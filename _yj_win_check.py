# -*- coding: utf-8 -*-
"""连主通道 35 秒，期间每 5 秒打一次窗口列表和 ffmpeg 进程，顺带看日志新增。"""
import asyncio
import ctypes
import json
import ssl
import sys
import urllib.parse

sys.path.insert(0, r"C:\Users\1\Desktop\游戏助手\mods\com.flint.yuanjing\assets\pylibs")
import aiohttp  # noqa: E402

APP = "yj-app-d41f7c82a6"
user32 = ctypes.windll.user32
LOG = r"C:\Users\1\Desktop\游戏助手\分发版\燧镜\logs\mods.log"


def visible_titles():
    out = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                out.append(buf.value)
        return True

    user32.EnumWindows(cb, 0)
    return out


def procs():
    import subprocess
    r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq ffmpeg.exe"],
                       capture_output=True, text=True)
    return "ffmpeg.exe" in r.stdout


async def main(url: str) -> None:
    p = urllib.parse.urlparse(url)
    host = f"127.0.0.1:{p.port}"
    tok = urllib.parse.parse_qs(p.query).get("t", [""])[0].split("（")[0]
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    base = set(visible_titles())
    nlog = len(open(LOG, encoding="utf-8", errors="ignore").read().splitlines())
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=ctx)) as s:
        async with s.ws_connect(f"wss://{host}/ws?t={tok}", headers={"X-YJ-App": APP}) as ws:
            newwin = []
            for i in range(7):
                await asyncio.sleep(5)
                newwin += [t for t in visible_titles() if t not in base]
                lines = open(LOG, encoding="utf-8", errors="ignore").read().splitlines()
                print(f"[{(i+1)*5}s] ffmpeg运行={procs()} 新窗口={newwin}")
                for ln in lines[nlog:]:
                    print("   ", ln[-120:])
                nlog = len(lines)
            await ws.send_str(json.dumps({"k": "release"}))
            print("通道仍然连着:", not ws.closed)


asyncio.run(main(sys.argv[1]))
