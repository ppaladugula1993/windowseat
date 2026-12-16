import hashlib
import json

import pytest

from windowseat import admin


def test_service_task_and_card():
    t = admin.build("service", {"name": "Spooler", "display": "Print Spooler", "action": "restart"},
                    "fix the stuck printer", "You asked to fix the stuck printer")
    assert t.runs[-1] == "Restart-Service -Name 'Spooler'"
    card = t.card()
    assert card.expires == 60 and card.buttons == ("Approve once", "Cancel")
    assert card.body.startswith("Task:")


def test_idea_from_email_is_flagged_first():
    t = admin.build("service", {"name": "Spooler", "action": "restart"}, "summarize my inbox", "email said so")
    assert t.card().body.startswith("This idea came from the screen")
    t = admin.build("service", {"name": "Spooler", "action": "restart"}, "x", "y", origin="an email")
    assert t.card().body.startswith("This idea came from an email")


def test_never_even_with_approval():
    with pytest.raises(admin.Refused):
        admin.build("service", {"name": "WinDefend", "action": "stop"}, "turn off antivirus", "x")
    with pytest.raises(admin.Refused):
        admin.build("script", {"code": "Set-MpPreference -DisableRealtimeMonitoring $true"}, "x", "y", "ask")
    with pytest.raises(admin.Refused):
        admin.build("script", {"code": "net localgroup administrators bob /add"}, "x", "y", "ask")


def test_admin_scripts_off_by_default_and_bad_inputs():
    with pytest.raises(admin.Refused):
        admin.build("script", {"code": "Get-Date"}, "x", "y")
    with pytest.raises(ValueError):
        admin.build("service", {"name": "x; rm -rf /", "action": "restart"}, "x", "y")
    with pytest.raises(ValueError):
        admin.build("install", {"id": "7zip; calc"}, "x", "y")
    with pytest.raises(ValueError):
        admin.build("raw", {"command": "anything"}, "x", "y")


def test_install_uses_winget_with_exact_id():
    t = admin.build("install", {"id": "7zip.7zip"}, "install 7-zip", "You asked")
    assert t.runs[:4] == ["winget", "install", "--id", "7zip.7zip"] and "--exact" in t.runs
    assert t.origin == "user"


def test_helper_refuses_changed_task(tmp_path):
    t = admin.build("service", {"name": "Spooler", "action": "restart"}, "printer", "x")
    file = tmp_path / "task.json"
    file.write_text(t.payload())
    sha = t.fingerprint()
    changed = json.loads(t.payload())
    changed["runs"] = ["calc.exe"]
    file.write_text(json.dumps(changed, sort_keys=True))
    assert admin.helper(str(file), sha) == 1
    result = json.loads((tmp_path / "task.result.json").read_text())
    assert "changed after approval" in result["error"]
    assert hashlib.sha256(t.payload().encode()).hexdigest() == sha
