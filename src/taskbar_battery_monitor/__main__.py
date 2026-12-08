"""Entry point: `uv run taskbar-battery-monitor` or `python -m taskbar_battery_monitor`."""

from __future__ import annotations

import sys


def main() -> None:
    from PySide6.QtWidgets import QApplication

    from .app import App

    qt_app = QApplication(sys.argv)
    app = App()  # noqa: F841 (kept alive for the event loop)
    sys.exit(qt_app.exec())


if __name__ == "__main__":
    main()
