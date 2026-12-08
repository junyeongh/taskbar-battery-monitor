"""SteelSeries devices, read from the local SteelSeries GG engine (GG must be running)."""

from __future__ import annotations

import http.client
import json
import ssl
import urllib.parse
from pathlib import Path

from ..model import Battery, device_type

CORE_PROPS = Path(r"C:\ProgramData\SteelSeries\GG\coreProps.json")
# GG's engine uses a self-signed certificate on 127.0.0.1, so verification is turned off for this host only.
_LOCAL_TLS = ssl.create_default_context()
_LOCAL_TLS.check_hostname = False
_LOCAL_TLS.verify_mode = ssl.CERT_NONE


def _engine_get(address: str, path: str) -> dict:
    # http.client rather than urllib: the engine resets some urllib requests.
    host, port = address.rsplit(":", 1)
    conn = http.client.HTTPSConnection(host, int(port), context=_LOCAL_TLS, timeout=3)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        if resp.status != 200:
            raise OSError(f"GG engine returned {resp.status} for {path}")
        return json.loads(resp.read())
    finally:
        conn.close()


class SteelSeriesSource:
    """config: devices.steelseries; each entry's `name` is GG's device name (see the engine's /devices)."""

    def validate(self, entry: dict) -> None:
        pass

    def read(self, entries: list[dict]) -> list[Battery]:
        wanted = {e["name"]: e for e in entries}
        if not wanted:
            return []
        try:
            address = json.loads(CORE_PROPS.read_text())["encryptedAddress"]
            devices = _engine_get(address, "/devices")["devices"]
        except Exception:
            return []

        out: list[Battery] = []
        for dev in devices:
            if not dev.get("connected") or "batteryLevels" not in (dev.get("genericDevicePropertiesStatus") or []):
                continue
            entry = wanted.get(dev["name"])
            if entry is None:
                continue
            query = urllib.parse.urlencode({"device": dev["name"], "loadoutId": "virtualLoadout"})
            try:
                cfg = _engine_get(address, f"/v2/device/config/loadout?{query}")
                levels = cfg["loadoutConfiguration"]["statuses"]["batteryLevels"]
            except Exception:
                continue

            name = dev.get("display_name") or dev.get("full_name") or dev["name"]  # GG's product name
            known = levels.get("primaryStatusKnown", levels.get("statusKnown", True))
            percent = levels.get("percent")
            if percent is None and "level" in levels and levels.get("numLevels"):
                percent = round(100 * (levels["level"] + 1) / levels["numLevels"])
            if not known and not percent:
                # e.g. headset switched off and never read: hide it rather than showing 0%.
                continue
            out.append(
                Battery(
                    name,
                    percent,
                    bool(levels.get("charging")),
                    stale=not known,
                    kind=device_type(entry.get("type") or dev.get("deviceTypeName")),
                    id=dev["name"],
                    spare=levels.get("backupPercent") or None,
                    spare_charging=bool(levels.get("backupCharging")),
                )
            )
        return out
