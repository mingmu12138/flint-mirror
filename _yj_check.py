# -*- coding: utf-8 -*-
"""对着正在跑的远镜服务拉一遍：直连被拒、带 App 头能进、WebSocket 收帧。"""
import asyncio
import json
import ssl
import sys
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, r"C:\Users\1\Desktop\游戏助手\mods\com.flint.yuanjing\assets\pylibs")
import aiohttp  # noqa: E402

APP = "yj-app-d41f7c82a6"


async def main(url: str) -> None:
    p = urlparse(url)
    code = p.path.rsplit("/", 1)[-1]
    token0 = parse_qs(p.query).get("t", [""])[0]
    host = f"127.0.0.1:{p.port}"
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ctx)) as s:
        r = await s.get(f"https://{host}/")
        print("浏览器直连 / ->", r.status, "(期望 403)")
        r = await s.get(f"https://{host}/", headers={"X-YJ-App": APP})
        print("带 App 头 / ->", r.status, "(期望 200)", "cookie", "yj_app" in r.cookies)
        r = await s.get(f"https://{host}/api/token?code={code}", headers={"X-YJ-App": APP})
        body = await r.json()
        print("/api/token ->", r.status, body.get("ok"), "token 一致", body.get("token") == token0)
        tok = body.get("token") or token0
        n = 0
        async with s.ws_connect(
            f"wss://{host}/ws?t={tok}", headers={"X-YJ-App": APP}
        ) as ws:
            loop = asyncio.get_event_loop()
            t0 = loop.time()
            while loop.time() - t0 < 5:
                try:
                    msg = await ws.receive(timeout=2.5)
                except asyncio.TimeoutError:
                    break
                if msg.type == aiohttp.WSMsgType.BINARY:
                    n += 1
                elif msg.type == aiohttp.WSMsgType.TEXT:
                    try:
                        print("txt", json.loads(msg.data).get("type"), str(msg.data)[:150])
                    except Exception:
                        print("txt", str(msg.data)[:150])
        print("5 秒内二进制帧：", n)


asyncio.run(main(sys.argv[1]))
