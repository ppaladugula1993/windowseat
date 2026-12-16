"""Script tool: runs exactly the code the user approved, as a normal user, with a time limit."""

import hashlib
import os
import re
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

RUNNERS = {
    ".ps1": ["powershell.exe", "-NoProfile", "-NonInteractive", "-File"],
    ".py": ["py", "-3"],
}
SECRET = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")

# Shown on the card. A help, not protection: a running script can do anything your account can.
RISKS = [
    ("deletes files", r"\b(Remove-Item|del|rmdir|rm|os\.remove|os\.unlink|shutil\.rmtree|unlink\(|rmtree)\b"),
    ("downloads", r"(Invoke-WebRequest|iwr\b|curl\b|wget\b|Start-BitsTransfer|DownloadFile|urllib|requests\.|httpx\.)"),
    ("runs downloaded or generated code", r"(Invoke-Expression|\biex\b|exec\(|eval\(|Start-Process|subprocess|os\.system)"),
    ("sends data out", r"(Invoke-RestMethod|Send-MailMessage|smtplib|\.post\(|UploadFile|ftp)"),
    ("changes startup items", r"(CurrentVersion\\Run|Startup|schtasks|Register-ScheduledTask|New-Service)"),
    ("reads browser or password data", r"(Login Data|Cookies|key4\.db|logins\.json|Credential|cmdkey|vaultcmd|keyring)"),
    ("changes system settings", r"(Set-ItemProperty\s+-Path\s+['\"]?HK|reg\s+add|Set-ExecutionPolicy|netsh|bcdedit)"),
]


def fingerprint(code: str, ext: str, cwd: str) -> str:
    return hashlib.sha256("\0".join([code, ext, cwd]).encode("utf-8")).hexdigest()


def flags(code: str) -> list[str]:
    return [label for label, pattern in RISKS if re.search(pattern, code, re.IGNORECASE)]


def runner(ext: str) -> list[str]:
    if ext not in RUNNERS:
        raise ValueError("Scripts must be .ps1 or .py")
    if ext == ".py" and sys.platform != "win32":
        return [sys.executable]  # tests and development off Windows
    return RUNNERS[ext]


@dataclass
class Result:
    code: int | None
    stdout: str
    stderr: str
    timed_out: bool = False
    stopped: bool = False

    def summary(self, limit: int = 6000) -> str:
        state = "timed out" if self.timed_out else "stopped" if self.stopped else f"exit code {self.code}"
        out = (self.stdout or "")[-limit:]
        err = (self.stderr or "")[-limit // 2:]
        return f"{state}\n--- output ---\n{out}" + (f"\n--- errors ---\n{err}" if err.strip() else "")


class _JobObject:
    """Windows Job Object: closing it stops the script and every program it started."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.handle = self.k32.CreateJobObjectW(None, None)

        class LIMITS(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class IO(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

        class EXTENDED(ctypes.Structure):
            _fields_ = [("Basic", LIMITS), ("Io", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        info = EXTENDED()
        info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        self.k32.SetInformationJobObject(self.handle, 9, ctypes.byref(info), ctypes.sizeof(info))

    def add(self, process: subprocess.Popen) -> None:
        self.k32.AssignProcessToJobObject(self.handle, int(process._handle))

    def stop(self) -> None:
        self.k32.TerminateJobObject(self.handle, 1)

    def close(self) -> None:
        self.k32.CloseHandle(self.handle)


def run(code: str, ext: str, cwd: str, approved: str, timeout: int = 120,
        stop: threading.Event | None = None) -> Result:
    """Run only the exact code, language and folder the user approved."""
    if fingerprint(code, ext, cwd) != approved:
        raise PermissionError("Script changed after approval. Ask again.")
    env = {k: v for k, v in os.environ.items() if not any(s in k.upper() for s in SECRET)}
    with tempfile.TemporaryDirectory() as folder:
        script = Path(folder) / f"job{ext}"
        # Windows PowerShell needs the BOM to read non-English text correctly.
        script.write_text(code, encoding="utf-8-sig" if ext == ".ps1" else "utf-8")
        job = _JobObject() if sys.platform == "win32" else None
        extra = {"creationflags": 0x08000000} if sys.platform == "win32" else {"start_new_session": True}
        process = subprocess.Popen([*runner(ext), str(script)], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                   encoding="utf-8", errors="replace", **extra)
        if job:
            job.add(process)
        timed_out = stopped = False
        deadline = timeout
        try:
            while True:
                try:
                    out, err = process.communicate(timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    deadline -= 0.25
                    if stop is not None and stop.is_set():
                        stopped = True
                    elif deadline <= 0:
                        timed_out = True
                    else:
                        continue
                    _kill(process, job)
                    out, err = process.communicate()
                    break
        finally:
            if job:
                job.close()
        return Result(None if timed_out or stopped else process.returncode, out, err, timed_out, stopped)


def _kill(process: subprocess.Popen, job) -> None:
    if job:
        job.stop()
        return
    import signal
    try:
        os.killpg(process.pid, signal.SIGKILL)  # the whole group, like a Job Object
    except (ProcessLookupError, PermissionError):
        process.kill()


def changes(old: str, new: str) -> str:
    import difflib
    return "\n".join(difflib.unified_diff(old.splitlines(), new.splitlines(), "approved", "new", lineterm=""))
