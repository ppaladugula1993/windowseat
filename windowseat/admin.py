"""Admin tasks: the only part that ever gets admin rights, one approved task at a time.

The agent proposes a task of a fixed type. This module builds the exact command from checked
inputs (the model never writes a raw admin command), shows the card, and after "Approve once"
starts `windowseat admin-run TASKFILE SHA256` through Windows' own admin prompt (UAC).
The helper checks the fingerprint again, runs exactly that, writes the result and exits.
"""

import hashlib
import json
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from .safety import Card

TASKS = Path.home() / ".windowseat" / "admin"
LOG = Path.home() / ".windowseat" / "admin.log"
CARD_SECONDS = 60

# Never, even with approval.
PROTECTED_SERVICES = {"windefend", "wdnissvc", "sense", "mpssvc", "bfe", "eventlog", "wscsvc", "securityhealthservice",
                      "wuauserv", "sgrmbroker", "mdcoresvc", "webthreatdefsvc"}
FORBIDDEN = [
    r"Set-MpPreference[^\n]*-Disable", r"DisableAntiSpyware", r"DisableRealtimeMonitoring",
    r"netsh\s+advfirewall[^\n]*\boff\b", r"Set-NetFirewallProfile[^\n]*-Enabled\s+(False|0|\$false)",
    r"EnableLUA", r"ConsentPromptBehaviorAdmin", r"localgroup\s+administrators[^\n]*/add",
    r"Add-LocalGroupMember[^\n]*Administrators", r"New-LocalUser", r"net\s+user\s+\S+\s+\S+\s+/add",
    r"wevtutil\s+(cl|clear-log)", r"Clear-EventLog", r"auditpol[^\n]*/(clear|remove)",
    r"(Stop|Disable|Set)-Service[^\n]*(WinDefend|mpssvc|EventLog|wscsvc|Sense|WdNisSvc)",
    r"sc(\.exe)?\s+(stop|config|delete)\s+(WinDefend|mpssvc|EventLog|wscsvc|Sense|WdNisSvc)",
    r"Remove-MpPreference", r"Add-MpPreference[^\n]*-Exclusion", r"bcdedit[^\n]*(testsigning|nointegritychecks)",
    r"HKLM\\SOFTWARE\\Policies", r"gpupdate\s*/force", r"Set-ExecutionPolicy[^\n]*(Unrestricted|Bypass)[^\n]*LocalMachine",
]
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+\-]{0,99}$")
_SERVICE = re.compile(r"^[A-Za-z0-9_.\- ]{1,80}$")
_HOST = re.compile(r"^(?=.{1,253}$)([A-Za-z0-9-]{1,63}\.)*[A-Za-z0-9-]{1,63}$")
_IP = re.compile(r"^(\d{1,3}\.){3}\d{1,3}$|^[0-9a-fA-F:]{2,39}$")


class Refused(Exception):
    """This task can't be done, even with approval."""


@dataclass
class Task:
    kind: str           # install | uninstall | service | timezone | hosts | script
    title: str          # Restart service "Print Spooler"
    why: str            # You asked to fix the stuck printer
    runs: list[str]     # exact argv the helper runs
    effect: str
    undo: str
    origin: str = "user"   # user | screen | email | file | page
    extra: str = ""        # publisher, source, signature, or the script code

    def payload(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)

    def fingerprint(self) -> str:
        return hashlib.sha256(self.payload().encode("utf-8")).hexdigest()

    def card(self) -> Card:
        lines = []
        if self.origin != "user":
            lines.append(f"This idea came from {self.origin}, not from your request.")
        lines += [f"Task:     {self.title}", f"Why:      {self.why}", f"Runs:     {_show(self.runs)}",
                  f"Effect:   {self.effect}", f"Undo:     {self.undo}"]
        if self.extra and self.kind != "script":
            lines.append(self.extra)
        return Card("ADMIN APPROVAL NEEDED", "\n".join(lines), kind="admin", buttons=("Approve once", "Cancel"),
                    expires=CARD_SECONDS, code=self.extra if self.kind == "script" else "",
                    warning="Windows will ask for admin rights next." +
                            (" Unsigned file." if "Signature: not signed" in self.extra else ""))


def _show(argv: list[str]) -> str:
    return subprocess.list2cmdline(argv)


def _powershell(command: str) -> list[str]:
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command]


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _forbidden(text: str) -> None:
    for pattern in FORBIDDEN:
        if re.search(pattern, text, re.IGNORECASE):
            raise Refused("This would turn off protection, add an admin account, clear logs or get around "
                          "an IT policy. Windowseat never does that, even with approval.")


