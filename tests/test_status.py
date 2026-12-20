"""Offline examples for the PI2501 formatter. Times are Beijing local time."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import runpy
import unittest


format_status = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "app" / "snow" / "status_format.py")
)["format_status"]
BEIJING = timezone(timedelta(hours=8))
NOW = datetime(2026, 1, 5, 8, 0, tzinfo=BEIJING)  # Monday
SECONDS = int(NOW.timestamp())
DAILY = [
    {"enabled": True, "minute": minute, "portions": 2} for minute in (410, 810, 1200)
]


class FormatTests(unittest.TestCase):
    def test_complete_status_is_json_and_unchanged(self):
        raw = dict(
            battery=70,
            charging=False,
            power_connected=True,
            charge_status="full",
            bowl_weight=-3,
            grain_block=False,
            grain_lack=True,
            bowl_missing=False,
            bowl_abnormal=False,
            bowl_stacking=True,
            bowl_overload=False,
            scale_failure=False,
            empty_bowl=False,
            drying_expired=False,
            quiet_mode=True,
            child_lock=True,
            grain_compensation=False,
            anti_stacking=True,
            meal_notify=True,
            meal_notify_hours=3,
            schedule_enabled=True,
            schedule_type="customization",
            plan=deepcopy(DAILY),
            timestamp=SECONDS - 60,
            single_weight=10,
            stack_weight=90,
            drying_days=30,
            drying_start=SECONDS - 300,
            firmware="1.1.12",
            refresh_ts=SECONDS * 1000 - 123,
        )
        previous = deepcopy(raw)
        out = format_status(raw, NOW)
        self.assertEqual(raw, previous)
        self.assertEqual({k: out[k] for k in raw}, raw)
        self.assertEqual(json.loads(json.dumps(out)), out)
        self.assertEqual(out["fetched"], NOW.isoformat())
        self.assertEqual(
            datetime.fromisoformat(out["reported"]), NOW - timedelta(milliseconds=123)
        )
        self.assertTrue(out["reported"].endswith("+08:00"))
        self.assertEqual(out["schedule_text"], "06:50 2 份、13:30 2 份、20:00 2 份")
        self.assertEqual(out["next_meal"], "今天 13:30 2 份")
        self.assertIs(out["bowl_issue"], False)

    def test_allowlist_and_nested_plan(self):
        raw = {
            "token": "sensitive",
            "device_id": "sensitive",
            "firmware": "sensitive",
            "charge_status": "sensitive",
            "schedule_type": "sensitive",
            "plan": [dict(DAILY[0], extra="sensitive"), {"minute": "sensitive"}],
            "next_meal": "sensitive",
            "reported": "sensitive",
            "bowl_issue": False,
        }
        out = format_status(raw, NOW)
        self.assertNotIn("sensitive", json.dumps(out))
        self.assertEqual(out["plan"], DAILY[:1])
        self.assertIsNone(out["bowl_issue"])
        self.assertIsNone(out["next_meal"])
        self.assertIsNone(out["reported"])

    def test_clock_fallback_and_invalid_time(self):
        for invalid in (None, True, str(SECONDS), 0, 10**100, (SECONDS + 301) * 1000):
            out = format_status({"refresh_ts": invalid, "timestamp": SECONDS}, NOW)
            self.assertEqual(out["reported"], NOW.isoformat())
        self.assertIsNone(format_status({"timestamp": 0}, NOW)["reported"])
        with self.assertRaises(ValueError):
            format_status({}, NOW.replace(tzinfo=None))

    def test_bowl_issue_requires_four_explicit_negatives(self):
        normal = dict(
            bowl_missing=False,
            bowl_abnormal=False,
            bowl_overload=False,
            scale_failure=False,
        )
        for key in normal:
            missing = normal.copy()
            del missing[key]
            self.assertIsNone(format_status(missing, NOW)["bowl_issue"])
            self.assertIsNone(
                format_status(dict(missing, **{key: 0}), NOW)["bowl_issue"]
            )
            self.assertIs(format_status({key: True}, NOW)["bowl_issue"], True)
        self.assertIsNone(
            format_status(
                {"grain_block": True, "empty_bowl": True, "bowl_stacking": True}, NOW
            )["bowl_issue"]
        )

    def test_at_last_slot_rolls_to_tomorrow(self):
        now = NOW.replace(hour=20, minute=0)
        out = format_status({"schedule_enabled": True, "plan": DAILY[::-1]}, now)
        self.assertEqual(out["next_meal"], "明天 06:50 2 份")
        self.assertEqual(out["plan"], DAILY[::-1])
        self.assertTrue(out["schedule_text"].startswith("06:50"))

    def test_weekday_mask_rollover_and_disabled_entries(self):
        raw = {
            "schedule_enabled": True,
            "plan": [
                dict(DAILY[0], weekdays=1),  # next Monday
                dict(DAILY[1], weekdays=2, enabled=False),
                dict(DAILY[2], weekdays=64),  # Sunday
            ],
        }
        out = format_status(raw, NOW)
        self.assertEqual(out["next_meal"], "1月11日（周日） 20:00 2 份")
        self.assertIn("周二 13:30 2 份（停用）", out["schedule_text"])
        raw["plan"].pop()
        self.assertEqual(
            format_status(raw, NOW)["next_meal"], "1月12日（周一） 06:50 2 份"
        )
        raw["plan"][1]["enabled"] = True
        self.assertEqual(format_status(raw, NOW)["next_meal"], "明天 13:30 2 份")

    def test_no_false_promises(self):
        disabled = format_status({"schedule_enabled": False, "plan": DAILY}, NOW)
        self.assertEqual(disabled["next_meal"], "计划已关闭")
        for invalid in (
            [],
            [dict(DAILY[0], weekdays=0)],
            [dict(DAILY[0], weekdays=256)],
            [dict(DAILY[0], minute=1440)],
            [dict(DAILY[0], enabled=False)],
        ):
            self.assertIsNone(
                format_status({"schedule_enabled": True, "plan": invalid}, NOW)[
                    "next_meal"
                ]
            )
        unknown = format_status(
            {"schedule_enabled": True, "plan": [{"minute": 0, "enabled": True}]}, NOW
        )
        self.assertEqual(unknown["next_meal"], "明天 00:00 份数未知")


if __name__ == "__main__":
    unittest.main()
