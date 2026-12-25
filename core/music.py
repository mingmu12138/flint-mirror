"""正在播放中枢：认出「此刻是谁在出声」，并把播放/暂停/切歌按到它身上。

两条通道合并成一个列表：

* ``smtc``    —— Windows 系统媒体会话（WinRT）。播放器只要向系统上报过会话，
                 就能读到歌名、歌手、封面、进度，控制命令也走这条，最准。
* ``netease`` —— 网易云专用：它启动子进程时带 ``--disable-features=...,MediaSessionService,...``，
                 自己关掉了向系统注册媒体会话的模块，系统媒体会话、媒体键广播、
                 注入热键、UI 自动化全部读不到也按不动。但它是个 Chromium 应用，
                 只要带 ``--remote-debugging-port`` 启动，就能透过 DevTools 协议
                 在页面里点它自己的播放条按钮——窗口缩在托盘里也照样生效。
* ``proc``    —— 音频峰值 + 窗口标题兜底。有些客户端（实测网易云 3.1.25、酷狗）
                 不注册系统会话，那就靠「这个进程在出声吗」认出它，歌名从窗口
                 标题「歌名 - 歌手」里拿。按它走系统媒体键（``media_key``），
                 由 Windows 交给当前在出声的那个播放器；进度条没有。
* ``builtin`` —— 燧镜自己放歌时的那条，等同内置播放器上报。

谁在出声谁就是当前源，判断依据是声卡上这个进程的峰值（`IAudioMeterInformation`），
不是「最后一次交互」。只读取状态、只发系统级控制命令，不取音频流、不登录账号。
"""

from __future__ import annotations

import asyncio
import base64
import ctypes
import ctypes.wintypes as _wt
import json
import logging
import os
import re
import socket
import struct
import subprocess
import threading
import time
import urllib.request
from datetime import timedelta
from typing import Dict, List, Optional

from PySide6 import QtCore

from core import music_sources as ms

log = logging.getLogger(__name__)

try:
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as _Manager,
    )
    from winrt.windows.storage.streams import DataReader

    HAVE_SMTC = True
    _IMPORT_ERR = ""
except Exception as exc:  # 没装 winrt 或系统太老
    _Manager = None
    DataReader = None
    HAVE_SMTC = False
    _IMPORT_ERR = str(exc)

try:
    from pycaw.pycaw import AudioUtilities, IAudioMeterInformation

    HAVE_AUDIO = True
    _AUDIO_ERR = ""
except Exception as exc:  # noqa: BLE001
    AudioUtilities = None
    IAudioMeterInformation = None
    HAVE_AUDIO = False
    _AUDIO_ERR = str(exc)


# 可执行名 / 包名片段 → 好认的名字
_APP_NAMES = {
    "cloudmusic": "网易云音乐",
    "netease": "网易云音乐",
    "qqmusic": "QQ 音乐",
    "qqm": "QQ 音乐",
    "kugou": "酷狗音乐",
    "kuwo": "酷我音乐",
    "kwmusic": "酷我音乐",
    "kwservice": "酷我音乐",
    "spotify": "Spotify",
    "foobar": "foobar2000",
    "potplayer": "PotPlayer",
    "vlc": "VLC",
    "zunemusic": "媒体播放器",
    "wmplayer": "Windows Media Player",
    # 视频客户端：它们也会上报媒体会话，但不是在放音乐。
    # 名字补上，否则界面会显示成 appid 尾段那种半截乱码。
    "bilibili": "哔哩哔哩",
    "douyin": "抖音",
    "aweme": "抖音",
    "iqiyi": "爱奇艺",
    "qyclient": "爱奇艺",
    "qqlive": "腾讯视频",
    "youku": "优酷",
    "msedge": "浏览器",
    "chrome": "浏览器",
    "firefox": "浏览器",
}

# 这些标题不是歌名，是窗口自用标签
_TITLE_NOISE = {
    "桌面歌词", "迷你播放器", "网易云音乐", "QQ音乐", "酷狗音乐", "酷我音乐",
    "Spotify", "默认 IME", "MSCTFIME UI", "GDI+ Window", "Program Manager",
    "Microsoft Text Input Application", "Settings",
}

# 这些窗口类是输入法/绘图层，标题里没信息
# 客户端自己的内部辅助窗口，标题看着像歌名其实不是（酷我一次挂六条）
_TITLE_SKIP_PREFIX = (
    "GDI+ Window", "KwWPMGR", "KwMessageQueueWnd", "NotifyRelay", "playtip",
    "KuwoWindowsMediaPlayerWnd",
)

_BAD_CLASSES = {
    "IME", "MSCTFIME UI", "Default IME", "GDI+ Window", "tooltips_class32",
    "SysShadow", "ForegroundStaging", "TaskListThumbnailWnd",
}

# 商店包名对不上进程名的时候，补几个候选去和音频会话对号
_PKG_EXTRA_EXE = {
    "zunemusic": ("media.player", "music.ui", "zune"),
    "music": ("media.player", "music.ui"),
}


# --------------------------------------------------------------- 网易云 DevTools 桥
# 先试自家的端口，再试 Chromium 默认的 9222（万一 Chrome 占着，会校验页面是不是 orpheus）
_NETEASE_PORTS = (28111, 9222)
_NETEASE_PROCS = ("cloudmusic.exe", "cloudmusic")

# 播放条上的状态。歌名歌手不从这里拿（播放条只显示「歌名 歌手」黏在一起，拆不准），
# 还是读窗口标题「歌名 - 歌手」，这里只补状态、封面、进度百分比。
_NETEASE_STATE_JS = """(function(){
  var f = document.querySelector('footer');
  if(!f) return null;
  var info = f.querySelector('[class*="songPlayInfo"]');
  var img = f.querySelector('.side .left img') || f.querySelector('img');
  var thumb = f.querySelector('[class*="StyledSliderContainer"] .thumb');
  var pct = -1;
  if(thumb){
    var l = window.getComputedStyle(thumb).left || '';
    if(l.indexOf('%') > 0){ pct = parseFloat(l) / 100; }
  }
  return {
    playing: !!f.querySelector('.cmd-icon-pause'),
    hasPlay: !!f.querySelector('.cmd-icon-play, .cmd-icon-pause'),
    hasNext: !!f.querySelector('.cmd-icon-next'),
    hasPrev: !!f.querySelector('.cmd-icon-pre'),
    text: info ? (info.innerText || '').replace(/\\s+/g, ' ').trim() : '',
    cover: img ? (img.src || '') : '',
    pct: pct
  };
})()"""

_NETEASE_ACT_JS = """(function(act){
  var f = document.querySelector('footer');
  if(!f) return false;
  var playing = !!f.querySelector('.cmd-icon-pause');
  if(act === 'play' && playing) return true;
  if(act === 'pause' && !playing) return true;
  var sel = act === 'next' ? '.cmd-icon-next'
          : act === 'prev' ? '.cmd-icon-pre'
          : '.cmd-icon-play, .cmd-icon-pause';
  var el = f.querySelector(sel);
  if(!el) return false;
  var p = el, up = 0;
  while(p && p.tagName !== 'BUTTON' && up < 5){ p = p.parentElement; up++; }
  (p || el).click();
  return true;
})"""


