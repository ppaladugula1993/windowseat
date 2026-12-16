"""The hands: a Windows-MCP client that stays running between commands.

Windows-MCP reads the Windows UI tree. It runs under uvx with its own Python 3.14,
separate from this app. Only the tools listed in TOOLS are switched on: PowerShell,
Registry, FileSystem and Process stay off, since files and scripts go through
files.py and scripts.py, which have the approval checks.
"""

import asyncio
import json
import os
import re
import shutil
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

WINDOWS_MCP = "windows-mcp@0.9.1"
TOOLS = ["App", "Snapshot", "Screenshot", "Click", "Type", "Scroll", "Move", "Shortcut",
         "Wait", "WaitFor", "Scrape", "Clipboard"]

# Windows-MCP 0.9 tree lines: `├── [#12] (640,380) button "Save"  [action: click]`. The label
# is missing on some elements; those are kept under negative keys (usable by coordinates only).
_ELEMENT = re.compile(r'(?:\[#(\d+)\]\s+)?\((-?\d+),(-?\d+)\)\s+([a-z][a-z ]*?)\s+"((?:[^"\\]|\\.)*)"\s+\[action:')
_WINDOW = re.compile(r'window "((?:[^"\\]|\\.)*)"')
_URL = re.compile(r"https?://[^\s\"'<>)]+")


def _unwrap(text: str) -> str:
    """Windows-MCP 0.9 sends some results as a JSON list of strings; join them back into text."""
    if text.startswith("[") and text.endswith("]"):
        try:
            parts = json.loads(text)
        except ValueError:
            return text
        if isinstance(parts, list) and all(isinstance(p, str) for p in parts):
            return "\n".join(parts)
    return text


def _table_names(text: str, heading: str) -> list[str]:
    """First column of a tabulate "simple" table under a heading (Windows-MCP's window lists)."""
    lines = text.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == heading)
    except StopIteration:
        return []
    names, rule = [], None
    for line in lines[start + 1:]:
        if rule is None:
            if re.match(r"^\s*-{2,}(\s+-{2,})*\s*$", line):
                rule = len(line) - len(line.lstrip()), line.strip().split(" ")[0]
            elif line.strip() and not line.lstrip().startswith("Name"):
                return []  # "No windows found" and the like
            continue
        if not line.strip():
            break
        indent, dashes = rule
        name = line[indent:indent + len(dashes)].strip()
        if name:
            names.append(name)
    return names


@dataclass
class Element:
    label: int
    x: int
    y: int
    kind: str
    name: str


@dataclass
class Screen:
    """What the last Snapshot showed: elements by label, windows, the first URL seen."""
    text: str = ""
    elements: dict[int, Element] = field(default_factory=dict)
    windows: list[str] = field(default_factory=list)
    url: str | None = None

    @classmethod
    def parse(cls, text: str) -> "Screen":
        elements: dict[int, Element] = {}
        for i, m in enumerate(_ELEMENT.finditer(text)):
            key = int(m[1]) if m[1] else -(i + 1)
            elements[key] = Element(key, int(m[2]), int(m[3]), m[4].lower(), m[5])
        windows: list[str] = []  # focused one first
        for name in (_table_names(text, "Focused Window:") + _table_names(text, "Opened Windows:")
                     + _WINDOW.findall(text)):
            if name not in windows:
                windows.append(name)
        url = _URL.search(text)
        return cls(text, elements, windows, url.group(0) if url else None)

    def at(self, x: int, y: int, radius: int = 30) -> Element | None:
        """Element whose centre is nearest a raw click, if any is close enough."""
        best = min(self.elements.values(), key=lambda e: (e.x - x) ** 2 + (e.y - y) ** 2, default=None)
        if best and (best.x - x) ** 2 + (best.y - y) ** 2 <= radius ** 2:
            return best
        return None

    @property
    def focused_window(self) -> str:
        return self.windows[0] if self.windows else ""


LOG = Path.home() / ".windowseat" / "hands.log"


class StartFailed(RuntimeError):
    pass


