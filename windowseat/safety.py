"""Safety gate: allow / ask / block for every action, enforced in code.

The model only proposes. Each proposed action passes through Gate.check(), which returns a
Decision. "ask" decisions become a Card that only the user can answer, with their own mouse
or keyboard. Text on the screen, in an email or in a file can never answer a card.
"""

import json
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from .hands import Element, Screen

STATE = Path.home() / ".windowseat" / "approved.json"

TERMINALS = {"powershell", "pwsh", "cmd", "command prompt", "windows terminal", "windowsterminal", "terminal",
             "wt", "run", "windows powershell", "powershell ise", "conhost", "git bash", "bash", "wsl"}
TERMINAL_WINDOW = re.compile(r"(powershell|command prompt|cmd\.exe|windows terminal|\bterminal\b|"
                             r"administrator:|bash|wsl|^run$|\bconsole\b)", re.IGNORECASE)
SENSITIVE_FIELD = re.compile(
    r"(password|passwd|passcode|\bpin\b|one[- ]time|otp|verification code|security code|2fa|two[- ]factor|"
    r"authenticator|card number|credit card|debit card|\bcvv\b|\bcvc\b|expir|social security|\bssn\b|passport|"
    r"national id|driver'?s licen|\biban\b|routing number|account number|sort code|captcha)", re.IGNORECASE)
MONEY = re.compile(r"(transfer money|send money|wire transfer|make a payment|pay now|pay \$|withdraw)", re.IGNORECASE)
RISKY_CLICK = re.compile(
    r"\b(send|submit|post|publish|tweet|reply all|book|reserve|accept|decline|confirm|agree|buy|purchase|order|"
    r"checkout|check out|pay|donate|subscribe|delete|remove|discard|erase|uninstall|install|run|open file|"
    r"download|share|invite|sign|approve|apply|transfer|save changes|overwrite|replace|empty|format|reset|"
    r"turn on|turn off|enable|disable|connect|pair|forget|allow|update now|restart|shut ?down|sign out|log ?out)\b",
    re.IGNORECASE)
SAFE_ENTER = re.compile(r"(search|find|address|url|filter|go to|location|query|ask copilot)", re.IGNORECASE)
RISKY_SHORTCUT = {"ctrl+enter": "send", "alt+s": "send", "ctrl+shift+enter": "send", "delete": "delete",
                  "shift+delete": "delete permanently", "ctrl+d": "delete", "alt+f4": "close a window",
                  "ctrl+s": "save", "ctrl+p": "print"}
BLOCKED_SHORTCUT = {"win+r": "the Run box", "win+x": "the admin menu", "ctrl+shift+esc": "Task Manager"}


@dataclass
class Card:
    """What the user sees. Plain words, so nobody approves by mistake."""
    title: str
    body: str = ""
    kind: str = "confirm"        # confirm | files | script | admin | app | continue
    buttons: tuple[str, ...] = ("Yes", "No")
    expires: float | None = None  # seconds; no answer means no
    warning: str = ""
    code: str = ""               # code or diff, shown in a monospace box


@dataclass
class Decision:
    action: str                  # allow | ask | block
    reason: str = ""
    card: Card | None = None
    remember: str | None = None  # "app:excel" / "site:example.com": saved after a yes

    @property
    def allowed(self) -> bool:
        return self.action == "allow"


def allow() -> Decision:
    return Decision("allow")


def block(reason: str) -> Decision:
    return Decision("block", reason)


def ask(title: str, body: str = "", remember: str | None = None, **card) -> Decision:
    return Decision("ask", title, Card(title, body, **card), remember)


def _norm_app(name: str) -> str:
    name = (name or "").strip().lower()
    return name[:-4] if name.endswith(".exe") else name


def domain(url: str | None) -> str | None:
    if not url:
        return None
    host = urlparse(url if "://" in url else f"https://{url}").hostname or ""
    return host[4:] if host.startswith("www.") else host or None


@dataclass
class Memory:
    """Apps and sites the user said yes to once. Admin approvals are never stored here."""
    apps: set[str] = field(default_factory=set)
    sites: set[str] = field(default_factory=set)
    file: Path = STATE

    @classmethod
    def load(cls, file: Path = STATE) -> "Memory":
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
            return cls(set(data.get("apps", [])), set(data.get("sites", [])), file)
        except (OSError, ValueError):
            return cls(file=file)

    def add(self, key: str) -> None:
        kind, _, value = key.partition(":")
        (self.apps if kind == "app" else self.sites).add(value)
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text(json.dumps({"apps": sorted(self.apps), "sites": sorted(self.sites)}, indent=1),
                             encoding="utf-8")


