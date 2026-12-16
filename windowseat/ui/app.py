"""The Windows app: floating pill + panel over every app, tray icon, hotkey, marker, cards, settings window."""

import sys
from pathlib import Path
import threading
import traceback

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from .. import config as cfg
from .. import files, routines, usage
from ..safety import Activity, Card, KillSwitch
from .overlay import Panel, Pill, foreground_title, with_context
from .widgets import CardDialog, Marker, Prompt, state_icon
from .windows import FirstRun, MainWindow

INSTANCE = "windowseat-app"


class Bridge(QObject):
    """The agent's UI, called from the worker thread. Blocking calls wait for the GUI's answer."""
    _status = Signal(str)
    _say = Signal(str)
    _plan = Signal(str)
    _step = Signal(str)
    _marker = Signal(int, int)
    _meter = Signal(str, str)
    _ask = Signal(str, object, object)   # kind, payload, reply box
    _done = Signal()

    def __init__(self, app: "WindowseatApp"):
        super().__init__()
        self.app = app
        self._last_meter = 0.0
        self._status.connect(app.set_status)
        self._say.connect(app.on_say)
        self._plan.connect(app.window.plan_box.setPlainText)
        self._step.connect(app.on_step)
        self._marker.connect(app.marker.point)
        self._meter.connect(app.panel.set_meter)
        self._ask.connect(app.answer, Qt.QueuedConnection)
        self._done.connect(app.job_done)

    def _wait(self, kind, payload):
        box = {"done": threading.Event(), "value": None}
        self._ask.emit(kind, payload, box)
        box["done"].wait()
        return box["value"]

    # agent UI protocol
    def status(self, state): self._status.emit(state)
    def say(self, text): self._say.emit(text)
    def plan(self, text): self._plan.emit(text)
    def step(self, text): self._step.emit(text)
    def marker(self, x, y): self._marker.emit(int(x), int(y))

    def meter(self, meter):
        import time
        now = time.monotonic()
        live = bool(meter.live_input or meter.live_output)
        if live and now - self._last_meter < 0.2:  # five redraws a second
            return
        self._last_meter = now
        use = self.app.data.get("usage") or {}
        level = "stop" if meter.total >= use.get("stop_job_tokens", 1e12) else \
            "warn" if meter.total >= use.get("warn_job_tokens", 1e12) else "ok"
        self._meter.emit(meter.line(), level)
        self.app.last_meter = meter

    def confirm(self, card: Card) -> bool: return bool(self._wait("confirm", card))
    def question(self, text): return self._wait("question", text)
    def wait_for_user(self, text): return bool(self._wait("your_turn", text))
    def paused(self): return bool(self._wait("paused", None))


