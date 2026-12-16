"""File tool: works only in chosen folders, backs up before every change, deletes to the Recycle Bin."""

import difflib
import fnmatch
import json
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path

BACKUPS = Path.home() / ".windowseat" / "backups"
OFFICE = {".docx", ".xlsx", ".xlsm", ".pdf"}
TEXT_LIMIT = 200_000


def check(path: str, folders: list[str]) -> Path:
    """Resolve '..' and links first, then make sure it is in a chosen folder."""
    full = Path(path).expanduser().resolve()
    if not any(full.is_relative_to(Path(f).expanduser().resolve()) for f in folders):
        raise PermissionError(f"Outside your chosen folders: {full}")
    return full


def read(path: str, folders: list[str]) -> str:
    # Bytes, not read_text, so Windows line endings survive an edit.
    full = check(path, folders)
    return full.read_bytes().decode("utf-8") if full.exists() else ""


def read_any(path: str, folders: list[str]) -> str:
    """Text of any file the agent may read: plain text, Word, Excel or PDF. Never edits."""
    full = check(path, folders)
    if not full.is_file():
        raise FileNotFoundError(f"No such file: {full}")
    ext = full.suffix.lower()
    if ext == ".docx":
        import docx
        document = docx.Document(str(full))
        parts = [p.text for p in document.paragraphs]
        for table in document.tables:
            parts += ["\t".join(c.text for c in row.cells) for row in table.rows]
        text = "\n".join(parts)
    elif ext in (".xlsx", ".xlsm"):
        import openpyxl
        book = openpyxl.load_workbook(str(full), read_only=True, data_only=True)
        rows = []
        for sheet in book.worksheets:
            rows.append(f"# sheet {sheet.title}")
            for row in sheet.iter_rows(values_only=True):
                rows.append("\t".join("" if v is None else str(v) for v in row))
        text = "\n".join(rows)
    elif ext == ".pdf":
        import pypdf
        text = "\n".join(page.extract_text() or "" for page in pypdf.PdfReader(str(full)).pages)
    else:
        text = full.read_bytes().decode("utf-8", errors="replace")
    return text[:TEXT_LIMIT] + ("\n[cut: file is longer]" if len(text) > TEXT_LIMIT else "")


def preview(old: str, new: str) -> str:
    return "\n".join(difflib.unified_diff(
        old.splitlines(), new.splitlines(), "before", "after", lineterm=""))


def write(path: str, old: str, new: str, folders: list[str]) -> Path | None:
    """Save an approved change. Return the backup path, or None for a new file."""
    full = check(path, folders)
    if full.suffix.lower() in OFFICE:
        raise PermissionError("Word, Excel and PDF files are never edited as text. Use a script.")
    if read(path, folders) != old:
        raise RuntimeError("File changed since the preview. Read it again.")
    backup = None
    if full.exists():
        backup = _backup(full)
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_bytes(new.encode("utf-8"))
    return backup


def _backup(full: Path) -> Path:
    BACKUPS.mkdir(parents=True, exist_ok=True)
    backup = BACKUPS / f"{time.time_ns()}-{full.name}"
    if full.is_dir():
        shutil.copytree(full, backup)
    else:
        shutil.copy2(full, backup)
    return backup


