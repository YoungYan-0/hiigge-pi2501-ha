"""Generate a private HA OS installation outside of this repository."""

import argparse
import asyncio
from getpass import getpass, GetPassWarning
import json
import logging
import os
from pathlib import Path
import re
import secrets
import shutil
import sys
import warnings

ROOT = Path(__file__).resolve().parent


def build(dest, session, device, port, remote):
    if ROOT in dest.parents or dest == ROOT or dest.exists():
        raise ValueError("Choose a new directory outside of the repository.")
    if not 1 <= port <= 65535 or not session.token or not device:
        raise ValueError("Invalid installation data.")
    dest.mkdir(mode=0o700)
    hook = secrets.token_urlsafe(36)
    grant = dict(
        device_id=device,
        token=session.token,
        uuid=session.uuid,
        channel=session.channel,
        hook=hook,
        ha_port=port,
        allow_remote=remote,
    )
    config = dest / "config"
    config.mkdir(mode=0o700)
    for f in sorted((ROOT / "ha").glob("hiigge_*.yaml")):
        template = json.loads(f.read_text(encoding="utf-8"))
        if f.name == "hiigge_snapshot.yaml":
            template["triggers"][0]["webhook_id"] = hook
        with (config / f.name).open("x", encoding="utf-8") as target:
            json.dump(template, target, indent=2, ensure_ascii=False)
            target.write("\n")
    with (dest / "grant.json").open("x", encoding="utf-8") as out:
        json.dump(grant, out)
    os.chmod(dest / "grant.json", 0o600)
    shutil.copytree(
        ROOT / "app",
        dest / "hiigge_pi2501",
        ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc", ".DS_Store", ".env", "*.log", "grant.json"
        ),
    )


async def authorize(dest, port, remote):
    sys.path.insert(0, str(ROOT / "app"))
    from snow.client import ReadClient

    client = ReadClient()
    mobile = getpass("国区手机号（隐藏输入）> ").strip()
    if not re.fullmatch(r"1[3-9][0-9]{9}", mobile):
        raise ValueError("Invalid phone")
    if input("输入 SMS 请求一条验证码，其他输入退出 > ").strip() != "SMS":
        return
    await client.send_verify_code(mobile)
    code = getpass("短信验证码（隐藏输入）> ").strip()
    if not re.fullmatch(r"[0-9]{6}", code):
        raise ValueError("Invalid code")
    await client.login_sms(mobile, code)
    await client.select_device()
    await client.read_state()
    build(dest, client.session, client.target_id, port, remote)
    print("已生成私有配置。请保护好授权文件和含 webhook 的配置，不要提交到 Git。")


def main():
    os.umask(0o077)
    logging.disable(logging.CRITICAL)
    warnings.simplefilter("error", GetPassWarning)
    parser = argparse.ArgumentParser(
        description="Generate private install files for one CN PI2501."
    )
    parser.add_argument("output", type=Path)
    parser.add_argument("--port", type=int, default=8123, help="HA internal HTTP port")
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="Enable manually confirmed remote portions.",
    )
    args = parser.parse_args()
    dest = args.output.expanduser().resolve()
    if (
        dest.exists()
        or ROOT in dest.parents
        or not dest.parent.is_dir()
        or not 1 <= args.port <= 65535
    ):
        parser.error("请指定仓库外的新目录和有效的 HA 内部端口。")
    if not (ROOT / "app/snow/vendor/api.py").is_file():
        parser.error("请先运行 prepare.py。")
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        parser.error("请在本机交互终端中授权。")
    print("仅适用国区 PI2501，建议使用家庭成员账号。登录可能使同账号的手机下线。")
    print("工具将保存登录凭据和设备标识，可能进入 HA 备份。授权不会触发出粮。")
    if args.allow_remote:
        print(
            "厂商的控制接口可能通过无 TLS 的公网 WebSocket 传输临时票据，存在被截获风险。"
        )
        if (
            input("接受风险并启用需确认的加餐请输入 ALLOW，其他输入退出 > ").strip()
            != "ALLOW"
        ):
            return
    try:
        asyncio.run(authorize(dest, args.port, args.allow_remote))
    except (KeyboardInterrupt, EOFError):
        sys.exit("已取消。")
    except Exception:
        sys.exit(
            "授权或写入失败。请检查网络、验证码、安装目录及唯一设备匹配。为保护隐私，未输出云端响应。"
        )


if __name__ == "__main__":
    main()
