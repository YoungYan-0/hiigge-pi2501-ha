"""Read-only decoder for a type 52 PetHiiggeFeederStatus protobuf."""

import re
import time


_MAX_BYTES = 65536
_FLAGS = {
    11: "quiet_mode",
    12: "grain_block",
    13: "grain_lack",
    14: "bowl_missing",
    15: "bowl_abnormal",
    16: "bowl_stacking",
    17: "bowl_overload",
    18: "scale_failure",
    19: "empty_bowl",
    20: "drying_expired",
}
_SWITCHES = {7: "child_lock", 9: "grain_compensation", 10: "anti_stacking"}
_CHARGE = {0: "unknown", 1: "charging", 2: "not_charging", 3: "full"}
_MODES = {1: "ai", 2: "science", 3: "customization"}


def _varint(data, pos):
    """Read at most one unsigned 64-bit varint, without accepting overflow."""
    value = 0
    for shift in range(0, 64, 7):
        if pos >= len(data):
            raise ValueError("Truncated protobuf varint")
        byte = data[pos]
        pos += 1
        if shift == 63 and byte > 1:
            raise ValueError("Oversized protobuf varint")
        value |= (byte & 127) << shift
        if byte < 128:
            return value, pos
    raise ValueError("Invalid protobuf varint")


def _fields(data):
    """Read varints and byte strings. Skip fixed-width extensions safely."""
    pos = 0
    while pos < len(data):
        tag, pos = _varint(data, pos)
        field, wire = divmod(tag, 8)
        if not 1 <= field < 1 << 29:
            raise ValueError("Invalid protobuf field")
        if wire == 0:
            value, pos = _varint(data, pos)
            yield field, value
        elif wire in (1, 2, 5):
            if wire == 2:
                size, pos = _varint(data, pos)
            else:
                size = 8 if wire == 1 else 4
            if size > len(data) - pos:
                raise ValueError("Truncated protobuf field")
            if wire == 2:
                yield field, data[pos : pos + size]
            pos += size
        else:
            raise ValueError("Unsupported protobuf wire type")


def _int32(value):
    # int32 is two's complement, not the zigzag encoding used for sint32.
    if value < 1 << 32:
        return value if value < 1 << 31 else value - (1 << 32)
    if value >= (1 << 64) - (1 << 31):
        return value - (1 << 64)
    return None


def _seconds(value, latest):
    # Exclude uninitialized clocks, far-future values and ambiguous units.
    earliest = 1577836800  # 2020-01-01 UTC
    if earliest <= value <= latest:
        return value
    if earliest * 1000 <= value <= latest * 1000:
        return value // 1000
    return None


def _battery(data, result):
    for field, message in _fields(data):
        if field != 1 or not isinstance(message, bytes):
            continue
        for key, value in _fields(message):
            if not isinstance(value, int):
                continue
            if key == 1 and value <= 100:
                result["battery"] = value
            elif key == 2 and value in _CHARGE:
                result["charge_status"] = _CHARGE[value]
                result.pop("charging", None)
                result.pop("power_connected", None)
                if value:
                    result["charging"] = value == 1
                # Full or idle alone cannot attest to the power cable state.
                if value == 1:
                    result["power_connected"] = True


def _meal(data):
    meal = {}
    for field, value in _fields(data):
        if not isinstance(value, int):
            continue
        if field == 1 and value in (0, 1):
            meal["enabled"] = bool(value)
        elif field == 2 and value < 1440:
            meal["minute"] = value
        elif field == 3 and value <= 255:
            meal["portions"] = value
        elif field == 4 and value <= 127:
            meal["weekdays"] = value
    if "enabled" in meal and "minute" in meal:
        return meal
    return None


def _schedule(data, result):
    for field, value in _fields(data):
        if field == 2 and value in _MODES:
            result["schedule_type"] = _MODES[value]
        elif field == 3 and value in (0, 1):
            result["schedule_enabled"] = bool(value)
        elif field == 4 and isinstance(value, bytes):
            meals = result.setdefault("plan", [])
            for tag, payload in _fields(value):
                if tag == 1 and isinstance(payload, bytes):
                    meal = _meal(payload)
                    if meal is not None:
                        meals.append(meal)


def decode_status_for(smart_type, hex_str) -> dict:
    """Decode a single feeder status, omitting unavailable or invalid values.

    A malformed frame is rejected as a whole. No defaults are inferred from
    absent optional fields, even if a different field reports a related state.
    """
    if type(smart_type) is not int or smart_type != 52:
        raise ValueError("Expected feeder smart type 52")
    if (
        not isinstance(hex_str, str)
        or len(hex_str) > 2 * _MAX_BYTES
        or len(hex_str) % 2
        or not re.fullmatch(r"[0-9a-fA-F]*", hex_str)
    ):
        raise ValueError("Invalid feeder status encoding")
    result = {}
    latest = int(time.time()) + 300
    for field, value in _fields(bytes.fromhex(hex_str)):
        if isinstance(value, int):
            if field in _FLAGS and value in (0, 1):
                result[_FLAGS[field]] = bool(value)
            elif field in _SWITCHES and value in (1, 2):
                result[_SWITCHES[field]] = value == 1
            elif field == 255:
                result["timestamp"] = _seconds(value, latest)
        elif field == 1:
            _battery(value, result)
        elif field == 6:
            _schedule(value, result)
        elif field in (3, 4, 8, 21, 22):
            for key, number in _fields(value):
                if not isinstance(number, int):
                    continue
                if field == 3 and key == 2:
                    result["drying_start"] = _seconds(number, latest)
                elif field == 8 and key == 2 and 1 <= number <= 12:
                    result["meal_notify_hours"] = number
                elif key == 1:
                    if field == 3 and number <= 65535:
                        result["drying_days"] = number
                    elif field == 4:
                        result["bowl_weight"] = _int32(number)
                    elif field == 8 and number in (0, 1):
                        result["meal_notify"] = bool(number)
                    elif field == 21:
                        result["single_weight"] = _int32(number)
                    elif field == 22 and number < 1 << 32:
                        result["stack_weight"] = number
    return {key: value for key, value in result.items() if value is not None}
