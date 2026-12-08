"""Shows mouse/headset/keyboard battery levels in the Windows 11 taskbar (Deskband11Lib + PySide6).

Settings live in config.json next to this file; saved changes are applied without a restart.
"""

from __future__ import annotations

import ctypes
import sys
import threading
import winreg
from pathlib import Path

from PySide6.QtCore import (
    QFileSystemWatcher,
    QObject,
    QPoint,
    QPointF,
    QRect,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QPainter,
)
from PySide6.QtWidgets import QApplication, QMenu, QToolTip, QWidget

from deskband11lib import TaskbarContentHostOptions, TaskbarContentPlacement
from deskband11lib.qt import QtTaskbarWidgetController

from battery_sources import CONFIG_PATH, Battery, load_config, read_all

# "Start with Windows": a per-user Run entry (no admin rights needed), visible in Task Manager > Startup apps.
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_VALUE = "TaskbarBatteryMonitor"


def autostart_command() -> str:
    """Starts this script with the same environment's pythonw.exe (no console window)."""
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    return f'"{pythonw if pythonw.exists() else exe}" "{Path(__file__).resolve()}"'


def autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as k:
            return bool(winreg.QueryValueEx(k, _RUN_VALUE)[0])
    except OSError:
        return False


def set_autostart(enabled: bool) -> None:
    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE
    ) as k:
        if enabled:
            winreg.SetValueEx(k, _RUN_VALUE, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(k, _RUN_VALUE)
            except FileNotFoundError:
                pass


# Segoe Fluent Icons glyphs (built into Windows 11)
ICON_FONT = "Segoe Fluent Icons"
ICONS = {"Mouse": "", "Headset": "", "Keyboard": ""}
ICON_PT, TEXT_PT = 11, 9
ICON_GAP, ITEM_GAP, RIGHT_PAD = 5, 14, 4
KEBAB_W = 20  # menu button at the right edge


# SHQueryUserNotificationState results that mean something is running full screen:
# QUNS_BUSY (full-screen app), QUNS_RUNNING_D3D_FULL_SCREEN (exclusive full-screen game),
# QUNS_PRESENTATION_MODE, QUNS_APP (full-screen Store app).
_FULLSCREEN_STATES = {2, 3, 4, 7}


def fullscreen_active() -> bool:
    state = ctypes.c_int(0)
    try:
        if (
            ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0
        ):  # S_OK
            return False
    except OSError:
        return False
    return state.value in _FULLSCREEN_STATES


def light_taskbar() -> bool:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as k:
            return winreg.QueryValueEx(k, "SystemUsesLightTheme")[0] == 1
    except OSError:
        return False


class Poller(QObject):
    """Reads batteries on a worker thread so HID/HTTP waits never block the UI.

    `config` is replaced as a whole on reload (never mutated), so the worker thread always sees a complete dict.
    """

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


class BatteryWidget(QWidget):
    def __init__(self, poller: Poller, show_menu=None) -> None:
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

    @staticmethod
    def label(b: Battery, show_name: bool) -> str:
        pct = "—" if b.percent is None else f"{b.percent}%"
        return f"{b.name} {pct}" if show_name else pct

    @staticmethod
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

    # Kebab (⋮) button at the right edge opens the menu.
    def _kebab_rect(self) -> QRect:
        return QRect(
            self.width() - KEBAB_W, (self.height() - KEBAB_W) // 2, KEBAB_W, KEBAB_W
        )

    def _set_kebab_hover(self, hover: bool) -> None:
        if hover != self._kebab_hover:
            self._kebab_hover = hover
            self.update()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self._kebab_rect().contains(
            e.position().toPoint()
        ):
            self._hover_timer.stop()
            QToolTip.hideText()
            if self._show_menu is not None:
                rect = self._kebab_rect()
                self._show_menu(
                    self.mapToGlobal(rect.topRight()),
                    self.mapToGlobal(rect.bottomRight()),
                )
            self._set_kebab_hover(False)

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
            text = self.label(b, show_names)
            iw, tw = icon_fm.horizontalAdvance(icon), text_fm.horizontalAdvance(text)
            left = x - (iw + ICON_GAP + tw)
            if left < 0:
                break

            low = b.percent is not None and b.percent <= low_pct
            color = (
                QColor(232, 72, 85)
                if low
                else (QColor(108, 203, 95) if b.charging else QColor(fg))
            )
            if b.stale or b.percent is None:
                color.setAlphaF(0.5)

            p.setPen(color)
            p.setFont(icon_font)
            p.drawText(QRect(left, 0, iw, h), Qt.AlignmentFlag.AlignCenter, icon)
            p.setFont(text_font)
            p.drawText(
                QRect(left + iw + ICON_GAP, 0, tw + 1, h),
                Qt.AlignmentFlag.AlignVCenter,
                text,
            )

            self.item_rects.append(
                (QRect(left - ITEM_GAP // 2, 0, iw + ICON_GAP + tw + ITEM_GAP, h), b)
            )
            x = left - ITEM_GAP


def host_options(config: dict) -> TaskbarContentHostOptions:
    item_width = 110 if config["general"]["show_names"] else 64
    return TaskbarContentHostOptions(
        preferred_width=item_width * config["display"]["max_items"] + KEBAB_W,
        preferred_height=48,
        placement=TaskbarContentPlacement.BEFORE_NOTIFICATION_AREA,
    )


class App(QObject):
    """Owns the poller, the taskbar controller and the config.json watcher (hot reload)."""

    def __init__(self) -> None:
        super().__init__()
        config = load_config()
        self.poller = Poller(config)
        self.controller = self._start_controller()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(int(config["general"]["poll_seconds"] * 1000))
        self.poller.poll()

        # While something runs full screen the scheduled polls are skipped; this cheap check notices when it ends
        # so the levels are refreshed right away instead of at the next scheduled poll.
        self._resume_timer = QTimer(self, interval=2000)
        self._resume_timer.timeout.connect(self._check_resume)

        # Editors often save by replacing the file, which drops it from the watcher, so the folder is watched too
        # and the file is re-added after every change. Saves arrive as bursts of events, hence the debounce.
        self.watcher = QFileSystemWatcher(self)
        self.watcher.addPath(str(CONFIG_PATH.parent))
        self._watch_file()
        self.watcher.fileChanged.connect(self._schedule_reload)
        self.watcher.directoryChanged.connect(self._schedule_reload)
        self._reload_timer = QTimer(self, singleShot=True, interval=300)
        self._reload_timer.timeout.connect(self.reload)
        self._last_text = self._read_text()

    def _tick(self) -> None:
        if self.poller.config["general"]["pause_in_fullscreen"] and fullscreen_active():
            if not self._resume_timer.isActive():
                self._resume_timer.start()
            return
        self.poller.poll()

    def _check_resume(self) -> None:
        if not (
            self.poller.config["general"]["pause_in_fullscreen"] and fullscreen_active()
        ):
            self._resume_timer.stop()
            self.poller.poll()

    def _watch_file(self) -> None:
        if CONFIG_PATH.exists() and str(CONFIG_PATH) not in self.watcher.files():
            self.watcher.addPath(str(CONFIG_PATH))

    @staticmethod
    def _read_text() -> str | None:
        try:
            return CONFIG_PATH.read_text(encoding="utf-8")
        except OSError:
            return None

    def _schedule_reload(self, *_args) -> None:
        self._reload_timer.start()

    def _start_controller(self) -> QtTaskbarWidgetController:
        controller = QtTaskbarWidgetController(
            lambda: BatteryWidget(self.poller, self.show_menu),
            host_options(self.poller.config),
        )
        controller.attach_failed.connect(lambda e: print("attach failed:", e, file=sys.stderr))
        controller.error.connect(lambda e: print("error:", e, file=sys.stderr))
        controller.start()
        return controller

    def show_menu(self, top_right: QPoint, bottom_right: QPoint) -> None:
        menu = QMenu()
        menu.addAction("Refresh now", self.poller.poll)
        menu.addAction(
            "Open config.json",
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(CONFIG_PATH))),
        )
        autostart = menu.addAction("Start with Windows")
        autostart.setCheckable(True)
        autostart.setChecked(autostart_enabled())
        autostart.toggled.connect(self._set_autostart)
        menu.addSeparator()
        menu.addAction("Exit", self.quit)
        # Right-aligned with the button; above it on a bottom taskbar, below it on a top one.
        size = menu.sizeHint()
        screen = QApplication.screenAt(top_right) or QApplication.primaryScreen()
        if top_right.y() > screen.geometry().center().y():
            pos = QPoint(
                top_right.x() - size.width() + 1, top_right.y() - size.height()
            )
        else:
            pos = QPoint(bottom_right.x() - size.width() + 1, bottom_right.y() + 1)
        menu.exec(pos)

    @staticmethod
    def _set_autostart(enabled: bool) -> None:
        try:
            set_autostart(enabled)
        except OSError as e:
            print(
                "could not change Start with Windows:", e, file=sys.stderr, flush=True
            )

    def quit(self) -> None:
        # Stop the host first so the taskbar gets its original layout back, then end the event loop.
        self.timer.stop()
        self._resume_timer.stop()
        self.controller.stop()
        QApplication.quit()

    def reload(self) -> None:
        self._watch_file()
        text = self._read_text()
        if text is None or text == self._last_text:
            return
        try:
            new = load_config(strict=True)
        except (OSError, ValueError) as e:
            print(
                "config.json not applied (keeping current settings):",
                e,
                file=sys.stderr,
                flush=True,
            )
            return
        self._last_text = text
        old, self.poller.config = self.poller.config, new
        print("config.json reloaded", file=sys.stderr, flush=True)

        if new["general"]["poll_seconds"] != old["general"]["poll_seconds"]:
            self.timer.start(int(new["general"]["poll_seconds"] * 1000))
        # The slot width is fixed when the widget attaches, so a width change re-creates the taskbar widget.
        if host_options(new).preferred_width != host_options(old).preferred_width:
            self.controller.stop()
            self.controller = self._start_controller()
        self.poller.poll()  # re-read devices now (device list, names or display order may have changed)
        widget = self.controller.widget
        if widget is not None:
            widget.update()


def main() -> None:
    qt_app = QApplication(sys.argv)
    app = App()  # noqa: F841 (kept alive for the event loop)
    sys.exit(qt_app.exec())


if __name__ == "__main__":
    main()
