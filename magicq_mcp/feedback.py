"""Persistent OSC feedback listener (MagicQ TX -> UDP 9000).

Lesson learned live: after `/feedback/off` MagicQ stops answering `/feedback/pb+exec` for a long time, so we
enable feedback ONCE and keep the stream (it is tiny, only changes are sent) instead of toggling it per request.
"""
from __future__ import annotations

import socket
import threading
import time
from typing import Any

from pythonosc.osc_message import OscMessage


class FeedbackListener:
    def __init__(self, mq, port: int):
        self.mq = mq
        self.port = port
        self.values: dict[str, Any] = {}
        self.last_rx = 0.0
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.error: str | None = None

    # ----------------------------------------------------------------
    def start(self, wait_s: float = 2.0) -> bool:
        with self._lock:
            if self._thread is None:
                try:
                    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    s.bind(("0.0.0.0", self.port))
                    s.settimeout(0.3)
                except OSError as exc:
                    self.error = f"cannot listen on UDP {self.port}: {exc}"
                    return False
                self._sock = s
                self._thread = threading.Thread(target=self._run, daemon=True, name="mq-feedback")
                self._thread.start()
        if not self.values:
            self.request_dump()
            end = time.time() + wait_s
            while not self.values and time.time() < end:
                time.sleep(0.05)
        return bool(self.values)

    def request_dump(self) -> None:
        try:
            self.mq.osc("/feedback/pb+exec")
        except Exception as exc:  # dry-run / blocked
            self.error = str(exc)

    def _run(self) -> None:
        assert self._sock is not None
        while True:
            try:
                data, _ = self._sock.recvfrom(8192)
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                msg = OscMessage(data)
            except Exception:
                continue
            p = msg.params
            self.values[msg.address] = p[0] if len(p) == 1 else list(p)
            self.last_rx = time.time()

    # ----------------------------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        return dict(self.values)

    def exec_pages(self) -> set[int]:
        out = set()
        for k in self.values:
            if k.startswith("/exec/"):
                parts = k.split("/")
                if len(parts) > 3 and parts[2].isdigit():
                    out.add(int(parts[2]))
        return out
