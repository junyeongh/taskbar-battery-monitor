"""Prints what every configured source reads: `uv run python -m taskbar_battery_monitor.sources`."""

from __future__ import annotations

from ..config import load_config
from . import read_all

for battery in read_all(load_config()):
    print(battery)
