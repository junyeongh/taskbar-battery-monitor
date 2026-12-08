"""Battery readers for SteelSeries (via the local GG engine) and ATK / Compx 8K dongles (via HID)."""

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
    "poll_seconds": 60,
    "low_percent": 20,
    "show_names": False,
    "max_items": 4,
    "steelseries": {"enabled": True, "types": ["Mouse", "Headset", "Keyboard"], "short_names": {}, "hide": []},
    "atk": {"enabled": True, "name": "ATK", "dongles": [["0x373B", "0x11D9"]]},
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
    except (OSError, ValueError):
        if strict:
            raise
        return cfg
    for key, value in user.items():
        if isinstance(value, dict) and isinstance(cfg.get(key), dict):
            cfg[key].update(value)
        else:
            cfg[key] = value
    return cfg


@dataclass
class Battery:
    name: str
    percent: int | None  # None = unknown / device asleep
    charging: bool = False
    detail: str = ""  # tooltip text
    stale: bool = False  # device asleep; percent is the last known value
    kind: str = "Mouse"  # Mouse / Headset / Keyboard, picks the icon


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


def read_steelseries(cfg: dict) -> list[Battery]:
    # cfg: config["steelseries"]. short_names maps GG device names to labels; anything not listed uses GG's display name.
    types, short_names, hide = set(cfg["types"]), cfg["short_names"], set(cfg["hide"])
    try:
        address = json.loads(CORE_PROPS.read_text())["encryptedAddress"]
        devices = _engine_get(address, "/devices")["devices"]
    except Exception:
        return []

    out: list[Battery] = []
    for dev in devices:
        if not dev.get("connected") or "batteryLevels" not in (dev.get("genericDevicePropertiesStatus") or []):
            continue
        if dev.get("deviceTypeName") not in types or dev["name"] in hide:
            continue
        query = urllib.parse.urlencode({"device": dev["name"], "loadoutId": "virtualLoadout"})
        try:
            cfg = _engine_get(address, f"/v2/device/config/loadout?{query}")
            levels = cfg["loadoutConfiguration"]["statuses"]["batteryLevels"]
        except Exception:
            continue

        name = short_names.get(dev["name"], dev.get("display_name") or dev["name"])
        known = levels.get("primaryStatusKnown", levels.get("statusKnown", True))
        percent = levels.get("percent")
        if percent is None and "level" in levels and levels.get("numLevels"):
            percent = round(100 * (levels["level"] + 1) / levels["numLevels"])
        detail = f"{dev.get('display_name', name)}"
        if levels.get("backupPercent"):
            detail += f"\nSpare battery: {levels['backupPercent']}%" + (" (charging)" if levels.get("backupCharging") else "")
        if not known and not percent:
            # e.g. headset switched off and never read: hide it rather than showing 0%.
            continue
        if not known:
            detail += "\n(asleep: last known level)"
        out.append(Battery(name, percent, bool(levels.get("charging")), detail, stale=not known,
                           kind=dev.get("deviceTypeName", "Mouse")))
    return out


# ---------------------------------------------------------------------------
# ATK / VXE (Compx "8k dongle"), protocol from libatk-rs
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


_atk_last: dict[tuple[int, int], Battery] = {}


def read_atk(cfg: dict) -> list[Battery]:
    # cfg: config["atk"]; dongles is a list of ["VID", "PID"] hex strings.
    import hid

    name = cfg["name"]
    out: list[Battery] = []
    for vid_s, pid_s in cfg["dongles"]:
        vid, pid = int(vid_s, 16), int(pid_s, 16)
        paths = [d["path"] for d in hid.enumerate(vid, pid) if d["usage_page"] == ATK_USAGE_PAGE]
        if not paths:
            continue
        h = hid.device()
        try:
            h.open_path(paths[0])
            h.set_nonblocking(True)
            # raw layout: [0]=report id, [1]=cmd, [2]=status, [3:5]=address, [5]=data length, [6:]=data
            # The dongle answers itself; the battery query only gets a reply while the mouse is awake.
            batt = _atk_request(h, _CMD_BATTERY)
            if batt is None:
                last = _atk_last.get((vid, pid))
                if last:
                    out.append(Battery(name, last.percent, False, "ATK mouse\n(asleep: last known level)", stale=True))
                else:
                    out.append(Battery(name, None, detail="ATK mouse: asleep or off"))
                continue
            # data[0] = battery %, data[1] = charging flag (data length is 2)
            level, charge = batt[6], batt[7]
            b = Battery(name, min(level, 100), charging=bool(charge), detail="ATK mouse")
            _atk_last[(vid, pid)] = b
            out.append(b)
        except OSError:
            out.append(Battery(name, None, detail="ATK dongle busy (is the web hub open?)"))
        finally:
            h.close()
    return out


def read_all(config: dict | None = None) -> list[Battery]:
    config = config or load_config()
    out: list[Battery] = []
    if config["steelseries"]["enabled"]:
        out += read_steelseries(config["steelseries"])
    if config["atk"]["enabled"]:
        out += read_atk(config["atk"])
    return out


if __name__ == "__main__":
    for b in read_all():
        print(b)