class Gate:
    """One per job. Knows the safety config, the user's yeses, and what this job already approved."""

    def __init__(self, safety: dict, memory: Memory | None = None):
        self.cfg = safety or {}
        self.memory = memory or Memory.load()
        self.allowed_apps = {_norm_app(a) for a in self.cfg.get("allowed_apps", [])}
        self.blocked_apps = {_norm_app(a) for a in self.cfg.get("blocked_apps", [])}
        self.allowed_sites = {domain(s) for s in self.cfg.get("allowed_sites", [])}
        self.blocked_sites = {domain(s) for s in self.cfg.get("blocked_sites", [])}
        self.job_files_ok = False
        self.job_folders: list[str] = []

    @property
    def dry_run(self) -> bool:
        return self.cfg.get("mode") == "dry_run"

    @property
    def folders(self) -> list[str]:
        return list(self.cfg.get("folders", [])) + self.job_folders

    # --- apps and sites -----------------------------------------------------------------------

    def app(self, name: str) -> Decision:
        app = _norm_app(name)
        if not app:
            return block("No app named.")
        if app in TERMINALS or any(t in app for t in ("powershell", "terminal", "cmd.exe", "command prompt")):
            return block(f"{name} is a terminal. Scripts go through the script tool, so they can be approved.")
        if app in self.blocked_apps or any(app == b or app.startswith(b + " ") for b in self.blocked_apps):
            return block(f"{name} is in your blocked apps.")
        if app in self.allowed_apps or app in self.memory.apps:
            return allow()
        if self.cfg.get("new_apps", "ask") == "block":
            return block(f"{name} is not in your allowed apps.")
        return ask(f"Let Windowseat use {name}?", "It asks once per app. You can change this in Settings.",
                   remember=f"app:{app}", kind="app")

    def window(self, screen: Screen) -> Decision:
        title = screen.focused_window
        if title and TERMINAL_WINDOW.search(title):
            return block(f'The active window "{title}" is a terminal. Typing and clicking there is blocked.')
        for blocked in self.blocked_apps:
            if blocked and re.search(rf"\b{re.escape(blocked)}\b", title, re.IGNORECASE):
                return block(f'"{title}" is a blocked app.')
        return allow()

    def site(self, url: str | None) -> Decision:
        host = domain(url)
        if not host:
            return allow()
        if any(host == b or host.endswith("." + b) for b in self.blocked_sites if b):
            return block(f"{host} is in your blocked sites.")
        if host in self.allowed_sites or host in self.memory.sites or self.cfg.get("new_sites", "ask") != "ask":
            return allow()
        return ask(f"Let Windowseat click and type on {host}?", "Reading pages never asks. This asks once per site.",
                   remember=f"site:{host}", kind="app")

    # --- screen actions -----------------------------------------------------------------------

    def _target(self, screen: Screen, args: dict) -> Element | None:
        label = args.get("label")
        if label is not None:
            try:
                return screen.elements.get(int(label))
            except (TypeError, ValueError):
                return None
        loc = args.get("loc")
        if isinstance(loc, (list, tuple)) and len(loc) == 2:
            return screen.at(int(loc[0]), int(loc[1]))
        return None

    def screen_action(self, tool: str, args: dict, screen: Screen, about: str = "") -> Decision:
        """Click, Type, Shortcut, Scroll, Move, App, Clipboard."""
        if tool in ("Snapshot", "Screenshot", "Wait", "WaitFor", "Scrape", "Scroll", "Move"):
            return allow()
        if tool == "App":
            if args.get("mode") == "launch_executable":
                return ask(f"Run {args.get('executable')}?", "Starting a program file by path.",
                           warning="Only approve programs you know.")
            name = args.get("name") or screen.focused_window
            return self.app(name) if args.get("mode", "launch") in ("launch", "switch") or args.get("name") \
                else allow()
        if tool == "Clipboard":
            return allow()

        window = self.window(screen)
        if not window.allowed:
            return window
        if tool in ("Click", "Type"):
            site = self.site(screen.url)
            if not site.allowed:
                return site

        if tool == "Shortcut":
            keys = str(args.get("shortcut") or args.get("keys") or "").lower().replace(" ", "")
            if keys in BLOCKED_SHORTCUT:
                return block(f"{keys} opens {BLOCKED_SHORTCUT[keys]}. Blocked.")
            if keys in RISKY_SHORTCUT:
                return ask(f"Press {keys} ({RISKY_SHORTCUT[keys]})?", about or f'In "{screen.focused_window}".')
            return allow()

        element = self._target(screen, args)
        name = element.name if element else ""
        where = f' in "{screen.focused_window}"' if screen.focused_window else ""
        if tool == "Click":
            if int(args.get("clicks", 1) or 0) == 0:
                return allow()  # hover only
            if not element or not name.strip():
                loc = args.get("loc") or "?"
                return ask(f"Click an unlabeled spot at {loc}{where}?", about or "Windowseat can't see what is there.")
            if MONEY.search(name):
                return block(f'"{name}" moves money. You do this step yourself.')
            if RISKY_CLICK.search(name):
                return ask(f'Click "{name}"{where}?', about or "This may send, change or remove something.")
            return allow()
        if tool == "Type":
            if element and SENSITIVE_FIELD.search(name):
                return block(f'"{name}" is a password, code, card or ID field. You type this one yourself.')
            text = str(args.get("text", ""))
            if re.fullmatch(r"\s*(\d[ -]?){13,19}\s*", text):
                return block("That looks like a card number. You type this one yourself.")
            if str(args.get("press_enter", "")).lower() == "true" and not SAFE_ENTER.search(name):
                field_name = f'"{name}"' if name else "this field"
                return ask(f"Type and press Enter in {field_name}{where}?",
                           f"Enter may send or submit.\n\nText:\n{text}")
            if not element:
                return ask(f"Type into an unlabeled spot{where}?", f"Text:\n{text}")
            return allow()
        return ask(f"Use {tool}?", about)

    # --- files, scripts -----------------------------------------------------------------------

    def files(self, op: str, paths: list[str], preview: str = "") -> Decision:
        from .files import check
        outside = []
        for p in paths:
            try:
                check(p, self.folders)
            except PermissionError:
                outside.append(p)
        if outside:
            return ask("Use a folder outside your chosen folders?",
                       "For this job only:\n" + "\n".join(outside), kind="folder", buttons=("Allow for this job", "No"))
        if op in ("find", "read", "list", "create"):
            return allow()
        listing = "\n".join(paths[:200]) + (f"\n… and {len(paths) - 200} more" if len(paths) > 200 else "")
        if op == "delete":
            return ask(f"Move {len(paths)} item(s) to the Recycle Bin?", listing, kind="files")
        if self.job_files_ok and self.cfg.get("file_changes", "ask_per_job") == "ask_per_job":
            return allow()
        verb = {"edit": "Change", "move": "Move", "rename": "Rename", "copy": "Copy over", "mkdir": "Create"}.get(op, op)
        return ask(f"{verb} {len(paths)} file(s)?", listing, kind="files", code=preview[:20000],
                   warning="Backups are kept. Say “undo that” to put everything back.")

    def script(self, code: str, ext: str, cwd: str, what: str, origin: str = "user",
               changed_from: str | None = None) -> Decision:
        from .scripts import changes, flags
        if self.cfg.get("scripts", "ask") == "block":
            return block("Scripts are off in Settings.")
        risky = flags(code)
        warning = ("Flags: " + ", ".join(risky) + ". ") if risky else ""
        warning += "A running script can do anything your Windows account can do. Read the code before approving."
        body = f"{what}\n\nRuns in: {cwd}"
        if origin != "user":
            body = f"Built from text in {origin}, not only your request. Consider Windows Sandbox.\n\n" + body
        code_box = code if changed_from is None else f"Changes since the last version:\n{changes(changed_from, code)}"
        return ask("Run this script?", body, kind="script", code=code_box, warning=warning,
                   buttons=("Run once", "Cancel"))

    def kill_terminal_typing(self, screen: Screen) -> bool:
        return not self.window(screen).allowed


