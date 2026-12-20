"""Single user-confirmed portion. Previous meals are informational only."""

import asyncio
from datetime import timedelta, timezone
import json
import os
from pathlib import Path
import time

from . import channel
from .feeder import _fields

TZ = timezone(timedelta(hours=8))
ONE = (
    channel._field_varint(1, 52)
    + channel._field_varint(2, 13)
    + channel._field_bytes(53, channel._field_bytes(7, channel._field_varint(1, 1)))
)
if ONE != bytes.fromhex("0834100daa03043a020801"):
    raise RuntimeError("Unexpected portion encoding")
FAULTS = (
    "grain_block",
    "grain_lack",
    "bowl_missing",
    "bowl_abnormal",
    "bowl_overload",
    "scale_failure",
)


class History:
    """Read legacy records too. Never gate a new user request on a previous one."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.record = self.folder / "last-portion.json"
        self.outcome = self.folder / "last-outcome.json"

    def latest(self):
        if not self.record.exists():
            return "idle", None
        try:
            rec = json.loads(self.record.read_text())
            outcome = json.loads(self.outcome.read_text())
            if outcome["at"] == rec["at"] and outcome.get("operation") == rec.get(
                "operation"
            ):
                datetime_check = time.gmtime(rec["at"])
                if datetime_check.tm_year >= 2020:
                    return outcome["result"], rec["at"]
        except (ValueError, KeyError, TypeError, OverflowError, OSError):
            pass
        return "unconfirmed", None

    def atomic(self, path, body):
        tmp = path.with_suffix(".next")
        with tmp.open("w") as f:
            json.dump(body, f)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(path)
        fd = os.open(self.folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def get_event(raw, expected_id, at):
    parts = list(_fields(raw))
    ev = dict(parts)
    if ev.get(1) != str(expected_id).encode():
        return {}
    if ev.get(2) not in (3, 6, 7):
        return {}
    attrs = {}
    for tag, val in parts:
        if tag != 3 or type(val) != bytes:
            continue
        prop = dict(_fields(val))
        if prop.get(1) in [1, 2, 3, 5, 6, 7, 8, 10]:
            value = prop.get(4, prop.get(5))
            if type(value) is int:
                attrs[prop[1]] = value
    ts = ev.get(4) or attrs.get(1) or attrs.get(2)
    if type(ts) != int:
        return {}
    if ts > 10**12:
        ts //= 1000
    if (
        not int(at) <= ts <= min(time.time() + 2, at + 90)
        or attrs.get(5) != 3
        or attrs.get(6) != 1
    ):
        return {}
    result = {"event": ev[2], "result": attrs.get(8), "grams": attrs.get(7)}
    return result


class Evidence:
    def __init__(self, ident, at):
        self.ident = str(ident)
        self.at = at
        self.route = None
        self.code = None
        self.event = {}
        self.after = None
        self.alert = False
        self.weighed = False
        self.first_weight = None

    def receive(self, msg):
        try:
            if self.at is None or not isinstance(msg, dict):
                return False
            if msg.get("deviceId") and str(msg["deviceId"]) != self.ident:
                return False
            if msg.get("isAck") is True and str(msg.get("ackCode", "")).isdigit():
                self.route = int(msg["ackCode"])
                if self.route != 200:
                    self.alert = True
            data = msg.get("content")
            if type(data) != str or len(data) > 120000:
                return False
            packet = dict(_fields(bytes.fromhex(data)))
            if packet.get(1) != 52:
                return False
            if (
                packet.get(2) == 13
                and type(packet.get(49)) is int
                and str(msg.get("deviceId")) == self.ident
            ):
                self.code = packet[49]
                if self.code != 0:
                    self.alert = True
            if type(packet.get(53)) != bytes:
                return False
            body = dict(_fields(packet[53]))
            events = []
            if type(body.get(1)) == bytes:
                events.append(body[1])
            if type(body.get(2)) == bytes:
                events.extend(
                    d for n, d in _fields(body[2]) if n == 1 and type(d) == bytes
                )
            for ev in events:
                event = get_event(ev, self.ident, self.at)
                if event:
                    if (
                        event["event"] == 7
                        or event.get("result") not in (None, 1)
                        or event.get("grams") == 0
                    ):
                        self.alert = True
                    self.event = event
        except Exception:
            pass
        return False

    def weigh(self, raw, before):
        ts = raw.get("refresh_ts")
        if self.at is None or type(ts) != int or ts <= before.get("refresh_ts", 0):
            return
        if not int(self.at) <= ts / 1000 <= min(time.time() + 2, self.at + 90):
            return
        if "timestamp" in raw and not int(self.at) <= raw["timestamp"] <= min(
            time.time() + 2, self.at + 90
        ):
            return
        if any(raw.get(f) is True for f in FAULTS):
            self.alert = True
        grams = raw.get("bowl_weight")
        if type(grams) == int:
            self.after = grams
            portion = before.get("single_weight")
            original = before.get("bowl_weight")
            if type(original) != int or type(portion) != int or portion <= 0:
                return
            delta = grams - original
            if max(1, portion - 3) <= delta <= portion + 3 and all(
                raw.get(f) is False for f in FAULTS
            ):
                if self.first_weight is None:
                    self.first_weight = (time.monotonic(), grams)
                t, g = self.first_weight
                if time.monotonic() - t >= 3 and abs(grams - g) <= 1:
                    self.weighed = True
            else:
                self.first_weight = None

    def result(self):
        if self.alert or self.route not in (None, 200) or self.code not in (None, 0):
            return "check_result"
        if self.event.get("event") == 6 or (
            self.event.get("event") == 3 and self.event.get("result") == 1
        ):
            return "device_confirmed"
        if self.route == 200 and self.code == 0 and self.weighed:
            return "weight_confirmed"
        return "unconfirmed"


async def dispense(client, history, *, can_send):
    """One send per confirmed operation. There is no retry queue."""
    skipped = {"result": "not_sent", "attempt": False}
    if not can_send():
        return skipped
    try:
        before = await client.read_state()
    except Exception:
        return skipped
    if any(before.get(key) is True for key in FAULTS):
        return {"result": "check_feeder", "attempt": False}
    if not can_send():
        return skipped
    evidence = Evidence(client.target_id, None)
    operation = os.urandom(12).hex()

    def guard(command, device):
        if (
            evidence.at is not None
            or command != ONE
            or str(device) != str(client.target_id)
            or not can_send()
        ):
            raise RuntimeError("Not confirmed")
        now = time.time()
        history.atomic(
            history.record, {"at": int(now), "portions": 1, "operation": operation}
        )
        evidence.at = now

    client.before_send = guard
    client.receive = evidence.receive
    try:
        await channel.send_command(client, client.target_id, ONE, timeout=9)
    except Exception:
        # The socket may have failed after the device received the command.
        pass
    finally:
        client.before_send = None
        client.receive = None
    if evidence.at is None:
        return skipped
    for wait in (0, 4, 9, 17, 30):
        await asyncio.sleep(wait)
        try:
            evidence.weigh(await client.read_state(), before)
        except Exception:
            continue
        if evidence.result() in (
            "device_confirmed",
            "weight_confirmed",
            "check_result",
        ):
            break
    info = {
        "result": evidence.result(),
        "attempt": True,
        "at": int(evidence.at),
        "operation": operation,
        "route": evidence.route,
        "device": evidence.code,
        "weight": evidence.after,
        "event": evidence.event,
    }
    history.atomic(history.outcome, info)
    return info
