"""Shows mouse/headset/keyboard battery levels in the Windows 11 taskbar (Deskband11Lib + PySide6)."""

from __future__ import annotations

import sys
import threading
import winreg

from PySide6.QtCore import QObject, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QApplication, QToolTip, QWidget

from deskband11lib import TaskbarContentHostOptions, TaskbarContentPlacement
from deskband11lib.qt import QtTaskbarWidgetController

from battery_sources import Battery, read_all

POLL_SECONDS = 60
LOW_PERCENT = 20
SHOW_NAMES = False
MAX_ITEMS = 4

# Segoe Fluent Icons glyphs (built into Windows 11)
ICON_FONT = "Segoe Fluent Icons"
ICONS = {"Mouse": "", "Headset": "", "Keyboard": ""}
ICON_PT, TEXT_PT = 11, 9
ICON_GAP, ITEM_GAP, RIGHT_PAD = 5, 14, 4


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
        self.setMouseTracking(True)
        # The taskbar-hosted window is never the active window; Qt hides tooltips for inactive windows by default.
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
        self._hover_item: Battery | None = None
        self._hover_timer = QTimer(self, singleShot=True, interval=500)
        self._hover_timer.timeout.connect(self._show_tooltip)
        self.items: list[Battery] = poller.latest
        self.item_rects: list[tuple[QRect, Battery]] = []
        poller.updated.connect(self.set_items)

    def set_items(self, items: list[Battery]) -> None:
        self.items = items
        self.update()

    @staticmethod
    def label(b: Battery, show_name: bool) -> str:
        pct = "—" if b.percent is None else f"{b.percent}%"
        return f"{b.name} {pct}" if show_name else pct

    @staticmethod
    def tooltip(b: Battery) -> str:
        pct = "unknown" if b.percent is None else f"{b.percent}%"
        state = " · charging" if b.charging else ""
        return f"{b.name}: {pct}{state}\n{b.detail}".strip()

    # Hover: Deskband11Lib only places the window, so hover is plain Qt. Qt's own tooltip timer never fires here
    # (the taskbar keeps re-sending Enter events, which reset it), so a timer of our own shows the tooltip.
    def _hit(self, pos) -> tuple[QRect, Battery] | None:
        return next(((r, b) for r, b in self.item_rects if r.contains(pos)), None)

    def mouseMoveEvent(self, e) -> None:
        hit = self._hit(e.position().toPoint())
        if hit is None:
            self._hover_timer.stop()
            QToolTip.hideText()
        elif hit[1] is not self._hover_item or not QToolTip.isVisible():
            self._hover_item = hit[1]
            self._hover_timer.start()

    def leaveEvent(self, _e) -> None:
        if not self.rect().contains(self.mapFromGlobal(QCursor.pos())):
            self._hover_timer.stop()
            self._hover_item = None
            QToolTip.hideText()

    def _show_tooltip(self) -> None:
        hit = self._hit(self.mapFromGlobal(QCursor.pos()))
        if hit is not None:
            rect, b = hit
            QToolTip.showText(QCursor.pos(), self.tooltip(b), self, rect)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        fg = QColor(0, 0, 0) if light_taskbar() else QColor(255, 255, 255)
        icon_font, text_font = QFont(ICON_FONT, ICON_PT), QFont("Segoe UI", TEXT_PT)
        icon_fm, text_fm = QFontMetrics(icon_font), QFontMetrics(text_font)
        h = self.height()

        # Lay out from the right edge (next to the tray) towards the left.
        self.item_rects = []
        x = self.width() - RIGHT_PAD
        for b in reversed(self.items[:MAX_ITEMS]):
            icon = ICONS.get(b.kind, ICONS["Mouse"])
            text = self.label(b, SHOW_NAMES)
            iw, tw = icon_fm.horizontalAdvance(icon), text_fm.horizontalAdvance(text)
            left = x - (iw + ICON_GAP + tw)
            if left < 0:
                break

            low = b.percent is not None and b.percent <= LOW_PERCENT
            color = QColor(232, 72, 85) if low else (QColor(108, 203, 95) if b.charging else QColor(fg))
            if b.stale or b.percent is None:
                color.setAlphaF(0.5)

            p.setPen(color)
            p.setFont(icon_font)
            p.drawText(QRect(left, 0, iw, h), Qt.AlignmentFlag.AlignCenter, icon)
            p.setFont(text_font)
            p.drawText(QRect(left + iw + ICON_GAP, 0, tw + 1, h), Qt.AlignmentFlag.AlignVCenter, text)

            self.item_rects.append((QRect(left - ITEM_GAP // 2, 0, iw + ICON_GAP + tw + ITEM_GAP, h), b))
            x = left - ITEM_GAP


def main() -> None:
    app = QApplication(sys.argv)
    poller = Poller()

    item_width = 110 if SHOW_NAMES else 64
    options = TaskbarContentHostOptions(
        preferred_width=item_width * MAX_ITEMS,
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