def find(query: str, folders: list[str], limit: int = 50, modified_days: int | None = None) -> list[dict]:
    """Find files by name words or glob, newest first. The model picks the right one from the list."""
    words = [w.lower() for w in query.replace("*", " ").split() if w]
    glob = query if any(c in query for c in "*?") else None
    since = time.time() - modified_days * 86400 if modified_days else None
    hits = []
    for folder in folders:
        root = Path(folder).expanduser()
        if not root.is_dir():
            continue
        for path in root.rglob("*"):
            if len(hits) > 5000:
                break
            try:
                if not path.is_file() or any(p.startswith(".") for p in path.relative_to(root).parts):
                    continue
                name = path.name.lower()
                if glob and not fnmatch.fnmatch(name, glob.lower()):
                    continue
                if not glob and words and not all(w in str(path.relative_to(root)).lower() for w in words):
                    continue
                stat = path.stat()
                if since and stat.st_mtime < since:
                    continue
                hits.append({"path": str(path), "size": stat.st_size,
                             "modified": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")})
            except OSError:
                continue
    hits.sort(key=lambda h: h["modified"], reverse=True)
    return hits[:limit]


def listing(path: str, folders: list[str]) -> list[str]:
    full = check(path, folders)
    return sorted(f"{p.name}/" if p.is_dir() else p.name for p in full.iterdir())


class Job:
    """Every change made in one job, so "undo that" can put it all back."""

    def __init__(self, folders: list[str], journal_dir: Path | None = None):
        self.folders = folders
        self.id = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        self.journal = (journal_dir or BACKUPS) / "jobs" / f"{self.id}.json"
        self.entries: list[dict] = []

    def _log(self, **entry) -> None:
        self.entries.append(entry)
        self.journal.parent.mkdir(parents=True, exist_ok=True)
        self.journal.write_text(json.dumps(self.entries, indent=1), encoding="utf-8")

    def edit(self, path: str, old: str, new: str) -> None:
        full = check(path, self.folders)
        existed = full.exists()
        backup = write(path, old, new, self.folders)
        self._log(op="edit", path=str(full), backup=str(backup) if backup else None, created=not existed)

    def move(self, src: str, dst: str) -> None:
        s, d = check(src, self.folders), check(dst, self.folders)
        if d.exists():
            raise FileExistsError(f"Already exists: {d}")
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(s), str(d))
        self._log(op="move", src=str(s), dst=str(d))

    def copy(self, src: str, dst: str) -> None:
        s, d = check(src, self.folders), check(dst, self.folders)
        backup = _backup(d) if d.exists() else None
        d.parent.mkdir(parents=True, exist_ok=True)
        (shutil.copytree if s.is_dir() else shutil.copy2)(str(s), str(d))
        self._log(op="copy", path=str(d), backup=str(backup) if backup else None)

    def mkdir(self, path: str) -> None:
        full = check(path, self.folders)
        existed = full.exists()
        full.mkdir(parents=True, exist_ok=True)
        if not existed:
            self._log(op="mkdir", path=str(full))

    def delete(self, paths: list[str]) -> None:
        """To the Recycle Bin. A backup copy is kept as well, so undo works without the bin."""
        from send2trash import send2trash
        for path in paths:
            full = check(path, self.folders)
            backup = _backup(full)
            send2trash(str(full))
            self._log(op="delete", path=str(full), backup=str(backup))


def undo(journal: Path) -> list[str]:
    """Reverse one job, last change first. Returns what was restored."""
    entries = json.loads(journal.read_text(encoding="utf-8"))
    done = []
    for e in reversed(entries):
        if e["op"] == "edit":
            if e.get("backup"):
                shutil.copy2(e["backup"], e["path"])
            elif e.get("created"):
                Path(e["path"]).unlink(missing_ok=True)
            done.append(e["path"])
        elif e["op"] == "move":
            if Path(e["dst"]).exists() and not Path(e["src"]).exists():
                Path(e["src"]).parent.mkdir(parents=True, exist_ok=True)
                shutil.move(e["dst"], e["src"])
                done.append(e["src"])
        elif e["op"] == "copy":
            target = Path(e["path"])
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink(missing_ok=True)
            if e.get("backup"):
                (shutil.copytree if Path(e["backup"]).is_dir() else shutil.copy2)(e["backup"], e["path"])
            done.append(e["path"])
        elif e["op"] == "mkdir":
            try:
                Path(e["path"]).rmdir()
                done.append(e["path"])
            except OSError:
                pass
        elif e["op"] == "delete":
            if not Path(e["path"]).exists():
                (shutil.copytree if Path(e["backup"]).is_dir() else shutil.copy2)(e["backup"], e["path"])
                done.append(e["path"])
    journal.rename(journal.with_suffix(".undone"))
    return done


def last_job(journal_dir: Path | None = None) -> Path | None:
    jobs = sorted(((journal_dir or BACKUPS) / "jobs").glob("*.json"))
    return jobs[-1] if jobs else None


def prune(days: int, journal_dir: Path | None = None) -> None:
    """Drop backups older than backup_days."""
    root = journal_dir or BACKUPS
    if not root.exists():
        return
    cutoff = (datetime.now() - timedelta(days=days)).timestamp()
    for p in root.rglob("*"):
        try:
            if p.is_file() and p.stat().st_mtime < cutoff:
                p.unlink()
        except OSError:
            pass
