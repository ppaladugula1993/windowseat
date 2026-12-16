import litellm
import pytest

from tests import fakes
from windowseat import keys, llm, usage


def test_limit_reached_pauses_before_any_call(monkeypatch):
    called = []
    monkeypatch.setattr(litellm, "completion", lambda **kw: called.append(kw))
    keys.save("a", "api_key", "key-a-123456")
    config = {"accounts": {"a": {"secrets": {"api_key": None}}}, "roles": {"fast": ["a:openai/gpt-4o-mini"]}}
    meter = usage.Meter(stop_at=5)
    with pytest.raises(usage.LimitReached):
        llm.ask(config, "fast", [{"role": "user", "content": "a long enough message " * 20}], meter=meter)
    assert not called


def test_unknown_price_never_shows_zero(monkeypatch):
    keys.save("c", "api_key", "key-c-123456")
    monkeypatch.setattr(litellm, "completion", fakes.mock_text("hi there"))
    config = {"accounts": {"c": {"secrets": {"api_key": None},
                                 "settings": {"api_base": "https://gw.example.com/v1"}}}}
    meter = usage.Meter()
    llm.call(config, "c:openai/totally-made-up-model-9", [{"role": "user", "content": "hi"}], meter=meter)
    assert "price unknown" in meter.line()
    assert "$0" not in meter.line()


def test_local_and_copilot_price_notes():
    assert llm.price_note({"settings": {"api_base": "http://localhost:11434"}}, "ollama_chat/x") == "free, local"
    assert llm.price_note({"platform": "copilot"}, "github_copilot/x") == "uses your plan"


def test_meter_shows_estimate_while_live_then_real_numbers():
    meter = usage.Meter()
    meter.talking(4300, "open notepad please")
    assert meter.line().startswith("~4,30")
    reply = litellm.ModelResponse(usage={"prompt_tokens": 4305, "completion_tokens": 102, "total_tokens": 4407})
    meter.finish("anthropic/claude-haiku-4-5", reply)
    assert meter.line().startswith("4,305 in · 102 out · $")


def test_history_keeps_totals_only(tmp_path):
    meter = usage.Meter()
    meter.input, meter.output, meter.cost = 10, 2, 0.001
    file = tmp_path / "u.jsonl"
    usage.record(meter, "a", "openai/x", file)
    text = file.read_text()
    assert '"input": 10' in text and "content" not in text
    assert usage.today(file)["input"] == 10
