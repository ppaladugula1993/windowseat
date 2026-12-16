# Windowseat

**Sit back. It flies your PC.** Voice + screen agent for Windows 10/11. Full spec: [WINDOWSEAT.md](WINDOWSEAT.md).

## Install

Download `Windowseat-Setup.exe` (one file) and run it.

- Installs for your user only: no admin rights, no UAC prompt.
- Puts `windowseat` on your PATH. Open a new terminal and run `windowseat ai add`.
- Uninstall from Settings > Apps. It asks whether to also delete your saved keys and history.
- Not code-signed yet, so Windows SmartScreen shows "Windows protected your PC": click More info > Run anyway.

Where to get it: GitHub > Actions > "Windows installer" > latest run > artifact `Windowseat-Setup`.
The build runs only by hand (Actions > Windows installer > Run workflow) or on a tag such as `v0.1.0`,
which also attaches it to a GitHub release. It does not run on every push, to save Actions minutes.

Build it yourself on Windows:

```powershell
pip install -e ".[all,dev]"
python installer/build.py                       # dist\windowseat\ (PyInstaller)
iscc installer\windowseat.iss                   # dist\Windowseat-Setup.exe (Inno Setup 6)
```

## Status

Milestone 1: AI accounts + model router.

```powershell
pip install -e ".[all,dev]"       # from source; the installer already includes everything
windowseat ai add                 # pick a platform, enter key (hidden), test, done
windowseat ai list                # never shows keys
windowseat ai test --all          # sign-in, tool calling, vision, speed
windowseat ai models NAME
windowseat ai update NAME
windowseat ai remove NAME         # also deletes its saved keys
windowseat use fast NAME:provider/model [--fallback]
windowseat ask "say hi"           # prints the reply, then tokens and cost
windowseat usage                  # today's totals
```

- Keys go to Windows Credential Manager (`keyring`). Never to `config.yaml` or any plain file.
- Config: `--config`, else `WINDOWSEAT_CONFIG`, else `./config.yaml`, else `~/.windowseat/config.yaml`.
- Usage history (`~/.windowseat/usage.jsonl`) keeps totals only: time, account, model, tokens, cost.

## Tests

```powershell
python -m pytest
```

Tests use an in-memory key store and fake replies: no real platform is called.
