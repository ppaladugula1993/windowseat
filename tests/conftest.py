import keyring
import pytest

from tests.memkeyring import Memory
from windowseat import usage


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """Fresh in-memory key store, no real key env vars, history in a temp folder."""
    store = Memory()
    keyring.set_keyring(store)
    for var in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "DASHSCOPE_API_KEY", "WINDOWSEAT_CONFIG"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(usage, "HISTORY", tmp_path / "usage.jsonl")
    monkeypatch.setattr("windowseat.llm.Path.home", lambda: tmp_path)
    return store
