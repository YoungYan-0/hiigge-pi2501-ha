"""Home Assistant OS app. PI2501 status + owner-confirmed single portions. No network listener."""

import asyncio, http.client, json, logging, os, re, sys, time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from snow.client import ReadClient, Rejected, Mismatch
from snow.status_format import format_status
from snow.confirmation import Confirmation

DATA = Path("/data")
TZ = timezone(timedelta(hours=8))
INTERVAL = 240
SETTINGS = DATA / "alerts"
OPS = {"refresh", "alerts_on", "alerts_off"}


def publish(secret, record, port=80):
    if not re.fullmatch(r"[A-Za-z0-9_-]{40,90}", secret):
        raise ValueError("Invalid local configuration")
    payload = json.dumps(record, ensure_ascii=False, allow_nan=False).encode()
    h = http.client.HTTPConnection("homeassistant", port, timeout=8)
    try:
        h.request(
            "POST",
            "/api/webhook/" + secret,
            payload,
            {"Content-Type": "application/json"},
        )
        r = h.getresponse()
        if r.status != 200:
            raise RuntimeError("HA unavailable")
        r.read(1024)
    finally:
        h.close()


def command(line):
    if len(line) > 200:
        return None
    try:
        body = json.loads(line)
        if type(body) is dict and list(body) == ["op"] and body.get("op") in OPS:
            return body["op"], None
        if type(body) is not dict or body.get("op") not in (
            "request_meal",
            "confirm_meal",
            "cancel_meal",
        ):
            return None
        stamp = body.get("issued")
        if (
            type(stamp) not in (int, str)
            or not str(stamp).isdigit()
            or not -1 <= time.time() - int(stamp) <= 5
        ):
            return None
        nonce = body.get("nonce")
        if body["op"] == "confirm_meal" and (
            not isinstance(nonce, str) or not re.fullmatch(r"r[0-9a-f]{24}", nonce)
        ):
            return None
        return body["op"], nonce
    except (ValueError, TypeError):
        pass
    return None


def record_event(kind, alerts, info, extra=None):
    event = {"sync": kind, "alerts": alerts}
    if extra:
        event.update(extra)
    if kind == "ok":
        event.update(info)
        labels = {
            "grain_lack": "储粮不足",
            "grain_block": "卡粮",
            "bowl_issue": "食盆或称重异常",
            "drying_expired": "干燥盒到期",
            "bowl_stacking": "食盆堆积",
        }
        event["warnings"] = "、".join(
            label for key, label in labels.items() if info.get(key) is True
        )
        event["checked"] = all(type(info.get(key)) is bool for key in labels)
    return event


async def service():
    logging.disable(logging.CRITICAL)
    os.umask(0o077)
    grant = json.loads((DATA / "grant.json").read_text())
    secret = grant.pop("hook")
    port = grant.pop("ha_port", 80)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Invalid internal HA port")
    remote = grant.pop("allow_remote", True) is True
    client = ReadClient.from_grant(grant)
    del grant
    loop = asyncio.get_running_loop()

    # No cloud or device operations. A stalled event loop stops updating the heartbeat.
    def heartbeat():
        Path("/tmp/hiigge-loop").write_text(str(time.monotonic()))
        loop.call_later(60, heartbeat)

    heartbeat()
    q = asyncio.Queue(maxsize=6)
    requests = Confirmation(DATA)

    def report():
        return record_event(
            state,
            alerts,
            data,
            {
                "seen": datetime.now(TZ).isoformat(),
                "meal_status": requests.display(),
                "meal_key": requests.nonce,
            },
        )

    def incoming():
        line = sys.stdin.readline(1024)
        if not line:
            loop.remove_reader(sys.stdin.fileno())
            return
        msg = command(line)
        if not msg:
            return
        op, nonce = msg
        if not remote and op in {"request_meal", "confirm_meal", "cancel_meal"}:
            return
        if op == "cancel_meal" or (
            requests.busy and op in ("request_meal", "confirm_meal")
        ):
            requests.cancel()
            op = "cancel_meal"
        if q.full():
            requests.cancel()
            return
        q.put_nowait((op, time.monotonic(), nonce, requests.generation))

    try:
        loop.add_reader(sys.stdin.fileno(), incoming)
    except (OSError, ValueError):
        print("stdin unavailable")
    alerts = not SETTINGS.exists() or SETTINGS.read_text().strip() != "off"
    print("Hiigge PI2501 started", "confirmed mode" if remote else "read only")
    since = 0
    fails = 0
    next_due = 0
    count = 0
    data = {}
    while True:
        if next_due > time.monotonic():
            try:
                wait = max(0.01, next_due - time.monotonic())
                if requests.pending is not None:
                    wait = min(
                        wait, max(0.01, requests.pending + 60.05 - time.monotonic())
                    )
                op, received, nonce, gen = await asyncio.wait_for(q.get(), wait)
            except asyncio.TimeoutError:
                op = "poll"
        else:
            op = "poll"
        requests.expire(time.monotonic())
        if op in {"request_meal", "confirm_meal", "cancel_meal"}:

            async def announce():
                await asyncio.to_thread(publish, secret, report(), port)

            await requests.apply(op, received, client, announce, nonce, gen)
            if op == "confirm_meal":
                since = 0
        if op.startswith("alerts_"):
            alerts = op == "alerts_on"
            tmp = SETTINGS.with_suffix(".new")
            tmp.write_text("on" if alerts else "off")
            tmp.replace(SETTINGS)
        if time.monotonic() - since >= 20 or not since:
            since = time.monotonic()
            try:
                if count and count % 90 == 0:
                    client._device = None
                raw = await client.read_state()
                data = format_status(raw, datetime.now(TZ))
                state = "ok"
                fails = 0
                count += 1
            except (Mismatch, Rejected) as exc:
                state = (
                    "profile_error" if isinstance(exc, Mismatch) else "request_rejected"
                )
                fails += 1
            except Exception:
                state = "network_error"
                fails += 1
            next_due = time.monotonic() + (
                min(3600, INTERVAL * (2 ** min(4, fails))) if fails else INTERVAL
            )
            if not fails:
                now = datetime.now(TZ)
                for meal in data.get("plan", []):
                    if not meal.get("enabled"):
                        continue
                    diff = (
                        meal["minute"] * 60
                        - (now.hour * 3600 + now.minute * 60 + now.second)
                    ) % 86400
                    if diff < INTERVAL:
                        next_due = min(next_due, time.monotonic() + diff + 25)
                    if diff > 86400 - 180:
                        next_due = min(next_due, time.monotonic() + 80)
        event = report()
        try:
            await asyncio.to_thread(publish, secret, event, port)
            print(
                "sync",
                state,
                "reason",
                op,
                "accepted by HA HTTP",
                datetime.now(TZ).isoformat(timespec="seconds"),
            )
        except Exception as exc:
            print("HA publish failed", type(exc).__name__)
            next_due = min(time.monotonic() + 60, next_due)


if __name__ == "__main__":
    try:
        asyncio.run(service())
    except Exception as e:
        print("Startup error", type(e).__name__)
        sys.exit(1)
