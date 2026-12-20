"""Synthetic state only. No real HA input, storage, sensor, socket or command."""

import asyncio, json, sys, time, tempfile, unittest
from pathlib import Path
from datetime import datetime
from unittest.mock import patch, AsyncMock

base = Path(__file__).resolve().parent
sys.path.insert(0, str(base.parent / "app"))
import run
from snow import confirmation, meal

NOW = datetime(2026, 12, 21, 3, 0, tzinfo=meal.TZ).timestamp()
S = dict(
    bowl_weight=0,
    single_weight=6,
    battery=100,
    schedule_enabled=True,
    refresh_ts=int(NOW * 1000),
    plan=[dict(enabled=True, minute=400), dict(enabled=True, minute=1250)],
    **dict.fromkeys(meal.FAULTS, False),
)


class Client:
    async def read_state(self):
        return S


class TestConfirm(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.now = 50
        for p in [
            patch.object(
                confirmation,
                "dispense",
                new_callable=AsyncMock,
                return_value={
                    "result": "device_confirmed",
                    "attempt": True,
                    "at": int(NOW),
                },
            ),
            patch.object(confirmation, "time"),
            patch.object(confirmation, "asyncio", wraps=asyncio),
        ]:
            x = p.start()
            self.addCleanup(p.stop)
        self.send = confirmation.dispense
        confirmation.time.monotonic.side_effect = lambda: self.now
        confirmation.time.time.return_value = NOW
        confirmation.asyncio.sleep = AsyncMock()
        self.c = confirmation.Confirmation(td.name)

    async def action(self, op, nonce=None, cb=None, gen=None):
        await self.c.apply(
            op + "_meal",
            self.now,
            Client(),
            cb or AsyncMock(),
            nonce,
            self.c.generation if gen is None else gen,
        )

    async def test_no_arm(self):
        await self.action("confirm")
        self.send.assert_not_called()

    async def test_valid_single(self):
        await self.action("request")
        nonce = self.c.nonce
        self.assertTrue(nonce)
        self.now += 10
        await self.action("confirm", nonce)
        self.now += 10
        await self.action("confirm", nonce)
        self.assertEqual(self.c.state, "device_confirmed")
        self.send.assert_awaited_once()

    async def test_expired(self):
        await self.action("request")
        self.now += 60
        await self.action("confirm", self.c.nonce)
        self.send.assert_not_called()

    async def test_repeated_user_request(self):
        for i in range(2):
            await self.action("request")
            self.now += 1
            await self.action("confirm", self.c.nonce)
        self.assertEqual(self.send.await_count, 2)

    async def test_old_nonce_and_renew(self):
        await self.action("request")
        old = self.c.nonce
        await self.action("request")
        new = self.c.nonce
        self.assertNotEqual(old, new)
        await self.action("confirm", old)
        self.send.assert_not_called()
        await self.action("confirm", new)
        self.send.assert_awaited_once()

    async def test_old_confirm(self):
        await self.action("request")
        old = self.c.nonce
        self.c.cancel()
        self.now += 10
        await self.action("request")
        self.now += 8
        await self.action("confirm", old)
        self.send.assert_not_called()

    async def test_cancel(self):
        await self.action("request")
        self.now += 10

        async def cancel():
            self.c.cancel()

        await self.action("confirm", self.c.nonce, cancel)
        self.send.assert_not_called()

    async def test_slow_publish(self):
        await self.action("request")
        self.now += 57

        async def wait():
            self.now += 5

        await self.action("confirm", self.c.nonce, wait)
        self.send.assert_not_called()

    async def test_cancel_queued(self):
        gen = self.c.generation
        self.c.cancel()
        await self.action("request", gen=gen)
        self.assertIsNone(self.c.pending)

    async def test_parser(self):
        self.assertEqual(run.command('{"op":"refresh"}'), ("refresh", None))
        self.assertIsNone(run.command('{"op":"confirm_meal"}'))
        nonce = "r" + "5" * 24
        self.assertIsNone(
            run.command(
                json.dumps(
                    dict(op="confirm_meal", issued=int(time.time()) - 7, nonce=nonce)
                )
            )
        )
        self.assertEqual(
            run.command(
                json.dumps(
                    dict(op="confirm_meal", issued=int(time.time()), nonce=nonce)
                )
            ),
            ("confirm_meal", nonce),
        )


if __name__ == "__main__":
    with patch("socket.socket.connect", side_effect=AssertionError("network disabled")):
        unittest.main()
