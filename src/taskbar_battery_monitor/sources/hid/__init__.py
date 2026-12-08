"""Devices read directly from their USB receiver. Each entry picks a protocol; each protocol is its own module."""

from __future__ import annotations

from collections.abc import Callable

from ...model import Battery
from . import atk

# protocol name -> reader(entry) returning a Battery, or None when the receiver is not plugged in
PROTOCOLS: dict[str, Callable[[dict], Battery | None]] = {
    "atk": atk.read,
}


class HidSource:
    """config: devices.hid; each entry has "dongle": ["VID", "PID"] and "protocol" (default "atk")."""

    def validate(self, entry: dict) -> None:
        if len(entry.get("dongle") or []) != 2:
            raise ValueError(f'devices.hid "{entry["name"]}" needs "dongle": ["VID", "PID"]')

    def read(self, entries: list[dict]) -> list[Battery]:
        out: list[Battery] = []
        for entry in entries:
            reader = PROTOCOLS.get(entry.get("protocol", "atk"))
            if reader is None:
                continue
            b = reader(entry)
            if b is not None:
                out.append(b)
        return out
