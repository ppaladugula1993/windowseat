"""Main window, settings, account form and first-run setup."""

import sys
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton,
                               QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget, QTextBrowser, QVBoxLayout,
                               QWidget, QWizard, QWizardPage)
from ruamel.yaml.comments import CommentedMap

from .. import config as cfg
from .. import keys, llm, platforms, routines, usage
from ..platforms import Field

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def start_with_windows(on: bool | None = None) -> bool:
    """Off until the user turns it on. Returns the current state."""
    if sys.platform != "win32":
        return False
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
        if on is True:
            winreg.SetValueEx(key, "Windowseat", 0, winreg.REG_SZ, f'"{sys.executable}" --tray')
        elif on is False:
            try:
                winreg.DeleteValue(key, "Windowseat")
            except FileNotFoundError:
                pass
        try:
            winreg.QueryValueEx(key, "Windowseat")
            return True
        except FileNotFoundError:
            return False


class _Done(QObject):
    finished = Signal(object)


def in_background(fn, then):
    """Run fn off the GUI thread, then call then(result) on it."""
    box = _Done()
    box.finished.connect(then)

    def work():
        try:
            result = fn()
        except Exception as exc:
            result = exc
        box.finished.emit(result)
    box._thread = threading.Thread(target=work, daemon=True)
    box._thread.start()
    return box


class AccountForm(QWidget):
    """Same questions as `windowseat ai add`, as a form. Secrets go to Credential Manager."""
    saved = Signal(str)

    def __init__(self, file, data):
        super().__init__()
        self.file, self.data = file, data
        self.platform_box = QComboBox()
        for p in platforms.PLATFORMS.values():
            self.platform_box.addItem(p.label, p.id)
        self.signin_box, self.region_box = QComboBox(), QComboBox()
        self.name = QLineEdit()
        self.model = QLineEdit()
        self.fields = QFormLayout()
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.result = QLabel()
        self.result.setWordWrap(True)
        self.button = QPushButton("Test and save")
        self.button.clicked.connect(self.save)
        form = QFormLayout()
        form.addRow("Platform", self.platform_box)
        form.addRow("Sign-in", self.signin_box)
        form.addRow("Region", self.region_box)
        form.addRow("Account name", self.name)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.note)
        layout.addLayout(self.fields)
        model_row = QFormLayout()
        model_row.addRow("Model", self.model)
        layout.addLayout(model_row)
        layout.addWidget(self.button)
        layout.addWidget(self.result)
        layout.addStretch(1)
        self.platform_box.currentIndexChanged.connect(self._platform)
        self.signin_box.currentIndexChanged.connect(self._signin)
        self._platform()

    def platform(self):
        return platforms.PLATFORMS[self.platform_box.currentData()]

    def _platform(self):
        p = self.platform()
        self.signin_box.blockSignals(True)
        self.signin_box.clear()
        for s in p.signins:
            self.signin_box.addItem(s.label, s.id)
        self.signin_box.blockSignals(False)
        self.region_box.clear()
        for r in p.regions:
            self.region_box.addItem(f"{r.label}  {r.api_base or '(type the URL below)'}", r.api_base)
        self.region_box.setEnabled(bool(p.regions))
        self.name.setText(p.id if p.id not in self.data["accounts"] else f"{p.id}-2")
        self.model.setText(p.example or "")
        self.model.setPlaceholderText(f"{p.prefix}/...")
        self._signin()

    def _signin(self):
        while self.fields.rowCount():
            self.fields.removeRow(0)
        p = self.platform()
        signin = p.signins[max(0, self.signin_box.currentIndex())]
        self.inputs = {}
        extra = list(signin.fields)
        if p.regions and any(r.api_base is None for r in p.regions):
            extra.append(Field("region_url", "Region URL (only if not listed above)", optional=True))
        for f in extra:
            box = QLineEdit(f.default or "")
            if f.secret:
                box.setEchoMode(QLineEdit.Password)
            self.inputs[f.name] = (f, box)
            self.fields.addRow(f.prompt, box)
        self.note.setText("\n".join(x for x in (p.note, signin.note) if x))

    def save(self):
        p = self.platform()
        signin = p.signins[max(0, self.signin_box.currentIndex())]
        name = self.name.text().strip()
        if not name or ":" in name or name in self.data["accounts"]:
            self.result.setText("Pick a new account name without ':'.")
            return
        account = CommentedMap(platform=p.id)
        if signin.login:
            account["login"] = signin.login
        settings, secrets = CommentedMap(), CommentedMap()
        if p.regions:
            settings["api_base"] = self.region_box.currentData() or self.inputs.get("region_url", (0, QLineEdit()))[1].text()
        try:
            for fname, (f, box) in self.inputs.items():
                value = box.text().strip()
                if fname == "region_url":
                    continue
                if f.secret:
                    if value:
                        keys.save(name, f.name, value)
                        taken = any(f.env and f.env in ((a or {}).get("secrets") or {}).values()
                                    for a in self.data["accounts"].values())
                        secrets[f.name] = None if taken else f.env
                    elif not f.optional:
                        raise ValueError(f"{f.prompt} is needed.")
                elif value:
                    settings[f.name] = llm.check_url(value) if f.name == "api_base" else value
                elif not f.optional:
                    raise ValueError(f"{f.prompt} is needed.")
            if settings.get("api_base"):
                settings["api_base"] = llm.check_url(settings["api_base"])
        except ValueError as exc:
            self.result.setText(str(exc))
            return
        if secrets:
            account["secrets"] = secrets
        if settings:
            account["settings"] = settings
        model = self.model.text().strip()
        if not model:
            self.result.setText("Type a model name.")
            return
        account["model"] = model if "/" in model else f"{p.prefix}/{model}"
        self.data["accounts"][name] = account
        cfg.save(self.data, self.file)
        self.button.setEnabled(False)
        self.result.setText("Testing…")

        def then(result):
            self.button.setEnabled(True)
            if isinstance(result, Exception):
                self.result.setText(f"Test failed: {type(result).__name__}")
                return
            self.data["accounts"][name]["tested"] = CommentedMap({k: v for k, v in result.items() if v is not None})
            if result.get("ok") and not (self.data.get("roles") or {}).get("fast"):
                self.data["roles"]["fast"] = [f"{name}:{account['model']}"]
            cfg.save(self.data, self.file)
            if result.get("ok"):
                self.result.setText(f"Works. Tool calling ok, vision {'ok' if result['vision'] else 'no'}, "
                                    f"{result['seconds']} s.")
                self.saved.emit(name)
            else:
                self.result.setText(f"Saved, but the test failed: {result.get('error')}")

        self._job = in_background(lambda: llm.test_account(self.data, name, account["model"]), then)


