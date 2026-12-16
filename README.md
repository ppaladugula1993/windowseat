# Windowseat

**Sit back. It flies your PC.** Voice + screen agent for Windows 10/11. Full spec: [WINDOWSEAT.md](WINDOWSEAT.md).

## Status

Milestone 1: AI accounts + model router.

```powershell
pip install -e ".[dev]"           # add ".[azure]" for Entra login, ".[vertex]" for Vertex AI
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
