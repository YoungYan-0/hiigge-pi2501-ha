"""只格式化 PI2501 已知的只读状态，不记录原始数据。

按北京时间展示计划。条目未提供 weekdays 时按每日推算，提供时以
最低位为周一，最高位为周日。下一餐是计划时间，不代表实际已出粮。
"""

from datetime import datetime, timedelta
import re


_ISSUES = ("bowl_missing", "bowl_abnormal", "bowl_overload", "scale_failure")
_FLAGS = _ISSUES + (
    "charging",
    "power_connected",
    "grain_block",
    "grain_lack",
    "bowl_stacking",
    "empty_bowl",
    "drying_expired",
    "quiet_mode",
    "child_lock",
    "grain_compensation",
    "anti_stacking",
    "meal_notify",
    "schedule_enabled",
)
_INTS = {
    "battery": (0, 100),
    "bowl_weight": (-(1 << 31), (1 << 31) - 1),
    "single_weight": (-(1 << 31), (1 << 31) - 1),
    "stack_weight": (0, (1 << 32) - 1),
    "drying_days": (0, 65535),
    "meal_notify_hours": (1, 12),
}
_ENUMS = {
    "charge_status": ("unknown", "charging", "not_charging", "full"),
    "schedule_type": ("ai", "science", "customization"),
}
_WEEK = "一二三四五六日"


def _within(value, low, high):
    return type(value) is int and low <= value <= high


def _clean_plan(entries):
    """Keep only explicitly declared plan fields, preserving source order."""
    plan = []
    for row in entries:
        if not isinstance(row, dict) or type(row.get("enabled")) is not bool:
            continue
        if not _within(row.get("minute"), 0, 1439):
            continue
        item = {"enabled": row["enabled"], "minute": row["minute"]}
        if "weekdays" in row:
            if not _within(row["weekdays"], 0, 127):
                continue  # A damaged mask must not become a daily plan.
            item["weekdays"] = row["weekdays"]
        if _within(row.get("portions"), 0, 255):
            item["portions"] = row["portions"]
        plan.append(item)
    return plan


def _schedule(result, now):
    """Render local wall times. Only enabled entries can become the next meal."""
    active = result.get("schedule_enabled")
    plan = result.get("plan")
    if plan is None:
        return None, ("计划已关闭" if active is False else None)
    lines = []
    upcoming = []
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    for item in sorted(plan, key=lambda row: row["minute"]):
        minute = item["minute"]
        mask = item.get("weekdays", 127)
        portions = f"{item['portions']} 份" if "portions" in item else "份数未知"
        clock = f"{minute // 60:02d}:{minute % 60:02d} {portions}"
        days = "".join(day for idx, day in enumerate(_WEEK) if mask & (1 << idx))
        prefix = "" if mask == 127 else (f"周{days} " if days else "未选日期 ")
        lines.append(prefix + clock + ("" if item["enabled"] else "（停用）"))
        if active is not True or not item["enabled"] or not mask:
            continue
        # Include day seven so a past weekly slot rolls to the same day next week.
        for offset in range(8):
            when = midnight + timedelta(days=offset, minutes=minute)
            if when > now and mask & (1 << when.weekday()):
                label = (
                    ("今天", "明天")[offset]
                    if offset < 2
                    else (f"{when.month}月{when.day}日（周{_WEEK[when.weekday()]}）")
                )
                upcoming.append((when, f"{label} {clock}"))
                break
    text = "、".join(lines) if lines else "无计划条目"
    if active is False:
        return "已关闭 · " + text, "计划已关闭"
    if not upcoming:
        return text, None
    return text, min(upcoming, key=lambda entry: entry[0])[1]


def format_status(raw, now):
    """Return JSON-safe state for an aware Beijing datetime, without side effects.

    The supplied time is the fetch time. The reported time is the cloud refresh
    in milliseconds, falling back to the feeder's status timestamp in seconds.
    Missing weekdays means daily. A missing bowl check cannot prove normality.
    """
    if not isinstance(now, datetime) or now.utcoffset() != timedelta(hours=8):
        raise ValueError("Expected an aware Beijing time")
    if not isinstance(raw, dict):
        raise ValueError("Expected a decoded status dictionary")
    result = {key: raw[key] for key in _FLAGS if type(raw.get(key)) is bool}
    for key, (low, high) in _INTS.items():
        if _within(raw.get(key), low, high):
            result[key] = raw[key]
    for key, allowed in _ENUMS.items():
        if type(raw.get(key)) is str and raw[key] in allowed:
            result[key] = raw[key]
    version = raw.get("firmware")
    if type(version) is str and re.fullmatch(
        r"[vV]?[0-9]{1,6}(?:[._][0-9]{1,6}){1,5}", version
    ):
        result["firmware"] = version
    if isinstance(raw.get("plan"), list):
        result["plan"] = _clean_plan(raw["plan"])

    latest = now.timestamp() + 300
    for key, scale in (("timestamp", 1), ("drying_start", 1), ("refresh_ts", 1000)):
        if _within(raw.get(key), 1577836800 * scale, int(latest * scale)):
            result[key] = raw[key]
    reported = None
    if "refresh_ts" in result:
        seconds, ms = divmod(result["refresh_ts"], 1000)
        reported = datetime.fromtimestamp(seconds, now.tzinfo) + timedelta(
            milliseconds=ms
        )
    elif "timestamp" in result:
        reported = datetime.fromtimestamp(result["timestamp"], now.tzinfo)
    result["reported"] = reported.isoformat() if reported else None
    result["fetched"] = now.isoformat()
    result["schedule_text"], result["next_meal"] = _schedule(result, now)

    if any(result.get(key) is True for key in _ISSUES):
        result["bowl_issue"] = True
    elif all(result.get(key) is False for key in _ISSUES):
        result["bowl_issue"] = False
    else:
        result["bowl_issue"] = None
    return result