def _leaves(exc: BaseException) -> list[BaseException]:
    if isinstance(exc, BaseExceptionGroup):
        return [leaf for inner in exc.exceptions for leaf in _leaves(inner)]
    return [exc]


def explain(exc: BaseException) -> str:
    """The real errors inside anyio's TaskGroup wrapper, plus the end of Windows-MCP's log."""
    causes = "; ".join(f"{type(e).__name__}: {e}" for e in _leaves(exc))
    try:
        tail = [line for line in LOG.read_text(encoding="utf-8", errors="replace").splitlines()
                if line.strip()][-6:]
    except OSError:
        tail = []
    text = causes
    if tail:
        text += "\nWindows-MCP said:\n  " + "\n  ".join(tail)
    return text + f"\nFull log: {LOG}"


def uv_command() -> str:
    """uvx shipped next to the app (installer), else on PATH."""
    here = Path(sys.executable).parent
    for candidate in (here / "uv" / "uvx.exe", here / "uvx.exe"):
        if candidate.exists():
            return str(candidate)
    found = shutil.which("uvx")
    if not found:
        raise RuntimeError("uvx not found. Reinstall Windowseat, or install uv: https://docs.astral.sh/uv/")
    return found


def server_command() -> tuple[str, list[str]]:
    return uv_command(), ["--python", "3.14", WINDOWS_MCP, "serve", "--tools", ",".join(TOOLS)]


class Hands:
    """Synchronous wrapper: one MCP session in a background event loop."""

    def __init__(self, timeout: float = 60):
        self.timeout = timeout
        self.screen = Screen()
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="windowseat-hands", daemon=True)
        self._session = None
        self._stop = None
        self.tool_names: list[str] = []
        self.images: list[tuple[str, str]] = []  # (mime, base64) from the last call that sent any

    def start(self) -> None:
        if self._session:
            return
        if not self._thread.is_alive():
            self._thread.start()
        ready = asyncio.run_coroutine_threadsafe(self._open(), self._loop)
        ready.result(timeout=300)  # first run downloads Windows-MCP and Python 3.14

    async def _open(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        command, args = server_command()
        env = {**os.environ, "ANONYMIZED_TELEMETRY": "false"}
        params = StdioServerParameters(command=command, args=args, env=env)
        # WindowseatApp.exe has no console (sys.stderr is None): send Windows-MCP's own
        # messages to a log file so start-up errors can be shown.
        LOG.parent.mkdir(parents=True, exist_ok=True)
        errlog = open(LOG, "a", encoding="utf-8", errors="replace")
        errlog.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} starting {command} {' '.join(args)}\n")
        errlog.flush()
        started = asyncio.get_running_loop().create_future()
        self._stop = asyncio.Event()

        async def hold():
            try:
                async with stdio_client(params, errlog=errlog) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        tools = await session.list_tools()
                        self.tool_names = [t.name for t in tools.tools]
                        self._session = session
                        started.set_result(True)
                        await self._stop.wait()
            except BaseException as exc:  # noqa: BLE001 - reported to the caller below
                if not started.done():
                    started.set_exception(StartFailed(explain(exc)))
            finally:
                errlog.close()

        asyncio.get_running_loop().create_task(hold())
        await started

    def call(self, tool: str, args: dict) -> str:
        if tool not in TOOLS:
            raise PermissionError(f"{tool} is not switched on")
        if not self._session:
            self.start()
        future = asyncio.run_coroutine_threadsafe(self._session.call_tool(tool, args), self._loop)
        result = future.result(timeout=self.timeout)
        text = "\n".join(_unwrap(getattr(c, "text", "")) for c in result.content
                         if getattr(c, "type", "") == "text")
        self.images = [(c.mimeType, c.data) for c in result.content if getattr(c, "type", "") == "image"]
        if getattr(result, "isError", False):
            raise RuntimeError(text or f"{tool} failed")
        if tool == "Snapshot":
            self.screen = Screen.parse(text)
        return text

    def close(self) -> None:
        if self._stop and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._stop.set)
            self._loop.call_soon_threadsafe(self._loop.stop)
        self._session = None
