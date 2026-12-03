# -*- coding: utf-8 -*-
"""对着跑起来的远镜：确认新页面能取到、输入通道认 raw 按键。"""
import asyncio
import ssl
import sys
import urllib.parse

sys.path.insert(0, r"C:\Users\1\Desktop\游戏助手\mods\com.flint.yuanjing\assets\pylibs")
import aiohttp  # noqa: E402

APP = "yj-app-d41f7c82a6"


async def main(url: str) -> None:
    p = urllib.parse.urlparse(url)
    host = f"127.0.0.1:{p.port}"
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ctx)) as s:
        r = await s.get(f"https://{host}/", headers={"X-YJ-App": APP})
        body = await r.text()
        print("页面 ->", r.status)
        for mark in ("id=\"stick\"", "pbtn", "手机摇杆", "摇杆", "keygrid"):
            print(f"  含 {mark}:", mark in body)
        tok = urllib.parse.parse_qs(p.query).get("t", [""])[0].split("（")[0]
        async with s.ws_connect(
            f"wss://{host}/ws?t={tok}&ch=in", headers={"X-YJ-App": APP}
        ) as ws:
            for ev in (
                {"k": "kd", "c": "ScrollLock", "raw": 1},
                {"k": "ku", "c": "ScrollLock", "raw": 1},
                {"k": "kd", "c": "NoSuchKey", "raw": 1},
                {"k": "release"},
            ):
                await ws.send_str(__import__("json").dumps(ev))
            await asyncio.sleep(0.6)
            print("输入通道发了 4 条，未断:", not ws.closed)


asyncio.run(main(sys.argv[1]))