class WindowseatApp(QObject):
    def __init__(self, qt: QApplication, config_path: str | None):
        super().__init__()
        self.qt = qt
        self.file = cfg.path(config_path)
        self.data = cfg.load(self.file)
        self.kill = KillSwitch()
        self.activity = Activity(self.kill)
        self.activity.start()
        self.hands = None
        self.worker = None
        self.last_report = None
        self.last_request = None
        self.last_meter = None
        hotkey = (self.data.get("voice") or {}).get("hotkey", "ctrl+alt+space")
        self.pill = Pill()
        self.panel = Panel(hotkey)
        self.marker = Marker()
        self.looking_at = ""
        self._job_title = ""
        self._watch = QTimer(self, interval=400, timeout=self._track_foreground)
        self._watch.start()
        self.window = MainWindow(self.file, self.data)
        self.bridge = Bridge(self)
        self.tray = QSystemTrayIcon(state_icon("idle"))
        self.tray.setToolTip("Windowseat: idle")
        menu = QMenu()
        menu.addAction("Ask…", self.open_panel)
        menu.addAction("Settings and history", self.show_window)
        self.pause_action = menu.addAction("Pause", self.toggle_pause)
        menu.addAction("Stop", self.stop)
        menu.addSeparator()
        menu.addAction("Quit", self.quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda reason: reason == QSystemTrayIcon.Trigger and self.toggle_panel())
        self.tray.show()
        self.pill.clicked.connect(self.toggle_panel)
        self.pill.stop_pressed.connect(self.stop)
        self.panel.submitted.connect(self.submit)
        self.panel.settings_pressed.connect(self.show_window)
        self.panel.meter_clicked.connect(self.meter_details)
        self.pill.place()
        self.pill.show()
        self.window.submitted.connect(self.submit)
        self.window.undo_requested.connect(self.undo)
        self.window.routine_run.connect(lambda name: self.submit(f"run {name}"))
        self.window.settings.changed.connect(self.reload)
        self.voice = None
        self.start_voice()
        threading.Thread(target=self._warm_hands, daemon=True).start()

    # --- start-up ---

    def _warm_hands(self):
        """Keep Windows-MCP running between commands. First start downloads it."""
        from ..hands import Hands
        try:
            self.hands = Hands()
            self.hands.start()
        except Exception as exc:
            self.hands = None
            self.bridge.say(f"Couldn't start the hands (Windows-MCP): {exc}")
            self.set_status_async("attention")

    def start_voice(self):
        voice = self.data.get("voice") or {}
        if voice.get("stt", "local") != "local":
            return
        try:
            from ..voice import PushToTalk, Transcriber
            if self.voice:
                self.voice.stop()
            self.voice = PushToTalk(voice.get("hotkey", "ctrl+alt+space"), self._voice_start, self._voice_partial,
                                    self._voice_final, Transcriber(voice.get("model", "base"), voice.get("language")),
                                    voice.get("microphone"))
            self.voice.start()
        except Exception as exc:
            self.voice = None
            self.on_say(f"Voice is off: {type(exc).__name__}. Typing still works.")

    def _voice_start(self):
        from ..agent import SYSTEM
        self._voice_title = foreground_title() or self.looking_at
        self.set_status_async("listening")
        self._base = usage.estimate("gpt-4o", [{"role": "system", "content": SYSTEM}])

    def _voice_partial(self, text):
        from ..usage import Meter
        m = Meter()
        m.talking(self._base, text)
        self.bridge._meter.emit(m.line(), "ok")
        QTimer.singleShot(0, lambda: self.pill.set_text(text or "Listening…"))

    def _voice_final(self, text):
        title = getattr(self, "_voice_title", "")
        if text:
            QTimer.singleShot(0, lambda: self.submit(text, title))
        else:
            self.set_status_async("idle")
            QTimer.singleShot(50, lambda: self.pill.set_text("Didn't catch that."))

    def set_status_async(self, state):
        self.bridge._status.emit(state)

    # --- jobs ---

    def submit(self, text: str, title: str = ""):
        if self.worker and self.worker.is_alive():
            self.pill.set_text("Still working: Stop or Esc twice first")
            return
        found = routines.match(text)
        if found and found[0] == "save":
            if self.last_report and self.last_report.done:
                routines.save(found[1]["name"], self.last_request, self.last_report.steps)
                self.on_say(f"Saved as routine \"{found[1]['name']}\".")
            else:
                self.on_say("Nothing to save yet: finish a job first.")
            return
        if text.strip().lower() in ("undo that", "undo", "undo the last job"):
            self.undo()
            return
        routine = found[1] if found and found[0] == "run" else None
        request = routine["goal"] if routine else with_context(text, title)
        self.window.add("You", text)
        self.panel.add("you", text)
        self._job_title = title
        self.panel.busy = True
        self.panel.hide()  # fold into the pill so the agent can see and click everything
        self.pill.set_state("working", text)

        def work():
            from ..agent import Agent
            from ..cli import _mail
            try:
                agent = Agent(self.data, self.bridge, hands=self.hands or _lazy_hands(self), kill=self.kill,
                              activity=self.activity, mail=_mail(self.data))
                report = agent.run(request, routine)
            except Exception as exc:
                traceback.print_exc()
                self.bridge.say(f"Something went wrong: {type(exc).__name__}: {exc}")
                self.bridge._done.emit()
                return
            self.last_report, self.last_request = report, request
            lines = [("Done: " if report.done else "Not finished: ") + report.summary]
            if report.not_done:
                lines.append("Not done: " + report.not_done)
            if report.reported:
                lines.append("Reported, and ignored: " + report.reported)
            if report.stopped:
                lines.append("Stopped: " + report.stopped)
            lines.append("Tokens: " + report.usage)
            self.bridge.say("\n".join(lines))
            self.bridge._step.emit(f"[history] {request} — {'done' if report.done else 'not finished'}")
            QTimer.singleShot(0, lambda: self.window.history.addItem(
                f"{request}  ·  {'done' if report.done else 'not finished'}  ·  {report.usage}"))
            self.bridge._done.emit()

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    @Slot(str, object, object)
    def answer(self, kind, payload, box):
        """Runs on the GUI thread. The agent thread is waiting on box['done']."""
        self.activity.watching = False
        try:
            if kind == "confirm":
                real = self.activity.real_input_recent if self.activity._listeners else None
                box["value"] = CardDialog.ask(payload, real)
            elif kind == "question":
                box["value"] = Prompt.question(payload)
            elif kind == "your_turn":
                box["value"] = Prompt.your_turn(f"Your turn: {payload}")
            elif kind == "paused":
                box["value"] = Prompt.your_turn("Paused: you took the controls. Continue?", ok="Continue")
        finally:
            box["done"].set()

    # --- overlay ---

    def _track_foreground(self):
        title = foreground_title()
        if title:
            self.looking_at = title

    def open_panel(self):
        self.panel.open_near(self.pill, foreground_title() or self.looking_at)

    def toggle_panel(self):
        if self.panel.isVisible():
            self.panel.hide()
        elif not self.panel.busy:
            self.open_panel()

    @Slot(str)
    def on_say(self, text: str):
        self.window.add("Windowseat", text)
        shown = "\n".join(line for line in text.splitlines() if not line.startswith("Tokens: "))
        self.panel.add("them", shown or text)
        if not self.panel.busy:
            self.open_panel()

    @Slot(str)
    def on_step(self, text: str):
        self.window.add("·", text)
        if text.startswith("[history]"):
            return
        self.panel.add("step", text)
        if self.pill.state in ("working", "paused"):
            self.pill.set_text(text)

    @Slot()
    def job_done(self):
        self.panel.busy = False
        self.pill.set_state("idle")
        self.panel.open_near(self.pill, self._job_title or self.looking_at)

    @Slot(str)
    def set_status(self, state: str):
        if state != "working" or self.pill.state != "working":
            self.pill.set_state(state)
        self.tray.setIcon(state_icon(state if state in ("idle", "listening", "working", "paused") else "idle"))
        self.tray.setToolTip(f"Windowseat: {state}")
        self.pause_action.setText("Resume" if state == "paused" else "Pause")

    def toggle_pause(self):
        if self.kill.paused.is_set():
            self.kill.paused.clear()
        else:
            self.kill.paused.set()

    def stop(self):
        self.kill.pull()
        self.tray.showMessage("Windowseat", "Pulled the cord. Stopping.")

    def undo(self):
        last = files.last_job()
        if not last:
            QMessageBox.information(None, "Undo", "No file changes to undo.")
            return
        if CardDialog.ask(Card("Undo the last job's file changes?", last.stem, kind="files"),
                          self.activity.real_input_recent if self.activity._listeners else None):
            restored = files.undo(last)
            self.on_say(f"Restored {len(restored)} item(s).")

    def meter_details(self):
        m = self.last_meter
        if not m:
            return
        QMessageBox.information(None, "Tokens", f"Model: {m.model}\nInput: {m.input:,} (cached {m.cached:,})\n"
                                f"Output: {m.output:,}\nSteps: {m.steps}\nCost: {m.price()}\n\n"
                                f"Today: {usage.today()['input'] + usage.today()['output']:,} tokens")

    def reload(self):
        self.data = cfg.load(self.file)
        self.window.data = self.data
        self.start_voice()

    def show_window(self):
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()

    def quit(self):
        self.kill.pull()
        if self.voice:
            self.voice.stop()
        self.activity.stop()
        if self.hands:
            self.hands.close()
        self.tray.hide()
        self.pill.hide()
        self.panel.hide()
        self.qt.quit()


