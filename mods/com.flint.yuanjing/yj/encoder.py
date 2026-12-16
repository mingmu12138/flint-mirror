# -*- coding: utf-8 -*-
"""H.264 编码：常驻 ffmpeg 子进程 + NVENC。

两种输出模式：
- out_file：直接写成 mp4，用于录制与验收画质；
- on_access_unit：从 stdout 读 H.264，按 AUD 切成一帧一帧的访问单元，交给上层推流。

关键编码参数（低延迟来源）：
  -preset p4 -tune ll    NVENC 低延迟档。p1 是最快也是画质最差的一档，
                         p4 在同一个 low-latency 通道里，延迟只多几毫秒
  -bf 0                  不留 B 帧，避免重排序带来的额外帧延迟
  -rc cbr -bufsize <码率> 码率控制窗口给满一秒。以前压到 1M，缓冲只有码率的
                         六分之一，画面一动就没有比特可借，编码器只能抬 QP，
                         表现出来就是「动一下糊一下、停手就清楚」
  -g <fps>               1 秒一个关键帧，丢帧后最多等 1 秒恢复
"""
from __future__ import annotations

import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np

from .config import find_ffmpeg

# 硬件编码器按「谁的机器都可能有」的顺序试：N 卡 → Intel 核显 → A 卡 → 媒体基金会 → 纯软件。
# 别人电脑上不是 NVENC 就一定得往下掉，不然一帧都出不来。
_ENC_ORDER = ("h264_nvenc", "h264_qsv", "h264_amf", "h264_mf", "libx264")
_ENC_PICKED: str | None = None


def _no_window_startupinfo():
    """Windows 下把子进程的窗口状态设成 SW_HIDE。

    只给 creationflags 不够稳：从 pythonw / 冻结 exe 起来时 ffmpeg 仍可能拿到一个
    可见控制台。两个都设才是「绝对不弹窗」。
    """
    if os.name != "nt":
        return None
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0  # SW_HIDE
    return si


def _probe_encoder(ff: str, name: str) -> bool:
    """真跑 3 帧空画面，能编码才算可用。比猜显卡厂商准。"""
    try:
        r = subprocess.run(
            [ff, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
             "-i", "nullsrc=s=320x240:d=0.2", "-c:v", name, "-f", "null", "-"],
            capture_output=True, timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            startupinfo=_no_window_startupinfo(),
        )
        return r.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def pick_encoder() -> str:
    """第一次用时探测一遍并记住；环境变量 YUANJING_ENCODER 可以硬指一个。"""
    global _ENC_PICKED
    env = os.environ.get("YUANJING_ENCODER", "").strip()
    if env:
        return env
    if _ENC_PICKED:
        return _ENC_PICKED
    ff = find_ffmpeg()
    for name in _ENC_ORDER:
        if _probe_encoder(ff, name):
            _ENC_PICKED = name
            break
    else:
        _ENC_PICKED = "libx264"
    return _ENC_PICKED


def set_encoder(name: str | None):
    """硬指一个编码器（None 恢复自动探测）。

    给「硬编反复不出码流」的降级用：AMF 哑掉之后再重建还是哑，只能换成
    libx264 顶上，至少手机能看见画面。
    """
    global _ENC_PICKED
    _ENC_PICKED = name


