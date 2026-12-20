"""Match only the hardware and module observed together on the owner's PI2501."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta


@dataclass(frozen=True)
class Snapshot:
    firmware: str | None
    last_online: datetime | None


def matches(info):
    if not isinstance(info, dict):
        return False
    for required, alias, expected in (
        ("type", "deviceType", "88"),
        ("module", "deviceModule", "88001"),
    ):
        values = [info[k] for k in (required, alias) if k in info]
        if not values or any(
            type(v) not in (int, str) or str(v) != expected for v in values
        ):
            return False
    for k in ("model", "deviceModel", "productModel", "deviceProto"):
        v = str(info.get(k, "")).strip().upper()
        if v.startswith("PI") and v != "PI2501":
            return False
    return True


def read_profile(info, now):
    if not matches(info):
        raise ValueError("Unrecognized feeder")
    firmware = info.get("softwareVersionNumber")
    if not isinstance(firmware, str) or not re.fullmatch(
        r"[vV]?[0-9]{1,3}(?:\.[0-9]{1,4}){1,3}(?:_[0-9]{1,5})?", firmware
    ):
        firmware = None
    raw = info.get("lastOnlineTs")
    stamp = None
    if type(raw) is int and (10**9 <= raw < 10**10 or 10**12 <= raw < 10**13):
        value = datetime.fromtimestamp(
            raw / 1000 if raw >= 10**12 else raw, tz=timezone.utc
        )
        if (
            datetime(2020, 1, 1, tzinfo=timezone.utc)
            <= value
            <= now + timedelta(minutes=5)
        ):
            stamp = value
    # Do not treat an old or recent timestamp as a live connectivity signal.
    return Snapshot(firmware, stamp)
