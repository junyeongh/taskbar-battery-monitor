"""config.json: location, defaults, loading/validation and the hot-reload file watcher."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal

from .sources import validate_entry

# For now config.json (and config.schema.json) sit at the project root, next to pyproject.toml.
# Everything that needs the location goes through CONFIG_PATH.
CONFIG_PATH = Path(__file__).resolve().parents[2] / "config.json"

DEFAULT_CONFIG = {
    "general": {
        "poll_seconds": 60,
        "low_percent": 20,
        "show_names": False,
        "pause_in_fullscreen": True,
    },
    "devices": {"steelseries": [], "hid": []},
    # display.devices: names to show, in left-to-right order. Omit it (or leave it empty) to show every configured device.
    "display": {"max_items": 4, "devices": []},
}


def load_config(strict: bool = False) -> dict:
    """Reads config.json; missing keys fall back to DEFAULT_CONFIG.

    strict=True raises on a missing or malformed file instead of returning the defaults (used by hot reload,
    so a half-saved file keeps the current settings).
    """
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        user = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if not isinstance(user, dict):
            raise ValueError("config.json must contain a JSON object")
        for key, value in user.items():
            if isinstance(cfg.get(key), dict):
                if not isinstance(value, dict):
                    raise ValueError(f'"{key}" must be an object')
                cfg[key].update(value)
            else:
                cfg[key] = value
        for group, entries in cfg["devices"].items():
            for dev in entries or []:
                if not isinstance(dev, dict) or not dev.get("name"):
                    raise ValueError(f'every devices.{group} entry needs a "name"')
                validate_entry(group, dev)
    except (OSError, ValueError):
        if strict:
            raise
        return json.loads(json.dumps(DEFAULT_CONFIG))
    return cfg


class ConfigWatcher(QObject):
    """Emits `changed(new_config)` when config.json is saved with valid content.

    Editors often save by replacing the file, which drops it from the watcher, so the folder is watched too and the
    file is re-added after every change. Saves arrive as bursts of events, hence the debounce. A file that does not
    parse (e.g. half-saved) is reported on stderr and ignored, so the current settings stay.
    """

    changed = Signal(dict)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._watcher = QFileSystemWatcher(self)
        self._watcher.addPath(str(CONFIG_PATH.parent))
        self._watch_file()
        self._watcher.fileChanged.connect(self._schedule)
        self._watcher.directoryChanged.connect(self._schedule)
        self._debounce = QTimer(self, singleShot=True, interval=300)
        self._debounce.timeout.connect(self._reload)
        self._last_text = self._read_text()

    def _watch_file(self) -> None:
        if CONFIG_PATH.exists() and str(CONFIG_PATH) not in self._watcher.files():
            self._watcher.addPath(str(CONFIG_PATH))

    @staticmethod
    def _read_text() -> str | None:
        try:
            return CONFIG_PATH.read_text(encoding="utf-8")
        except OSError:
            return None

    def _schedule(self, *_args) -> None:
        self._debounce.start()

    def _reload(self) -> None:
        self._watch_file()
        text = self._read_text()
        if text is None or text == self._last_text:
            return
        try:
            new = load_config(strict=True)
        except (OSError, ValueError) as e:
            print("config.json not applied (keeping current settings):", e, file=sys.stderr, flush=True)
            return
        self._last_text = text
        print("config.json reloaded", file=sys.stderr, flush=True)
        self.changed.emit(new)
