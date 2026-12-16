"""Voice: hold the hotkey, talk, let go. Speech-to-text runs on this PC (faster-whisper).

faster-whisper doesn't stream, so while the key is held it runs again on the audio so far
about every half second, for the partial text in the floating bar and the live token meter.
"""

import threading
import time

RATE = 16000


def parse_hotkey(text: str) -> set:
    """'ctrl+alt+space' -> pynput keys."""
    from pynput import keyboard
    names = {"ctrl": keyboard.Key.ctrl_l, "control": keyboard.Key.ctrl_l, "alt": keyboard.Key.alt_l,
             "shift": keyboard.Key.shift, "win": keyboard.Key.cmd, "space": keyboard.Key.space}
    keys = set()
    for part in text.lower().replace(" ", "").split("+"):
        if part in names:
            keys.add(names[part])
        elif hasattr(keyboard.Key, part):
            keys.add(getattr(keyboard.Key, part))
        elif len(part) == 1:
            keys.add(keyboard.KeyCode.from_char(part))
        else:
            raise ValueError(f"Unknown key in hotkey: {part}")
    return keys


def _canon(key):
    from pynput import keyboard
    pairs = {keyboard.Key.ctrl_r: keyboard.Key.ctrl_l, keyboard.Key.ctrl: keyboard.Key.ctrl_l,
             keyboard.Key.alt_r: keyboard.Key.alt_l, keyboard.Key.alt: keyboard.Key.alt_l,
             keyboard.Key.alt_gr: keyboard.Key.alt_l, keyboard.Key.shift_r: keyboard.Key.shift,
             keyboard.Key.shift_l: keyboard.Key.shift, keyboard.Key.cmd_r: keyboard.Key.cmd,
             keyboard.Key.cmd_l: keyboard.Key.cmd}
    return pairs.get(key, key)


class Transcriber:
    def __init__(self, model: str = "base", language: str | None = None):
        self.model_name, self.language = model, language
        self._model = None

    def load(self):
        if self._model is None:
            from faster_whisper import WhisperModel
            self._model = WhisperModel(self.model_name, device="cpu", compute_type="int8")
        return self._model

    def text(self, audio) -> str:
        if audio is None or len(audio) < RATE // 4:
            return ""
        segments, _ = self.load().transcribe(audio, language=self.language, beam_size=1, vad_filter=True,
                                             condition_on_previous_text=False)
        return " ".join(s.text.strip() for s in segments).strip()


class PushToTalk:
    """Hold the hotkey to record. on_partial(text) while held, on_final(text) on release."""

    def __init__(self, hotkey: str, on_start, on_partial, on_final, transcriber: Transcriber | None = None,
                 device=None):
        self.hotkey = {_canon(k) for k in parse_hotkey(hotkey)}
        self.on_start, self.on_partial, self.on_final = on_start, on_partial, on_final
        self.stt = transcriber or Transcriber()
        self.device = device
        self.down: set = set()
        self.recording = False
        self.frames: list = []
        self._lock = threading.Lock()
        self._listener = None
        self._stream = None

    def start(self) -> None:
        from pynput import keyboard
        threading.Thread(target=self.stt.load, daemon=True).start()  # warm up the model
        self._listener = keyboard.Listener(on_press=self._press, on_release=self._release)
        self._listener.daemon = True
        self._listener.start()

    def stop(self) -> None:
        if self._listener:
            self._listener.stop()

    def _press(self, key, injected=False):
        if injected:
            return
        self.down.add(_canon(key))
        if not self.recording and self.hotkey <= self.down:
            self._begin()

    def _release(self, key, injected=False):
        if injected:
            return
        k = _canon(key)
        self.down.discard(k)
        if self.recording and k in self.hotkey:
            self._end()

    def _begin(self) -> None:
        import numpy as np
        import sounddevice as sd
        self.recording, self.frames = True, []
        self.on_start()

        def callback(data, frames, when, status):
            with self._lock:
                self.frames.append(data[:, 0].copy())

        self._stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32", callback=callback,
                                      device=self.device)
        self._stream.start()

        def partials():
            while self.recording:
                time.sleep(0.5)
                with self._lock:
                    audio = np.concatenate(self.frames) if self.frames else None
                if self.recording and audio is not None:
                    try:
                        self.on_partial(self.stt.text(audio))
                    except Exception:
                        pass

        threading.Thread(target=partials, daemon=True).start()

    def _end(self) -> None:
        import numpy as np
        self.recording = False
        if self._stream:
            self._stream.stop()
            self._stream.close()
        with self._lock:
            audio = np.concatenate(self.frames) if self.frames else None
        threading.Thread(target=lambda: self.on_final(self.stt.text(audio)), daemon=True).start()


def microphones() -> list[str]:
    try:
        import sounddevice as sd
        return [d["name"] for d in sd.query_devices() if d.get("max_input_channels", 0) > 0]
    except Exception:
        return []
