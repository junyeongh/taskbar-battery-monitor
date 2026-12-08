"""The widget hosted in the taskbar: device icons and levels, hover tooltips, and the kebab menu button."""

from __future__ import annotations

from collections.abc import Callable

from deskband11lib import TaskbarContentHostOptions, TaskbarContentPlacement
from PySide6.QtCore import QPoint, QPointF, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QToolTip, QWidget

from ..model import Battery
from ..polling import Poller
from ..system import light_taskbar

# Segoe Fluent Icons glyphs (built into Windows 11)
ICON_FONT = "Segoe Fluent Icons"
ICONS = {"Mouse": "", "Headset": "", "Keyboard": ""}
ICON_PT, TEXT_PT = 11, 9
ICON_GAP, ITEM_GAP, RIGHT_PAD = 5, 14, 4
KEBAB_W = 20  # menu button at the right edge


def host_options(config: dict) -> TaskbarContentHostOptions:
    """Taskbar slot for the widget. The width is fixed when the widget attaches."""
    item_width = 110 if config["general"]["show_names"] else 64
    return TaskbarContentHostOptions(
        preferred_width=item_width * config["display"]["max_items"] + KEBAB_W,
        preferred_height=48,
        placement=TaskbarContentPlacement.BEFORE_NOTIFICATION_AREA,
    )


def label(b: Battery, show_name: bool) -> str:
    pct = "—" if b.percent is None else f"{b.percent}%"
    return f"{b.name} {pct}" if show_name else pct


def tooltip(b: Battery) -> str:
    """Always two lines: name (+ state) and battery (+ spare battery if the device has one)."""
    name = b.name
    if b.stale:
        name += " (asleep)"
    elif b.note:
        name += f" ({b.note})"
    level = "—" if b.percent is None else f"{b.percent}%"
    if b.charging:
        level += ", charging"
    if b.stale:
        level += " (last known level)"
    if b.spare is not None:
        level += f" (Spare: {b.spare}%{', charging' if b.spare_charging else ''})"
    return f"{name}\n{level}"


class BatteryWidget(QWidget):
    def __init__(self, poller: Poller, show_menu: Callable[[QPoint, QPoint], None] | None = None) -> None:
        super().__init__()
        self._show_menu = show_menu  # called with the kebab button's global top-right and bottom-right corners
        self._kebab_hover = False
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        # The taskbar-hosted window is never the active window; Qt hides tooltips for inactive windows by default.
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
        self._hover_item: Battery | None = None
        self._hover_timer = QTimer(self, singleShot=True, interval=500)
        self._hover_timer.timeout.connect(self._show_tooltip)
        self.poller = poller
        self.items: list[Battery] = poller.latest
        self.item_rects: list[tuple[QRect, Battery]] = []
        poller.updated.connect(self.set_items)

    @property
    def config(self) -> dict:
        return self.poller.config

    def set_items(self, items: list[Battery]) -> None:
        self.items = items
        self.update()

    # Hover: Deskband11Lib only places the window, so hover is plain Qt. Qt's own tooltip timer never fires here
    # (the taskbar keeps re-sending Enter events, which reset it), so a timer of our own shows the tooltip.
    def _hit(self, pos) -> tuple[QRect, Battery] | None:
        return next(((r, b) for r, b in self.item_rects if r.contains(pos)), None)

    def mouseMoveEvent(self, e) -> None:
        self._set_kebab_hover(self._kebab_rect().contains(e.position().toPoint()))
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
            self._set_kebab_hover(False)

    def _show_tooltip(self) -> None:
        hit = self._hit(self.mapFromGlobal(QCursor.pos()))
        if hit is not None:
            rect, b = hit
            QToolTip.showText(QCursor.pos(), tooltip(b), self, rect)

    # Kebab (⋮) button at the right edge opens the menu.
    def _kebab_rect(self) -> QRect:
        return QRect(self.width() - KEBAB_W, (self.height() - KEBAB_W) // 2, KEBAB_W, KEBAB_W)

    def _set_kebab_hover(self, hover: bool) -> None:
        if hover != self._kebab_hover:
            self._kebab_hover = hover
            self.update()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self._kebab_rect().contains(e.position().toPoint()):
            self._hover_timer.stop()
            QToolTip.hideText()
            if self._show_menu is not None:
                rect = self._kebab_rect()
                self._show_menu(self.mapToGlobal(rect.topRight()), self.mapToGlobal(rect.bottomRight()))
            self._set_kebab_hover(False)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        fg = QColor(0, 0, 0) if light_taskbar() else QColor(255, 255, 255)
        low_pct = self.config["general"]["low_percent"]
        show_names = self.config["general"]["show_names"]
        icon_font, text_font = QFont(ICON_FONT, ICON_PT), QFont("Segoe UI", TEXT_PT)
        icon_fm, text_fm = QFontMetrics(icon_font), QFontMetrics(text_font)
        h = self.height()

        # Kebab button: three dots, with a soft background while hovered.
        kebab = self._kebab_rect()
        if self._kebab_hover:
            hover_bg = QColor(fg)
            hover_bg.setAlphaF(0.12)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(hover_bg)
            p.drawRoundedRect(kebab, 4, 4)
        dot = QColor(fg)
        dot.setAlphaF(0.8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(dot)
        cx, cy = kebab.center().x() + 0.5, kebab.center().y() + 0.5
        for dy in (-5, 0, 5):
            p.drawEllipse(QPointF(cx, cy + dy), 1.5, 1.5)
        p.setBrush(Qt.BrushStyle.NoBrush)

        # Lay out from the kebab button (next to the tray) towards the left.
        self.item_rects = []
        x = self.width() - KEBAB_W - RIGHT_PAD
        for b in reversed(self.items[: self.config["display"]["max_items"]]):
            icon = ICONS.get(b.kind, ICONS["Mouse"])
            text = label(b, show_names)
            iw, tw = icon_fm.horizontalAdvance(icon), text_fm.horizontalAdvance(text)
            left = x - (iw + ICON_GAP + tw)
            if left < 0:
                break

            low = b.percent is not None and b.percent <= low_pct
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
