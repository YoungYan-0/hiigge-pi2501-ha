"""A distinct, explicit confirmation consumes the current request once."""

import asyncio
from datetime import datetime
import secrets
import threading
import time

from .meal import History, TZ, dispense

LABELS = {
    "idle": "未申请",
    "expired": "申请已过期",
    "not_sent": "未发送 · 请检查连接",
    "check_feeder": "未发送 · 请检查雪仓和食盆",
    "unconfirmed": "结果未确认 · 请核对设备记录",
    "check_result": "请检查食盆和设备记录",
    "pending": "正在处理加餐",
    "cancelled": "已取消",
}


class Confirmation:
    def __init__(self, folder):
        self.history = History(folder)
        self.pending = None
        self.state, self.last = self.history.latest()
        self.busy = False
        self.nonce = None
        self.invalid = threading.Event()
        self.generation = 0
        self.until = ""

    def cancel(self):
        self.generation += 1
        self.invalid.set()
        if not self.busy and self.pending is not None:
            self.pending = self.nonce = None
            self.state = "cancelled"

    def expire(self, now):
        if self.pending is not None and now - self.pending >= 60:
            self.pending = self.nonce = None
            self.invalid.set()
            self.state = "expired"

    def display(self):
        self.expire(time.monotonic())
        if self.state == "armed":
            return "已申请 · 请在 " + self.until + " 前确认"
        if self.state in ("device_confirmed", "weight_confirmed") and self.last:
            return datetime.fromtimestamp(self.last, TZ).strftime(
                "%m月%d日 %H:%M · 已加一份"
            )
        return LABELS.get(self.state, LABELS["unconfirmed"])

    async def apply(self, op, received, client, publish_progress, nonce, gen):
        now = time.monotonic()
        self.expire(now)
        if self.busy or gen != self.generation or op == "cancel_meal":
            return
        if not 0 <= now - received <= 5:
            self.cancel()
            return
        if op == "request_meal":
            # A new request supersedes any previous, unconfirmed one.
            self.invalid.clear()
            self.pending = received
            self.nonce = "r" + secrets.token_hex(12)
            deadline = time.time() + 60 - (now - received)
            self.until = datetime.fromtimestamp(deadline, TZ).strftime("%H:%M:%S")
            self.state = "armed"
            return
        if (
            op != "confirm_meal"
            or self.pending is None
            or not nonce
            or nonce != self.nonce
        ):
            return
        end = self.pending + 60
        self.pending = self.nonce = None
        self.state = "pending"
        self.busy = True

        def active():
            return not self.invalid.is_set() and time.monotonic() < end

        try:
            await asyncio.wait_for(
                publish_progress(), timeout=min(7, max(0, end - time.monotonic()))
            )
            if not active():
                self.state = "cancelled" if self.invalid.is_set() else "expired"
                return
            info = await dispense(client, self.history, can_send=active)
            self.state = info["result"]
            if info.get("attempt"):
                self.last = info["at"]
            elif self.invalid.is_set():
                self.state = "cancelled"
        except Exception:
            self.state = "unconfirmed"
        finally:
            self.busy = False
