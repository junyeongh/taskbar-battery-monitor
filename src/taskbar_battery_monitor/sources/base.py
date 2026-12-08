"""The interface every battery source implements."""

from __future__ import annotations

from typing import Protocol

from ..model import Battery


class Source(Protocol):
    """One group under `devices` in config.json, e.g. devices.steelseries.

    read() is called on the poller's worker thread, so it may block (HTTP, HID), but should return within a few
    seconds. Devices that are not connected are left out of the result.
    """

    def validate(self, entry: dict) -> None:
        """Raises ValueError if a config entry is unusable. `name` is already checked by the config loader."""
        ...

    def read(self, entries: list[dict]) -> list[Battery]:
        """Reads the given config entries. Battery.id must be the entry's `name`."""
        ...
