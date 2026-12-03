# -*- coding: utf-8 -*-
"""直接起编码器写一段 mp4，同时看有没有 ffmpeg 控制台窗冒出来。"""
import ctypes
import os
import sys
import time

sys.path.insert(0, r"C:\Users\1\Desktop\游戏助手\mods\com.flint.yuanjing")
import numpy as np  # noqa: E402

from yj.encoder import H264Encoder, pick_encoder  # noqa: E402

RAW = r"C:\Users\1\Desktop\游戏助手\_enc_test.mp4"
OUT = r"C:\Users\1\Desktop\游戏助手\_enc_test.h264"


def t():
    out = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def cb(hwnd, _):
        u = ctypes.windll.user32
        if u.IsWindowVisible(hwnd):
            n = u.GetWindowTextLengthW(hwnd)
            if n:
                b = ctypes.create_unicode_buffer(n + 1)
                u.GetWindowTextW(hwnd, b, n + 1)
                out.append(b.value)
        return True

    ctypes.windll.user32.EnumWindows(cb, 0)
    return set(out)


print("encoder:", pick_encoder())
base = t()
enc = H264Encoder(640, 360, 30, out_file=RAW).start()
print("PID:", enc._proc.pid)
worst = []
for i in range(30):
    fr = np.zeros((360, 640, 4), np.uint8)
    fr[:, :, 0] = i * 8
    enc.feed(fr)
    new = [x for x in (t() - base) if "ffmpeg" in x.lower() or "cmd" in x.lower()]
    if new:
        worst.append(new)
    time.sleep(0.02)
enc.stop()
print("编码中出现的控制台窗口:", worst or "无")
print("输出:", RAW, os.path.getsize(RAW), "字节")
print("stderr:", enc.stderr_text()[:200])