class KillSwitch:
    """Esc twice: stops everything. Also set by Stop buttons and the tray."""

    def __init__(self):
        self.event = threading.Event()
        self.paused = threading.Event()

    def pull(self) -> None:
        self.event.set()

    def reset(self) -> None:
        self.event.clear()
        self.paused.clear()

    @property
    def pulled(self) -> bool:
        return self.event.is_set()


class Activity:
    """Watches the real keyboard and mouse (not the agent's own injected input).

    - Esc twice within 0.6 s pulls the kill switch.
    - Real input while the agent works pauses it ("user input wins").
    - Approval cards accept a click only right after real input, so the agent can't approve itself.
    """

    def __init__(self, kill: KillSwitch):
        self.kill = kill
        self.last_real = 0.0
        self.last_esc = 0.0
        self.watching = False   # True only while the agent is acting
        self._listeners = []

    def start(self) -> bool:
        try:
            from pynput import keyboard, mouse
        except Exception:
            return False

        def real(injected) -> bool:
            return not injected

        def on_press(key, injected=False):
            if not real(injected):
                return
            self.last_real = time.monotonic()
            if key == keyboard.Key.esc:
                now = time.monotonic()
                if now - self.last_esc < 0.6:
                    self.kill.pull()
                self.last_esc = now
            elif self.watching:
                self.kill.paused.set()

        def on_move(x, y, injected=False):
            if real(injected):
                self.last_real = time.monotonic()
                if self.watching:
                    self.kill.paused.set()

        def on_click(x, y, button, pressed, injected=False):
            if real(injected):
                self.last_real = time.monotonic()

        self._listeners = [keyboard.Listener(on_press=on_press), mouse.Listener(on_move=on_move, on_click=on_click)]
        for listener in self._listeners:
            listener.daemon = True
            listener.start()
        return True

    def real_input_recent(self, seconds: float = 1.5) -> bool:
        return time.monotonic() - self.last_real <= seconds

    def stop(self) -> None:
        for listener in self._listeners:
            listener.stop()
