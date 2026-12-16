"""Model router: one call format for every account in config.yaml."""

import base64
import os
import re
import struct
import time
import zlib
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

import litellm

from . import keys, platforms
from .usage import Meter

TIMEOUT = 30
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}

litellm.suppress_debug_info = True
litellm.telemetry = False


class NotReady(Exception):
    """The account can't be used yet: missing key, bad config, missing package."""


class CallFailed(Exception):
    """The platform refused or failed the call. The message never holds a secret."""


class NoModelWorked(RuntimeError):
    pass


def is_local(url: str | None) -> bool:
    return bool(url) and urlparse(url).hostname in LOCAL_HOSTS


def check_url(url: str) -> str:
    """Endpoints must use https://, except on this PC."""
    url = url.strip().rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme == "https" and parsed.hostname:
        return url
    if parsed.scheme == "http" and is_local(url):
        return url
    raise ValueError("Endpoint must start with https:// (http:// is allowed only for localhost).")


def split(entry: str) -> tuple[str, str]:
    name, _, model = str(entry).partition(":")
    if not name or not model:
        raise ValueError(f"'{entry}' should look like account:provider/model")
    return name, model


@lru_cache
def azure_login():
    try:
        from azure.identity import DefaultAzureCredential, get_bearer_token_provider
    except ImportError:
        raise NotReady("Entra login needs azure-identity: pip install azure-identity") from None
    return get_bearer_token_provider(
        DefaultAzureCredential(), "https://cognitiveservices.azure.com/.default")


def _copilot_token_dir() -> None:
    """LiteLLM keeps the Copilot token as a plain file. Keep it in a folder only this user can open."""
    if os.getenv("GITHUB_COPILOT_TOKEN_DIR"):
        return
    folder = Path.home() / ".windowseat" / "github_copilot"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder.chmod(0o700)  # Windows: the folder is already inside the user's own profile
    except OSError:
        pass
    os.environ["GITHUB_COPILOT_TOKEN_DIR"] = str(folder)


def connect(name: str, account: dict | None) -> dict:
    """Turn one account from config.yaml into arguments for the model call."""
    account = account or {}
    args = dict(account.get("settings") or {})
    for field, env in (account.get("secrets") or {}).items():
        value = keys.get(name, field, env)
        if not value:
            raise NotReady(f"{field} not saved. Run: windowseat ai update {name}")
        args[field] = value
    if account.get("login") == "azure":
        args["azure_ad_token_provider"] = azure_login()
    elif "api_base" in args and "api_key" not in args:
        # Stops an OPENAI_API_KEY in the environment from going to a custom endpoint.
        args["api_key"] = "not-needed"
    if account.get("platform") == "copilot":
        _copilot_token_dir()
    return args


def price_note(account: dict, model: str) -> str | None:
    if account.get("platform") == "copilot" or model.startswith("github_copilot/"):
        return "uses your plan"
    if model.startswith(("ollama/", "ollama_chat/")) or is_local((account.get("settings") or {}).get("api_base")):
        return "free, local"
    return None


# --- Error messages -------------------------------------------------------------------------

_TOKENISH = re.compile(r"[A-Za-z0-9_\-+/=.]{24,}")
_AUTH_NAMES = ("AuthenticationError", "ClientAuthenticationError", "CredentialUnavailableError",
               "NoCredentialsError", "TokenRetrievalError", "UnauthorizedSSOTokenError",
               "SSOTokenLoadError", "DefaultCredentialsError", "RefreshError")
_AUTH_WORDS = ("token has expired", "expired token", "invalid api key", "invalid_api_key",
               "incorrect api key", "az login", "sso session", "aws sso login")


def _chain(exc: BaseException):
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        yield exc
        exc = exc.__cause__ or exc.__context__


def redact(text: str, secrets: list[str]) -> str:
    for value in secrets:
        if value and len(value) >= 6:
            text = text.replace(value, "***")
    return _TOKENISH.sub("***", text)


def explain(exc: Exception, name: str, account: dict, model: str, secrets: list[str] = ()) -> str:
    """Plain words and the next step. Never includes a key."""
    chain = list(_chain(exc))
    types = {type(e).__name__ for e in chain}
    text = " ".join(str(e) for e in chain).lower()
    settings = account.get("settings") or {}

    if types & {"PermissionDeniedError"}:
        return f"Signed in, but no access to {model}. Check the model is enabled for this account."
    if types & set(_AUTH_NAMES) or any(w in text for w in _AUTH_WORDS):
        if account.get("login") == "azure":
            hint = "Azure sign-in missing or expired. Run: az login"
        elif settings.get("aws_profile_name"):
            hint = f"AWS sign-in missing or expired. Run: aws sso login --profile {settings['aws_profile_name']}"
        elif account.get("platform") == "vertex" or model.startswith("vertex_ai/"):
            hint = "Google sign-in missing or expired. Run: gcloud auth application-default login"
        elif account.get("platform") == "copilot":
            hint = "GitHub sign-in failed. Check your Copilot plan, then try again to get a new code."
        else:
            hint = f"Key rejected (wrong, expired or revoked). Run: windowseat ai update {name}"
        others = platforms.other_regions(platforms.guess(account), settings.get("api_base"))
        if others:
            hint += ". " + platforms.REGION_HINT + " Try: " + " or ".join(r.label for r in others)
        return hint
    if "NotFoundError" in types:
        return f"Model not found: {model}. Check the exact name (Azure: your deployment name)."
    if "RateLimitError" in types:
        return "Rate limit or quota reached. Wait, or check the plan's limits."
    if "Timeout" in types or "TimeoutError" in types:
        return f"No answer in {TIMEOUT} seconds."
    if "APIConnectionError" in types or "ConnectionError" in types:
        return "Could not reach the endpoint. Check the URL and the network."
    if "ContextWindowExceededError" in types:
        return "Request too long for this model."
    detail = redact(str(exc).strip().splitlines()[0] if str(exc).strip() else "", list(secrets))[:200]
    return f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__


