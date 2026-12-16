import os

import pytest

from windowseat import files


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(files, "BACKUPS", tmp_path / "backups")
    root = tmp_path / "docs"
    root.mkdir()
    return root


def test_refuses_outside_folders_including_dotdot_and_links(folder, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("x")
    with pytest.raises(PermissionError):
        files.check(str(folder / ".." / "secret.txt"), [str(folder)])
    link = folder / "shortcut.txt"
    try:
        os.symlink(secret, link)
    except OSError:
        pytest.skip("symlinks need Developer Mode on Windows")
    with pytest.raises(PermissionError):
        files.read(str(link), [str(folder)])


def test_ten_file_edit_then_undo(folder, tmp_path):
    paths = []
    for i in range(10):
        p = folder / f"app{i}.conf"
        p.write_bytes(b"port=80\r\nname=x\r\n")
        paths.append(p)
    job = files.Job([str(folder)], tmp_path / "backups")
    for p in paths:
        old = files.read(str(p), [str(folder)])
        job.edit(str(p), old, old.replace("port=80", "port=8080"))
    assert all(b"port=8080\r\n" in p.read_bytes() for p in paths)
    restored = files.undo(files.last_job(tmp_path / "backups"))
    assert len(restored) == 10
    assert all(p.read_bytes() == b"port=80\r\nname=x\r\n" for p in paths)


def test_changed_since_preview_not_overwritten(folder):
    p = folder / "a.txt"
    p.write_text("one")
    old = files.read(str(p), [str(folder)])
    p.write_text("someone else")
    with pytest.raises(RuntimeError, match="changed since the preview"):
        files.write(str(p), old, "two", [str(folder)])
    assert p.read_text() == "someone else"


def test_office_files_never_edited_as_text(folder):
    with pytest.raises(PermissionError):
        files.write(str(folder / "a.docx"), "", "x", [str(folder)])


def test_move_new_file_and_delete_undo(folder, tmp_path, monkeypatch):
    trashed = []
    monkeypatch.setattr("send2trash.send2trash", lambda p: (trashed.append(p), os.remove(p)))
    (folder / "inv.pdf").write_text("pdf")
    job = files.Job([str(folder)], tmp_path / "backups")
    job.mkdir(str(folder / "Taxes"))
    job.move(str(folder / "inv.pdf"), str(folder / "Taxes" / "inv.pdf"))
    job.edit(str(folder / "new.txt"), "", "hi")
    job.delete([str(folder / "Taxes" / "inv.pdf")])
    assert trashed and not (folder / "Taxes" / "inv.pdf").exists()
    files.undo(files.last_job(tmp_path / "backups"))
    assert (folder / "inv.pdf").read_text() == "pdf"
    assert not (folder / "new.txt").exists() and not (folder / "Taxes").exists()


def test_find_and_read_office(folder):
    import docx
    import openpyxl
    d = docx.Document()
    d.add_paragraph("Invoice total 42")
    d.save(folder / "Invoice March.docx")
    book = openpyxl.Workbook()
    book.active["A1"] = 7
    book.save(folder / "numbers.xlsx")
    hits = files.find("invoice march", [str(folder)])
    assert hits and hits[0]["path"].endswith("Invoice March.docx")
    assert "Invoice total 42" in files.read_any(hits[0]["path"], [str(folder)])
    assert "7" in files.read_any(str(folder / "numbers.xlsx"), [str(folder)])
    assert files.find("*.xlsx", [str(folder)])[0]["path"].endswith("numbers.xlsx")
