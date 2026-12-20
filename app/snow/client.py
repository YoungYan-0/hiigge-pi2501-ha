"""CN profile only. Sign-in is interactive. The runtime loads an owner-provisioned grant from app storage."""

from __future__ import annotations

from datetime import datetime, timezone
import http.client
import json
import ssl
from uuid import NAMESPACE_URL, uuid5

from .vendor.api import HiiggeApi, Session
from .profile import matches, read_profile

HOST = "api.70mai.com.cn"
REQUESTS = (
    "/accountApi/V3/sendUserVerifyCode",
    "/accountApi/V2/userLogin",
    "/hiiggeHomeApi/homeList",
    "/hiiggeHomeApi/homeDetail",
    "/hiigge/device/api/getDeviceInfo",
    "/hiigge/device/api/getHiiggeDeviceStatus",
)
LIMIT = 2 * 1024 * 1024


class Rejected(Exception):
    """No server response body in errors."""


class Mismatch(Exception):
    """No unique hardware match."""


class ReadClient(HiiggeApi):
    def __init__(self):
        super().__init__("https://" + HOST, verify_ssl=True)
        self._used = {}
        self.target_id = None

    def _call(self, path, body):
        # Always called by the upstream async client's executor thread.
        if self.base_url != "https://" + HOST or path not in REQUESTS:
            raise Rejected()
        if path not in REQUESTS[4:]:
            if self.target_id is not None:
                raise Rejected()
            self._used[path] = self._used.get(path, 0) + 1
            if self._used[path] > (10 if path == REQUESTS[3] else 1):
                raise Rejected()
        elif not self.target_id or str(body.get("deviceId")) != self.target_id:
            raise Rejected()
        if path == REQUESTS[5] and (
            body.get("smartType") != 52
            or str(body.get("deviceType")) != "88"
            or str(body.get("deviceModule")) != "88001"
        ):
            raise Rejected()
        context = ssl.create_default_context()
        if not context.check_hostname or context.verify_mode != ssl.CERT_REQUIRED:
            raise Rejected()
        conn = http.client.HTTPSConnection(HOST, timeout=16, context=context)
        try:
            conn.request(
                "POST",
                path,
                json.dumps(body).encode("utf-8"),
                {
                    "Content-Type": "application/json",
                    "User-Agent": "PI2501-Owner-Info/1.0",
                },
            )
            response = conn.getresponse()
            if response.status != 200:
                raise Rejected()
            content = response.read(LIMIT + 1)
            if len(content) > LIMIT:
                raise Rejected()
            result = json.loads(content)
            if not isinstance(result, dict) or result.get("error"):
                raise Rejected()
            if "resultBodyObject" not in result and path != REQUESTS[0]:
                raise Rejected()
            return result.get("resultBodyObject")
        finally:
            conn.close()

    async def select_device(self):
        candidates = [
            row
            for row in await self.all_devices()
            if matches(row) and row.get("deviceId")
        ]
        if len(candidates) != 1:
            raise Mismatch()
        self.target_id = str(candidates[0]["deviceId"])
        return uuid5(NAMESPACE_URL, "hiigge_pi2501:" + self.target_id).hex

    async def snapshot(self):
        if not self.target_id:
            raise Mismatch()
        info = await self.device_info(self.target_id)
        if not matches(info) or (
            info.get("deviceId") and str(info["deviceId"]) != self.target_id
        ):
            raise Mismatch()
        return read_profile(info, datetime.now(timezone.utc))

    @classmethod
    def from_grant(cls, grant):
        client = cls()
        if not all(grant.get(k) for k in ("device_id", "uuid", "token")):
            raise Rejected()
        client.session = Session(
            token=grant["token"], uuid=grant["uuid"], channel=grant["channel"]
        )
        client.target_id = str(grant["device_id"])
        return client

    async def read_state(self):
        if not self.target_id:
            raise Mismatch()
        if not getattr(self, "_device", None):
            info = await self.device_info(self.target_id)
            if not matches(info) or (
                info.get("deviceId") and str(info["deviceId"]) != self.target_id
            ):
                raise Mismatch()
            self._device = {
                "deviceId": info.get("deviceId") or self.target_id,
                "type": 88,
                "module": 88001,
                "channel": info.get("channel"),
            }
            self.firmware = read_profile(info, datetime.now(timezone.utc)).firmware
        status = await self.device_status(self._device, 52)
        if not isinstance(status, dict) or not any(
            k in status
            for k in ("battery", "bowl_weight", "schedule_enabled", "grain_lack")
        ):
            raise Mismatch()
        status["firmware"] = self.firmware
        return status
