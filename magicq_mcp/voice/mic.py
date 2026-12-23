"""Microphone capture: push-to-talk (hold a key) or hands-free VAD (energy gate)."""
from __future__ import annotations

import queue
import threading
import time

import numpy as np
import sounddevice as sd

from .stt import SAMPLE_RATE


def pick_device(hint: str | None = None) -> int | None:
    devs = sd.query_devices()
    if hint:
        h = hint.lower()
        for i, d in enumerate(devs):
            if d["max_input_channels"] > 0 and h in d["name"].lower():
                return i
        if hint.isdigit():
            return int(hint)
    return None  # system default


class PushToTalk:
    """Hold `key` (e.g. 'f9', 'space', 'ctrl_r') to record; release to get audio."""

    def __init__(self, key: str = "f9", device: str | None = None):
        from pynput import keyboard

        self.kb = keyboard
        self.key = getattr(keyboard.Key, key.lower(), None) or keyboard.KeyCode.from_char(key.lower())
        self.device = pick_device(device)
        self._frames: list[np.ndarray] = []
        self._rec = False
        self._out: queue.Queue[np.ndarray] = queue.Queue()
        self._stream: sd.InputStream | None = None

    def _cb(self, indata, frames, t, status):  # noqa: ANN001
        if self._rec:
            self._frames.append(indata[:, 0].copy())

    def start(self) -> None:
        self._stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", device=self.device, callback=self._cb)
        self._stream.start()

        def on_press(k):  # noqa: ANN001
            if k == self.key and not self._rec:
                self._frames.clear()
                self._rec = True

        def on_release(k):  # noqa: ANN001
            if k == self.key and self._rec:
                self._rec = False
                if self._frames:
                    audio = np.concatenate(self._frames)
                    if len(audio) > SAMPLE_RATE * 0.25:
                        self._out.put(audio)

        self._listener = self.kb.Listener(on_press=on_press, on_release=on_release)
        self._listener.start()

    def get(self, timeout: float | None = None) -> np.ndarray | None:
        try:
            return self._out.get(timeout=timeout)
        except queue.Empty:
            return None

    def stop(self) -> None:
        if self._stream:
            self._stream.stop(); self._stream.close()
        self._listener.stop()


class VadListener:
    """Always listening: a phrase starts when level > threshold, ends after `hang_s` of quiet."""

    def __init__(self, device: str | None = None, threshold: float = 0.015, hang_s: float = 0.7, max_s: float = 12.0):
        self.device = pick_device(device)
        self.threshold, self.hang_s, self.max_s = threshold, hang_s, max_s
        self._q: queue.Queue[np.ndarray] = queue.Queue()
        self._out: queue.Queue[np.ndarray] = queue.Queue()
        self._stop = threading.Event()
        self.muted = False  # set while we speak / process so we do not hear ourselves

    def _cb(self, indata, frames, t, status):  # noqa: ANN001
        self._q.put(indata[:, 0].copy())

    def start(self) -> None:
        self._stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", device=self.device,
                                      blocksize=int(SAMPLE_RATE * 0.05), callback=self._cb)
        self._stream.start()
        threading.Thread(target=self._loop, daemon=True, name="vad").start()

    def _loop(self) -> None:
        buf: list[np.ndarray] = []
        pre: list[np.ndarray] = []
        speaking = False
        last_voice = 0.0
        started = 0.0
        while not self._stop.is_set():
            try:
                chunk = self._q.get(timeout=0.2)
            except queue.Empty:
                continue
            if self.muted:
                buf.clear(); pre.clear(); speaking = False
                continue
            level = float(np.sqrt(np.mean(chunk ** 2)))
            now = time.time()
            if level > self.threshold:
                if not speaking:
                    speaking, started = True, now
                    buf = list(pre)  # keep ~0.3 s before onset
                last_voice = now
            if speaking:
                buf.append(chunk)
                if now - last_voice > self.hang_s or now - started > self.max_s:
                    audio = np.concatenate(buf)
                    if len(audio) > SAMPLE_RATE * 0.4:
                        self._out.put(audio)
                    buf, speaking = [], False
            else:
                pre.append(chunk)
                pre[:] = pre[-6:]

    def get(self, timeout: float | None = None) -> np.ndarray | None:
        try:
            return self._out.get(timeout=timeout)
        except queue.Empty:
            return None

    def stop(self) -> None:
        self._stop.set()
        self._stream.stop(); self._stream.close()