def _pids_of(exe_names) -> List[tuple]:
    """按可执行名找进程，返回 [(pid, 完整路径)]。不依赖 psutil。"""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    arr = (ctypes.c_ulong * 4096)()
    need = ctypes.c_ulong()
    if not psapi.EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(need)):
        return []
    count = need.value // ctypes.sizeof(ctypes.c_ulong)
    out: List[tuple] = []
    for i in range(count):
        pid = int(arr[i])
        if not pid:
            continue
        handle = k32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            continue
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = ctypes.c_ulong(1024)
            if k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                low = os.path.basename(buf.value).lower()
                if low in exe_names:
                    out.append((pid, buf.value))
        finally:
            k32.CloseHandle(handle)
    return out


def _kill_pid(pid: int) -> bool:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = k32.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
    if not handle:
        return False
    try:
        return bool(k32.TerminateProcess(handle, 1))
    finally:
        k32.CloseHandle(handle)


def _netease_hwnd() -> int:
    """网易云的主窗口：类名 OrpheusBrowserHost，找不到就退回标题里带「网易云音乐」的。"""
    try:
        u = ctypes.windll.user32
        hits = []
        proto = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _cb(hwnd, _lp):
            cls = ctypes.create_unicode_buffer(80)
            u.GetClassNameW(hwnd, cls, 80)
            if cls.value == "OrpheusBrowserHost":
                hits.append(hwnd)
                return False
            ttl = ctypes.create_unicode_buffer(160)
            u.GetWindowTextW(hwnd, ttl, 160)
            if "网易云音乐" in ttl.value and u.IsWindowVisible(hwnd):
                hits.append(hwnd)
                return False
            return True

        u.EnumWindows(proto(_cb), 0)
        return int(hits[0] or 0) if hits else 0
    except Exception:  # noqa: BLE001
        return 0


def _netease_win_hidden() -> bool:
    """它在托盘里 / 最小化 / 被挪到屏幕外，都算「用户没在用它」。"""
    hwnd = _netease_hwnd()
    if not hwnd:
        return True
    try:
        u = ctypes.windll.user32
        if u.IsIconic(hwnd):
            return True
        if not u.IsWindowVisible(hwnd):
            return True

        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        r = RECT()
        u.GetWindowRect(hwnd, ctypes.byref(r))
        return r.left <= -10000 or r.top <= -10000
    except Exception:  # noqa: BLE001
        return True


def _hide_netease_window() -> bool:
    """重启后把它缩回托盘，别把用户从全屏游戏里顶出来。"""
    hwnd = _netease_hwnd()
    if not hwnd:
        return False
    try:
        ctypes.windll.user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE，不激活
        return True
    except Exception:  # noqa: BLE001
        return False


