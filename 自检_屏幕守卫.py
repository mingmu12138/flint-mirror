# -*- coding: utf-8 -*-
"""远镜「屏幕守卫」自检。

用假采集／假编码器把服务真起起来，再用真实 WebSocket 连进去看下发什么。
四件事：没人看不盯、锁屏有提示、解锁有撤回、全黑会去叫醒。
"""
import asyncio
import sys
import threading
import time

MOD = r"C:\Users\1\Desktop\游戏助手\mods\com.flint.yuanjing"
sys.path.insert(0, MOD)

import os

os.environ["YJ_RES"] = MOD + r"\assets"
os.environ["YJ_DATA"] = MOD + r"\data"

import numpy as np
import aiohttp

import yj.server as S
from yj import awake

OK, NG = [], []


def check(name, cond):
    (OK if cond else NG).append(name)
    print(("PASS  " if cond else "FAIL  ") + name)


class FakeCam:
    size = (1280, 720)
    black = False          # 切换成 True 就吐全黑帧，模拟屏保／息屏

    def __init__(self, fps):
        pass

    def start(self, video_mode=False):
        return self

    def get_latest_frame(self):
        time.sleep(0.02)
        if FakeCam.black:
            return np.zeros((720, 1280, 4), dtype=np.uint8)
        return np.full((720, 1280, 4), 160, dtype=np.uint8)

    def stop(self):
        pass


class FakeEnc:
    def __init__(self, w, h, fps, bitrate=None, on_access_unit=None, **kw):
        self.obu = on_access_unit
        self.flag = threading.Event()

    def start(self):
        threading.Thread(target=self.loop, daemon=True).start()
        return self

    def loop(self):
        while not self.flag.is_set():
            if self.obu:
                self.obu(b"\x00\x00\x00\x01\x65" + b"P" * 16)
            time.sleep(0.03)

    def feed(self, f):
        return True

    def stop(self):
        self.flag.set()

    def kill_now(self):
        self.flag.set()


S.ScreenCapture = FakeCam
S.H264Encoder = FakeEnc

nudges = {"n": 0}
_real_nudge = awake.nudge


def spy_nudge(px=2):
    nudges["n"] += 1
    _real_nudge(px)


awake.nudge = spy_nudge

check("hold() 返回真", awake.hold() is True)
check("release() 返回真", awake.release() is True)
check("未锁屏时 locked() 为假", awake.locked() is False)

_sleep_msg = {"on": None}


async def collect(ws, seconds, sink):
    end = time.time() + seconds
    frames = 0
    while time.time() < end:
        try:
            m = await ws.receive(timeout=0.3)
        except asyncio.TimeoutError:
            continue
        if m.type == aiohttp.WSMsgType.TEXT:
            if '"sleep"' in m.data:
                sink.append(m.data)
        elif m.type == aiohttp.WSMsgType.BINARY:
            frames += 1
    return frames


async def main():
    srv = S.RemoteServer(port=8099, fps=30, bitrate=1_000_000)
    srv.on_state = lambda t: sink_state.append(t)
    task = asyncio.create_task(srv.run())
    await asyncio.sleep(0.8)

    url = f"wss://127.0.0.1:8099/ws?t={srv.token}"
    async with aiohttp.ClientSession() as sess:
        async with sess.ws_connect(url, headers={"X-YJ-App": S.APP_KEY}, ssl=False) as ws:
            hello = await ws.receive(timeout=5)
            check("首包是 hello",
                  hello.type == aiohttp.WSMsgType.TEXT and '"hello"' in hello.data)

            sleep_msgs = []
            frames = await collect(ws, 4, sleep_msgs)
            check(f"正常推流有画面（{frames} 帧）", frames > 20)
            check("没锁屏不乱报 sleep", sleep_msgs == [])
            check("没全黑就不叫醒", nudges["n"] == 0)

            awake.locked = lambda: True
            sleep_msgs = []
            await collect(ws, 2.5, sleep_msgs)
            check("锁屏下发 on:true", any('"on": true' in m for m in sleep_msgs))

            awake.locked = lambda: False
            sleep_msgs = []
            await collect(ws, 2.5, sleep_msgs)
            check("解锁下发 on:false", any('"on": false' in m for m in sleep_msgs))

            FakeCam.black = True
            nudges["n"] = 0
            frames = await collect(ws, 4, [])
            FakeCam.black = False
            check(f"全黑会去叫醒（叫了 {nudges['n']} 次）", nudges["n"] >= 1)
            check("叫醒有写进状态栏", any("叫醒" in s for s in sink_state))

    srv.shutdown()
    await asyncio.sleep(0.6)
    task.cancel()
    await asyncio.sleep(0.2)
    check("收尾后采集线程已退出", srv._thread is None)


sink_state = []
asyncio.run(main())

print()
print(f"{len(OK)} 通过，{len(NG)} 失败")
if NG:
    print("失败项：" + "、".join(NG))
    sys.exit(1)