class SettingsTab(QWidget):
    changed = Signal()

    def __init__(self, file, data):
        super().__init__()
        self.file, self.data = file, data
        tabs = QTabWidget()
        tabs.addTab(self._accounts(), "AI accounts")
        tabs.addTab(self._general(), "General")
        tabs.addTab(self._safety(), "Safety")
        layout = QVBoxLayout(self)
        layout.addWidget(tabs)
        save = QPushButton("Save settings")
        save.clicked.connect(self.save)
        layout.addWidget(save)

    # accounts
    def _accounts(self):
        w = QWidget()
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Account", "Platform", "Model", "Last test"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.roles = QLabel()
        add, test, remove = QPushButton("Add…"), QPushButton("Test"), QPushButton("Remove")
        fast, smart = QPushButton("Use for fast"), QPushButton("Use for smart")
        add.clicked.connect(self.add_account)
        test.clicked.connect(self.test_account)
        remove.clicked.connect(self.remove_account)
        fast.clicked.connect(lambda: self.set_role("fast"))
        smart.clicked.connect(lambda: self.set_role("smart"))
        row = QHBoxLayout()
        for b in (add, test, remove, fast, smart):
            row.addWidget(b)
        layout = QVBoxLayout(w)
        layout.addWidget(self.table)
        layout.addLayout(row)
        layout.addWidget(self.roles)
        self.refresh_accounts()
        return w

    def refresh_accounts(self):
        accounts = self.data["accounts"]
        self.table.setRowCount(len(accounts))
        for i, (name, a) in enumerate(accounts.items()):
            a = a or {}
            p = platforms.guess(a)
            t = a.get("tested") or {}
            last = "never" if not t else ("ok" if t.get("ok") else "FAILED") + f" {t.get('at', '')}"
            for j, v in enumerate([name, p.label if p else a.get("platform", "?"), a.get("model", "-"), last]):
                self.table.setItem(i, j, QTableWidgetItem(str(v)))
        roles = self.data.get("roles") or {}
        self.roles.setText("\n".join(f"{r}: {' → '.join(map(str, e or []))}" for r, e in roles.items()))

    def _selected(self):
        row = self.table.currentRow()
        return self.table.item(row, 0).text() if row >= 0 else None

    def add_account(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Add an AI account")
        form = AccountForm(self.file, self.data)
        form.saved.connect(lambda _: (self.refresh_accounts(), dialog.accept()))
        QVBoxLayout(dialog).addWidget(form)
        dialog.resize(560, 520)
        dialog.exec()
        self.refresh_accounts()

    def test_account(self):
        name = self._selected()
        if not name:
            return
        account = self.data["accounts"][name] or {}

        def then(result):
            if not isinstance(result, Exception):
                self.data["accounts"][name]["tested"] = CommentedMap({k: v for k, v in result.items() if v is not None})
                cfg.save(self.data, self.file)
            self.refresh_accounts()
            QMessageBox.information(self, "Test", "Works." if not isinstance(result, Exception) and result.get("ok")
                                    else f"Failed: {getattr(result, 'get', lambda k: result)('error')}")
        self._job = in_background(lambda: llm.test_account(self.data, name, str(account.get("model"))), then)

    def remove_account(self):
        name = self._selected()
        if not name or QMessageBox.question(self, "Remove", f"Remove {name} and delete its saved keys?") \
                != QMessageBox.Yes:
            return
        for field in (self.data["accounts"][name] or {}).get("secrets") or {}:
            keys.remove(name, field)
        del self.data["accounts"][name]
        for role, entries in (self.data.get("roles") or {}).items():
            self.data["roles"][role] = [e for e in entries or [] if not str(e).startswith(name + ":")]
        cfg.save(self.data, self.file)
        self.refresh_accounts()

    def set_role(self, role):
        name = self._selected()
        if name:
            model = (self.data["accounts"][name] or {}).get("model")
            self.data["roles"][role] = [f"{name}:{model}"]
            cfg.save(self.data, self.file)
            self.refresh_accounts()

    # general
    def _general(self):
        from ..voice import microphones
        w = QWidget()
        voice = self.data.get("voice") or {}
        use = self.data.get("usage") or {}
        self.hotkey = QLineEdit(voice.get("hotkey", "ctrl+alt+space"))
        self.mic = QComboBox()
        self.mic.addItem("Default", None)
        for m in microphones():
            self.mic.addItem(m, m)
        if voice.get("microphone"):
            self.mic.setCurrentText(voice["microphone"])
        self.stt_model = QComboBox()
        self.stt_model.addItems(["tiny", "base", "small", "medium"])
        self.stt_model.setCurrentText(voice.get("model", "base"))
        self.startup = QCheckBox("Start Windowseat when Windows starts")
        self.startup.setChecked(start_with_windows())
        self.warn = QSpinBox(maximum=10_000_000, singleStep=10000, value=int(use.get("warn_job_tokens", 200000)))
        self.stop = QSpinBox(maximum=50_000_000, singleStep=10000, value=int(use.get("stop_job_tokens", 500000)))
        self.budget = QLineEdit(str(use.get("daily_budget_usd", 2.0)))
        form = QFormLayout(w)
        form.addRow("Hotkey (hold to talk)", self.hotkey)
        form.addRow("Microphone", self.mic)
        form.addRow("Speech model (bigger = better, slower)", self.stt_model)
        form.addRow("Warn at job tokens", self.warn)
        form.addRow("Pause at job tokens", self.stop)
        form.addRow("Daily budget (USD)", self.budget)
        form.addRow(self.startup)
        return w

    # safety
    def _safety(self):
        w = QWidget()
        s = self.data.get("safety") or {}
        self.mode = QComboBox()
        self.mode.addItems(["confirm", "dry_run"])
        self.mode.setCurrentText(s.get("mode", "confirm"))
        self.new_apps = QComboBox()
        self.new_apps.addItems(["ask", "block"])
        self.new_apps.setCurrentText(s.get("new_apps", "ask"))
        self.lists = {}
        form = QFormLayout(w)
        form.addRow("Mode", self.mode)
        form.addRow("New apps", self.new_apps)
        for key, label in (("folders", "Folders it may use"), ("allowed_apps", "Allowed apps"),
                           ("blocked_apps", "Blocked apps (add your password manager)"),
                           ("blocked_sites", "Blocked sites (bank, payroll, HR)")):
            box = QPlainTextEdit("\n".join(map(str, s.get(key, []) or [])))
            box.setMaximumHeight(90)
            self.lists[key] = box
            if key == "folders":
                pick = QPushButton("Add folder…")
                pick.clicked.connect(lambda _=False, b=box: self._pick(b))
                holder = QWidget()
                h = QVBoxLayout(holder)
                h.setContentsMargins(0, 0, 0, 0)
                h.addWidget(box)
                h.addWidget(pick)
                form.addRow(label, holder)
            else:
                form.addRow(label, box)
        return w

    def _pick(self, box):
        folder = QFileDialog.getExistingDirectory(self, "Choose a folder")
        if folder:
            box.appendPlainText(folder)

    def save(self):
        data = self.data
        data.setdefault("voice", CommentedMap())
        data["voice"]["hotkey"] = self.hotkey.text().strip() or "ctrl+alt+space"
        data["voice"]["model"] = self.stt_model.currentText()
        if self.mic.currentData():
            data["voice"]["microphone"] = self.mic.currentData()
        data.setdefault("usage", CommentedMap())
        data["usage"]["warn_job_tokens"] = self.warn.value()
        data["usage"]["stop_job_tokens"] = self.stop.value()
        try:
            data["usage"]["daily_budget_usd"] = float(self.budget.text())
        except ValueError:
            pass
        data.setdefault("safety", CommentedMap())
        data["safety"]["mode"] = self.mode.currentText()
        data["safety"]["new_apps"] = self.new_apps.currentText()
        for key, box in self.lists.items():
            data["safety"][key] = [x.strip() for x in box.toPlainText().splitlines() if x.strip()]
        cfg.save(data, self.file)
        start_with_windows(self.startup.isChecked())
        self.changed.emit()
        QMessageBox.information(self, "Settings", "Saved.")


class MainWindow(QMainWindow):
    """Chat, current plan, history of finished jobs with Undo, usage, routines, settings."""
    submitted = Signal(str)
    undo_requested = Signal()
    routine_run = Signal(str)

    def __init__(self, file, data):
        super().__init__()
        self.setWindowTitle("Windowseat")
        self.resize(900, 640)
        self.file, self.data = file, data
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        # chat
        chat = QWidget()
        self.log = QTextBrowser()
        self.entry = QLineEdit()
        self.entry.setPlaceholderText("Type a request and press Enter. Or hold the hotkey and talk.")
        self.entry.returnPressed.connect(self._send)
        c = QVBoxLayout(chat)
        c.addWidget(self.log)
        c.addWidget(self.entry)
        self.tabs.addTab(chat, "Chat")
        # plan
        self.plan_box = QPlainTextEdit()
        self.plan_box.setReadOnly(True)
        self.tabs.addTab(self.plan_box, "Plan")
        # history
        history = QWidget()
        self.history = QListWidget()
        undo = QPushButton("Undo the last job's file changes")
        undo.clicked.connect(self.undo_requested)
        h = QVBoxLayout(history)
        h.addWidget(self.history)
        h.addWidget(undo)
        self.tabs.addTab(history, "History")
        # usage
        self.usage = QTextBrowser()
        self.tabs.addTab(self.usage, "Usage")
        # routines
        rt = QWidget()
        self.routines = QListWidget()
        run, delete = QPushButton("Run"), QPushButton("Delete")
        run.clicked.connect(lambda: self.routines.currentItem() and
                            self.routine_run.emit(self.routines.currentItem().data(Qt.UserRole)))
        delete.clicked.connect(self._delete_routine)
        r = QVBoxLayout(rt)
        r.addWidget(QLabel('After a job works, say or type "save this as morning check".'))
        r.addWidget(self.routines)
        row = QHBoxLayout()
        row.addWidget(run)
        row.addWidget(delete)
        r.addLayout(row)
        self.tabs.addTab(rt, "Routines")
        # settings
        self.settings = SettingsTab(file, data)
        self.tabs.addTab(self.settings, "Settings")
        self.tabs.currentChanged.connect(self._refresh)

    def _send(self):
        text = self.entry.text().strip()
        if text:
            self.entry.clear()
            self.submitted.emit(text)

    def add(self, who: str, text: str):
        from html import escape
        self.log.append(f"<b>{escape(who)}</b>: {escape(text).replace(chr(10), '<br>')}")

    def _refresh(self, _=None):
        t = usage.today()
        rows = "".join(f"<tr><td>{k}</td><td>{v['calls']}</td><td>{v['input']:,}</td><td>{v['output']:,}</td></tr>"
                       for k, v in t["by"].items())
        speed = ""
        for r in usage.speed():
            median = "-" if r["median"] is None else f"{r['median']:.2f}"
            speed += f"<tr><td>{r['entry']}</td><td>{r['calls']}</td><td>{median}</td><td>{r['success']:.0%}</td></tr>"
        cost = usage.money(t["cost"]) + (" + some at unknown price" if t["unknown"] else "")
        self.usage.setHtml(f"<h3>Today</h3><p>{t['input']:,} in · {t['output']:,} out · {cost}</p>"
                           f"<table border=1 cellpadding=4><tr><th>account:model</th><th>calls</th><th>in</th>"
                           f"<th>out</th></tr>{rows}</table><h3>Speed (per step)</h3><table border=1 cellpadding=4>"
                           f"<tr><th>account:model</th><th>steps</th><th>median s</th><th>success</th></tr>{speed}</table>")
        self.routines.clear()
        for item in routines.names():
            self.routines.addItem(f"{item['name']}: {item['goal']}")
            self.routines.item(self.routines.count() - 1).setData(Qt.UserRole, item["name"])

    def _delete_routine(self):
        item = self.routines.currentItem()
        if item:
            routines.remove(item.data(Qt.UserRole))
            self._refresh()

    def closeEvent(self, event):
        event.ignore()  # closing keeps it in the tray; Quit stops everything
        self.hide()


class FirstRun(QWizard):
    """Add one AI account, test it, pick folders, try "open Notepad"."""

    def __init__(self, file, data, try_it):
        super().__init__()
        self.setWindowTitle("Welcome aboard Windowseat")
        self.resize(640, 560)
        welcome = QWizardPage()
        welcome.setTitle("Sit back. It flies your PC.")
        QVBoxLayout(welcome).addWidget(QLabel(
            "Hold the hotkey, say what you need, and Windowseat does the work.\n\n"
            "Nothing is sent, submitted, deleted or paid for without your yes.\n"
            "Esc twice pulls the cord and stops everything."))
        account = QWizardPage()
        account.setTitle("Add an AI account")
        self.form = AccountForm(file, data)
        QVBoxLayout(account).addWidget(self.form)
        folders = QWizardPage()
        folders.setTitle("Which folders may it use?")
        self.folders = QPlainTextEdit("\n".join((data.get("safety") or {}).get("folders", []) or
                                                ["~/Documents", "~/Downloads", "~/Desktop"]))
        add = QPushButton("Add folder…")
        add.clicked.connect(lambda: (lambda f: f and self.folders.appendPlainText(f))(
            QFileDialog.getExistingDirectory(self, "Choose a folder")))
        fl = QVBoxLayout(folders)
        fl.addWidget(QLabel("It finds, reads and changes files only in these folders."))
        fl.addWidget(self.folders)
        fl.addWidget(add)
        trial = QWizardPage()
        trial.setTitle("Try it")
        go = QPushButton('Try "open Notepad and type hello"')
        go.clicked.connect(lambda: try_it("open Notepad and type hello"))
        tl = QVBoxLayout(trial)
        tl.addWidget(QLabel("Windowseat will ask once before using Notepad."))
        tl.addWidget(go)
        for page in (welcome, account, folders, trial):
            self.addPage(page)
        self.file, self.data = file, data

    def accept(self):
        self.data.setdefault("safety", CommentedMap())
        self.data["safety"]["folders"] = [x.strip() for x in self.folders.toPlainText().splitlines() if x.strip()]
        cfg.save(self.data, self.file)
        super().accept()
