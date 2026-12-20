"""MIT lzg134679/ha-hiigge @ 7841af08ca3892a922f3ce8dc437fc3f11afcab1. Verified HTTPS for session setup. Vendor ticket may use the owner-approved ws:// route. No fountain operations or message logging."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any

_LOGGER = logging.getLogger(__name__)

FIXED_IV = bytes.fromhex("000102030405060708090a0b0c0d0e0f")

WS_DEVICE_TYPE = 74

DEFAULT_TIMEOUT = 12.0


def _varint(value: int) -> bytes:
    out = b""
    while value > 0x7F:
        out += bytes([(value & 0x7F) | 0x80])
        value >>= 7
    return out + bytes([value])


def _field_varint(num: int, value: int) -> bytes:
    return _varint((num << 3) | 0) + _varint(value)


def _field_bytes(num: int, data: bytes) -> bytes:
    return _varint((num << 3) | 2) + _varint(len(data)) + data


_cmd_counter = 16  # 从 17 开始递增（id=1 会被设备拒绝 NOT_SUPPORT）

SWITCHER_ON = 1
SWITCHER_OFF = 2


def _pkcs7_pad(data: bytes) -> bytes:
    n = 16 - len(data) % 16
    return data + bytes([n]) * n


def encrypt_frame(key_hex: str, plaintext: str) -> str:
    """把 JSON 明文加密成 WS 文本帧（hex 字符串）。

    帧格式：AES-CBC 密文 + CRC32(密文) 小端 4 字节，整体 hex 编码。
    """
    import struct
    import zlib

    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    key = bytes.fromhex(key_hex)
    data = _pkcs7_pad(plaintext.encode("utf-8"))
    enc = Cipher(algorithms.AES(key), modes.CBC(FIXED_IV)).encryptor()
    ct = enc.update(data) + enc.finalize()
    crc = struct.pack("<I", zlib.crc32(ct) & 0xFFFFFFFF)
    return (ct + crc).hex()


def decrypt_frame(key_hex: str, frame_hex: str) -> str:
    """把收到的 hex 帧解密成 JSON 明文（去掉末尾 4 字节 CRC32）."""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    key = bytes.fromhex(key_hex)
    raw = bytes.fromhex(frame_hex)
    ct = raw[:-4] if len(raw) % 16 == 4 else raw
    if len(ct) % 16:
        return ""
    dec = Cipher(algorithms.AES(key), modes.CBC(FIXED_IV)).decryptor()
    out = dec.update(ct) + dec.finalize()
    pad = out[-1]
    if 1 <= pad <= 16:
        out = out[:-pad]
    return out.decode("utf-8", "replace")


def _ws_address(api: Any) -> dict[str, Any]:
    """取 WS 地址/鉴权 token/AES key（同步，标准库实现，需在 executor 内调用）."""
    import ssl
    import urllib.request

    from snow.vendor.api import sign_general

    ts0 = int(time.time() * 1000)
    body = {
        "uuid": api.session.uuid,
        "channel": api.session.channel,
        "ts": ts0,
        "token": api.session.token,
        "sig": sign_general(
            api.session.token, api.session.uuid, api.session.channel, ts0
        ),
    }
    ctx = ssl.create_default_context()
    req = urllib.request.Request(
        f"{api.base_url}/hiiggeWebsocketApi/getWebsocketAddress",
        data=json.dumps(body).encode(),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            NoRedirect(),
            urllib.request.HTTPSHandler(context=ctx),
        ).open(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode())
    except Exception:  # noqa: BLE001
        raise RuntimeError("Service unavailable") from None

    info = payload.get("resultBodyObject") if isinstance(payload, dict) else None
    if not isinstance(info, dict) or not info.get("websocketAddress"):
        raise RuntimeError("Missing service address")
    if not trusted(info["websocketAddress"]):
        raise RuntimeError("Untrusted endpoint")
    return info


def _connect(address: str):
    """建立 WS 连接（wss 时跳过证书校验——服务端证书链在部分设备上不完整）."""
    import ssl

    from websockets.sync.client import connect

    if address.startswith("wss://"):
        ctx = ssl.create_default_context()
        return connect(address, open_timeout=10, close_timeout=3, ssl=ctx, proxy=None)
    if not trusted(address):
        raise RuntimeError("Destination rejected")
    return connect(address, open_timeout=10, close_timeout=3, proxy=None)


def _parse_message(aes_key: str, msg: Any) -> dict[str, Any] | None:
    """解析一帧下行消息：hex 密文或明文 JSON，无法识别时返回 None."""
    if not isinstance(msg, str) or not msg:
        return None
    if msg.startswith("{"):
        try:
            return json.loads(msg)
        except json.JSONDecodeError:
            return {"raw": msg}
    if all(c in "0123456789abcdefABCDEF" for c in msg):
        try:
            plain = decrypt_frame(aes_key, msg)
            return json.loads(plain)
        except Exception:  # noqa: BLE001
            return None
    return None


def _send_sync(
    api: Any, device_id: str, command: bytes, timeout: float = DEFAULT_TIMEOUT
) -> dict[str, Any]:
    """完整的一问一答会话（同步）。异常统一按 RuntimeError 抛出."""
    info = _ws_address(api)
    addr = info["websocketAddress"]
    ws_token = info["websocketToken"]
    aes_key = info["websocketAesKey"]

    payload = {
        "content": command.hex(),
        "deviceId": device_id,
        "deviceType": WS_DEVICE_TYPE,
        "operateId": str(uuid.uuid4()),
        "target": 2,
        "ts": int(time.time() * 1000),
    }
    frame = encrypt_frame(aes_key, json.dumps(payload, separators=(",", ":")))

    try:
        from websockets.sync.client import connect  # noqa: F401
    except ImportError:
        raise RuntimeError("Sync client unavailable") from None

    with _connect(addr) as ws:
        auth = {
            "operateId": 10000000,
            "handshakeToken": ws_token,
            "ts": int(time.time() * 1000),
        }
        ws.send(json.dumps(auth))
        try:
            ack = ws.recv(timeout=6)
            try:
                reply = json.loads(ack)
            except (ValueError, TypeError):
                raise RuntimeError("No valid service acknowledgement") from None
            if (
                not isinstance(reply, dict)
                or str(reply.get("ackCode")) != "200"
                or not reply.get("isAck")
            ):
                raise RuntimeError("Service did not authorize the connection")

        except TimeoutError:
            raise RuntimeError("No acknowledgement") from None

        api.before_send(command, device_id)
        ws.send(frame)

        observed = None
        for _ in range(6):
            try:
                msg = ws.recv(timeout=timeout)
            except TimeoutError:
                break
            parsed = _parse_message(aes_key, msg)
            if parsed is not None:
                if not callable(getattr(api, "receive", None)):
                    return parsed
                if observed is None:
                    observed = parsed
                if api.receive(parsed):
                    return parsed
        if observed is not None:
            return observed

    return {"ok": True, "note": "命令已发送，无显式 ack"}


async def send_command(
    api: Any,
    device_id: str,
    command: bytes,
    *,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """通过 WebSocket 下发一条控制命令（网络阻塞部分放入 executor）.

    api 需要有 `session` 与 `base_url`（HiiggeApi 实例）。
    返回服务端 ack 的 JSON。
    """
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None, _send_sync, api, device_id, command, timeout
    )


from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kw):
        raise RuntimeError("Redirects forbidden")


def trusted(address):
    # Only an address returned from the certificate-verified service, never an input.
    from ipaddress import ip_address

    dest = urlsplit(address)
    if dest.username or dest.password or dest.fragment:
        return False
    if dest.scheme == "wss":
        return (dest.hostname or "").endswith(
            (".70mai.com.cn", ".70mai.com", ".hiigge.com.cn", ".hiigge.com")
        )
    if dest.scheme != "ws" or dest.port != 21004:
        return False
    try:
        ip = ip_address(dest.hostname)
    except ValueError:
        return False
    return (
        ip.version == 4 and ip.is_global and not ip.is_multicast and not ip.is_reserved
    )
