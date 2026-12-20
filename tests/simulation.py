"""Simulation only. No socket, real ID, credential, device API or live storage."""

from unittest.mock import patch
from pathlib import Path
from datetime import datetime
from tempfile import TemporaryDirectory
import asyncio, sys, json

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from snow import meal, confirmation
import run


class Fake:
    target_id = "simulated"

    async def read_state(self):
        return dict(
            bowl_weight=17 if self.done else 12,
            single_weight=6,
            battery=99,
            schedule_enabled=False,
            plan=[],
            refresh_ts=int((self.observed if self.done else now - 3600) * 1000),
            **dict.fromkeys(meal.FAULTS, False),
        )

    done = False


now = datetime(2026, 12, 23, 3, 30, tzinfo=meal.TZ).timestamp()


class Clock:
    gmtime = staticmethod(__import__("time").gmtime)
    tick = 0.0

    @classmethod
    def monotonic(cls):
        return cls.tick

    @classmethod
    def time(cls):
        return now + cls.tick


async def delay(t):
    Clock.tick += t


async def sim():
    calls = []

    async def standin(c, device, command, timeout):
        assert device == "simulated"
        c.before_send(command, device)
        assert command == meal.ONE
        assert g.record.exists()
        calls.append(1)
        c.done = True
        c.observed = Clock.time() + 1
        c.receive({"isAck": True, "ackCode": 200})
        c.receive(
            {
                "deviceId": "simulated",
                "content": (
                    meal.channel._field_varint(1, 52)
                    + meal.channel._field_varint(2, 13)
                    + meal.channel._field_varint(49, 0)
                ).hex(),
            }
        )

    with (
        TemporaryDirectory() as td,
        patch.object(meal, "time", Clock),
        patch.object(run, "time", Clock),
        patch.object(confirmation, "time", Clock),
        patch.object(meal.channel, "send_command", standin),
        patch.object(asyncio, "sleep", delay),
    ):
        g = meal.History(td)
        c = confirmation.Confirmation(td)

        async def display():
            assert c.display() == "正在处理加餐"

        client = Fake()

        async def click(op):
            msg = {"op": op + "_meal", "issued": int(Clock.time())}
            if op == "confirm":
                msg["nonce"] = c.nonce or "no-request"
            result = run.command(json.dumps(msg))
            if result:
                await c.apply(
                    result[0],
                    Clock.monotonic(),
                    client,
                    display,
                    result[1],
                    c.generation,
                )

        await click("confirm")
        assert not calls
        await click("request")
        assert c.nonce
        await delay(9)
        await click("confirm")
        await click("confirm")
        assert len(calls) == 1
        assert c.state == "weight_confirmed", c.state
        assert "已加一份" in c.display()
        c = confirmation.Confirmation(td)
        assert "已加一份" in c.display()
        await click("request")
        assert c.nonce, "history must not block a new request"
        client.done = False
        await click("confirm")
        assert len(calls) == 2

        async def fail(c, device, command, timeout):
            c.before_send(command, device)
            calls.append(1)
            raise TimeoutError

        with patch.object(meal.channel, "send_command", fail):
            await click("request")
            await click("confirm")
            await click("confirm")
            assert len(calls) == 3
            assert c.state == "unconfirmed"
        c = confirmation.Confirmation(td)
        await click("request")
        assert c.nonce and len(calls) == 3
        print(
            "PASS: no historic, bowl, schedule or daily restriction. A missing acknowledgment never retries."
        )


with patch("socket.socket.connect", side_effect=AssertionError("No network")):
    asyncio.run(sim())
