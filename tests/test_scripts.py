import os
import time

import pytest

from windowseat import scripts


def test_changed_by_one_character_not_run(tmp_path):
    code = "print('hi')"
    ok = scripts.fingerprint(code, ".py", str(tmp_path))
    with pytest.raises(PermissionError):
        scripts.run(code + " ", ".py", str(tmp_path), ok)
    assert scripts.run(code, ".py", str(tmp_path), ok).stdout.strip() == "hi"


def test_script_finds_no_api_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp")
    code = "import os; print(sorted(k for k in os.environ if 'KEY' in k or 'TOKEN' in k))"
    out = scripts.run(code, ".py", str(tmp_path), scripts.fingerprint(code, ".py", str(tmp_path)))
    assert out.stdout.strip() == "[]"


def test_timeout_stops_script_and_children(tmp_path):
    marker = tmp_path / "child_alive"
    code = ("import subprocess, sys, time\n"
            f"subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(3); open(\"{marker.as_posix()}\", \"w\")'])\n"
            "time.sleep(60)\n")
    started = time.monotonic()
    result = scripts.run(code, ".py", str(tmp_path), scripts.fingerprint(code, ".py", str(tmp_path)), timeout=1)
    assert result.timed_out and time.monotonic() - started < 10
    time.sleep(4)
    assert not marker.exists()


def test_flags():
    assert "deletes files" in scripts.flags("Remove-Item C:\\x -Recurse")
    assert "downloads" in scripts.flags("Invoke-WebRequest https://x")
    assert scripts.flags("Get-ChildItem") == []
