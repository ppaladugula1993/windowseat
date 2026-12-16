"""What each platform asks for in `windowseat ai add`.

Model names change often: the examples are only defaults for the prompt.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Field:
    name: str                 # argument name passed to LiteLLM
    prompt: str
    secret: bool = False      # secrets go to Credential Manager, the rest to config.yaml
    env: str | None = None    # environment variable tried if Credential Manager has nothing
    default: str | None = None
    optional: bool = False


@dataclass(frozen=True)
class SignIn:
    id: str
    label: str
    fields: tuple[Field, ...] = ()
    login: str | None = None  # "azure": uses az login, no key stored
    note: str = ""


@dataclass(frozen=True)
class Region:
    label: str
    api_base: str | None      # None: ask for the URL (shown in the platform's console)


@dataclass(frozen=True)
class Platform:
    id: str
    label: str
    prefix: str               # LiteLLM provider prefix, without the slash
    example: str | None       # example model; None means the user must type one
    signins: tuple[SignIn, ...]
    regions: tuple[Region, ...] = ()
    note: str = ""
    china: bool = False


def _key(env: str | None, optional: bool = False) -> SignIn:
    return SignIn("key", "API key", (Field("api_key", "API key", secret=True, env=env, optional=optional),))


_CHINA_NOTE = ("This platform receives your screen text, emails and files, and may process them "
               "in China under its own terms. For work data, use only platforms your employer has approved.")
REGION_HINT = "Region must match the key: a China key usually fails on the international URL, and the other way round."

_AWS_REGION = Field("aws_region_name", "AWS region", default="us-east-1")
_AZ_BASE = Field("api_base", "Endpoint (from the resource page in the Azure portal)")
_AZ_VERSION = Field("api_version", "API version (from the Azure portal)")

PLATFORMS: dict[str, Platform] = {p.id: p for p in [
    Platform("anthropic", "Anthropic", "anthropic", "anthropic/claude-haiku-5-5", (_key("ANTHROPIC_API_KEY"),)),
    Platform("openai", "OpenAI", "openai", "openai/gpt-6-luna", (_key("OPENAI_API_KEY"),)),
    Platform("gemini", "Google Gemini", "gemini", "gemini/gemini-3.1-flash-lite", (_key("GEMINI_API_KEY"),)),
    Platform(
        "copilot", "GitHub Copilot", "github_copilot", "github_copilot/claude-haiku-latest",
        (SignIn("github", "GitHub login (no API key)",
                note="The first call prints a code. Open the GitHub link, enter the code, done."),),
        note=("Needs a Copilot plan; your plan and org policy decide which models work. Every call "
              "counts against your Copilot allowance. The sign-in token is a plain file, kept in "
              "~/.windowseat/github_copilot unless GITHUB_COPILOT_TOKEN_DIR says otherwise. If your "
              "org blocks the default sign-in app, set GITHUB_COPILOT_CLIENT_ID.")),
    Platform(
        "azure", "Azure OpenAI", "azure", None,
        (SignIn("key", "API key + endpoint", (Field("api_key", "API key", secret=True, env="AZURE_API_KEY"),
                                              _AZ_BASE, _AZ_VERSION)),
         SignIn("entra", "Microsoft Entra login (az login, no key stored)", (_AZ_BASE, _AZ_VERSION), login="azure",
                note="Run `az login` first. Your user needs a role such as Cognitive Services OpenAI User.")),
        note="The model name is your deployment name, e.g. azure/my-deployment."),
    Platform(
        "azure_ai", "Azure AI Foundry", "azure_ai", None,
        (SignIn("key", "API key + endpoint", (Field("api_key", "API key", secret=True, env="AZURE_AI_API_KEY"),
                                              Field("api_base", "Endpoint (from the Azure portal)"))),),
        note="The model name is your deployment name, e.g. azure_ai/my-deployment."),
    Platform(
        "bedrock", "AWS Bedrock", "bedrock", None,
        (SignIn("profile", "AWS profile / SSO (no key stored, best for company accounts)",
                (Field("aws_profile_name", "AWS profile name"), _AWS_REGION),
                note="Run `aws sso login --profile NAME` first, and again when it expires."),
         SignIn("apikey", "Bedrock API key (simplest; prefer a short-lived one)",
                (Field("api_key", "Bedrock API key", secret=True, env="AWS_BEARER_TOKEN_BEDROCK"), _AWS_REGION)),
         SignIn("access", "Access key + secret",
                (Field("aws_access_key_id", "Access key ID", secret=True, env="AWS_ACCESS_KEY_ID"),
                 Field("aws_secret_access_key", "Secret access key", secret=True, env="AWS_SECRET_ACCESS_KEY"),
                 _AWS_REGION),
                note="These often open far more than AI. Use a user limited to Bedrock model calls.")),
        note=("Copy the exact model ID from the Bedrock console. Many need a region prefix, "
              "e.g. bedrock/us.anthropic.claude-haiku-5-5.")),
    Platform(
        "vertex", "Google Vertex AI", "vertex_ai", "vertex_ai/claude-haiku-5-5",
        (SignIn("gcloud", "gcloud login (no key stored)",
                (Field("vertex_project", "Google Cloud project ID"),
                 Field("vertex_location", "Location", default="global")),
                note="Run `gcloud auth application-default login` first."),)),
    Platform("openrouter", "OpenRouter", "openrouter", "openrouter/anthropic/claude-haiku-5.5",
             (_key("OPENROUTER_API_KEY"),)),
    Platform(
        "ollama", "Ollama (local)", "ollama_chat", None,
        (SignIn("none", "No sign-in", (Field("api_base", "Ollama URL", default="http://localhost:11434"),)),),
        note="Runs on this PC. Nothing leaves it."),
    Platform(
        "custom", "Custom endpoint (LM Studio, vLLM, company gateway)", "openai", None,
        (SignIn("url", "URL + optional key",
                (Field("api_base", "Endpoint URL (https://, or http://localhost)"),
                 Field("api_key", "API key (Enter for none)", secret=True, optional=True))),),
        note="Only add endpoints you trust: they receive your screen content."),
    Platform(
        "mimo", "Xiaomi MiMo", "xiaomi_mimo", "xiaomi_mimo/mimo-v2.6-flash", (_key("XIAOMI_MIMO_API_KEY"),),
        regions=(Region("Standard key", "https://api.xiaomimimo.com/v1"),
                 Region("Token Plan key (starts tp- or ttp-)", "https://token-plan-cn.xiaomimimo.com/v1")),
        note=_CHINA_NOTE, china=True),
    Platform("deepseek", "DeepSeek", "deepseek", "deepseek/deepseek-flash", (_key("DEEPSEEK_API_KEY"),),
             note=_CHINA_NOTE, china=True),
    Platform(
        "qwen", "Alibaba Qwen", "dashscope", "dashscope/qwen3.8-flash", (_key("DASHSCOPE_API_KEY"),),
        regions=(Region("International", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"),
                 Region("China", "https://dashscope.aliyuncs.com/compatible-mode/v1")),
        note=_CHINA_NOTE, china=True),
    Platform(
        "kimi", "Moonshot Kimi", "moonshot", "moonshot/kimi-k3", (_key("MOONSHOT_API_KEY"),),
        regions=(Region("International", "https://api.moonshot.ai/v1"),
                 Region("China (URL from your console)", None)),
        note=_CHINA_NOTE, china=True),
    Platform(
        "glm", "Z.ai / Zhipu GLM", "zai", "zai/glm-5.2", (_key("ZAI_API_KEY"),),
        regions=(Region("International", "https://api.z.ai/api/paas/v4"),
                 Region("China (URL from your console)", None)),
        note=_CHINA_NOTE + " Some GLM models read text only: they use the UI tree, not screenshots.", china=True),
    Platform(
        "minimax", "MiniMax", "minimax", "minimax/MiniMax-M3", (_key("MINIMAX_API_KEY"),),
        regions=(Region("International", "https://api.minimax.io/v1"),
                 Region("China", "https://api.minimaxi.com/v1")),
        note=_CHINA_NOTE, china=True),
    Platform(
        "doubao", "ByteDance Doubao", "volcengine", None, (_key("ARK_API_KEY"),),
        regions=(Region("China", "https://ark.cn-beijing.volces.com/api/v3"),),
        note=_CHINA_NOTE, china=True),
    Platform(
        "tencent", "Tencent", "tencent", "tencent/hy4", (_key("TENCENT_API_KEY"),),
        regions=(Region("International", "https://tokenhub-intl.tencentcloudmaas.com/v1"),
                 Region("China (URL from your console)", None)),
        note=_CHINA_NOTE, china=True),
]}

OTHER = "other"  # any LiteLLM provider: asks for its prefix and fields


def get(platform_id: str) -> Platform | None:
    return PLATFORMS.get(platform_id)


def guess(account: dict) -> Platform | None:
    """Platform for an account: its `platform:` key, else the model prefix."""
    if account.get("platform") in PLATFORMS:
        return PLATFORMS[account["platform"]]
    prefix = str(account.get("model") or "").partition("/")[0]
    if account.get("login") == "azure":
        return PLATFORMS["azure"]
    for p in PLATFORMS.values():
        if prefix and p.prefix == prefix and p.id != "custom":
            return p
    return None


def other_regions(platform: Platform | None, api_base: str | None) -> list[Region]:
    """Regions the user did not pick: suggested when a key is rejected."""
    if not platform or len(platform.regions) < 2:
        return []
    return [r for r in platform.regions if r.api_base != api_base]
