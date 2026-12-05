# -*- coding: utf-8 -*-
"""远镜 · 电脑声音：WASAPI 回环采集，直接把 PCM 交给上层。

只做一件事：把这台电脑正在放出来的声音抓成一小段一小段的 PCM。
不装虚拟声卡、不碰麦克风，抓的是默认输出设备的回环——耳机、音箱、HDMI 都认，
系统里放什么就抓什么（游戏、音乐、视频、语音全在里面）。

为什么不用 ffmpeg 转 Opus 再发：ffmpeg 7.1 往管道里写 Ogg 时有个 32 KB 的
avio 缓冲，64 kbps 下要攒 4 秒才吐一次，`-flush_packets` / `-avioflags direct`
这版都是空操作。音频不能等 4 秒，所以改成裸 PCM 直发：局域网多 1.5 Mbps，
换零延迟，也不用在手机端解码。

链路：
    IAudioClient(loopback) --PCM--> s16le 交织 --> on_packet（每 20 ms 一段）
"""
from __future__ import annotations

import ctypes
import os
import threading
import time
from ctypes import POINTER, byref, c_void_p, c_uint32, c_uint64
from typing import Callable, Optional

CLSID_MMDeviceEnumerator = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
IID_IMMDeviceEnumerator = "{A95664D2-9614-4F35-A746-DE8DB63617E6}"
IID_IAudioClient = "{1CB9AD4C-DBFA-4C32-B178-C2F568A703B2}"
IID_IAudioCaptureClient = "{C8ADBD64-E71E-48A0-A4DE-185C395CD317}"

CLSCTX_INPROC_SERVER = 1
E_RENDER = 0                      # 输出设备
E_CONSOLE = 0                     # 默认设备
AUDCLNT_SHAREMODE_SHARED = 0
AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
AUDCLNT_BUFFERFLAGS_SILENT = 0x2
REFTIMES_PER_SEC = 10_000_000
CHUNK_MS = 20                     # 一次交出去多少毫秒

try:                              # 有 numpy 就走快路
    import numpy as _np
except Exception:                 # noqa: BLE001
    _np = None


class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32),
                ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16),
                ("Data4", ctypes.c_ubyte * 8)]


def _guid(text: str) -> GUID:
    import uuid

    u = uuid.UUID(text)
    return GUID(u.fields[0], u.fields[1], u.fields[2], (ctypes.c_ubyte * 8)(*u.bytes[8:]))


class WAVEFORMATEX(ctypes.Structure):
    _fields_ = [("wFormatTag", ctypes.c_ushort),
                ("nChannels", ctypes.c_ushort),
                ("nSamplesPerSec", ctypes.c_uint32),
                ("nAvgBytesPerSec", ctypes.c_uint32),
                ("nBlockAlign", ctypes.c_ushort),
                ("wBitsPerSample", ctypes.c_ushort),
                ("cbSize", ctypes.c_ushort)]


def _vcall(ptr, index: int, restype, argtypes: tuple):
    """拿 COM 对象虚表里第 index 个函数，并绑好签名。"""
    vtbl = ctypes.cast(ptr, POINTER(POINTER(c_void_p))).contents
    proto = ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)
    return proto(vtbl[index])


class _DevSwitched(Exception):
    """默认输出设备被换掉了，得重新挂到新的那台上去。"""


