"""The kebab button's menu."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication, QMenu


def show_menu(
    top_right: QPoint,
    bottom_right: QPoint,
    *,
    on_refresh: Callable[[], None],
    on_open_config: Callable[[], None],
    autostart: bool,
    on_autostart: Callable[[bool], None],
    on_exit: Callable[[], None],
) -> None:
    """Shows the menu next to the button whose global top-right / bottom-right corners are given; blocks until closed."""
    menu = QMenu()
    menu.addAction("Refresh now", on_refresh)
    menu.addAction("Open config.json", on_open_config)
    start = menu.addAction("Start with Windows")
    start.setCheckable(True)
    start.setChecked(autostart)
    start.toggled.connect(on_autostart)
    menu.addSeparator()
    menu.addAction("Exit", on_exit)
    # Right-aligned with the button; above it on a bottom taskbar, below it on a top one.
    size = menu.sizeHint()
    screen = QApplication.screenAt(top_right) or QApplication.primaryScreen()
    if top_right.y() > screen.geometry().center().y():
        pos = QPoint(top_right.x() - size.width() + 1, top_right.y() - size.height())
    else:
        pos = QPoint(bottom_right.x() - size.width() + 1, bottom_right.y() + 1)
    menu.exec(pos)