def _user_said(request: str, *words: str) -> bool:
    """Did the user's own request name it? Compares letters and digits only: "7-Zip" matches "7zip"."""
    def squash(text: str) -> str:
        return re.sub(r"[^a-z0-9]", "", text.lower())
    low = squash(request)
    return any(squash(w) and squash(w) in low for w in words if w)


def build(kind: str, args: dict, request: str, why: str, admin_scripts: str = "block",
          origin: str | None = None) -> Task:
    """Build a task from checked inputs. Raises Refused or ValueError."""
    kind = (kind or "").lower()
    if kind in ("install", "uninstall"):
        package = str(args.get("id") or args.get("package") or "").strip()
        path = str(args.get("path") or "").strip()
        if path:
            if kind == "uninstall":
                raise ValueError("Uninstall takes a winget package id.")
            file = Path(path).expanduser().resolve()
            if file.suffix.lower() not in (".msi", ".exe") or not file.is_file():
                raise ValueError("Install from a downloaded .msi or .exe file that exists.")
            runs = ["msiexec.exe", "/i", str(file)] if file.suffix.lower() == ".msi" else [str(file)]
            extra = signature(file)
            label = file.name
            source = f"Source:   {file.parent}"
        else:
            if not _ID.match(package):
                raise ValueError("Give the winget package id, e.g. 7zip.7zip")
            verb = "install" if kind == "install" else "uninstall"
            runs = ["winget", verb, "--id", package, "--exact", "--source", "winget", "--scope", "machine",
                    "--accept-source-agreements", "--disable-interactivity"]
            if kind == "install":
                runs.insert(-1, "--accept-package-agreements")
            extra = winget_info(package) if kind == "install" else ""
            label = package
            source = "Source:   winget (Microsoft's package source)"
        task = Task(kind, f"{kind.title()} {label}", why, runs,
                    "Adds a program for all users" if kind == "install" else "Removes the program",
                    f"Uninstall {label}" if kind == "install" else f"Install {label} again",
                    extra=(source + ("\n" + extra if extra else "")))
        idea = origin or ("user" if _user_said(request, label, label.split(".")[-1], Path(path).stem if path else "")
                          else "the screen")
    elif kind == "service":
        name = str(args.get("name") or "").strip()
        action = str(args.get("action") or "").lower()
        if action not in ("start", "stop", "restart") or not _SERVICE.match(name):
            raise ValueError("Service needs action start/stop/restart and a service name.")
        if name.lower().replace(" ", "") in PROTECTED_SERVICES and action != "start":
            raise Refused(f"Stopping {name} would turn off protection or logging. Not done, even with approval.")
        verb = {"start": "Start-Service", "stop": "Stop-Service", "restart": "Restart-Service"}[action]
        display = str(args.get("display") or name)
        task = Task(kind, f'{action.title()} service "{display}"', why, _powershell(f"{verb} -Name {_quote(name)}"),
                    "The service stops for a few seconds" if action == "restart" else
                    ("The service stops until restarted" if action == "stop" else "The service starts"),
                    "Not needed" if action == "restart" else f"{'Start' if action == 'stop' else 'Stop'} it again")
        idea = origin or ("user" if _user_said(request, name, display, "service", "spooler", "print") else "the screen")
    elif kind == "timezone":
        zone = str(args.get("zone") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9 ()+\-.,_]{3,60}", zone):
            raise ValueError("Give a Windows time zone name, e.g. Pacific Standard Time")
        task = Task(kind, f"Set time zone to {zone}", why, ["tzutil.exe", "/s", zone], "Changes the clock for all users",
                    "Set the previous time zone again")
        idea = origin or ("user" if _user_said(request, "time zone", "timezone", zone) else "the screen")
    elif kind == "hosts":
        ip, host = str(args.get("ip") or "").strip(), str(args.get("host") or "").strip()
        if not _IP.match(ip) or not _HOST.match(host):
            raise ValueError("hosts needs an IP address and a host name.")
        line = f"{ip} {host}"
        hosts = r"$env:SystemRoot\System32\drivers\etc\hosts"
        command = (f"Copy-Item {hosts} ($env:SystemRoot + '\\System32\\drivers\\etc\\hosts.windowseat.bak') -Force; "
                   f"Add-Content -Path {hosts} -Value {_quote(line)}")
        task = Task(kind, f"Add {line} to the hosts file", why, _powershell(command),
                    f"{host} goes to {ip} on this PC", "Remove the line (a backup is kept as hosts.windowseat.bak)")
        idea = origin or ("user" if _user_said(request, host, "hosts") else "the screen")
    elif kind == "script":
        if admin_scripts != "ask":
            raise Refused("Admin scripts are off (safety.admin_scripts: block).")
        code = str(args.get("code") or "")
        if not code.strip():
            raise ValueError("No script given.")
        _forbidden(code)
        task = Task(kind, "Run a script as admin", why, _powershell(code), str(args.get("effect") or "See the code"),
                    str(args.get("undo") or "See the code"), extra=code)
        idea = origin or "user"
    else:
        raise ValueError("Admin tasks are: install, uninstall, service, timezone, hosts" +
                         (", script" if admin_scripts == "ask" else ""))
    task.origin = idea
    _forbidden(" ".join(task.runs))
    return task