class LoopbackAudio:
    """默认输出设备的回环采集。

    用法：建对象 → start() → PCM 在 on_packet 里一段段出来 → stop()。
    起不来会当场抛 RuntimeError，带上人话原因，让界面能写「为什么没声音」。

    对外属性：rate / channels / level（0–1 峰值）/ running / label。
    """

    def __init__(self, on_packet: Callable[[bytes], None], chunk_ms: int = CHUNK_MS):
        self.on_packet = on_packet
        self.chunk_ms = max(10, min(100, int(chunk_ms)))
        self.level = 0.0
        self.rate = 48000
        self.channels = 2
        self.label = "—"
        self.packets = 0
        self.bytes_out = 0

        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._err = ""
        self._pending = bytearray()
        self._block = 8
        self._fmt = "f32le"
        self._reads = 0
        self._dev_id = ""            # 挂在哪个端点上
        self._dev_rate = 48000       # 设备自己的采样率
        self._resample = False       # 设备不是 48k 就补到 48k，换设备不变调
        self._opened = False         # 成功跑起来过（之后出错就静默重连，不炸界面）

    # ---------- 对外 ----------
    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def error(self) -> str:
        return self._err

    def start(self):
        if os.name != "nt":
            raise RuntimeError("只有 Windows 能抓回环")
        if self.running:
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="yj-audio")
        self._thread.start()
        # 等一下下，让「设备打不开」当场报出来，而不是过两秒才哑
        for _ in range(60):
            if self._err:
                raise RuntimeError(self._err)
            if self._reads or not self._thread.is_alive():
                break
            time.sleep(0.05)
        if self._err:
            raise RuntimeError(self._err)
        return self

    def stop(self, timeout: float = 2.0):
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        self._thread = None

    # ---------- 采集线程 ----------
    def _run(self):
        ole32 = ctypes.windll.ole32
        try:
            ole32.CoInitialize(None)
        except Exception:
            pass
        try:
            self._open_and_loop()
        except Exception as e:                       # noqa: BLE001
            if not self._stop.is_set():
                self._err = f"{type(e).__name__}: {e}"
        finally:
            try:
                ole32.CoUninitialize()
            except Exception:
                pass

    def _open_and_loop(self):
        """跑起来；设备被换掉就自己重挂。

        WASAPI 的回环在 Initialize 那一刻就钉死在某个端点上了，系统里把默认
        输出换成耳机/扬声器，老客户端还在抓上一台（而且那台已经没声音进
        来），表现就是「切一下就没声，得关一次再开」。所以这里每秒探一次默认
        端点，变了就松手重挂，协议那头一直是同一条流，手机不用重连。
        """
        while not self._stop.is_set():
            first = not self._opened
            try:
                self._open_once()
                return
            except _DevSwitched:
                self._err = ""
                continue
            except Exception as e:                   # noqa: BLE001
                if self._stop.is_set():
                    return
                if first:
                    self._err = f"{type(e).__name__}: {e}"
                    return
                # 跑起来过：多半是设备正在切换/拔插，等它稳下来再连
                self._err = ""
                self.label = "换设备中…"
                for _ in range(20):
                    if self._stop.is_set():
                        return
                    time.sleep(0.05)

    def _open_once(self):
        ole32 = ctypes.windll.ole32

        enum = c_void_p()
        hr = ole32.CoCreateInstance(
            byref(_guid(CLSID_MMDeviceEnumerator)), None, CLSCTX_INPROC_SERVER,
            byref(_guid(IID_IMMDeviceEnumerator)), byref(enum))
        if hr != 0 or not enum:
            raise RuntimeError(f"打不开音频设备枚举（0x{hr & 0xFFFFFFFF:08X}）")

        dev = c_void_p()
        fn = _vcall(enum, 4, ctypes.c_long, (ctypes.c_int, ctypes.c_int, POINTER(c_void_p)))
        hr = fn(enum, E_RENDER, E_CONSOLE, byref(dev))
        if hr != 0 or not dev:
            self._release(enum)
            raise RuntimeError("这台机器没有默认输出设备，先把声音放出来再说")

        # 记住现在挂的是哪个端点，后面靠它认「被换掉了」
        self._dev_id = self._default_id(enum, fn) or self._dev_id

        client = c_void_p()
        hr = _vcall(dev, 3, ctypes.c_long,
                    (POINTER(GUID), ctypes.c_uint32, c_void_p, POINTER(c_void_p)))(
            dev, byref(_guid(IID_IAudioClient)), 1, None, byref(client))
        if hr != 0 or not client:
            self._release(dev)
            self._release(enum)
            raise RuntimeError(f"拿不到音频客户端（0x{hr & 0xFFFFFFFF:08X}）")

        pfmt = c_void_p()
        hr = _vcall(client, 8, ctypes.c_long, (POINTER(c_void_p),))(client, byref(pfmt))
        if hr != 0 or not pfmt:
            self._release(client)
            self._release(dev)
            self._release(enum)
            raise RuntimeError("读不到混音格式")

        wf = ctypes.cast(pfmt, POINTER(WAVEFORMATEX)).contents
        # wf 是「指过去」的视图，CoTaskMemFree 之后全是垃圾，先把要用的抄成整数
        tag = int(wf.wFormatTag)
        ch = int(wf.nChannels)
        rate = int(wf.nSamplesPerSec)
        bits = int(wf.wBitsPerSample)
        block = int(wf.nBlockAlign)
        sub = 0
        if tag == 0xFFFE and int(wf.cbSize) >= 22:
            sub = ctypes.c_uint32.from_address(pfmt.value + 24).value
        if not (1 <= block <= 1024):
            block = max(1, ch * max(1, bits // 8))

        if tag == 3 or (tag == 0xFFFE and sub == 3):
            fmt = "f32le"
        elif tag == 1 or (tag == 0xFFFE and sub == 1):
            fmt = {8: "u8", 16: "s16le", 24: "s24le", 32: "s32le"}.get(bits, "s16le")
        else:
            fmt = "f32le"

        self._dev_rate = rate
        self._resample = (rate != 48000) and _np is not None
        self.rate = 48000 if self._resample else rate
        self.channels = 2 if ch >= 2 else 1
        self._block = block
        self._fmt = fmt
        self.label = f"{self.rate} Hz · {self.channels} ch"

        hr = _vcall(client, 3, ctypes.c_long,
                    (ctypes.c_int, ctypes.c_uint32, c_uint64, c_uint64,
                     c_void_p, c_void_p))(
            client, AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_LOOPBACK,
            2 * REFTIMES_PER_SEC // 10, 0, pfmt, None)
        ole32.CoTaskMemFree(pfmt)
        if hr != 0:
            self._release(client)
            self._release(dev)
            self._release(enum)
            raise RuntimeError(f"音频初始化失败（0x{hr & 0xFFFFFFFF:08X}），"
                               "多半是有独占模式的程序占着输出设备")

        cap = c_void_p()
        hr = _vcall(client, 14, ctypes.c_long, (POINTER(GUID), POINTER(c_void_p)))(
            client, byref(_guid(IID_IAudioCaptureClient)), byref(cap))
        if hr != 0 or not cap:
            self._release(client)
            self._release(dev)
            self._release(enum)
            raise RuntimeError("拿不到采集接口")

        if _vcall(client, 10, ctypes.c_long, ())(client) != 0:
            self._release(cap)
            self._release(client)
            self._release(dev)
            self._release(enum)
            raise RuntimeError("音频流起不来")
        self._opened = True

        buf_ptr = POINTER(ctypes.c_ubyte)()
        frames = c_uint32()
        flags = c_uint32()
        dpos = c_uint64()
        qpc = c_uint64()
        getbuf = _vcall(cap, 3, ctypes.c_long,
                        (POINTER(POINTER(ctypes.c_ubyte)), POINTER(c_uint32),
                         POINTER(c_uint32), POINTER(c_uint64), POINTER(c_uint64)))
        release_buf = _vcall(cap, 4, ctypes.c_long, (c_uint32,))
        next_pkt = _vcall(cap, 5, ctypes.c_long, (POINTER(c_uint32),))

        try:
            last_chk = time.time()
            fails = 0
            while not self._stop.is_set():
                # 每秒看一次默认输出有没有被换掉。不能只在「没数据」时看：
                # 游戏一直出声的话回环永远有包，那个空档条件几乎不成立。
                nowt = time.time()
                if nowt - last_chk > 1.0:
                    last_chk = nowt
                    cur = self._default_id(enum, fn)
                    if cur and self._dev_id and cur != self._dev_id:
                        raise _DevSwitched()

                n = c_uint32()
                if next_pkt(cap, byref(n)) != 0:
                    fails += 1
                    if fails > 300:          # 设备被拔了/停了，重挂一次
                        raise _DevSwitched()
                    time.sleep(0.005)
                    continue
                if n.value == 0:
                    fails = 0
                    time.sleep(0.005)
                    continue
                if getbuf(cap, byref(buf_ptr), byref(frames), byref(flags),
                          byref(dpos), byref(qpc)) != 0:
                    fails += 1
                    if fails > 300:
                        raise _DevSwitched()
                    time.sleep(0.005)
                    continue
                fails = 0
                count = frames.value
                self._reads += 1
                if count:
                    nbytes = min(count, 1 << 20) * block
                    if flags.value & AUDCLNT_BUFFERFLAGS_SILENT:
                        raw = b"\x00" * nbytes
                    else:
                        raw = ctypes.string_at(buf_ptr, nbytes)
                    self._feed(raw)
                release_buf(cap, count)
        finally:
            try:
                _vcall(client, 11, ctypes.c_long, ())(client)
            except Exception:
                pass
            self._release(cap)
            self._release(client)
            self._release(dev)
            self._release(enum)

    # ---------- 格式转换与分包 ----------
    def _feed(self, raw: bytes):
        pcm = self._to_s16(raw)
        if not pcm:
            return
        if self._resample:
            pcm = self._to_48k(pcm)
        if not pcm:
            return
        self._pending += pcm
        step = max(2, int(self.rate * self.chunk_ms / 1000) * 2 * self.channels)
        while len(self._pending) >= step:
            chunk = bytes(self._pending[:step])
            del self._pending[:step]
            self.packets += 1
            self.bytes_out += len(chunk)
            try:
                self.on_packet(chunk)
            except Exception:                     # noqa: BLE001
                pass

    def _to_s16(self, raw: bytes) -> bytes:
        """统一成 s16le 交织；顺手量一下电平。"""
        fmt = self._fmt
        if fmt == "s16le":
            pcm = raw
        elif _np is not None:
            if fmt == "s24le":
                b = _np.frombuffer(raw[: len(raw) // 3 * 3], dtype="u1").reshape(-1, 3)
                v = (b[:, 0].astype("<i4") | (b[:, 1].astype("<i4") << 8)
                     | (b[:, 2].astype("<i4") << 16))
                v = (v << 8) >> 8                     # 补符号位
                pcm = (v >> 8).astype("<i2").tobytes()
            else:
                dt = {"f32le": "<f4", "s32le": "<i4", "u8": "u1"}.get(fmt, "<f4")
                a = _np.frombuffer(raw, dtype=dt)
                if dt == "<f4":
                    a = _np.clip(a, -1.0, 1.0) * 32767.0
                elif dt == "<i4":
                    a = a / 65536.0
                elif dt == "u1":
                    a = (a.astype(_np.int16) - 128) * 256
                pcm = a.astype("<i2").tobytes()
        else:
            pcm = self._slow_s16(raw)

        # 电平表：拿 s16 的绝对值峰值，平滑一下
        try:
            if pcm:
                if _np is not None:
                    a = _np.frombuffer(pcm, dtype="<i2")
                    peak = float(_np.abs(a).max()) / 32768.0 if a.size else 0.0
                else:
                    import array

                    a = array.array("h")
                    a.frombytes(pcm[: len(pcm) // 2 * 2])
                    peak = max((abs(v) for v in a), default=0) / 32768.0
                self.level = self.level * 0.6 + peak * 0.4
        except Exception:                         # noqa: BLE001
            pass
        return pcm

    @staticmethod
    def _slow_s16(raw: bytes) -> bytes:
        """没有 numpy 时的兜底：f32 → s16。"""
        import array

        a = array.array("f")
        a.frombytes(raw[: len(raw) // 4 * 4])
        out = array.array("h", (int(max(-1.0, min(1.0, v)) * 32767) for v in a))
        return out.tobytes()

    @staticmethod
    def _default_id(enum, get_default) -> str:
        """默认输出端点的 id。拿不到就回空串（那就先按原样继续抓）。"""
        d = c_void_p()
        try:
            if get_default(enum, E_RENDER, E_CONSOLE, byref(d)) != 0 or not d:
                return ""
            s = ctypes.c_wchar_p()
            if _vcall(d, 5, ctypes.c_long, (ctypes.POINTER(ctypes.c_wchar_p),))(
                    d, byref(s)) != 0 or not s:
                return ""
            try:
                return s.value or ""
            finally:
                ctypes.windll.ole32.CoTaskMemFree(s)
        except Exception:                            # noqa: BLE001
            return ""
        finally:
            if d:
                LoopbackAudio._release(d)

    def _to_48k(self, pcm: bytes) -> bytes:
        """设备不是 48k 时补到 48k，手机端一直按 48k 播，换设备不会变调。"""
        try:
            a = _np.frombuffer(pcm, dtype="<i2")
            ch = max(1, self.channels)
            a = a[: len(a) // ch * ch].reshape(-1, ch).astype(_np.float32)
            n = a.shape[0]
            if n < 2:
                return pcm
            m = max(1, int(round(n * 48000 / max(1, self._dev_rate))))
            src = _np.arange(n, dtype=_np.float32)
            dst = _np.linspace(0, n - 1, m, dtype=_np.float32)
            out = _np.empty((m, ch), dtype=_np.float32)
            for c in range(ch):
                out[:, c] = _np.interp(dst, src, a[:, c])
            return out.astype("<i2").tobytes()
        except Exception:                            # noqa: BLE001
            return pcm

    @staticmethod
    def _release(obj):
        try:
            _vcall(obj, 2, ctypes.c_ulong, ())(obj)
        except Exception:
            pass
