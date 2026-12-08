"""Windows integration: full-screen detection, taskbar theme and Start with Windows."""

from __future__ import annotations

import ctypes
import sys
import winreg
from pathlib import Path

# SHQueryUserNotificationState results that mean something is running full screen:
# QUNS_BUSY (full-screen app), QUNS_RUNNING_D3D_FULL_SCREEN (exclusive full-screen game),
# QUNS_PRESENTATION_MODE, QUNS_APP (full-screen Store app).
_FULLSCREEN_STATES = {2, 3, 4, 7}


def fullscreen_active() -> bool:
    state = ctypes.c_int(0)
    try:
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:  # S_OK
            return False
    except OSError:
        return False
    return state.value in _FULLSCREEN_STATES


def light_taskbar() -> bool:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        ) as k:
            return winreg.QueryValueEx(k, "SystemUsesLightTheme")[0] == 1
    except OSError:
        return False


# "Start with Windows": a per-user Run entry (no admin rights needed), visible in Task Manager > Startup apps.
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_VALUE = "TaskbarBatteryMonitor"


def autostart_command() -> str:
    """Starts the package with the same environment's pythonw.exe (no console window)."""
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    return f'"{pythonw if pythonw.exists() else exe}" -m taskbar_battery_monitor'


def autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as k:
            return bool(winreg.QueryValueEx(k, _RUN_VALUE)[0])
    except OSError:
        return False


def set_autostart(enabled: bool) -> None:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, _RUN_VALUE, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(k, _RUN_VALUE)
            except FileNotFoundError:
                pass
