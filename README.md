# Windowseat

**Sit back. It flies your PC.** Voice + screen agent for Windows 10/11. Full spec: [WINDOWSEAT.md](WINDOWSEAT.md).

## Install

Download `Windowseat-Setup.exe` (one file) and run it.

- Installs for your user only: no admin rights needed.
- Start menu: **Windowseat** (the app). `windowseat` also works in any new terminal.
- First start: add one AI account, test it, pick folders, try "open Notepad and type hello".
- Uninstall from Settings > Apps. It asks whether to also delete saved keys and history.
- Not code-signed yet: SmartScreen shows "Windows protected your PC" → More info → Run anyway.
- First job downloads Windows-MCP and its Python (about a minute, once).

Get it: GitHub > Actions > "Windows installer" > latest run > artifact `Windowseat-Setup`.
Build runs only by hand (Run workflow) or on a `v*` tag (also makes a release), to save Actions minutes.

## Use

- A small **pill** floats on the edge of your screen, over every app. Drag it where you like.
- **Click it** to open the panel. It already knows which window you were looking at, so
  "summarize this" or "draft a reply to this" just works. Quick buttons do the common ones.
- **Hold `ctrl+alt+space`**, speak, let go. No need to open anything.
- While it works, the panel folds back into the pill (so it never covers what it clicks).
  The pill shows each step live; ■ stops. The panel opens again with the result.
- ⚙ in the panel (or the tray menu) opens settings, history, usage and routines.
- **Esc twice** stops everything, even mid-action. Moving the mouse or typing pauses it.
- Cards ask before anything is sent, submitted, deleted, bought, installed or run. Only your real
  mouse/keyboard can answer them. Admin tasks also show Windows' own UAC prompt.
- "Undo that" restores the last job's file changes. "Save this as morning check" saves a routine;
  "run morning check" runs it.

## Commands

```powershell
windowseat ai add | list | test --all | models NAME | update NAME | remove NAME
windowseat use fast NAME:provider/model [--fallback]
windowseat run "open Notepad and type hello" [--save-as NAME]
windowseat ask "say hi"            # one model call, prints tokens and cost
windowseat app                     # the app (same as Start menu shortcut)
windowseat undo                    # last job's file changes
windowseat routine list | run NAME | remove NAME
windowseat connect microsoft | google | off   # optional email + calendar
windowseat usage                   # today's tokens and cost
windowseat speed [--set-fast]      # time per step per model
windowseat forget-all              # delete keys, connections, history
```

## Modules

| Module | Does |
|---|---|
| `keys.py` | Windows Credential Manager. Never a plain file. |
| `platforms.py`, `llm.py`, `usage.py` | AI accounts, router + fallbacks, token meter, cost, speed |
| `hands.py` | Windows-MCP client, kept warm. Screen tools only: no PowerShell/Registry/FileSystem/Process. |
| `safety.py` | Allow/ask/block per action, kill switch, user-input-wins, real-input check on cards |
| `files.py` | Chosen folders only, backup first, Recycle Bin, per-job undo, Word/Excel/PDF reading |
| `scripts.py` | Runs exactly the approved code, secrets stripped, time limit, Job Object |
| `admin.py` | Fixed admin task types from checked inputs, 60 s card, UAC helper re-checks fingerprint |
| `connect.py` | Optional Outlook (Graph) or Gmail + Calendar. Read/draft; send only with `allow_send`. |
| `agent.py` | Plan, route, act through gate, check, switch to `smart` after two failures |
| `voice.py` | Hold-to-talk, local faster-whisper, partial text every 0.5 s |
| `routines.py` | Saved goals + steps in words, never recorded clicks |
| `ui/` | Floating pill + panel (`overlay.py`), tray, action marker, cards, settings window, first-run |
| `installer/` | PyInstaller (two programs) + Inno Setup + bundled uv |

Config: `--config` > `WINDOWSEAT_CONFIG` > `./config.yaml` > `~/.windowseat/config.yaml`.

## Email and calendar (optional)

Agent reads Outlook or webmail on screen with no setup. For speed, connect directly:

- **Outlook / Microsoft 365:** register app in Entra admin center (Mobile and desktop, redirect
  `http://localhost`), then `windowseat connect microsoft`, paste client ID. Work mailboxes often need IT approval.
- **Gmail:** Desktop OAuth client in Google Cloud, enable Gmail + Calendar APIs, then `windowseat connect google`.
- Sending stays off until `connections.allow_send: true` + reconnect. Each send still asks.

## Build on your own PC

```powershell
git clone https://github.com/ppaladugula1993/windowseat.git
cd windowseat
.\build.ps1 -InstallTools   # first time only, then open a new PowerShell
.\build.ps1                 # -> dist\Windowseat-Setup.exe
.\build.ps1 -Try            # run from source without building
.\build.ps1 -SkipTests      # faster rebuild after git pull
```

If scripts are blocked: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

## Development

```powershell
pip install -e ".[all,dev]"
python -m pytest
python installer/build.py          # dist\windowseat\
iscc installer\windowseat.iss      # dist\Windowseat-Setup.exe
```

Tests use in-memory key store, scripted model, fake hands. `installer/ci_hands_check.py`
drives real Notepad through Windows-MCP on CI's Windows runner.
