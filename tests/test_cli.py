"""Milestone 1: add and test two accounts on different platforms, switch with `use`, print tokens and cost."""

import litellm
import pytest

from tests import fakes
from windowseat import cli, config, keys

ANTHROPIC_KEY = "sk-ant-cli-0123456789abcdefghij"
QWEN_KEY = "sk-qwen-cli-0123456789abcdefghij"


@pytest.fixture
def cfg_file(tmp_path, monkeypatch):
    monkeypatch.setattr(litellm, "completion", fakes.tool_reply())
    monkeypatch.setattr(litellm, "stream_chunk_builder", fakes.fake_builder)
    return tmp_path / "config.yaml"


def feed(monkeypatch, answers, secrets):
    answers, secrets = iter(answers), iter(secrets)
    monkeypatch.setattr("builtins.input", lambda _="": next(answers))
    monkeypatch.setattr(cli, "secret", lambda _="": next(secrets))


def run(file, *argv):
    return cli.main(["--config", str(file), *argv])


def test_add_two_platforms_test_use_and_ask(cfg_file, monkeypatch, capsys):
    # Anthropic: name default, model default, then "yes" to make it the fast model.
    feed(monkeypatch, ["", "", "y"], [ANTHROPIC_KEY])
    assert run(cfg_file, "ai", "add", "anthropic") == 0
    # Qwen: pick region 2 (China), model default.
    feed(monkeypatch, ["2", ""], [QWEN_KEY])
    assert run(cfg_file, "ai", "add", "qwen", "--name", "qwen-cn") == 0

    data = config.load(cfg_file)
    assert data["roles"]["fast"] == ["anthropic:anthropic/claude-haiku-5-5"]
    assert data["accounts"]["qwen-cn"]["settings"]["api_base"].startswith("https://dashscope.aliyuncs.com")
    assert data["accounts"]["anthropic"]["tested"]["ok"] is True
    assert keys.get("qwen-cn", "api_key") == QWEN_KEY
    text = cfg_file.read_text()
    assert ANTHROPIC_KEY not in text and QWEN_KEY not in text

    assert run(cfg_file, "ai", "test", "--all") == 0
    assert run(cfg_file, "use", "fast", "qwen-cn:dashscope/qwen3.8-flash") == 0
    assert config.load(cfg_file)["roles"]["fast"] == ["qwen-cn:dashscope/qwen3.8-flash"]

    monkeypatch.setattr(litellm, "completion", fakes.mock_text("Hello from Qwen"))
    monkeypatch.setattr(litellm, "stream_chunk_builder", fakes.REAL_BUILDER)
    capsys.readouterr()
    assert run(cfg_file, "ask", "say", "hi") == 0
    out = capsys.readouterr().out
    assert "Hello from Qwen" in out
    assert "[dashscope/qwen3.8-flash]" in out and " in · " in out and " out · " in out

    assert run(cfg_file, "ai", "list") == 0
    listing = capsys.readouterr().out
    assert ANTHROPIC_KEY not in listing and QWEN_KEY not in listing
    assert "api_key saved" in listing and "dashscope.aliyuncs.com" in listing


def test_second_account_on_platform_has_no_env_fallback(cfg_file, monkeypatch):
    feed(monkeypatch, ["", "", "n"], ["key-one-123456"])
    run(cfg_file, "ai", "add", "anthropic")
    feed(monkeypatch, ["", "n"], ["key-two-123456"])
    run(cfg_file, "ai", "add", "anthropic", "--name", "anthropic-2")
    data = config.load(cfg_file)
    assert data["accounts"]["anthropic"]["secrets"]["api_key"] == "ANTHROPIC_API_KEY"
    assert data["accounts"]["anthropic-2"]["secrets"]["api_key"] is None


def test_custom_endpoint_rejects_plain_http(cfg_file, monkeypatch, capsys):
    feed(monkeypatch, ["http://gw.example.com/v1", "https://gw.example.com/v1", "openai/my-model", "n"], [""])
    run(cfg_file, "ai", "add", "custom", "--name", "gw")
    assert "must start with https://" in capsys.readouterr().out
    assert config.load(cfg_file)["accounts"]["gw"]["settings"]["api_base"] == "https://gw.example.com/v1"


def test_remove_deletes_keys_and_role_entries(cfg_file, monkeypatch):
    feed(monkeypatch, ["", "", "y"], [ANTHROPIC_KEY])
    run(cfg_file, "ai", "add", "anthropic")
    assert run(cfg_file, "ai", "remove", "anthropic", "-y") == 0
    data = config.load(cfg_file)
    assert "anthropic" not in data["accounts"]
    assert data["roles"]["fast"] == []
    assert keys.get("anthropic", "api_key") is None


def test_use_rejects_unknown_account(cfg_file):
    with pytest.raises(SystemExit, match="No account called nope"):
        run(cfg_file, "use", "fast", "nope:openai/x")


def test_config_comments_survive_a_save(tmp_path):
    file = tmp_path / "config.yaml"
    file.write_text("# keep me\naccounts: {}\nroles:\n  fast: []  # and me\n")
    data = config.load(file)
    data["roles"]["smart"] = ["a:b/c"]
    config.save(data, file)
    text = file.read_text()
    assert "# keep me" in text and "# and me" in text


def test_forget_all_deletes_keys_and_history(cfg_file, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "HOME", tmp_path / "home")
    (tmp_path / "home").mkdir()
    history = tmp_path / "home" / "usage.jsonl"
    history.write_text("{}\n")
    feed(monkeypatch, ["", "", "y"], [ANTHROPIC_KEY])
    run(cfg_file, "ai", "add", "anthropic")
    assert run(cfg_file, "forget-all", "--yes") == 0
    assert keys.get("anthropic", "api_key") is None
    assert not history.exists()
    assert cfg_file.exists()
