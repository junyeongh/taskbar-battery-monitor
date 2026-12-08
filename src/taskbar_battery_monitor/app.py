"""Composition: wires the config, the poller (and through it the sources) and the taskbar UI together."""

from __future__ import annotations

import sys

from deskband11lib.qt import QtTaskbarWidgetController
from PySide6.QtCore import QObject, QPoint, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication

from .config import CONFIG_PATH, ConfigWatcher, load_config
from .polling import Poller
from .system import autostart_enabled, fullscreen_active, set_autostart
from .ui.menu import show_menu
from .ui.widget import BatteryWidget, host_options


class App(QObject):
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

        self.config_watcher = ConfigWatcher(self)
        self.config_watcher.changed.connect(self._apply_config)

    # --- taskbar widget ---------------------------------------------------------------------------------------

    def _start_controller(self) -> QtTaskbarWidgetController:
        controller = QtTaskbarWidgetController(
            lambda: BatteryWidget(self.poller, self._show_menu),
            host_options(self.poller.config),
        )
        controller.attach_failed.connect(lambda e: print("attach failed:", e, file=sys.stderr))
        controller.error.connect(lambda e: print("error:", e, file=sys.stderr))
        controller.start()
        return controller

    def _show_menu(self, top_right: QPoint, bottom_right: QPoint) -> None:
        show_menu(
            top_right,
            bottom_right,
            on_refresh=self.poller.poll,
            on_open_config=lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(CONFIG_PATH))),
            autostart=autostart_enabled(),
            on_autostart=self._set_autostart,
            on_exit=self.quit,
        )

    @staticmethod
    def _set_autostart(enabled: bool) -> None:
        try:
            set_autostart(enabled)
        except OSError as e:
            print("could not change Start with Windows:", e, file=sys.stderr, flush=True)

    def quit(self) -> None:
        # Stop the host first so the taskbar gets its original layout back, then end the event loop.
        self.timer.stop()
        self._resume_timer.stop()
        self.controller.stop()
        QApplication.quit()

    # --- polling ----------------------------------------------------------------------------------------------

    def _tick(self) -> None:
        if self.poller.config["general"]["pause_in_fullscreen"] and fullscreen_active():
            if not self._resume_timer.isActive():
                self._resume_timer.start()
            return
        self.poller.poll()

    def _check_resume(self) -> None:
        if not (self.poller.config["general"]["pause_in_fullscreen"] and fullscreen_active()):
            self._resume_timer.stop()
            self.poller.poll()

    # --- hot reload -------------------------------------------------------------------------------------------

    def _apply_config(self, new: dict) -> None:
        old, self.poller.config = self.poller.config, new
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