class _WS:
    """够用就行的 WebSocket 客户端：只走明文 ws://，只收发文本帧。"""

    def __init__(self, url: str, timeout: float = 4.0) -> None:
        rest = url[5:] if url.startswith("ws://") else url
        hostport, _, path = rest.partition("/")
        path = "/" + path
        host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host, int(port or 80)), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = ("GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\n"
               "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
               "Sec-WebSocket-Version: 13\r\n\r\n" % (path, hostport, key))
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise IOError("握手失败")
            buf += chunk
        if b"101" not in buf.split(b"\r\n")[0]:
            raise IOError("握手被拒")
        self._buf = buf.split(b"\r\n\r\n", 1)[1]
        self._id = 0

    def _take(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise IOError("连接断开")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def _send(self, obj) -> None:
        data = json.dumps(obj).encode("utf-8")
        n = len(data)
        head = bytearray([0x81])
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head.append(0x80 | 126)
            head += struct.pack(">H", n)
        else:
            head.append(0x80 | 127)
            head += struct.pack(">Q", n)
        mask = os.urandom(4)
        head += mask
        self.sock.sendall(bytes(head) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _recv_text(self) -> str:
        while True:
            b1, b2 = self._take(2)
            op = b1 & 0x0F
            ln = b2 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self._take(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self._take(8))[0]
            if b2 & 0x80:
                mask = self._take(4)
                payload = bytes(c ^ mask[i % 4] for i, c in enumerate(self._take(ln)))
            else:
                payload = self._take(ln)
            if op == 9:
                self.sock.sendall(bytes([0x8A, 0x80]) + os.urandom(4))
                continue
            if op == 8:
                raise IOError("对端关闭")
            if op in (1, 2):
                return payload.decode("utf-8", "replace")

    def call(self, method: str, params=None, timeout: float = 4.0) -> dict:
        self._id += 1
        mid = self._id
        self._send({"id": mid, "method": method, "params": params or {}})
        self.sock.settimeout(timeout)
        while True:
            msg = json.loads(self._recv_text())
            if msg.get("id") != mid:
                continue
            if "error" in msg:
                raise IOError(str(msg["error"])[:200])
            return msg.get("result", {})

    def eval(self, expr: str, timeout: float = 4.0):
        res = self.call("Runtime.evaluate",
                        {"expression": expr, "returnByValue": True,
                         "awaitPromise": False, "userGesture": True},
                        timeout=timeout)
        if res.get("exceptionDetails"):
            raise IOError("脚本报错")
        return res.get("result", {}).get("value")

    def close(self) -> None:
        try:
            self.sock.close()
        except Exception:  # noqa: BLE001
            pass


class _NeteaseCDP:
    """连到网易云客户端内部的页面，读播放状态、点它的播放条按钮。"""

    def __init__(self) -> None:
        self.ws: Optional[_WS] = None
        self.port = 0
        self.last_try = 0.0
        self.state: Dict = {}
        self.err = ""
        self.lock = threading.RLock()   # 轮询线程和界面线程会同时用它，一条连接不能两个线程乱插

    # ---- 连接
    def _page(self, port: int) -> Optional[dict]:
        url = "http://127.0.0.1:%d/json/list" % port
        with urllib.request.urlopen(url, timeout=1.5) as resp:
            items = json.loads(resp.read().decode("utf-8", "replace"))
        if not isinstance(items, list):
            return None
        for p in items:
            if p.get("type") == "page" and "orpheus" in (p.get("url") or ""):
                return p
        return None

    def connect(self) -> bool:
        with self.lock:
            self.last_try = time.time()
            self.close()
            for port in _NETEASE_PORTS:
                try:
                    page = self._page(port)
                except Exception:  # noqa: BLE001
                    continue
                if not page:
                    continue
                url = page.get("webSocketDebuggerUrl") or ""
                if not url:
                    continue
                try:
                    self.ws = _WS(url, timeout=3.0)
                    self.port = port
                    return True
                except Exception as exc:  # noqa: BLE001
                    self.err = str(exc)[:120]
                    self.ws = None
            return False

    def close(self) -> None:
        with self.lock:
            if self.ws is not None:
                self.ws.close()
            self.ws = None
            self.port = 0
            self.state = {}

    # ---- 读
    def poll(self) -> Dict:
        with self.lock:
            if self.ws is None:
                return {}
            try:
                snap = self.ws.eval(_NETEASE_STATE_JS, timeout=3.0)
            except Exception:  # noqa: BLE001
                self.close()
                return {}
        if not isinstance(snap, dict):
            self.close()
            return {}
        self.state = snap
        return snap

    # ---- 控
    def act(self, action: str) -> bool:
        js = "(%s)(%s)" % (_NETEASE_ACT_JS, json.dumps(action))
        with self.lock:
            if self.ws is None:
                return False
            try:
                return bool(self.ws.eval(js, timeout=3.0))
            except Exception:  # noqa: BLE001
                self.close()
                return False


def _big_cover(url: str) -> str:
    """网易云的封面是 40x40 缩略图，换成能看清的尺寸。"""
    if not url:
        return ""
    if "music.126.net" in url:
        return re.sub(r"\?.*$", "?param=300y300", url)
    return url


def friendly_app(app_id: str) -> str:
    """把 SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify 这类 id 抹成好认的名字。"""
    if not app_id:
        return "系统"
    low = app_id.lower()
    for k, v in _APP_NAMES.items():
        if k in low:
            return v
    tail = app_id.split("!")[-1].strip()
    if tail:
        return tail
    return app_id.split(".")[-1]


# 这些进程本来就放音乐，标题里没有「歌名 - 歌手」也认它。
# 名单的权威定义在 core/music_sources.py，这里只留一个由它算出来的元组，
# 给「窗口标题能不能当歌名用」这类判断当兜底（不改设置也不影响它）。
_MUSIC_EXES = (
    "cloudmusic", "qqmusic", "kugou", "kwmusic", "kwservice", "kuwo", "spotify",
    "foobar", "potplayer", "vlc", "musicbee", "zunemusic", "aimp", "groove",
)

# 音频会话挂在伴生进程上、窗口标题留在主进程里的客户端：伴生 exe → 主 exe 片段
# 酷我 9.6 就是这样：出声的是 KwService.exe，标题「歌名-歌手-酷我音乐」在 kwmusic.exe
_WINDOW_ALIAS = {
    "kwservice.exe": "kwmusic",
    "kwservice": "kwmusic",
}

# 独占互斥只看名单："这个来源算不算在放音乐"。
# 名单在 core/music_sources.py，一条记录一个开关，用户在设置 → 音乐里勾。
# 这里留一个默认状态下的片段表，供日志与老自检引用；判定本身一律走名单。
_EXCLUSIVE_EXES = ms.exe_patterns()


def _is_music_source(src: Dict, saved: Optional[Dict] = None) -> bool:
    """这个源算不算"在放音乐"。

    B站、抖音、浏览器、Oopz 这些也会往系统上报媒体会话或者出声，它们不是
    音乐播放器。名单里没有的来源一律按"不是音乐"处理 —— 新装的软件最坏
    只是没被管，不会出现"正看着视频被暂停"。

    判断结果决定三件事：能不能参与独占互斥、能不能抢主角、要不要进音乐卡片。

    `saved` 是用户在设置里改过的开关（key → 是否算音乐），缺省取出厂默认。
    """
    if not src:
        return False
    if src.get("kind") in ("builtin", "netease"):
        return True
    tag = "%s %s" % (src.get("appid") or "", src.get("app") or "")
    return ms.is_music(tag, saved)


_K32 = ctypes.WinDLL("kernel32", use_last_error=True)
_K32.OpenProcess.argtypes = [_wt.DWORD, _wt.BOOL, _wt.DWORD]
_K32.OpenProcess.restype = _wt.HANDLE
_K32.QueryFullProcessImageNameW.argtypes = [
    _wt.HANDLE, _wt.DWORD, _wt.LPWSTR, ctypes.POINTER(_wt.DWORD)]
_K32.QueryFullProcessImageNameW.restype = _wt.BOOL
_K32.CloseHandle.argtypes = [_wt.HANDLE]
_K32.CloseHandle.restype = _wt.BOOL


def _exe_name(pid: int) -> str:
    """pid → 小写 exe 名（带扩展名）；拿不到就空串。"""
    k32 = _K32
    h = k32.OpenProcess(0x1000, False, int(pid))  # QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(520)
        size = _wt.DWORD(520)
        if not k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return ""
        return buf.value.rsplit("\\", 1)[-1].lower()
    finally:
        k32.CloseHandle(h)


def _exe_stems(app_id: str) -> List[str]:
    """从 AUMID 里猜可执行名（可能有多个候选），用于和音频会话对上号。"""
    low = (app_id or "").lower()
    out = [k for k in _APP_NAMES if k in low]
    for pkg, extra in _PKG_EXTRA_EXE.items():
        if pkg in low:
            out.extend(x for x in extra if x not in out)
    return out


def _seconds(span) -> float:
    """TimeSpan（pywinrt 里是 timedelta）→ 秒。"""
    if span is None:
        return 0.0
    try:
        return max(0.0, span.total_seconds())
    except AttributeError:
        return max(0.0, float(span) / 10_000_000.0)


def _blank(sid: str = "") -> Dict:
    return {
        "sid": sid,
        "kind": "",
        "app": "",
        "appid": "",
        "title": "",
        "artist": "",
        "album": "",
        "playing": False,
        "pos": 0.0,
        "dur": 0.0,
        "cover": None,
        "can_play": False,
        "can_next": False,
        "can_prev": False,
        "can_seek": False,
        "peak": 0.0,
        "controllable": False,
        "pid": 0,
        "pct": -1.0,      # 只有拿得到播放进度的源才填，0~1；-1 表示不知道
    }


# --------------------------------------------------------------------------- #
# 窗口标题：兜底源靠它拿歌名
# --------------------------------------------------------------------------- #
class _Windows:
    """枚举顶层窗口，按 pid 收集标题；结果缓存一小会儿。"""

    def __init__(self) -> None:
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._titles: Dict[int, List[str]] = {}
        self._at = 0.0

    def by_pid(self) -> Dict[int, List[str]]:
        now = time.time()
        if now - self._at < 2.0:
            return self._titles
        self._at = now
        got: Dict[int, List[str]] = {}
        user32 = self._user32

        @ctypes.WINFUNCTYPE(_wt.BOOL, _wt.HWND, _wt.LPARAM)
        def cb(hwnd, _lp):
            # 不看 IsWindowVisible：网易云最小化到托盘以后主窗口是隐藏的，
            # 但标题里的「歌名 - 歌手」照样能读，那才是我们要的。
            cls = ctypes.create_unicode_buffer(160)
            user32.GetClassNameW(hwnd, cls, 160)
            if cls.value in _BAD_CLASSES:
                return True
            n = user32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 2)
            user32.GetWindowTextW(hwnd, buf, n + 2)
            text = (buf.value or "").strip()
            if not text or text in _TITLE_NOISE:
                return True
            if text.startswith(_TITLE_SKIP_PREFIX):
                return True
            if "Default IME" in text or "MSCTFIME" in text:
                return True
            pid = _wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            got.setdefault(pid.value, []).append(text)
            return True

        try:
            user32.EnumWindows(cb, 0)
        except Exception:  # noqa: BLE001
            pass
        self._titles = got
        return got

    def _alias_texts(self, pid: int) -> List[str]:
        """伴生进程拿不到标题时，去主进程的窗口里借（酷我 KwService → kwmusic）。"""
        target = _WINDOW_ALIAS.get(_exe_name(pid))
        if not target:
            return []
        out: List[str] = []
        for pid2, ts in self.by_pid().items():
            if pid2 == pid or not ts:
                continue
            if target in _exe_name(pid2):
                out.extend(ts)
        return out

    def song_of(self, pid: int):
        """从窗口标题里挑「歌名 - 歌手」那条。

        能拆出歌手的那条优先于只是「看着像标题」的那条：酷我同时挂着
        「KwWPMGR」「GDI+ Window (kwmusic.exe)」「偏爱-张芸京-酷我音乐」几条，
        只按长度挑会挑到中间那串，歌名和歌手全丢。
        """
        best = None
        best_key = (-1, -1)
        texts = list(self.by_pid().get(pid, []))
        alias = self._alias_texts(pid)
        if alias:
            texts.extend(alias)
        for text in texts:
            if " - " in text:
                left, right = text.rsplit(" - ", 1)
                left, right = left.strip(), right.strip()
                if not left or len(left) > 90:
                    continue
                cand = (left, right)
            else:
                cand = self._tight_title(text)
                if cand is None and 0 < len(text) <= 90:
                    cand = (text, "")
            if not cand:
                continue
            key = (1 if cand[1] else 0, len(cand[0]))
            if key > best_key:
                best, best_key = cand, key
        return best

    @staticmethod
    def _tight_title(text: str):
        """「偏爱-张芸京-酷我音乐」→（偏爱, 张芸京）。

        酷我这类标题三截之间不带空格，只认末尾是客户端名（含「音乐」）的形状，
        别的标题照旧整条当歌名，不乱拆。
        """
        if "-" not in text:
            return None
        parts = [p.strip() for p in text.split("-")]
        if len(parts) < 3 or "音乐" not in parts[-1]:
            return None
        name = parts[0]
        if not name or len(name) > 90:
            return None
        return (name, parts[1])


# --------------------------------------------------------------------------- #
# 音频峰值：判断「谁在出声」
# --------------------------------------------------------------------------- #
def _warm_uia() -> None:
    """后台把 UIA 通道先热起来，别让用户第一次按键等好几秒。"""
    try:
        from . import uia_press

        uia_press.warm()
    except Exception:  # noqa: BLE001
        log.debug("预热 UIA 失败", exc_info=True)


def _press_proc(pid: int, action: str) -> None:
    """按那种「不告诉系统、也不理媒体键」的客户端。

    先摸它窗口上那颗按钮（酷狗实测只有这条路有效），摸不到再退系统媒体键。
    """
    if action not in ("toggle", "play", "pause", "next", "prev"):
        return
    try:
        from . import uia_press

        if uia_press.press(pid, action):
            return
    except Exception:  # noqa: BLE001
        log.debug("UIA 按按钮没走通", exc_info=True)
    try:
        from .input_send import media_key

        media_key(action)
    except Exception:  # noqa: BLE001
        log.debug("系统媒体键也没发出去", exc_info=True)


def _peaks() -> List[tuple]:
    """[(pid, 进程名, 峰值)]，只列有声的会话。"""
    if not HAVE_AUDIO:
        return []
    out = []
    try:
        for s in AudioUtilities.GetAllSessions():
            proc = getattr(s, "Process", None)
            if proc is None:
                continue
            try:
                peak = float(s._ctl.QueryInterface(IAudioMeterInformation).GetPeakValue())
            except Exception:  # noqa: BLE001
                continue
            try:
                pid = int(proc.pid)
            except Exception:  # noqa: BLE001
                pid = 0
            try:
                name = proc.name() or ""
            except Exception:  # noqa: BLE001
                name = ""
            out.append((pid, name, max(0.0, min(1.0, peak))))
    except Exception:  # noqa: BLE001
        pass
    return out


# --------------------------------------------------------------------------- #
# 中枢
# --------------------------------------------------------------------------- #
class Hub(QtCore.QObject):
    """合并 SMTC / 进程兜底 / 内置播放器，挑出当前该伺候的那个源。"""

    sources_changed = QtCore.Signal(list)
    active_changed = QtCore.Signal(dict)
    changed = QtCore.Signal(dict)  # 兼容旧 Watcher：只发当前源
    netease_hint = QtCore.Signal(str)  # 网易云在放但没接通，提示去接管（一次）

    _builtin_cmd = QtCore.Signal(str, object)

    def __init__(self, player=None, cfg=None, parent=None) -> None:
        super().__init__(parent)
        self.available = HAVE_SMTC
        self.reason = _IMPORT_ERR
        self.audio_available = HAVE_AUDIO
        self.player = player
        self.cfg = cfg

        self._lock = threading.Lock()
        self._smtc: Dict[str, Dict] = {}
        self._sessions: Dict[str, object] = {}
        self._covers: Dict[str, tuple] = {}
        self._cover_job: Dict[str, bool] = {}
        self._windows = _Windows()

        self._sources: List[Dict] = []
        self._active: Dict = {}
        self._active_sid = ""
        self._sig = None
        self._quiet: Dict[int, int] = {}
        self._true_peak: Dict[int, float] = {}

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._t_smtc: Optional[threading.Thread] = None
        self._t_merge: Optional[threading.Thread] = None
        self._t_cdp: Optional[threading.Thread] = None
        self._ncdp = _NeteaseCDP()
        self._netease: Dict = {}
        self._last_pick: Dict = {}
        self._hinted = False
        self._stop = False
        self._excl_sid = ""
        self._started_at = 0.0
        # 自动接管：盯网易云的出声，连续几轮都在响才动手，免得刚切歌的空档误判
        self._netease_peak = 0.0
        self._auto_hits = 0
        self._auto_tries = 0
        self._taking_over = False

        self._builtin_cmd.connect(self._on_builtin_cmd)

    # ---------------------------------------------------------------- 生命周期
    def start(self) -> None:
        if self._stop is False and (self._t_merge or self._t_smtc):
            return
        self._stop = False
        self._started_at = time.time()
        if HAVE_SMTC:
            self._t_smtc = threading.Thread(target=self._run_smtc, name="hub-smtc", daemon=True)
            self._t_smtc.start()
        self._t_cdp = threading.Thread(target=self._run_netease, name="hub-netease", daemon=True)
        self._t_cdp.start()
        self._t_merge = threading.Thread(target=self._run_merge, name="hub-merge", daemon=True)
        self._t_merge.start()
        # 预热按按钮那条通道：第一次要用 UIAutomationCore 生成类型库，几秒钟，
        # 放在后台做完，用户第一次点手机上的键就不用等
        threading.Thread(target=_warm_uia, name="hub-uia", daemon=True).start()

    def stop(self) -> None:
        self._stop = True
        self._loop = None

    # ---------------------------------------------------------------- SMTC 线程
    def _run_smtc(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._poll_smtc())
        except Exception:  # noqa: BLE001
            log.exception("媒体会话轮询退出")
        finally:
            try:
                loop.close()
            except Exception:  # noqa: BLE001
                pass
            self._loop = None

    async def _poll_smtc(self) -> None:
        mgr = None
        while not self._stop:
            try:
                if mgr is None:
                    mgr = await _Manager.request_async()
                await asyncio.wait_for(self._collect(mgr), timeout=6.0)
            except asyncio.TimeoutError:
                log.info("媒体会话读取超时，重建管理器")
                mgr = None
            except Exception:  # noqa: BLE001
                mgr = None
            await asyncio.sleep(1.0)

    async def _collect(self, mgr) -> None:
        try:
            sessions = list(mgr.get_sessions())
        except Exception:  # noqa: BLE001
            sessions = []
        seen = set()
        for s in sessions:
            try:
                appid = (s.source_app_user_model_id or "").strip()
            except Exception:  # noqa: BLE001
                continue
            sid = "smtc:" + (appid or "unknown")
            if sid in seen:
                sid = sid + "#" + str(len(seen))
            seen.add(sid)

            src = _blank(sid)
            src["kind"] = "smtc"
            src["appid"] = appid
            src["app"] = friendly_app(appid)
            src["controllable"] = True
            try:
                info = s.get_playback_info()
                ctl = info.controls
                src["can_play"] = bool(getattr(ctl, "is_play_enabled", False)
                                       or getattr(ctl, "is_pause_enabled", False))
                src["can_next"] = bool(getattr(ctl, "is_next_enabled", False))
                src["can_prev"] = bool(getattr(ctl, "is_previous_enabled", False))
                src["can_seek"] = bool(getattr(ctl, "is_playback_position_enabled", False))
                src["playing"] = int(info.playback_status) == 4  # PLAYING
            except Exception:  # noqa: BLE001
                pass

            try:
                props = await s.try_get_media_properties_async()
                src["title"] = (props.title or "").strip()
                src["artist"] = (props.artist or "").strip()
                src["album"] = (props.album_title or "").strip()
                key = (src["title"], src["artist"])
                cached = self._covers.get(sid)
                if cached and cached[0] == key:
                    src["cover"] = cached[1]
                elif not self._cover_job.get(sid):
                    self._cover_job[sid] = True
                    try:
                        data = await self._cover_bytes(props.thumbnail)
                        self._covers[sid] = (key, data)
                        src["cover"] = data
                    except Exception:  # noqa: BLE001
                        self._covers[sid] = (key, None)
                    finally:
                        self._cover_job[sid] = False
            except Exception:  # noqa: BLE001
                pass

            try:
                tl = s.get_timeline_properties()
                src["pos"] = _seconds(tl.position)
                src["dur"] = _seconds(tl.end_time)
            except Exception:  # noqa: BLE001
                pass

            with self._lock:
                self._smtc[sid] = src
                self._sessions[sid] = s
        with self._lock:
            for gone in [k for k in self._smtc if k not in seen]:
                self._smtc.pop(gone, None)
                self._sessions.pop(gone, None)
                self._covers.pop(gone, None)

    async def _cover_bytes(self, ref) -> Optional[bytes]:
        if ref is None or DataReader is None:
            return None
        stream = await ref.open_read_async()
        size = int(stream.size)
        if size <= 0 or size > 4_000_000:
            return None
        buf = await stream.read_async(size, 0)  # 0 = InputStreamOptions.NONE
        reader = DataReader.from_buffer(buf)
        return bytes(reader.read_buffer(int(buf.length)))

    # ---------------------------------------------------------------- 合并线程
    # ---------------------------------------------------------------- 网易云线程
    def _run_netease(self) -> None:
        """网易云不往系统上报，只能连它自己的调试端口读状态、点按钮。"""
        while not self._stop:
            try:
                if self._ncdp.ws is None:
                    procs = _pids_of(_NETEASE_PROCS)
                    if procs and time.time() - self._ncdp.last_try > 4.0:
                        self._ncdp.connect()
                    if self._ncdp.ws is None:
                        self._maybe_auto_takeover(bool(procs))
                        # 只在真的在放歌时提一句。光开着客户端不打扰；
                        # 接管会杀掉重启客户端，所以要说清代价，让用户自己决定。
                        if not self._hinted and self._netease_peak >= 0.02 \
                                and time.time() - self._started_at > 8 \
                                and procs and not self._auto_on():
                            self._hinted = True
                            self._emit_hint("网易云在放歌 · 接管会重启客户端，"
                                            "需要的话去设置 → 音乐点「立即接管」")
                else:
                    snap = self._ncdp.poll()
                    self._netease = snap or {}
                    self._auto_hits = 0
            except Exception:  # noqa: BLE001
                self._ncdp.close()
            time.sleep(0.7)

    def _emit_hint(self, text: str) -> None:
        try:
            self.netease_hint.emit(text)
        except Exception:  # noqa: BLE001
            pass

    def _auto_on(self) -> bool:
        """设置 → 音乐 → 自动接管网易云。默认关：接管要重启客户端。"""
        cfg = self.cfg
        if cfg is None:
            return False
        try:
            val = getattr(cfg, "netease_auto", None)
            if val is None and hasattr(cfg, "get"):
                val = cfg.get("netease_auto", False)
            return bool(val)
        except Exception:  # noqa: BLE001
            return False

    def _maybe_auto_takeover(self, has_proc: bool) -> None:
        """检测到网易云在放歌就自己重启一次接上去，用户不用点按钮。

        判定看两点：进程在、音量峰值连续 4 轮（约 3 秒）都在响。
        接管必然要杀掉重启它，所以试两次还不成就收手，别再反复折腾。
        """
        if self._taking_over or not self._auto_on() or self._auto_tries >= 2:
            self._auto_hits = 0
            return
        if not has_proc or self._netease_peak < 0.02:
            self._auto_hits = 0
            return
        if time.time() - self._started_at < 6.0:  # 刚开机别抢在用户前面动手
            return
        self._auto_hits += 1
        if self._auto_hits < 4:
            return
        self._auto_hits = 0
        self._auto_tries += 1
        self._taking_over = True
        try:
            self._emit_hint("检测到网易云在放歌，正在接管…")
            ok = self.netease_takeover()
            if ok:
                self._emit_hint("网易云已接管，灵动岛和悬浮条能直控了")
            elif self._auto_tries >= 2:
                self._emit_hint("网易云两次都没接通，到设置 → 音乐里手动接管一次")
        except Exception:  # noqa: BLE001
            log.exception("自动接管网易云失败")
        finally:
            self._taking_over = False

    def reset_auto_takeover(self) -> None:
        """用户手动接管过一次，或者改过设置，就重新给自动接管两次机会。"""
        self._auto_tries = 0
        self._auto_hits = 0

    # ---------------------------------------------------------------- 网易云对外
    def netease_status(self) -> Dict:
        """给界面用：连上没、要不要先把网易云重启一次。"""
        running = bool(_pids_of(_NETEASE_PROCS))
        return {
            "running": running,
            "connected": self._ncdp.ws is not None,
            "port": self._ncdp.port,
            "need_takeover": bool(running and self._ncdp.ws is None),
            "state": dict(self._netease),
        }

    def netease_takeover(self) -> bool:
        """把网易云关掉，带上调试端口重新拉起来，再接着放。

        它自己关掉了系统媒体会话，除此之外没有别的办法按动它。
        用户看得见的就是客户端闪一下、从头接上刚才那首。
        """
        procs = _pids_of(_NETEASE_PROCS)
        if not procs:
            return False
        exe = procs[0][1]
        # 接管之前 self._netease 一定是空的（触发接管的前提就是没连上），
        # 所以只看它永远是 False，续播那句永远不执行。补上峰值：既然是因为
        # 听到声音才来接管，重启后就该接着放。
        was_playing = bool((self._netease or {}).get("playing")) or self._netease_peak >= 0.02
        # 它刚才要是缩在托盘里，重启后还得缩回去，不能把用户从全屏游戏里顶出来
        was_hidden = _netease_win_hidden()
        for pid, _ in procs:
            _kill_pid(pid)
        self._ncdp.close()
        self._netease = {}
        time.sleep(1.2)
        try:
            subprocess.Popen([exe, "--remote-debugging-port=%d" % _NETEASE_PORTS[0]],
                             close_fds=True, creationflags=0x00000008)
        except Exception:  # noqa: BLE001
            log.exception("拉起网易云失败")
            return False
        for _ in range(22):
            time.sleep(0.6)
            if self._ncdp.connect():
                break
        if self._ncdp.ws is None:
            log.info("网易云起来了但连不上调试端口 %s", _NETEASE_PORTS[0])
            return False
        # 窗口藏着的时候它不渲染界面（#root 一直是空的），所以这会儿先让它露着，
        # 等真的能读到播放条了再缩回去，不然接上了也按不动
        snap: Dict = {}
        deadline = time.time() + 26.0
        while time.time() < deadline:
            if self._ncdp.ws is None and not self._ncdp.connect():
                time.sleep(0.6)
                continue
            snap = self._ncdp.poll() or {}
            if snap:
                break
            time.sleep(0.6)
        self._netease = snap
        if snap and not snap.get("playing") and was_playing:
            # 刚起来的客户端界面上播放键可能还没挂上，act() 会空点。play 是幂等
            # 的（已经在放就直接返回 true），多点几次不会把正在放的停掉。
            for _ in range(6):
                if snap.get("hasPlay") and self._ncdp.act("play"):
                    break
                time.sleep(0.6)
                snap = self._ncdp.poll() or snap
                if snap.get("playing"):
                    break
        if was_hidden:
            # 界面就绪了，把它缩回托盘，别把用户从全屏游戏里顶出来
            for _ in range(12):
                _hide_netease_window()
                time.sleep(0.35)
                if _netease_win_hidden():
                    break
            guard = time.time() + 9.0
            while time.time() < guard:
                if not _netease_win_hidden():
                    _hide_netease_window()
                time.sleep(0.4)
        self._auto_tries = 0
        log.info("网易云已接管，调试端口 %d", self._ncdp.port)
        return True

    def _run_merge(self) -> None:
        try:
            import comtypes

            try:
                comtypes.CoInitialize()
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001
            pass
        while not self._stop:
            try:
                self._merge_once()
            except Exception:  # noqa: BLE001
                log.exception("合并音乐源失败")
            time.sleep(0.8)

    def _merge_once(self) -> None:
        with self._lock:
            smtc = [dict(s) for s in self._smtc.values()]
        peaks = _peaks()
        peak_by_pid: Dict[int, float] = {}
        names: Dict[int, str] = {}
        for pid, name, peak in peaks:
            peak_by_pid[pid] = max(peak_by_pid.get(pid, 0.0), peak)
            names[pid] = name

        # SMTC 源：把 AUMID 对到音频会话上，拿它真实的音量
        matched_pids = set()
        for src in smtc:
            stems = _exe_stems(src["appid"])
            best_pid, best_peak = 0, 0.0
            for pid, name, peak in peaks:
                low = (name or "").lower()
                if not any(st and st in low for st in stems):
                    continue
                if peak > best_peak or best_pid == 0:
                    best_pid, best_peak = pid, peak
            if best_pid:
                matched_pids.add(best_pid)
                src["pid"] = best_pid
                src["peak"] = best_peak
            elif src["playing"]:
                # 对不上进程也留一口气，但别拿假音量去抢真实出声的
                src["peak"] = 0.0

        # 网易云：连上调试端口就当「可控」，同一时间别再把它算成只能看的 proc 源
        netease_src: Optional[Dict] = None
        netease_pid = 0
        nstate = dict(self._netease or {})
        # 没接通的时候也得知道它在不在出声：自动接管就靠这个峰值判断
        if self._ncdp.ws is None:
            cur = 0.0
            for pid, name, peak in peaks:
                if "cloudmusic" in (name or "").lower():
                    cur = max(cur, peak)
            self._netease_peak = cur if cur > 0.004 else 0.0
        else:
            self._netease_peak = 0.0
        if self._ncdp.ws is not None and nstate:
            for pid, name, peak in peaks:
                if "cloudmusic" not in (name or "").lower():
                    continue
                netease_pid = pid
                src = _blank("netease:cdp")
                src["kind"] = "netease"
                src["app"] = "网易云音乐"
                src["appid"] = name
                src["pid"] = pid
                src["peak"] = peak
                src["playing"] = bool(nstate.get("playing"))
                song = self._windows.song_of(pid)
                if song:
                    src["title"], src["artist"] = song
                if not src["title"]:
                    src["title"] = str(nstate.get("text") or "").strip()
                pct = float(nstate.get("pct", -1) or -1)
                src["pct"] = pct if pct >= 0 else -1.0
                src["cover_url"] = _big_cover(nstate.get("cover") or "")
                src["controllable"] = True
                src["can_play"] = True
                src["can_next"] = bool(nstate.get("hasNext", True))
                src["can_prev"] = bool(nstate.get("hasPrev", True))
                src["can_seek"] = False
                netease_src = src
                break

        # 进程兜底：在出声、但系统里没有对应会话的客户端
        proc_srcs: List[Dict] = []
        my_pid = os.getpid()
        smtc_titles = {(s["title"], s["artist"]) for s in smtc if s["title"]}
        for pid, name, peak in peaks:
            if pid == netease_pid:
                continue
            if peak <= 0.002:
                self._quiet[pid] = self._quiet.get(pid, 0) + 1
            else:
                self._quiet[pid] = 0
            stem = (name or "").lower().rsplit(".", 1)[0]
            if not stem or pid == my_pid:  # 燧镜自己出声归 builtin
                continue
            if pid in matched_pids:
                continue
            if any(stem in (s["appid"] or "").lower() for s in smtc):
                continue
            if self._quiet.get(pid, 0) >= 2 and peak <= 0.002:
                continue

            song = self._windows.song_of(pid)
            if song and song in smtc_titles:
                continue  # 同一条歌已经有系统会话了，别报两遍
            # 兜底源得「像首歌」：要么标题是「歌名 - 歌手」，要么本来就是音乐播放器。
            # 否则语音开黑、游戏语音这些也一直在出声，会被误认成在放音乐。
            known = any(k in stem for k in _MUSIC_EXES)
            if not (known or (song and song[1])):
                continue
            if song is None and peak <= 0.002:
                continue
            sid = "proc:%d" % pid
            src = _blank(sid)
            src["kind"] = "proc"
            src["appid"] = name
            src["app"] = friendly_app(name)
            src["pid"] = pid
            src["peak"] = peak
            src["playing"] = peak > 0.002
            # 系统媒体键能按到它：播放暂停 / 上一首 / 下一首，进度条没有
            src["controllable"] = True
            src["can_play"] = True
            src["can_next"] = True
            src["can_prev"] = True
            src["can_seek"] = False
            if song:
                src["title"], src["artist"] = song
            proc_srcs.append(src)

        # 内置播放器
        builtin = self._builtin_source(my_pid, peak_by_pid.get(my_pid, 0.0))

        all_srcs = smtc + proc_srcs + ([netease_src] if netease_src else []) \
            + ([builtin] if builtin else [])
        all_srcs.sort(key=lambda s: (not s["playing"], -float(s.get("peak") or 0.0)))

        music_on = self._music_on()
        act = self._pick(all_srcs, music_on)
        if not act:
            # 刚暂停时别立刻从岛上撤掉，留着好按回来；真关了播放器就自然消失。
            # 兜底同样只认音乐源，不然非音乐的源会借这条路回到岛上。
            last = self._last_pick
            if last and last.get("sid") and _is_music_source(last, music_on):
                for s in all_srcs:
                    if s["sid"] == last["sid"]:
                        act = s
                        break
        if act.get("sid"):
            self._last_pick = dict(act)
        self._sources = all_srcs
        self._active = act
        self._discover_sources(all_srcs, music_on)

        self._enforce_exclusive(all_srcs, act)

        prev_sid = self._active_sid
        self._active_sid = act.get("sid", "") if act else ""
        if prev_sid != self._active_sid:
            log.info("正在播放切到：%s", (act or {}).get("app", "无"))

        # 结构没变就别刷列表（进度每秒在动，只走 active_changed）
        sig = tuple(
            (s["sid"], s["playing"], s["title"], s["artist"], s["controllable"],
             bool(s.get("cover")))
            for s in all_srcs
        )
        try:
            if sig != self._sig:
                self._sig = sig
                self.sources_changed.emit([dict(s) for s in all_srcs])
            self.active_changed.emit(dict(act) if act else {})
            self.changed.emit(dict(act) if act else _blank())
        except Exception:  # noqa: BLE001
            pass

    def _builtin_source(self, my_pid: int, peak: float) -> Optional[Dict]:
        pl = self.player
        if pl is None:
            return None
        try:
            st = pl.state()
        except Exception:  # noqa: BLE001
            return None
        track = st.get("track") or {}
        if not track or not (track.get("name") or track.get("id")):
            return None
        src = _blank("builtin")
        src["kind"] = "builtin"
        src["app"] = "燧镜"
        src["appid"] = "flint-mirror"
        src["title"] = str(track.get("name") or "")
        src["artist"] = str(track.get("artist") or "")
        src["album"] = str(track.get("album") or "")
        src["pos"] = float(st.get("pos") or 0.0) / 1000.0
        src["dur"] = float(st.get("dur") or 0.0) / 1000.0
        src["playing"] = bool(st.get("playing"))
        src["peak"] = peak
        src["pid"] = my_pid
        src["controllable"] = True
        src["can_play"] = True
        src["can_next"] = bool(st.get("total", 0) > 1)
        src["can_prev"] = bool(st.get("total", 0) > 1)
        src["can_seek"] = True
        cover = getattr(pl, "cover_bytes", None)
        if callable(cover):
            try:
                src["cover"] = cover()
            except Exception:  # noqa: BLE001
                pass
        return src

    @staticmethod
    def _pick(sources: List[Dict], saved: Optional[Dict] = None) -> Dict:
        """谁当主角。

        音乐优先：有音乐在放就轮不到视频当主角。以前只看音量峰值，B站 一出声
        峰值最高就成了"正在播放：某视频"，灵巧岛和手机卡片全跟着错。

        名单外的来源不进候选。以前"算不算音乐"只当排序权重，max() 总要挑出一个，
        于是玩游戏时 javaw.exe 一出声，灵动岛就显示"Minecraft* 26.3"。
        """
        playing = [s for s in sources if s["playing"]]
        if not playing:
            return {}
        music = [s for s in playing if _is_music_source(s, saved)]
        if not music:
            return {}
        return max(music, key=lambda s: (
            float(s.get("peak") or 0.0),
            1 if s["kind"] == "builtin" else 0,
        ))

    # ---------------------------------------------------------------- 互斥
    def _music_on(self) -> Dict[str, bool]:
        """用户在设置 → 音乐里改过的来源开关（key → 算不算音乐）。"""
        cfg = self.cfg
        if cfg is None:
            return {}
        try:
            val = getattr(cfg, "music_source_on", None)
            if val is None and hasattr(cfg, "get"):
                val = cfg.get("music_source_on", {})
            return dict(val or {})
        except Exception:  # noqa: BLE001
            return {}

    def _discover_sources(self, sources: List[Dict], music_on: Dict) -> None:
        """把系统里出现、名单里没有的来源记进配置，给设置页的「未分类」用。

        只在真的有新条目时才写盘 —— 这个方法每秒被调一次（# 注：轮询间隔）。
        没新增就什么都不做，count / last 的更新留着下次有新条目时一起落盘。
        """
        cfg = self.cfg
        seen = getattr(cfg, "music_source_seen", None) if cfg is not None else None
        if not isinstance(seen, dict):
            return
        try:
            added = ms.discover(sources, seen, music_on)
        except Exception:  # noqa: BLE001
            return
        if not added:
            return
        log.info("播放来源：新发现 %d 个未分类客户端（共 %d 个）", added, len(seen))
        saver = getattr(cfg, "save", None)
        if callable(saver):
            try:
                saver()
            except Exception:  # noqa: BLE001
                pass

    def _exclusive_on(self) -> bool:
        cfg = self.cfg
        if cfg is None:
            return False
        try:
            val = getattr(cfg, "music_exclusive", None)
            if val is None and hasattr(cfg, "get"):
                val = cfg.get("music_exclusive", False)
            return bool(val)
        except Exception:  # noqa: BLE001
            return False

    def _exclusive_mode(self) -> str:
        """app = 以音乐软件为主（软件出声就把燧镜按停）；flint = 以燧镜为主。"""
        cfg = self.cfg
        if cfg is None:
            return "app"
        try:
            val = getattr(cfg, "music_exclusive_mode", None)
            if val is None and hasattr(cfg, "get"):
                val = cfg.get("music_exclusive_mode", "app")
            val = str(val or "app").strip().lower()
            return val if val in ("app", "flint") else "app"
        except Exception:  # noqa: BLE001
            return "app"

    def _enforce_exclusive(self, sources: List[Dict], act: Dict) -> None:
        """独占：以谁为主，谁出声的时候就把另一方按停。

        app   - 音乐软件为主：外部播放器一出声，燧镜内置的停
        flint - 燧镜为主：燧镜内置一出声，外部播放器停
        """
        if not self._exclusive_on() or not act or not act.get("playing"):
            self._excl_sid = ""
            return
        music_on = self._music_on()
        # 主角本身不是音乐（在放视频、开着浏览器、语音软件在响），谁也别停。
        # 以前这里不看类型，B站视频一出声就被当成"当前音乐"，别的源跟着遭殃。
        if not _is_music_source(act, music_on):
            self._excl_sid = act.get("sid", "")
            return
        builtin = act.get("kind") == "builtin"
        if self._exclusive_mode() == "flint":
            if not builtin:  # 以燧镜为主，外部软件出声不管它
                self._excl_sid = act.get("sid", "")
                return
        elif builtin:  # 以音乐软件为主，燧镜自己出声不抢
            self._excl_sid = act.get("sid", "")
            return
        if self._excl_sid == act.get("sid"):
            return
        self._excl_sid = act.get("sid", "")
        for s in sources:
            if s.get("sid") == act.get("sid"):
                continue
            if not s.get("playing") or not s.get("controllable"):
                continue
            # 不是音乐的源不碰：视频客户端、浏览器、语音软件一律放过
            if not _is_music_source(s, music_on):
                continue
            if s.get("kind") in ("smtc", "builtin", "netease"):
                log.info("互斥：暂停 %s", s.get("app"))
                self.control(s["sid"], "pause")

    # ---------------------------------------------------------------- 读
    def sources(self) -> List[Dict]:
        return [dict(s) for s in self._sources]

    def active(self) -> Dict:
        return dict(self._active) if self._active else {}

    # ---------------------------------------------------------------- 控
    def control(self, sid: str, action: str, arg=None) -> bool:
        if not sid:
            return False
        if sid == "builtin" or sid.startswith("builtin"):
            self._builtin_cmd.emit(action, arg)
            return True
        if sid.startswith("netease:"):
            return self._netease_act(action)
        if sid.startswith("proc:"):
            # 兜底源：这类客户端不往系统上报会话，也不理系统媒体键（实测酷狗两者都不行），
            # 只能摸到它窗口上那颗按钮去按。UIA 走后台线程，别把界面卡住。
            try:
                pid = int(sid.split(":", 1)[1])
            except Exception:  # noqa: BLE001
                return False
            threading.Thread(target=_press_proc, args=(pid, action), daemon=True).start()
            return True
        loop = self._loop
        if loop is None or loop.is_closed():
            return False
        try:
            asyncio.run_coroutine_threadsafe(self._do_control(sid, action, arg), loop)
            return True
        except Exception:  # noqa: BLE001
            log.exception("投递媒体控制命令失败")
            return False

    def _netease_act(self, action: str) -> bool:
        """点网易云自己的播放条按钮。seek 做不到——它不对外暴露进度，只能看。"""
        if action == "seek":
            return False
        if self._ncdp.ws is None:
            return False
        ok = self._ncdp.act(action)
        if ok:
            snap = self._ncdp.poll()
            if snap:
                self._netease = snap
        return ok

    async def _do_control(self, sid: str, action: str, arg=None) -> None:
        sess = self._sessions.get(sid)
        if sess is None:
            try:
                mgr = await _Manager.request_async()
                for s in mgr.get_sessions():
                    if "smtc:" + (s.source_app_user_model_id or "") == sid:
                        sess = s
                        break
            except Exception:  # noqa: BLE001
                pass
        if sess is None:
            log.info("控制落空：会话已经不在了 %s", sid)
            return
        try:
            if action == "toggle":
                await sess.try_toggle_play_pause_async()
            elif action == "play":
                await sess.try_play_async()
            elif action == "pause":
                await sess.try_pause_async()
            elif action == "next":
                await sess.try_skip_next_async()
            elif action == "prev":
                await sess.try_skip_previous_async()
            elif action == "seek":
                await sess.try_change_playback_position_async(
                    timedelta(seconds=max(0.0, float(arg or 0.0)))
                )
        except Exception:  # noqa: BLE001
            log.exception("媒体控制失败：%s", action)

    # 便捷入口：不指定就控当前源
    def toggle(self, sid: str = "") -> bool:
        return self.control(sid or self._active_sid, "toggle")

    def next(self, sid: str = "") -> bool:
        return self.control(sid or self._active_sid, "next")

    def prev(self, sid: str = "") -> bool:
        return self.control(sid or self._active_sid, "prev")

    def seek(self, seconds: float, sid: str = "") -> bool:
        return self.control(sid or self._active_sid, "seek", seconds)

    def _on_builtin_cmd(self, action: str, arg) -> None:
        pl = self.player
        if pl is None:
            return
        try:
            if action == "toggle":
                pl.toggle()
            elif action == "play":
                if not pl.state().get("playing"):
                    pl.toggle()
            elif action == "pause":
                if pl.state().get("playing"):
                    pl.pause()
            elif action == "next":
                pl.next()
            elif action == "prev":
                pl.prev()
            elif action == "seek":
                pl.seek(int(max(0.0, float(arg or 0.0)) * 1000))
        except Exception:  # noqa: BLE001
            log.exception("内置播放器控制失败：%s", action)


class Watcher(Hub):
    """旧名字，留个壳：只关心「当前这一个」的调用方可以直接用。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent=parent)
        self.last: Dict = {}
        self.changed.connect(self._remember)

    def _remember(self, snap: Dict) -> None:
        self.last = snap

    # 旧接口：无参
    def toggle(self, sid: str = "") -> bool:  # type: ignore[override]
        return super().toggle(sid)

    def next(self, sid: str = "") -> bool:  # type: ignore[override]
        return super().next(sid)

    def prev(self, sid: str = "") -> bool:  # type: ignore[override]
        return super().prev(sid)
