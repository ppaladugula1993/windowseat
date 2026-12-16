"""The Windows app: tray icon, hotkey, floating bar, action marker, approval cards, main window."""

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
from .widgets import CardDialog, FloatingBar, Marker, Prompt, state_icon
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

    def __init__(self, app: "WindowseatApp"):
        super().__init__()
        self.app = app
        self._last_meter = 0.0
        self._status.connect(app.set_status)
        self._say.connect(lambda t: app.window.add("Windowseat", t))
        self._plan.connect(app.window.plan_box.setPlainText)
        self._step.connect(lambda t: app.window.add("·", t))
        self._marker.connect(app.marker.point)
        self._meter.connect(app.bar.set_meter)
        self._ask.connect(app.answer, Qt.QueuedConnection)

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
        self.bar = FloatingBar()
        self.marker = Marker()
        self.window = MainWindow(self.file, self.data)
        self.bridge = Bridge(self)
        self.tray = QSystemTrayIcon(state_icon("idle"))
        self.tray.setToolTip("Windowseat: idle")
        menu = QMenu()
        menu.addAction("Open", self.show_window)
        self.pause_action = menu.addAction("Pause", self.toggle_pause)
        menu.addAction("Stop", self.stop)
        menu.addSeparator()
        menu.addAction("Quit", self.quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda reason: reason == QSystemTrayIcon.Trigger and self.bar.popup())
        self.tray.show()
        self.bar.submitted.connect(self.submit)
        self.bar.stop_pressed.connect(self.stop)
        self.bar.meter_clicked.connect(self.meter_details)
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
            self.window.add("Windowseat", f"Voice is off: {type(exc).__name__}. Typing still works.")

    def _voice_start(self):
        from ..agent import SYSTEM
        self.set_status_async("listening")
        self._base = usage.estimate("gpt-4o", [{"role": "system", "content": SYSTEM}])
        QTimer.singleShot(0, self.bar.popup)

    def _voice_partial(self, text):
        from ..usage import Meter
        m = Meter()
        m.talking(self._base, text)
        self.bridge._meter.emit(m.line(), "ok")
        QTimer.singleShot(0, lambda: self.bar.heard.setText(text or "Listening…"))

    def _voice_final(self, text):
        QTimer.singleShot(0, lambda: self.bar.heard.setText(text or "Didn't catch that."))
        if text:
            QTimer.singleShot(0, lambda: self.submit(text))
        else:
            self.set_status_async("idle")

    def set_status_async(self, state):
        self.bridge._status.emit(state)

    # --- jobs ---

    @Slot(str)
    def submit(self, text: str):
        if self.worker and self.worker.is_alive():
            self.tray.showMessage("Windowseat", "Still working. Press Stop or Esc twice first.")
            return
        found = routines.match(text)
        if found and found[0] == "save":
            if self.last_report and self.last_report.done:
                routines.save(found[1]["name"], self.last_request, self.last_report.steps)
                self.window.add("Windowseat", f"Saved as routine \"{found[1]['name']}\".")
            else:
                self.window.add("Windowseat", "Nothing to save yet: finish a job first.")
            return
        if text.strip().lower() in ("undo that", "undo", "undo the last job"):
            self.undo()
            return
        routine = found[1] if found and found[0] == "run" else None
        request = routine["goal"] if routine else text
        self.window.add("You", text)
        self.bar.heard.setText(text)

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

    @Slot(str)
    def set_status(self, state: str):
        self.tray.setIcon(state_icon(state))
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
            self.window.add("Windowseat", f"Restored {len(restored)} item(s).")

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
        conn.readyRead.connect(lambda: (conn.readAll(), app.show_window()))
    server.newConnection.connect(on_connect)
    if not app.data["accounts"]:
        FirstRun(app.file, app.data, app.submit).exec()
        app.reload()
        app.window.settings.refresh_accounts()
    if not tray_only:
        app.show_window()
    app.tray.showMessage("Windowseat", f"Ready. Hold {(app.data.get('voice') or {}).get('hotkey', 'ctrl+alt+space')} "
                         "and talk, or click the tray icon.")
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
