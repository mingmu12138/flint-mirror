# -*- coding: utf-8 -*-
"""自检：燧镜里的远镜是不是真的只对局域网开放。

跑法：
    .venv313\\Scripts\\python.exe -X utf8 自检_远镜局域网.py

检查三件事：
1. 来源判据：私网放行、公网拒绝、IPv6 与非 IP 一律拒绝；
2. 真实监听：只有 IPv4 的 0.0.0.0，没有 [::]（没有 IPv6 通道）；
3. 真实请求：不带 App 头被 403，带了才通；公网来源在中间件就被挡掉。
"""
from __future__ import annotations

import asyncio
import os
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

MOD = Path(__file__).resolve().parent / "mods" / "com.flint.yuanjing"
ROOT = MOD
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "assets" / "pylibs"))

TMP = tempfile.mkdtemp(prefix="yjlan-")
os.environ["YJ_RES"] = str(ROOT / "assets")
os.environ["YJ_DATA"] = TMP
os.environ["YJ_HOST_DIR"] = str(ROOT)

PORT = 8099
OK = 0
FAIL = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global OK, FAIL
    if cond:
        OK += 1
        print(f"  [OK] {name}")
    else:
        FAIL += 1
        print(f"  [XX] {name} {extra}")


# ---------------- 1. 来源判据 ----------------
from yj.server import _lan_only, _is_lan_peer  # noqa: E402

print("1. 来源判据")
for ip in ("192.168.5.11", "10.0.0.7", "172.16.9.3", "127.0.0.1", "169.254.1.2"):
    check(f"{ip} 放行", _is_lan_peer(ip))
for ip in ("8.8.8.8", "203.0.113.9", "100.64.1.2", "1.2.3.4", "::1", "", None, "abc"):
    check(f"{ip!r} 拒绝", not _is_lan_peer(ip))


# ---------------- 2. 真实监听 ----------------
print("2. 真实监听")


class _FakeReq:
    def __init__(self, remote):
        self.remote = remote


async def _fake_handler(request):
    from aiohttp import web

    return web.Response(text="passed")


async def _middleware_case(remote):
    resp = await _lan_only(_FakeReq(remote), _fake_handler)
    return getattr(resp, "status", 200)


for remote, want in (("192.168.5.11", 200), ("8.8.8.8", 403), ("203.0.113.9", 403), (None, 403)):
    got = asyncio.run(_middleware_case(remote))
    check(f"中间件 {remote} → {want}", got == want, f"实际 {got}")


# ---------------- 3. 起真服务 ----------------
print("3. 服务与请求")
from yj.server import RemoteServer  # noqa: E402

srv = RemoteServer(port=PORT, fps=30, bitrate=2_000_000)
_state = []
srv.on_state = _state.append


def _run():
    try:
        asyncio.run(srv.run())
    except Exception as e:  # noqa: BLE001
        _state.append(f"RUN-FAIL {type(e).__name__}: {e}")


th = threading.Thread(target=_run, daemon=True)
th.start()

def port_up() -> bool:
    import socket

    s = socket.socket()
    s.settimeout(0.5)
    try:
        s.connect(("127.0.0.1", PORT))
        return True
    except OSError:
        return False
    finally:
        s.close()


deadline = time.time() + 12
up = False
while time.time() < deadline:
    if port_up():
        up = True
        break
    time.sleep(0.3)


check("端口起来了", up, str(_state))

# 监听地址
out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True,
                     errors="ignore").stdout
listen = [l.split() for l in out.splitlines() if f":{PORT}" in l and "LISTENING" in l.upper()]
locals_ = [row[1] for row in listen if len(row) > 1]
check("有 IPv4 监听", any(a.startswith("0.0.0.0:") for a in locals_), str(locals_))
check("没有 IPv6 监听", not any(a.startswith("[") for a in locals_), str(locals_))
print(f"     local: {locals_}")

CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE


def req(path: str, headers: dict | None = None):
    r = urllib.request.Request(f"https://127.0.0.1:{PORT}{path}", headers=headers or {})
    try:
        with urllib.request.urlopen(r, context=CTX, timeout=4) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception as e:  # noqa: BLE001
        return f"ERR {e}"


APP = {"X-YJ-App": "yj-app-d41f7c82a6"}
check("首页不带 App 头 → 403", req("/") == 403, str(req("/")))
check("首页带 App 头 → 200", req("/", APP) == 200, str(req("/", APP)))
check("token 不带 App 头 → 403", req(f"/api/token?code={srv.code}") == 403)
check("token 带 App 头 → 200", req(f"/api/token?code={srv.code}", APP) == 200,
      str(req(f"/api/token?code={srv.code}", APP)))
check("错码 → 403", req("/api/token?code=0000", APP) == 403)

srv.shutdown()
th.join(timeout=4)
check("服务已收干净", not th.is_alive())

print(f"\n通过 {OK} 项，失败 {FAIL} 项")
sys.exit(1 if FAIL else 0)
