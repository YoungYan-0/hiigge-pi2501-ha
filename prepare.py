"""Prepare the pinned MIT client without bundling login constants in the repo."""

import ast
import hashlib
import http.client
from pathlib import Path
import ssl
import argparse

PIN = "7841af08ca3892a922f3ce8dc437fc3f11afcab1"
EXPECTED = "eb0681f2299edd57c50f1c055e1549f220d93828a9c79d626df65cb86943bf2e"
ALLOWED = (
    "/accountApi/V3/sendUserVerifyCode",
    "/accountApi/V2/userLogin",
    "/hiiggeHomeApi/homeList",
    "/hiiggeHomeApi/homeDetail",
    "/hiigge/device/api/getDeviceInfo",
)
out = Path(__file__).resolve().parent / "app/snow/vendor"
cli = argparse.ArgumentParser()
cli.add_argument(
    "--source", type=Path, help="Previously downloaded, unmodified upstream api.py"
)
args = cli.parse_args()
if args.source:
    source = args.source.read_bytes()
else:
    c = http.client.HTTPSConnection(
        "raw.githubusercontent.com", timeout=25, context=ssl.create_default_context()
    )
    try:
        c.request("GET", f"/lzg134679/ha-hiigge/{PIN}/custom_components/hiigge/api.py")
        r = c.getresponse()
        if r.status != 200:
            raise SystemExit("Upstream unavailable. Use --source with the pinned file.")
        source = r.read(1024 * 1024)
    finally:
        c.close()
if hashlib.sha256(source).hexdigest() != EXPECTED:
    raise SystemExit("Source checksum mismatch. No changes made.")
code = source.decode().splitlines()
root = ast.parse(source)
start = lambda node: (
    min([node.lineno] + [z.lineno for z in getattr(node, "decorator_list", [])]) - 1
)


def omit(node, replacement=""):
    code[start(node) : node.end_lineno] = [replacement] + [""] * (
        node.end_lineno - start(node) - 1
    )


for node in root.body:
    if isinstance(node, ast.Expr) and node.lineno == 1:
        omit(
            node,
            '"""lzg134679/ha-hiigge @ '
            + PIN
            + '. MIT, see LICENSE. Read-only subset. Transport implemented by ReadClient."""',
        )
    if isinstance(node, ast.ImportFrom) and node.module == "catalog":
        omit(node, "from ..feeder import decode_status_for\nDEFAULT_SMART_TYPE = 52")
    if isinstance(node, ast.ClassDef) and node.name == "HiiggeApi":
        for fn in node.body:
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if fn.name == "_call":
                omit(
                    fn,
                    '    def _call(self, path, body):\n        raise RuntimeError("No default transport")',
                )
            elif fn.name not in {
                "__init__",
                "_post",
                "_body",
                "client_uuid",
                "send_verify_code",
                "login_sms",
                "homes",
                "all_devices",
                "device_info",
                "device_status",
            }:
                omit(fn)
    if isinstance(node, ast.ClassDef) and node.name == "HiiggeDevice":
        omit(node)
    if isinstance(node, ast.ClassDef) and node.name == "Session":
        for fn in node.body:
            if isinstance(fn, ast.FunctionDef) and fn.name in (
                "as_dict",
                "from_capture",
            ):
                omit(fn)
    if isinstance(node, ast.FunctionDef) and node.name in [
        "summarize_today_drink",
        "_device_list",
        "_as_int",
    ]:
        omit(node)
    if (
        isinstance(node, ast.Assign)
        and any(getattr(k, "id", "").startswith("EP_") for k in node.targets)
        and getattr(node.value, "value", None)
        not in (*ALLOWED, "/hiigge/device/api/getHiiggeDeviceStatus")
    ):
        omit(node)
clean = (
    "\n".join(line for line in code if not line.strip().startswith("#")).rstrip() + "\n"
)
while "\n\n\n\n" in clean:
    clean = clean.replace("\n\n\n\n", "\n\n\n")
compile(clean, "api", "exec")
assert all(
    s not in clean
    for s in [
        "CERT_NONE",
        "urlopen",
        "_do(False)",
        "import socket",
        "import urllib",
        "set_device_config(",
    ]
)

if (
    hashlib.sha256(clean.encode()).hexdigest()
    != "9ebd1b472ca6ef16efaf25839cba292b2c13a31fd97c23b88c45548868c570c0"
):
    raise SystemExit("Unexpected client output. No changes made.")
target = out / "api.py"
if target.is_symlink() or (target.exists() and target.read_text() != clean):
    raise SystemExit("Refusing to overwrite a modified file.")
target.write_text(clean)
print("Verified the upstream source and prepared the local client.")
