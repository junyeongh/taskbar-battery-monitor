"""Battery readers for SteelSeries (via the local GG engine) and HID-dongle mice such as ATK / Compx 8K."""

from __future__ import annotations

import http.client
import json
import ssl
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path


CONFIG_PATH = Path(__file__).with_name("config.json")
DEFAULT_CONFIG = {
    "general": {
        "poll_seconds": 60,
        "low_percent": 20,
        "show_names": False,
        "pause_in_fullscreen": True,
    },
    "devices": {"steelseries": [], "hid": []},
    # display.devices: names to show, in left-to-right order. Omit it (or leave it empty) to show every configured device.
    "display": {"max_items": 4, "devices": []},
}


def load_config(strict: bool = False) -> dict:
    """Reads config.json next to this file; missing keys fall back to DEFAULT_CONFIG.

    strict=True raises on a missing or malformed file instead of returning the defaults (used by hot reload,
    so a half-saved file keeps the current settings).
    """
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        user = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if not isinstance(user, dict):
            raise ValueError("config.json must contain a JSON object")
        for key, value in user.items():
            if isinstance(cfg.get(key), dict):
                if not isinstance(value, dict):
                    raise ValueError(f'"{key}" must be an object')
                cfg[key].update(value)
            else:
                cfg[key] = value
        for group in ("steelseries", "hid"):
            for dev in cfg["devices"].get(group) or []:
                if not isinstance(dev, dict) or not dev.get("name"):
                    raise ValueError(f'every devices.{group} entry needs a "name"')
                if group == "hid" and len(dev.get("dongle") or []) != 2:
                    raise ValueError(
                        f'devices.hid "{dev["name"]}" needs "dongle": ["VID", "PID"]'
                    )
    except (OSError, ValueError):
        if strict:
            raise
        return json.loads(json.dumps(DEFAULT_CONFIG))
    return cfg


def device_type(value: str | None) -> str:
    """Normalises "mouse" / "MOUSE" etc. to the icon names Mouse / Headset / Keyboard."""
    return (value or "Mouse").strip().capitalize()


@dataclass
class Battery:
    name: str  # SteelSeries: GG's product name; HID: config display_name
    percent: int | None  # None = unknown / device asleep
    charging: bool = False
    note: str = ""  # state shown after the name in the tooltip, e.g. "asleep or off"
    stale: bool = False  # device asleep; percent is the last known value
    kind: str = "Mouse"  # Mouse / Headset / Keyboard, picks the icon
    id: str = ""  # config "name", used for display ordering
    spare: int | None = (
        None  # SteelSeries base-station spare battery, if the device has one
    )
    spare_charging: bool = False


# ---------------------------------------------------------------------------
# SteelSeries GG
# ---------------------------------------------------------------------------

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


def read_steelseries(entries: list[dict]) -> list[Battery]:
    # entries: config devices.steelseries; "name" is GG's device name (see /devices), only these are read.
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
        if not dev.get("connected") or "batteryLevels" not in (
            dev.get("genericDevicePropertiesStatus") or []
        ):
            continue
        entry = wanted.get(dev["name"])
        if entry is None:
            continue
        query = urllib.parse.urlencode(
            {"device": dev["name"], "loadoutId": "virtualLoadout"}
        )
        try:
            cfg = _engine_get(address, f"/v2/device/config/loadout?{query}")
            levels = cfg["loadoutConfiguration"]["statuses"]["batteryLevels"]
        except Exception:
            continue

        name = (
            dev.get("display_name") or dev.get("full_name") or dev["name"]
        )  # GG's product name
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


# ---------------------------------------------------------------------------
# HID dongles. protocol "atk": ATK / VXE (Compx "8k dongle"), from libatk-rs
# ---------------------------------------------------------------------------

ATK_USAGE_PAGE = 0xFF02
_REPORT_ID = 0x08
_CMD_BATTERY = 0x04


def _atk_packet(cmd: int) -> bytes:
    pkt = [_REPORT_ID, cmd] + [0] * 14
    pkt.append((0x55 - sum(pkt)) & 0xFF)
    return bytes(pkt)


def _atk_request(h, cmd: int, timeout: float = 0.6) -> list[int] | None:
    h.write(_atk_packet(cmd))
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        r = h.read(64)
        if r and len(r) >= 7 and r[0] == _REPORT_ID and r[1] == cmd:
            return r
        time.sleep(0.01)
    return None


_atk_last: dict[str, Battery] = {}


def _read_atk(entry: dict) -> Battery | None:
    import hid  # ty: ignore[unresolved-import]

    key, name, kind = (
        entry["name"],
        entry.get("display_name") or entry["name"],
        device_type(entry.get("type")),
    )
    vid, pid = (int(v, 16) for v in entry["dongle"])
    paths = [
        d["path"] for d in hid.enumerate(vid, pid) if d["usage_page"] == ATK_USAGE_PAGE
    ]
    if not paths:
        return None  # dongle not plugged in
    h = hid.device()
    try:
        h.open_path(paths[0])
        h.set_nonblocking(True)
        # raw layout: [0]=report id, [1]=cmd, [2]=status, [3:5]=address, [5]=data length, [6:]=data
        # The dongle answers itself; the battery query only gets a reply while the mouse is awake.
        batt = _atk_request(h, _CMD_BATTERY)
        if batt is None:
            last = _atk_last.get(key)
            if last:
                return Battery(name, last.percent, stale=True, kind=kind, id=key)
            return Battery(name, None, note="asleep or off", kind=kind, id=key)
        # data[0] = battery %, data[1] = charging flag (data length is 2)
        level, charge = batt[6], batt[7]
        b = Battery(name, min(level, 100), charging=bool(charge), kind=kind, id=key)
        _atk_last[key] = b
        return b
    except OSError:
        return Battery(
            name, None, note="dongle busy, is the web hub open?", kind=kind, id=key
        )
    finally:
        h.close()


HID_PROTOCOLS = {"atk": _read_atk}


def read_hid(entries: list[dict]) -> list[Battery]:
    # entries: config devices.hid; each has "dongle": ["VID", "PID"] and "protocol" (default "atk").
    out: list[Battery] = []
    for entry in entries:
        reader = HID_PROTOCOLS.get(entry.get("protocol", "atk"))
        if reader is None:
            continue
        b = reader(entry)
        if b is not None:
            out.append(b)
    return out


def read_all(config: dict | None = None) -> list[Battery]:
    """Reads only the devices listed in display.devices (all configured devices if that list is empty), in that order."""
    config = config or load_config()
    devices, order = config["devices"], config["display"].get("devices") or []
    show = set(order)

    def pick(entries: list[dict] | None) -> list[dict]:
        return [e for e in entries or [] if not show or e["name"] in show]

    found = read_steelseries(pick(devices.get("steelseries"))) + read_hid(
        pick(devices.get("hid"))
    )
    if order:
        found.sort(key=lambda b: order.index(b.id))
    return found


if __name__ == "__main__":
    for b in read_all():
        print(b)
