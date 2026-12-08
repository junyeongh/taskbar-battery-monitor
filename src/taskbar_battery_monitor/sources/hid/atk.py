"""protocol "atk": ATK / VXE mice on Compx 8K receivers.

The battery command (report ID, command byte, checksum, reply layout) follows the protocol documented by libatk-rs
(https://github.com/cyberphantom52/libatk-rs); this is an independent implementation.
"""

from __future__ import annotations

import time

from ...model import Battery, device_type

USAGE_PAGE = 0xFF02
_REPORT_ID = 0x08
_CMD_BATTERY = 0x04

_last: dict[str, Battery] = {}  # last good reading per device, shown while the mouse sleeps


def _packet(cmd: int) -> bytes:
    pkt = [_REPORT_ID, cmd] + [0] * 14
    pkt.append((0x55 - sum(pkt)) & 0xFF)
    return bytes(pkt)


def _request(h, cmd: int, timeout: float = 0.6) -> list[int] | None:
    h.write(_packet(cmd))
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        r = h.read(64)
        if r and len(r) >= 7 and r[0] == _REPORT_ID and r[1] == cmd:
            return r
        time.sleep(0.01)
    return None


def read(entry: dict) -> Battery | None:
    import hid  # ty: ignore[unresolved-import]

    key, name, kind = entry["name"], entry.get("display_name") or entry["name"], device_type(entry.get("type"))
    vid, pid = (int(v, 16) for v in entry["dongle"])
    paths = [d["path"] for d in hid.enumerate(vid, pid) if d["usage_page"] == USAGE_PAGE]
    if not paths:
        return None  # dongle not plugged in
    h = hid.device()
    try:
        h.open_path(paths[0])
        h.set_nonblocking(True)
        # raw layout: [0]=report id, [1]=cmd, [2]=status, [3:5]=address, [5]=data length, [6:]=data
        # The dongle answers itself; the battery query only gets a reply while the mouse is awake.
        batt = _request(h, _CMD_BATTERY)
        if batt is None:
            last = _last.get(key)
            if last:
                return Battery(name, last.percent, stale=True, kind=kind, id=key)
            return Battery(name, None, note="asleep or off", kind=kind, id=key)
        # data[0] = battery %, data[1] = charging flag (data length is 2)
        level, charge = batt[6], batt[7]
        b = Battery(name, min(level, 100), charging=bool(charge), kind=kind, id=key)
        _last[key] = b
        return b
    except OSError:
        return Battery(name, None, note="dongle busy, is the web hub open?", kind=kind, id=key)
    finally:
        h.close()
