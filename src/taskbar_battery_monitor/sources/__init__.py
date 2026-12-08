"""Battery sources. Each group under `devices` in config.json maps to one source in SOURCES."""

from __future__ import annotations

from ..model import Battery
from .base import Source
from .hid import HidSource
from .steelseries import SteelSeriesSource

# config.json devices.<key> -> source
SOURCES: dict[str, Source] = {
    "steelseries": SteelSeriesSource(),
    "hid": HidSource(),
}


def validate_entry(group: str, entry: dict) -> None:
    source = SOURCES.get(group)
    if source is not None:
        source.validate(entry)


def read_all(config: dict) -> list[Battery]:
    """Reads only the devices listed in display.devices (all configured devices if that list is empty), in that order."""
    devices, order = config["devices"], config["display"].get("devices") or []
    show = set(order)

    found: list[Battery] = []
    for key, source in SOURCES.items():
        entries = [e for e in devices.get(key) or [] if not show or e["name"] in show]
        if entries:
            found += source.read(entries)
    if order:
        found.sort(key=lambda b: order.index(b.id))
    return found
