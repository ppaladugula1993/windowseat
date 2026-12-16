from windowseat.hands import Screen

# Layout as Windows-MCP 0.9 renders it (tabulate window tables + semantic tree).
SNAPSHOT = '''
Focused Window:
Name                  Depth  Status      Width    Height    Handle
------------------  -------  --------  -------  --------  --------
Untitled - Notepad        0  Normal       1024       768    123456

Opened Windows:
Name                  Depth  Status      Width    Height    Handle
------------------  -------  --------  -------  --------  --------
Untitled - Notepad        0  Normal       1024       768    123456
Program Manager           1  Normal       1024       768         1

UI Tree:
desktop
└── window "Untitled - Notepad"
    ├── [#0] (500,400) document "Text editor"  [action: type]
    ├── (30,20) menuitem "File"  [action: click]
    └── [#1] (90,20) button "Say \\"hi\\""  [action: click]  [state:on]
'''


def test_parse_real_layout():
    screen = Screen.parse(SNAPSHOT)
    assert screen.windows == ["Untitled - Notepad", "Program Manager"]
    assert screen.focused_window == "Untitled - Notepad"
    assert screen.elements[0].kind == "document" and (screen.elements[0].x, screen.elements[0].y) == (500, 400)
    assert screen.elements[1].name == 'Say \\"hi\\"'
    unlabeled = [e for k, e in screen.elements.items() if k < 0]
    assert [e.name for e in unlabeled] == ["File"]
    assert screen.at(32, 22).name == "File"


def test_no_windows():
    assert Screen.parse("Focused Window:\nNo active window found\n").windows == []