class H264Encoder:
    def __init__(
        self,
        width: int,
        height: int,
        fps: int,
        bitrate: int = 8_000_000,
        out_file: str | Path | None = None,
        on_access_unit: Callable[[bytes], None] | None = None,
        preset: str = "p4",
        scale_to: tuple[int, int] | None = None,
    ):
        if out_file is None and on_access_unit is None:
            raise ValueError("要么给 out_file，要么给 on_access_unit")

        self.width = width
        self.height = height
        # 送进来的帧始终是 width×height（原画），要发小图就让 ffmpeg 缩放，
        # 不在 Python 里做——numpy 缩放 1080p60 会把 CPU 吃满。
        self.scale_to = scale_to if scale_to and tuple(scale_to) != (width, height) else None
        self.fps = fps
        self.bitrate = bitrate
        self.out_file = Path(out_file) if out_file else None
        self.on_access_unit = on_access_unit
        self.preset = preset
        self.encoder: str | None = None

        self._proc: subprocess.Popen | None = None
        self._reader: threading.Thread | None = None
        self._buf = bytearray()
        self._au: list[bytes] = []
        self._au_has_vcl = False
        self._stop_flag = threading.Event()

        self.frames_in = 0
        self.bytes_out = 0
        self.write_ms_sum = 0.0
        self.write_ms_max = 0.0
        self._stderr_text = ""
        self._t_start = 0.0

    # ---------- 生命周期 ----------
    def _build_cmd(self) -> list[str]:
        ff = find_ffmpeg()
        kbps = f"{self.bitrate // 1_000_000}M" if self.bitrate % 1_000_000 == 0 else str(self.bitrate)
        # VBV 窗口按每秒码率给满：缓冲太小，画面一有变化编码器就没有比特可借，
        # 只能把 QP 抬上去，糊在眼睛上就是「动一下糊一下」。下限 1M，防止码率配得极低时算出 0。
        bufsize = f"{max(1, round(self.bitrate / 1_000_000))}M"
        # 半秒一个 I 帧。丢帧之后 P 链断了只能等 I 帧重对齐，GOP 多长，
        # 那个「糊」就最长多久。60 帧是 1 秒，太久了；缩到 30 只多几个比特，
        # 延迟一点都不变（GOP 跟延迟无关，只跟码率和恢复速度有关）。
        gop = str(max(1, self.fps // 2))
        cmd = [
            ff, "-hide_banner", "-loglevel", "error", "-y" if self.out_file else "-nostdin",
            "-f", "rawvideo", "-pixel_format", "bgra",
            "-video_size", f"{self.width}x{self.height}",
            "-framerate", str(self.fps),
            "-i", "pipe:0",
        ]
        enc = self.encoder or pick_encoder()
        self.encoder = enc
        if enc == "h264_nvenc":
            cmd += [
                "-c:v", "h264_nvenc",
                "-preset", self.preset, "-tune", "ll",
                "-rc", "cbr", "-b:v", kbps, "-maxrate", kbps, "-bufsize", bufsize,
                "-bf", "0", "-g", gop,
            ]
        elif enc == "h264_qsv":
            cmd += ["-c:v", "h264_qsv", "-preset", "veryfast",
                    "-b:v", kbps, "-g", gop]
        elif enc == "h264_amf":
            cmd += ["-c:v", "h264_amf", "-quality", "speed",
                    "-b:v", kbps, "-g", gop]
        elif enc == "h264_mf":
            cmd += ["-c:v", "h264_mf", "-b:v", kbps, "-g", gop]
        else:
            # 纯软件兜底：核显/独显都没有的机器只能靠 CPU，档位拉到最快
            cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
                    "-b:v", kbps, "-g", gop, "-bf", "0"]
        cmd += ["-pix_fmt", "yuv420p"]
        if self.scale_to:
            sw, sh = self.scale_to
            # area 是降采样的正确算法（整块加权平均），fast_bilinear 只取最近邻点，
            # 1080p 缩到 540p 会同时出现锯齿和糊
            cmd[-2:-2] = ["-vf", f"scale={sw}:{sh}:flags=area"]
        if self.out_file:
            cmd += ["-movflags", "+faststart", str(self.out_file)]
        else:
            cmd += ["-flush_packets", "1", "-f", "h264", "pipe:1"]
        return cmd

    def start(self):
        cmd = self._build_cmd()
        if self.out_file:
            self.out_file.parent.mkdir(parents=True, exist_ok=True)

        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE if not self.out_file else subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            bufsize=0,
            # 打包后的 exe 挂在托盘跑，不隐藏的话每次启动编码器都会闪一个控制台黑窗
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            startupinfo=_no_window_startupinfo(),
        )
        self._t_start = time.perf_counter()

        if not self.out_file:
            self._reader = threading.Thread(target=self._read_loop, daemon=True)
            self._reader.start()
        return self

    def _read_loop(self):
        assert self._proc is not None and self._proc.stdout is not None
        while not self._stop_flag.is_set():
            chunk = self._proc.stdout.read(8192)
            if not chunk:
                break
            self.bytes_out += len(chunk)
            self._buf += chunk
            self._split_aus()
        self._split_aus(final=True)

    def _split_aus(self, final: bool = False):
        """按 Annex-B 起始码切 NAL，再按「新图开始」的规则拼成一帧一帧的访问单元。

        规则：一帧的典型顺序是 SPS/PPS/SEI … 一个 VCL（1 或 5）。
        遇到 SPS/PPS/SEI/AUD 而手上已有 VCL，说明上一帧结束了；
        遇到新的 VCL 而手上已有 VCL，说明一个 VCL 独占一帧。
        """
        b = self._buf
        starts = []
        i = 0
        while True:
            j = b.find(b"\x00\x00\x01", i)
            if j < 0:
                break
            starts.append(j)
            i = j + 3

        if not starts:
            return

        complete_count = len(starts) if final else len(starts) - 1
        consumed_end = 0
        for k in range(complete_count):
            s = starts[k]
            e = starts[k + 1] if k + 1 < len(starts) else len(b)
            p = s + 3
            while p < e and b[p] == 0:
                p += 1
            if p >= e:
                continue
            typ = b[p] & 0x1F
            nal = bytes(b[s:e])
            if self._au_has_vcl and typ in (1, 5, 6, 7, 8, 9):
                self._emit_au()
            self._au.append(nal)
            if typ in (1, 5):
                self._au_has_vcl = True
            consumed_end = e

        if final:
            self._emit_au()
            self._buf.clear()
        else:
            # 保留最后一个可能不完整的 NAL
            self._buf = bytearray(b[starts[-1]:])

    def _emit_au(self):
        if self._au:
            au = b"".join(self._au)
            self._au.clear()
            self._au_has_vcl = False
            if self.on_access_unit:
                self.on_access_unit(au)

    # ---------- 喂帧 ----------
    def feed(self, frame: np.ndarray) -> bool:
        """送入一帧 BGRA。返回 False 表示编码器已退出。"""
        if self._proc is None or self._proc.stdin is None:
            return False
        if frame.shape[0] != self.height or frame.shape[1] != self.width:
            raise ValueError(f"帧尺寸 {frame.shape[1]}x{frame.shape[0]} 与编码器 {self.width}x{self.height} 不符")
        t0 = time.perf_counter()
        try:
            self._proc.stdin.write(frame.tobytes())
        except (BrokenPipeError, OSError):
            return False
        dt = (time.perf_counter() - t0) * 1000
        self.frames_in += 1
        self.write_ms_sum += dt
        self.write_ms_max = max(self.write_ms_max, dt)
        return True

    # ---------- 收尾 ----------
    def stop(self, timeout: float = 10.0):
        self._stop_flag.set()
        if self._proc is None:
            return
        try:
            if self._proc.stdin:
                self._proc.stdin.close()
        except OSError:
            pass
        try:
            self._proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            self._proc.wait(timeout=3)
        if self._proc and self._proc.stderr:
            try:
                self._stderr_text = self._proc.stderr.read().decode("utf-8", "ignore").strip()
            except Exception:
                self._stderr_text = ""
        if self._reader:
            self._reader.join(timeout=3)
        self._proc = None

    def kill_now(self):
        """直接弄死 ffmpeg。

        采集线程可能正卡在 stdin.write（管道写满），stop() 里那套优雅退出
        就跟着一起卡；这里先杀进程，写操作立刻 BrokenPipe，线程便能退出。
        """
        self._stop_flag.set()
        proc = self._proc
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass

    def stderr_text(self) -> str:
        return self._stderr_text

    # ---------- 统计 ----------
    def stats(self) -> dict:
        elapsed = max(time.perf_counter() - self._t_start, 1e-6)
        avg_ms = self.write_ms_sum / self.frames_in if self.frames_in else 0.0
        size = self.out_file.stat().st_size if self.out_file and self.out_file.exists() else self.bytes_out
        return {
            "frames": self.frames_in,
            "seconds": round(elapsed, 2),
            "fps": round(self.frames_in / elapsed, 1),
            "bytes": size,
            "mbps": round(size * 8 / elapsed / 1e6, 2),
            "write_avg_ms": round(avg_ms, 2),
            "write_max_ms": round(self.write_ms_max, 2),
        }
