from windowseat.hands import Screen
from windowseat.safety import Gate, Memory

SNAP = '''window "Inbox - Outlook"
[#1] (100,200) button "Send"  [action: click]
[#2] (300,200) edit "Password"  [action: type]
[#3] (500,200) edit "Search mail"  [action: type]
[#4] (700,200) edit "Message"  [action: type]
[#5] (900,200) button "Bold"  [action: click]
[#6] (50,50) button "Pay now"  [action: click]
https://mail.example.com/inbox
'''


def gate(tmp_path, **safety):
    cfg = {"allowed_apps": ["notepad.exe"], "blocked_apps": ["regedit.exe", "keepass.exe"],
           "blocked_sites": ["mybank.com"], "new_apps": "ask", "new_sites": "ask", **safety}
    return Gate(cfg, Memory.load(tmp_path / "approved.json"))


def test_screen_parse():
    s = Screen.parse(SNAP)
    assert s.elements[1].name == "Send" and s.elements[2].kind == "edit"
    assert s.focused_window == "Inbox - Outlook"
    assert s.url == "https://mail.example.com/inbox"
    assert s.at(102, 198).label == 1 and s.at(1500, 1500) is None


def test_new_app_asks_once_then_remembers(tmp_path):
    g = gate(tmp_path)
    d = g.app("Excel")
    assert d.action == "ask" and d.remember == "app:excel"
    g.memory.add(d.remember)
    assert gate(tmp_path).app("excel.exe").allowed  # saved for next time
    assert g.app("notepad").allowed


def test_blocked_app_and_terminals_refused_even_if_named(tmp_path):
    g = gate(tmp_path)
    assert g.app("regedit").action == "block"
    assert g.app("KeePass.exe").action == "block"
    for t in ("PowerShell", "cmd", "Windows Terminal", "Command Prompt"):
        assert g.app(t).action == "block"


def test_blocked_new_apps_mode(tmp_path):
    assert gate(tmp_path, new_apps="block").app("Excel").action == "block"


def test_clicks(tmp_path):
    g = gate(tmp_path)
    g.memory.add("site:mail.example.com")
    s = Screen.parse(SNAP)
    assert g.screen_action("Click", {"label": 1}, s).action == "ask"           # Send
    assert g.screen_action("Click", {"label": 5}, s).allowed                    # Bold
    assert g.screen_action("Click", {"loc": [1200, 900]}, s).action == "ask"   # unlabeled
    assert g.screen_action("Click", {"label": 6}, s).action == "block"         # money


def test_typing(tmp_path):
    g = gate(tmp_path)
    g.memory.add("site:mail.example.com")
    s = Screen.parse(SNAP)
    assert g.screen_action("Type", {"label": 2, "text": "x"}, s).action == "block"
    assert g.screen_action("Type", {"label": 4, "text": "4111 1111 1111 1111"}, s).action == "block"
    assert g.screen_action("Type", {"label": 3, "text": "invoice", "press_enter": True}, s).allowed
    assert g.screen_action("Type", {"label": 4, "text": "late", "press_enter": True}, s).action == "ask"
    assert g.screen_action("Type", {"label": 4, "text": "hello"}, s).allowed


def test_terminal_window_blocked(tmp_path):
    g = gate(tmp_path)
    s = Screen.parse('window "Windows PowerShell"\n[#1] (1,1) edit "Input"  [action: type]')
    assert g.screen_action("Type", {"label": 1, "text": "dir"}, s).action == "block"
    s = Screen.parse('window "main.py - VS Code"\n[#1] (1,1) edit "Terminal 1, powershell"  [action: type]')
    assert g.screen_action("Shortcut", {"shortcut": "win+r"}, s).action == "block"


def test_sites(tmp_path):
    g = gate(tmp_path)
    s = Screen.parse('window "Bank"\n[#1] (1,1) button "Details"  [action: click]\nhttps://www.mybank.com/x')
    assert g.screen_action("Click", {"label": 1}, s).action == "block"
    s = Screen.parse('window "Shop"\n[#1] (1,1) button "Details"  [action: click]\nhttps://shop.example.org/')
    d = g.screen_action("Click", {"label": 1}, s)
    assert d.action == "ask" and d.remember == "site:shop.example.org"
    assert g.screen_action("Snapshot", {}, s).allowed  # reading never asks


def test_files_and_scripts(tmp_path):
    g = gate(tmp_path, folders=[str(tmp_path)])
    assert g.files("read", [str(tmp_path / "a.txt")]).allowed
    assert g.files("edit", [str(tmp_path / "a.txt")]).action == "ask"
    assert g.files("delete", [str(tmp_path / "a.txt")]).card.title.startswith("Move 1")
    assert g.files("read", ["/etc/passwd"]).card.kind == "folder"
    d = g.script("Remove-Item x", ".ps1", str(tmp_path), "clean up", origin="an email")
    assert d.action == "ask" and "deletes files" in d.card.warning and "an email" in d.card.body
    assert gate(tmp_path, scripts="block").script("x", ".py", "/", "x").action == "block"
