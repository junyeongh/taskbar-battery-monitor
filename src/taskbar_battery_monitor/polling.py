"""Background polling: reads all sources on a worker thread so HID/HTTP waits never block the UI."""

from __future__ import annotations

import sys
import threading

from PySide6.QtCore import QObject, Signal

from .model import Battery
from .sources import read_all


class Poller(QObject):
    """`config` is replaced as a whole on reload (never mutated), so the worker thread always sees a complete dict."""

    updated = Signal(list)

    def __init__(self, config: dict) -> None:
        super().__init__()
        self.config = config
        self.latest: list[Battery] = []
        self._lock = threading.Lock()
        self._running = False
        self._again = False  # a poll was requested while one was running (e.g. after a config reload)
        self.updated.connect(self._store)

    def _store(self, items: list[Battery]) -> None:
        self.latest = items

    def poll(self) -> None:
        with self._lock:
            if self._running:
                self._again = True
                return
            self._running = True

        def run() -> None:
            while True:
                try:
                    self.updated.emit(read_all(self.config))
                except Exception as e:
                    print("poll failed:", e, file=sys.stderr)
                with self._lock:
                    if not self._again:
                        self._running = False
                        return
                    self._again = False

        threading.Thread(target=run, daemon=True).start()
