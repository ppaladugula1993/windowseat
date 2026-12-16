"""Saved routines: a named goal plus the steps in plain words. Never recorded clicks.

Running one re-reads the screen at each step, so it still works after windows move, and
every confirmation still applies.
"""

import json
import re
import time
from pathlib import Path

FOLDER = Path.home() / ".windowseat" / "routines"


def _file(name: str, folder: Path) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if not slug:
        raise ValueError("Give the routine a name.")
    return folder / f"{slug}.json"


def save(name: str, goal: str, steps: list[str], folder: Path = FOLDER) -> Path:
    file = _file(name, folder)
    file.parent.mkdir(parents=True, exist_ok=True)
    # Keep the words of each step, drop approvals and blocked attempts: they are asked again anyway.
    keep = [s for s in steps if not s.startswith(("Approved:", "Declined:", "Blocked:", "Reading the screen"))]
    file.write_text(json.dumps({"name": name, "goal": goal, "steps": keep,
                                "saved": time.strftime("%Y-%m-%d %H:%M")}, indent=1), encoding="utf-8")
    return file


def load(name: str, folder: Path = FOLDER) -> dict:
    file = _file(name, folder)
    if not file.exists():
        raise FileNotFoundError(f"No routine called {name}. See: windowseat routine list")
    return json.loads(file.read_text(encoding="utf-8"))


def names(folder: Path = FOLDER) -> list[dict]:
    if not folder.exists():
        return []
    return [json.loads(f.read_text(encoding="utf-8")) for f in sorted(folder.glob("*.json"))]


def remove(name: str, folder: Path = FOLDER) -> None:
    _file(name, folder).unlink(missing_ok=True)


def match(text: str, folder: Path = FOLDER) -> tuple[str, dict] | None:
    """'save this as morning check' / 'run morning check' from a spoken or typed command."""
    m = re.match(r"\s*(save|remember) (this|that|it) as (?P<name>.+?)\s*\.?$", text, re.I)
    if m:
        return "save", {"name": m["name"]}
    m = re.match(r"\s*(run|do|start) (my |the )?(?P<name>.+?)( routine)?\s*\.?$", text, re.I)
    if m:
        try:
            return "run", load(m["name"], folder)
        except (FileNotFoundError, ValueError):
            return None
    return None
