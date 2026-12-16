import litellm
import pytest

from tests import fakes
from windowseat import keys, llm, usage

KEY = "sk-ant-test-0123456789abcdefghijklmnop"


def cfg(**accounts):
    return {"accounts": accounts, "roles": {}}


# --- Missing key -------------------------------------------------------------------------------

def test_missing_key_gives_clear_message_and_no_call(monkeypatch):
    called = []
    monkeypatch.setattr(litellm, "completion", lambda **kw: called.append(kw))
    config = cfg(anthropic={"secrets": {"api_key": "ANTHROPIC_API_KEY"}})
    config["roles"]["fast"] = ["anthropic:anthropic/claude-haiku-5-5"]
    with pytest.raises(llm.NoModelWorked) as err:
        llm.ask(config, "fast", [{"role": "user", "content": "hi"}])
    assert "api_key not saved" in str(err.value)
    assert "windowseat ai update anthropic" in str(err.value)
    assert not called


def test_env_var_used_when_nothing_saved(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    args = llm.connect("anthropic", {"secrets": {"api_key": "ANTHROPIC_API_KEY"}})
    assert args["api_key"] == KEY


def test_unknown_role_and_account():
    with pytest.raises(llm.NoModelWorked, match="windowseat use fast"):
        llm.ask(cfg(), "fast", [])
    config = cfg()
    config["roles"]["fast"] = ["ghost:openai/x"]
    with pytest.raises(llm.NoModelWorked, match="no account called ghost"):
        llm.ask(config, "fast", [{"role": "user", "content": "hi"}])


# --- Failed model -----------------------------------------------------------------------------

def test_wrong_key_message_never_shows_key(monkeypatch):
    keys.save("anthropic", "api_key", KEY)
    err = litellm.AuthenticationError(f"invalid x-api-key {KEY}", llm_provider="anthropic",
                                      model="claude-haiku-5-5")
    monkeypatch.setattr(litellm, "completion", fakes.raises(err))
    config = cfg(anthropic={"secrets": {"api_key": "ANTHROPIC_API_KEY"}})
    config["roles"]["fast"] = ["anthropic:anthropic/claude-haiku-5-5"]
    with pytest.raises(llm.NoModelWorked) as exc:
        llm.ask(config, "fast", [{"role": "user", "content": "hi"}])
    text = str(exc.value)
    assert "Key rejected" in text and "windowseat ai update anthropic" in text
    assert KEY not in text and KEY[:12] not in text


def test_other_error_detail_is_redacted(monkeypatch):
    keys.save("custom", "api_key", "shortsecret99")
    err = litellm.BadRequestError("bad thing near shortsecret99", model="x", llm_provider="openai")
    monkeypatch.setattr(litellm, "completion", fakes.raises(err))
    config = cfg(custom={"secrets": {"api_key": None}, "settings": {"api_base": "https://gw.example.com"}})
    with pytest.raises(llm.CallFailed) as exc:
        llm.call(config, "custom:openai/m", [{"role": "user", "content": "hi"}])
    assert "shortsecret99" not in str(exc.value)
    assert "BadRequestError" in str(exc.value)


def test_falls_back_to_next_entry_and_counts_tokens(monkeypatch):
    keys.save("a", "api_key", "key-a-123456")
    keys.save("b", "api_key", "key-b-123456")
    calls = []

    def fake(**kw):
        calls.append(kw["api_key"])
        if kw["api_key"] == "key-a-123456":
            raise litellm.APIConnectionError("down", llm_provider="openai", model="m")
        return fakes.mock_text("hello")(**kw)

    monkeypatch.setattr(litellm, "completion", fake)
    config = cfg(a={"secrets": {"api_key": None}}, b={"secrets": {"api_key": None}})
    config["roles"]["fast"] = ["a:openai/gpt-4o-mini", "b:openai/gpt-4o-mini"]
    meter = usage.Meter()
    msg = llm.ask(config, "fast", [{"role": "user", "content": "hi"}], meter=meter)
    assert msg.content == "hello"
    assert calls == ["key-a-123456", "key-b-123456"]
    assert meter.account == "b" and meter.input > 0 and meter.output > 0
    assert meter.cost_known and meter.price().startswith("$")


def test_expired_logins_name_the_command(monkeypatch):
    class ClientAuthenticationError(Exception):
        pass
    azure = {"login": "azure", "settings": {"api_base": "https://x.openai.azure.com"}}
    assert "az login" in llm.explain(ClientAuthenticationError("token"), "az", azure, "azure/d")
    aws = {"settings": {"aws_profile_name": "work"}}
    exc = Exception("Error when retrieving token from sso: Token has expired and refresh failed")
    assert "aws sso login --profile work" in llm.explain(exc, "aws", aws, "bedrock/x")


def test_china_key_on_wrong_region_suggests_other(monkeypatch):
    keys.save("qwen", "api_key", "sk-qwen-123456")
    err = litellm.AuthenticationError("Invalid API-key provided.", llm_provider="dashscope", model="q")
    monkeypatch.setattr(litellm, "completion", fakes.raises(err))
    config = cfg(qwen={"platform": "qwen", "secrets": {"api_key": "DASHSCOPE_API_KEY"},
                       "settings": {"api_base": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"}})
    with pytest.raises(llm.CallFailed) as exc:
        llm.call(config, "qwen:dashscope/qwen3.8-flash", [{"role": "user", "content": "hi"}])
    assert "Try: China" in str(exc.value)


# --- Accounts ---------------------------------------------------------------------------------

def test_custom_endpoint_without_key_never_gets_openai_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-real-openai-key")
    args = llm.connect("lmstudio", {"settings": {"api_base": "http://localhost:1234/v1"}})
    assert args["api_key"] == "not-needed"


def test_two_accounts_on_one_platform_use_their_own_keys():
    keys.save("azure-work", "api_key", "work-key-123")
    keys.save("azure-test", "api_key", "test-key-456")
    a = llm.connect("azure-work", {"secrets": {"api_key": "AZURE_API_KEY"},
                                   "settings": {"api_base": "https://work.openai.azure.com"}})
    b = llm.connect("azure-test", {"secrets": {"api_key": None},
                                   "settings": {"api_base": "https://test.openai.azure.com"}})
    assert (a["api_key"], a["api_base"]) == ("work-key-123", "https://work.openai.azure.com")
    assert (b["api_key"], b["api_base"]) == ("test-key-456", "https://test.openai.azure.com")


def test_https_required_except_localhost():
    assert llm.check_url("https://gw.example.com/v1/") == "https://gw.example.com/v1"
    assert llm.check_url("http://localhost:1234/v1")
    assert llm.check_url("http://127.0.0.1:11434")
    with pytest.raises(ValueError):
        llm.check_url("http://gw.example.com/v1")
    with pytest.raises(ValueError):
        llm.check_url("ftp://localhost")


def test_long_secret_refused():
    with pytest.raises(ValueError, match="Credential Manager"):
        keys.save("vertex", "json", "x" * 1500)


# --- Account test -----------------------------------------------------------------------------

def test_account_test_checks_tools_and_vision(monkeypatch):
    keys.save("a", "api_key", "key-a-123456")
    monkeypatch.setattr(litellm, "completion", fakes.tool_reply())
    monkeypatch.setattr(litellm, "stream_chunk_builder", fakes.fake_builder)
    result = llm.test_account(cfg(a={"secrets": {"api_key": None}}), "a", "openai/gpt-4o-mini")
    assert result["ok"] and result["tools"] and result["vision"]


def test_text_only_model_reported_without_vision(monkeypatch):
    keys.save("glm", "api_key", "key-glm-123456")
    monkeypatch.setattr(litellm, "completion", fakes.tool_reply(vision_answer="I cannot see images"))
    monkeypatch.setattr(litellm, "stream_chunk_builder", fakes.fake_builder)
    result = llm.test_account(cfg(glm={"secrets": {"api_key": None}}), "glm", "zai/glm-5.2")
    assert result["ok"] and not result["vision"]


def test_model_without_tool_calling_fails_test(monkeypatch):
    keys.save("a", "api_key", "key-a-123456")
    monkeypatch.setattr(litellm, "completion", fakes.mock_text("I can't call tools"))
    result = llm.test_account(cfg(a={"secrets": {"api_key": None}}), "a", "openai/gpt-4o-mini")
    assert not result["ok"] and "tool calling" in result["error"]
