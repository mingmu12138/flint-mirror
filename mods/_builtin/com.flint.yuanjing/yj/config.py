# -*- coding: utf-8 -*-
"""远镜 · 模组内配置与路径解析（从独立版搬过来，路径换成模组口径）。"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

PKG = Path(__file__).resolve().parent
RES_DIR = Path(os.environ.get("YJ_RES") or (PKG.parent / "assets"))
DATA_DIR = Path(os.environ.get("YJ_DATA") or (PKG.parent / "data"))
HOST_DIR = Path(os.environ.get("YJ_HOST_DIR") or "")

APP_KEY = "yj-app-d41f7c82a6"
APP_HDR = "X-YJ-App"


def res_dir() -> Path:
    return RES_DIR


def app_dir() -> Path:
    """可写目录：证书、日志都写这儿。"""
    return DATA_DIR


def find_ffmpeg() -> str:
    """环境变量 → 模组数据 bin → 燧镜自带 → 独立远镜 → PATH。"""
    env = os.environ.get("YUANJING_FFMPEG")
    if env and Path(env).exists():
        return env

    cands = [
        DATA_DIR / "bin" / "ffmpeg.exe",
        HOST_DIR / "bundled" / "ffmpeg" / "ffmpeg.exe",
        HOST_DIR / "_internal" / "bundled" / "ffmpeg" / "ffmpeg.exe",
        PKG.parent / "assets" / "bin" / "ffmpeg.exe",
    ]
    for p in cands:
        try:
            if p.exists():
                return str(p)
        except OSError:
            continue

    found = shutil.which("ffmpeg")
    if found:
        return found

    raise FileNotFoundError("找不到 ffmpeg.exe，可放到 mods_data\\com.flint.yuanjing\\bin\\ 下")


def _no_window_startupinfo():
    """Windows 下让子进程彻底不弹窗；非 Windows 返回 None。"""
    if os.name != "nt":
        return None
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0
    return si

def lan_ip() -> str:
    import socket as _socket

    s = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 53))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def lan_ipv6() -> str | None:
    try:
        out = subprocess.run(
            ["ipconfig"], capture_output=True, timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            startupinfo=_no_window_startupinfo(),
        ).stdout
    except Exception:
        out = b""
    text = out.decode("utf-8", "ignore") or out.decode("gbk", "ignore")

    cands: list[str] = []
    for line in text.splitlines():
        m = re.search(r"([0-9A-Fa-f]{1,4}(?::[0-9A-Fa-f]{0,4}){3,7})", line)
        if not m:
            continue
        addr = m.group(1).strip(":")
        low = addr.lower()
        if addr.count(":") < 3 or low.startswith("fe80") or low in ("::1", "::"):
            continue
        if addr not in cands:
            cands.append(addr)

    if not cands:
        return None

    def score(a: str) -> int:
        first = int(a.split(":")[0], 16)
        if 0x2000 <= first <= 0x3FFF:
            return 0
        if 0xFC00 <= first <= 0xFDFF:
            return 1
        return 5

    return sorted(cands, key=score)[0]


def extra_v4_ips() -> list[str]:
    try:
        out = subprocess.run(
            ["ipconfig"], capture_output=True, timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            startupinfo=_no_window_startupinfo(),
        ).stdout
    except Exception:
        return []
    text = out.decode("utf-8", "ignore") or out.decode("gbk", "ignore")
    ips: list[str] = []
    for line in text.splitlines():
        for m in re.finditer(r"\b(100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3})\b", line):
            ip = m.group(1)
            if ip not in ips:
                ips.append(ip)
    return ips