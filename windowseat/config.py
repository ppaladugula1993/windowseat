"""Load and save config.yaml. Comments and order survive a save."""

import os
from pathlib import Path

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap

HOME = Path.home() / ".windowseat"

_yaml = YAML()
_yaml.preserve_quotes = True
_yaml.indent(mapping=2, sequence=4, offset=2)
_yaml.width = 4096


def path(explicit: str | None = None) -> Path:
    """--config, then WINDOWSEAT_CONFIG, then ./config.yaml, then ~/.windowseat/config.yaml."""
    if explicit:
        return Path(explicit).expanduser()
    if os.getenv("WINDOWSEAT_CONFIG"):
        return Path(os.environ["WINDOWSEAT_CONFIG"]).expanduser()
    local = Path.cwd() / "config.yaml"
    return local if local.exists() else HOME / "config.yaml"


def load(file: Path) -> CommentedMap:
    data = _yaml.load(file.read_text(encoding="utf-8")) if file.exists() else None
    data = data if data is not None else CommentedMap()
    for key in ("accounts", "roles"):
        if data.get(key) is None:
            data[key] = CommentedMap()
    return data


def save(data, file: Path) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_suffix(".yaml.tmp")
    with tmp.open("w", encoding="utf-8") as out:
        _yaml.dump(data, out)
    tmp.replace(file)