# --- Calls ------------------------------------------------------------------------------------

def call(config: dict, entry: str, messages: list, tools: list | None = None,
         meter: Meter | None = None, **extra):
    """One account:model. Return the reply message, or raise NotReady / CallFailed / LimitReached."""
    meter = meter if meter is not None else Meter()
    name, model = split(entry)
    accounts = config.get("accounts") or {}
    if name not in accounts:
        raise NotReady(f"no account called {name}")
    account = accounts[name] or {}
    args = connect(name, account)
    secrets = [str(args[f]) for f in (account.get("secrets") or {}) if args.get(f)]
    if tools:
        args["tools"] = tools
    meter.note, meter.account = price_note(account, model), name
    meter.start(model, messages, tools)  # raises LimitReached, which must reach the user
    chunks, reported = [], False
    try:
        for chunk in litellm.completion(
            model=model, messages=messages, timeout=TIMEOUT, stream=True,
            stream_options={"include_usage": True}, **args, **extra
        ):
            chunks.append(chunk)
            reported = reported or bool(getattr(chunk, "usage", None))
            meter.chunk(chunk)
        reply = litellm.stream_chunk_builder(chunks, messages=messages)
        message = reply.choices[0].message
    except Exception as exc:
        meter.failed()
        raise CallFailed(explain(exc, name, account, model, secrets)) from None
    meter.finish(model, reply, reported)
    return message


def ask(config: dict, role: str, messages: list, tools: list | None = None,
        meter: Meter | None = None, **extra):
    """Try each account:model for the role in order. Return the first full reply."""
    meter = meter if meter is not None else Meter()
    entries = (config.get("roles") or {}).get(role) or []
    if not entries:
        raise NoModelWorked(f"No model set for '{role}'. Run: windowseat use {role} ACCOUNT:MODEL")
    errors = []
    for entry in entries:
        try:
            return call(config, entry, messages, tools, meter, **extra)
        except (NotReady, CallFailed, ValueError) as exc:
            errors.append(f"{entry}: {exc}")
    raise NoModelWorked("No model worked. " + "; ".join(errors))


# --- Account test -----------------------------------------------------------------------------

PING = {"type": "function", "function": {
    "name": "ping", "description": "Answer a connection test.",
    "parameters": {"type": "object", "properties": {"word": {"type": "string"}}, "required": ["word"]}}}


def _red_png(size: int = 16) -> str:
    def part(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = b"".join(b"\x00" + b"\xff\x00\x00" * size for _ in range(size))
    png = (b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
           + part(b"IDAT", zlib.compress(rows)) + part(b"IEND", b""))
    return "data:image/png;base64," + base64.b64encode(png).decode()


def test_account(config: dict, name: str, model: str, meter: Meter | None = None) -> dict:
    """Check sign-in, tool calling and vision. Returns a result dict for config.yaml."""
    meter = meter if meter is not None else Meter()
    entry = f"{name}:{model}"
    result = {"at": time.strftime("%Y-%m-%d %H:%M"), "model": model, "ok": False,
              "tools": False, "vision": False, "usage": False, "seconds": None, "error": None}
    started = time.monotonic()
    try:
        message = call(config, entry, [{"role": "user", "content":
                       "Connection test. Call the ping tool with word set to ok. Reply with nothing else."}],
                       [PING], meter, max_tokens=200)
    except (NotReady, CallFailed, ValueError) as exc:
        result["error"] = str(exc)
        return result
    result["seconds"] = round(time.monotonic() - started, 2)
    result["usage"] = not meter.estimated
    result["tools"] = bool(getattr(message, "tool_calls", None))
    if not result["tools"]:
        result["error"] = "No tool call. Windowseat needs a model that supports tool calling."
        return result
    result["ok"] = True
    try:
        seen = call(config, entry, [{"role": "user", "content": [
            {"type": "text", "text": "What colour is this square? One word."},
            {"type": "image_url", "image_url": {"url": _red_png()}}]}], None, meter, max_tokens=20)
        result["vision"] = "red" in (seen.content or "").lower()
    except (NotReady, CallFailed, ValueError):
        result["vision"] = False
    return result


def list_models(name: str, account: dict) -> tuple[list[str], bool]:
    """Models for an account. (models, True) if the platform listed them, else LiteLLM's known list."""
    platform = platforms.guess(account)
    prefix = platform.prefix if platform else str(account.get("model") or "").partition("/")[0]
    args = connect(name, account)
    try:
        models = litellm.get_valid_models(check_provider_endpoint=True, custom_llm_provider=prefix,
                                          api_key=args.get("api_key"), api_base=args.get("api_base"))
        if models:
            return sorted({m if "/" in m else f"{prefix}/{m}" for m in models}), True
    except Exception:
        pass
    known = litellm.models_by_provider.get(prefix, [])
    return sorted({m if m.startswith(prefix + "/") else f"{prefix}/{m}" for m in known}), False