def _lazy_hands(app):
    from ..hands import Hands
    app.hands = Hands()
    return app.hands


def main(config_path: str | None = None, tray_only: bool = False) -> int:
    qt = QApplication.instance() or QApplication(sys.argv)
    qt.setApplicationName("Windowseat")
    qt.setQuitOnLastWindowClosed(False)
    qt.setStyle("Fusion")  # follows Windows light/dark mode
    probe = QLocalSocket()
    probe.connectToServer(INSTANCE)
    if probe.waitForConnected(300):
        probe.write(b"show")
        probe.flush()
        probe.waitForBytesWritten(300)
        return 0
    server = QLocalServer()
    QLocalServer.removeServer(INSTANCE)
    server.listen(INSTANCE)
    app = WindowseatApp(qt, config_path)

    def on_connect():
        conn = server.nextPendingConnection()
        conn.readyRead.connect(lambda: (conn.readAll(), app.open_panel()))
    server.newConnection.connect(on_connect)
    if not app.data["accounts"]:
        FirstRun(app.file, app.data, app.submit).exec()
        app.reload()
        app.window.settings.refresh_accounts()
    if not tray_only:
        app.open_panel()
    app.tray.showMessage("Windowseat", f"Ready. Click the pill, or hold "
                         f"{(app.data.get('voice') or {}).get('hotkey', 'ctrl+alt+space')} and talk.")
    return qt.exec()


def hands_check(out: str) -> int:
    """CI: start Windows-MCP from the windowed exe (no console) and take one snapshot."""
    from ..hands import Hands
    try:
        hands = Hands(timeout=120)
        hands.start()
        hands.call("Snapshot", {"use_vision": False})
        result = f"PASS windows={hands.screen.windows[:3]} elements={len(hands.screen.elements)}"
        hands.close()
    except Exception as exc:  # noqa: BLE001 - written for CI to show
        result = f"FAIL {exc}"
    Path(out).write_text(result, encoding="utf-8")
    return 0 if result.startswith("PASS") else 1


def gui_entry() -> int:
    """WindowseatApp.exe: no console window."""
    args = sys.argv[1:]
    if "--hands-check" in args:
        return hands_check(args[args.index("--hands-check") + 1])
    config_path = args[args.index("--config") + 1] if "--config" in args else None
    return main(config_path, tray_only="--tray" in args)
