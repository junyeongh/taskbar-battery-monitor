"""Shows mouse/headset battery levels in the Windows 11 taskbar (Deskband11Lib + PySide6)."""

from __future__ import annotations

import sys
import threading
import winreg

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget

from deskband11lib import TaskbarContentHostOptions, TaskbarContentPlacement
from deskband11lib.qt import QtTaskbarWidgetController

from battery_sources import Battery, read_all

POLL_SECONDS = 60
LOW_PERCENT = 20
ITEM_WIDTH = 62
MAX_ITEMS = 3


def light_taskbar() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "SystemUsesLightTheme")[0] == 1
    except OSError:
        return False


class Poller(QObject):
    """Reads batteries on a worker thread so HID/HTTP waits never block the UI."""

    updated = Signal(list)

    def __init__(self) -> None:
        super().__init__()
        self.latest: list[Battery] = []
        self._busy = threading.Lock()
        self.updated.connect(self._store)

    def _store(self, items: list[Battery]) -> None:
        self.latest = items

    def poll(self) -> None:
        if not self._busy.acquire(blocking=False):
            return

        def run() -> None:
            try:
                self.updated.emit(read_all())
            except Exception as e:
                print("poll failed:", e, file=sys.stderr)
            finally:
                self._busy.release()

        threading.Thread(target=run, daemon=True).start()


class BatteryWidget(QWidget):
    def __init__(self, poller: Poller) -> None:
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.items = poller.latest
        poller.updated.connect(self.set_items)

    def set_items(self, items: list[Battery]) -> None:
        self.items = items
        self.setToolTip("\n\n".join(
            f"{b.detail or b.name}\n{'—' if b.percent is None else f'{b.percent}%'}{' (charging)' if b.charging else ''}"
            for b in items) or "No devices found")
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        fg = QColor(0, 0, 0) if light_taskbar() else QColor(255, 255, 255)
        dim = QColor(fg)
        dim.setAlphaF(0.65)
        h = self.height()

        if not self.items:
            p.setPen(dim)
            p.setFont(QFont("Segoe UI", 9))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "…")
            return

        for i, b in enumerate(self.items[:MAX_ITEMS]):
            x = i * ITEM_WIDTH
            # name
            p.setFont(QFont("Segoe UI", 8))
            p.setPen(dim)
            p.drawText(x, 4, ITEM_WIDTH, h // 2 - 4, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom, b.name)
            # battery icon + percent
            low = b.percent is not None and b.percent <= LOW_PERCENT
            color = QColor(232, 72, 85) if low else (QColor(108, 203, 95) if b.charging else QColor(fg))
            if b.stale:
                color.setAlphaF(0.5)
            text = "—" if b.percent is None else f"{b.percent}%"
            p.setFont(QFont("Segoe UI Semibold", 10))
            tw = p.fontMetrics().horizontalAdvance(text)
            icon_w, icon_h = 14, 8
            total = icon_w + 4 + tw
            ix = x + (ITEM_WIDTH - total) // 2
            iy = h // 2 + 5
            p.setPen(QPen(dim, 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(ix, iy, icon_w - 2, icon_h, 1.5, 1.5)
            p.fillRect(ix + icon_w - 2, iy + 2, 2, icon_h - 4, dim)
            if b.percent is not None:
                p.fillRect(ix + 2, iy + 2, max(1, round((icon_w - 6) * b.percent / 100)), icon_h - 3, color)
            p.setPen(color)
            p.drawText(ix + icon_w + 4, iy - 5, tw + 2, icon_h + 10, Qt.AlignmentFlag.AlignVCenter, text)


def main() -> None:
    app = QApplication(sys.argv)
    poller = Poller()

    options = TaskbarContentHostOptions(
        preferred_width=ITEM_WIDTH * MAX_ITEMS,
        preferred_height=48,
        placement=TaskbarContentPlacement.BEFORE_NOTIFICATION_AREA,
    )
    controller = QtTaskbarWidgetController(lambda: BatteryWidget(poller), options)
    controller.attach_failed.connect(lambda e: print("attach failed:", e, file=sys.stderr))
    controller.error.connect(lambda e: print("error:", e, file=sys.stderr))
    controller.start()

    timer = QTimer()
    timer.timeout.connect(poller.poll)
    timer.start(POLL_SECONDS * 1000)
    poller.poll()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