def signature(file: Path) -> str:
    if sys.platform != "win32":
        return "Signature: unknown (not Windows)"
    try:
        out = subprocess.run(_powershell(
            f"$s = Get-AuthenticodeSignature -FilePath {_quote(str(file))}; "
            "\"$($s.Status)|$($s.SignerCertificate.Subject)\""), capture_output=True, text=True, timeout=30).stdout
        status, _, subject = out.strip().partition("|")
        if status == "Valid":
            publisher = re.search(r"CN=([^,]+)", subject)
            return f"Publisher: {publisher.group(1) if publisher else subject}\nSignature: valid"
        return "Signature: not signed or not valid"
    except Exception:
        return "Signature: could not check"


def winget_info(package: str) -> str:
    if sys.platform != "win32":
        return ""
    try:
        out = subprocess.run(["winget", "show", "--id", package, "--exact", "--accept-source-agreements",
                              "--disable-interactivity"], capture_output=True, text=True, timeout=60).stdout
        found = {k: re.search(rf"^{k}:\s*(.+)$", out, re.MULTILINE) for k in ("Publisher", "Version")}
        return "\n".join(f"{k}: {m.group(1).strip()}" for k, m in found.items() if m)
    except Exception:
        return ""


def log(entry: dict) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as out:
        out.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S"), **entry}) + "\n")


def elevate(task: Task, timeout: int = 900) -> dict:
    """After approval: start the helper through UAC and wait for its result."""
    TASKS.mkdir(parents=True, exist_ok=True)
    sha = task.fingerprint()
    file = TASKS / f"{sha[:16]}.json"
    file.write_text(task.payload(), encoding="utf-8")
    result_file = file.with_suffix(".result.json")
    result_file.unlink(missing_ok=True)
    if sys.platform != "win32":
        raise RuntimeError("Admin tasks run on Windows only.")
    import ctypes
    from ctypes import wintypes

    class SHELLEXECUTEINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HANDLE),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIcon", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]

    exe, params = helper_command(file, sha)
    info = SHELLEXECUTEINFO(cbSize=ctypes.sizeof(SHELLEXECUTEINFO), fMask=0x40, lpVerb="runas", lpFile=exe,
                            lpParameters=params, nShow=0)
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)):
        log({"task": task.title, "answer": "windows_prompt_cancelled"})
        return {"ok": False, "error": "Windows admin prompt was cancelled."}
    ctypes.windll.kernel32.WaitForSingleObject(info.hProcess, timeout * 1000)
    ctypes.windll.kernel32.CloseHandle(info.hProcess)
    try:
        return json.loads(result_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"ok": False, "error": "The helper gave no result."}


def helper_command(file: Path, sha: str) -> tuple[str, str]:
    if getattr(sys, "frozen", False):
        return sys.executable, subprocess.list2cmdline(["admin-run", str(file), sha])
    return sys.executable, subprocess.list2cmdline(["-m", "windowseat.cli", "admin-run", str(file), sha])


def helper(file: str, sha: str) -> int:
    """Runs elevated. Checks the fingerprint, runs exactly the approved argv, writes the result."""
    path = Path(file)
    result_file = path.with_suffix(".result.json")
    try:
        payload = path.read_text(encoding="utf-8")
        if hashlib.sha256(payload.encode("utf-8")).hexdigest() != sha:
            raise PermissionError("Task changed after approval. Not run.")
        task = json.loads(payload)
        _forbidden(" ".join(task["runs"]) + "\n" + task.get("extra", ""))
        done = subprocess.run(task["runs"], capture_output=True, text=True, timeout=1800)
        result = {"ok": done.returncode == 0, "code": done.returncode,
                  "output": (done.stdout or "")[-4000:], "error": (done.stderr or "")[-2000:]}
    except Exception as exc:
        result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    result_file.write_text(json.dumps(result), encoding="utf-8")
    path.unlink(missing_ok=True)
    return 0 if result.get("ok") else 1
