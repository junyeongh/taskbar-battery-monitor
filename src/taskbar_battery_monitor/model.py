"""Data shared by the battery sources and the UI."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Battery:
    name: str  # SteelSeries: GG's product name; HID: config display_name
    percent: int | None  # None = unknown / device asleep
    charging: bool = False
    note: str = ""  # state shown after the name in the tooltip, e.g. "asleep or off"
    stale: bool = False  # device asleep; percent is the last known value
    kind: str = "Mouse"  # Mouse / Headset / Keyboard, picks the icon
    id: str = ""  # config "name", used for display ordering
    spare: int | None = None  # SteelSeries base-station spare battery, if the device has one
    spare_charging: bool = False


def device_type(value: str | None) -> str:
    """Normalises "mouse" / "MOUSE" etc. to the icon names Mouse / Headset / Keyboard."""
    return (value or "Mouse").strip().capitalize()
