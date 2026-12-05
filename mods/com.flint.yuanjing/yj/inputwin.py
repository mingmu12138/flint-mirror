# -*- coding: utf-8 -*-
"""远镜 · 键鼠注入（Windows SendInput 封装）

坐标约定：客户端一律传 0..1 的归一化值，这里按主屏像素换算。
之所以不用 MOUSEEVENTF_ABSOLUTE：它按 65535 网格取整，多屏和高缩放下
会有 1~2 像素的漂移；直接 SetCursorPos 反而更准。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
import time

if sys.platform != "win32":
    raise ImportError("inputwin 只能在 Windows 上运行")

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

# 关掉 DPI 虚拟化。不关的话，系统缩放 125% 时 SetCursorPos 传入的坐标
# 会被系统再缩放一次，指针永远对不上手指。
try:
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
except Exception:
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass

ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wt.LONG),
        ("dy", wt.LONG),
        ("mouseData", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wt.WORD),
        ("wScan", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wt.DWORD), ("u", _UNION)]


INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x0100

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

WHEEL_DELTA = 120
MAPVK_VK_TO_VSC = 0

# 浏览器 KeyboardEvent.key → 虚拟键码
VK_TABLE = {
    "Backspace": 0x08, "Tab": 0x09, "Enter": 0x0D, "Shift": 0x10, "Control": 0x11,
    "Alt": 0x12, "Pause": 0x13, "CapsLock": 0x14, "Escape": 0x1B, " ": 0x20,
    "Space": 0x20, "PageUp": 0x21, "PageDown": 0x22, "End": 0x23, "Home": 0x24,
    "ArrowLeft": 0x25, "ArrowUp": 0x26, "ArrowRight": 0x27, "ArrowDown": 0x28,
    "PrintScreen": 0x2C, "Insert": 0x2D, "Delete": 0x2E, "Meta": 0x5B,
    "ContextMenu": 0x5D, "NumLock": 0x90, "ScrollLock": 0x91,
    "F1": 0x70, "F2": 0x71, "F3": 0x72, "F4": 0x73, "F5": 0x74, "F6": 0x75,
    "F7": 0x76, "F8": 0x77, "F9": 0x78, "F10": 0x79, "F11": 0x7A, "F12": 0x7B,
}

_BUTTONS = {
    "l": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "r": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "m": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}

# 手柄按键名的别名（客户端写短名，省一串全称）
_KEY_ALIAS = {
    "Esc": "Escape", "Del": "Delete", "空格": "Space",
    "ShiftLeft": "Shift", "ShiftRight": "Shift",
}

_EXTENDED_VK = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E}

# 快捷键用的短名：手机上填的是小写，这边直接认
_HOT_ALIAS = {
    "esc": 0x1B, "escape": 0x1B, "del": 0x2E, "delete": 0x2E, "ins": 0x2D,
    "insert": 0x2D, "space": 0x20, "空格": 0x20, "enter": 0x0D, "return": 0x0D,
    "tab": 0x09, "backspace": 0x08, "printscreen": 0x2C, "prtsc": 0x2C,
    "pause": 0x13, "home": 0x24, "end": 0x23, "pageup": 0x21, "pgup": 0x21,
    "pagedown": 0x22, "pgdn": 0x22, "up": 0x26, "down": 0x28,
    "left": 0x25, "right": 0x27, "menu": 0x5D,
}

_HOT_MODS = {"ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12,
             "win": 0x5B, "meta": 0x5B, "cmd": 0x5B, "super": 0x5B}


def vk_hot(name: str) -> int:
    """快捷键里的一个键 → 虚拟键码。小写、短名、单字符都认。"""
    low = (name or "").strip().lower()
    if not low:
        return 0
    if low in _HOT_ALIAS:
        return _HOT_ALIAS[low]
    if low in _HOT_MODS:
        return _HOT_MODS[low]
    for k, v in VK_TABLE.items():
        if k.lower() == low:
            return v
    if len(low) == 1:
        return vk_of(low)
    return vk_of(name)


def vk_of(name: str) -> int:
    """按键名 → 虚拟键码。字母数字按 ASCII 直接算，其余查表或问系统。"""
    name = _KEY_ALIAS.get(name, name)
    if name in VK_TABLE:
        return VK_TABLE[name]
    if len(name) == 1:
        if name.isascii() and name.isalnum():
            return ord(name.upper())
        vk = user32.VkKeyScanW(ctypes.c_wchar(name))
        return 0 if vk == -1 else (vk & 0xFF)
    return 0


def _send(*events: INPUT) -> bool:
    n = len(events)
    arr = (INPUT * n)(*events)
    return bool(user32.SendInput(n, arr, ctypes.sizeof(INPUT)))


def _mouse(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> INPUT:
    return INPUT(type=INPUT_MOUSE, u=_UNION(mi=MOUSEINPUT(dx, dy, data, flags, 0, 0)))


def _key_vk(vk: int, down: bool, extended: bool = False) -> INPUT:
    flags = (0 if down else KEYEVENTF_KEYUP) | (KEYEVENTF_EXTENDEDKEY if extended else 0)
    return INPUT(type=INPUT_KEYBOARD, u=_UNION(ki=KEYBDINPUT(vk, 0, flags, 0, 0)))


def _key_unicode(unit: int, down: bool) -> INPUT:
    flags = KEYEVENTF_UNICODE | (0 if down else KEYEVENTF_KEYUP)
    return INPUT(type=INPUT_KEYBOARD, u=_UNION(ki=KEYBDINPUT(0, unit, flags, 0, 0)))


class CURSORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("flags", wt.DWORD),
        ("hCursor", wt.HANDLE),
        ("ptScreenPos", wt.POINT),
    ]


class ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", wt.BOOL),
        ("xHotspot", wt.DWORD),
        ("yHotspot", wt.DWORD),
        ("hbmMask", wt.HBITMAP),
        ("hbmColor", wt.HBITMAP),
    ]


class BITMAP(ctypes.Structure):
    _fields_ = [
        ("bmType", wt.LONG), ("bmWidth", wt.LONG), ("bmHeight", wt.LONG),
        ("bmWidthBytes", wt.LONG), ("bmPlanes", wt.WORD), ("bmBitsPixel", wt.WORD),
        ("bmBits", ctypes.c_void_p),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD),
    ]


CURSOR_SHOWING = 0x00000001
_CUR_CACHE: dict[int, tuple] = {}


def screen_size() -> tuple[int, int]:
    return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


def virtual_rect() -> tuple[int, int, int, int]:
    """所有显示器拼起来的桌面范围 (x, y, w, h)。单屏时就是 (0, 0, 主屏宽, 主屏高)。"""
    return (user32.GetSystemMetrics(76), user32.GetSystemMetrics(77),
            user32.GetSystemMetrics(78), user32.GetSystemMetrics(79))


def cursor_pos() -> tuple[int, int] | None:
    ci = CURSORINFO()
    ci.cbSize = ctypes.sizeof(CURSORINFO)
    if not user32.GetCursorInfo(ctypes.byref(ci)):
        return None
    return int(ci.ptScreenPos.x), int(ci.ptScreenPos.y)


def cursor_info():
    """返回 {x, y, vis, hid}（x/y 为 0..1 归一化）。拿不到返回 None。"""
    ci = CURSORINFO()
    ci.cbSize = ctypes.sizeof(CURSORINFO)
    if not user32.GetCursorInfo(ctypes.byref(ci)):
        return None
    w, h = screen_size()
    if w <= 0 or h <= 0:
        return None
    return {
        "x": min(1.0, max(0.0, ci.ptScreenPos.x / w)),
        "y": min(1.0, max(0.0, ci.ptScreenPos.y / h)),
        "vis": 1 if (ci.flags & CURSOR_SHOWING) else 0,
        "hid": int(ci.hCursor or 0),
    }


def _png(w: int, h: int, rgba: bytes) -> bytes:
    import struct
    import zlib

    raw = bytearray()
    stride = w * 4
    for y in range(h):
        raw.append(0)                       # 每行一个 filter 字节
        raw += rgba[y * stride:(y + 1) * stride]

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b""))


def cursor_image(hcursor: int):
    """把系统当前光标画成图，返回 (w, h, hotx, hoty, png) ；失败返回 None。

    直接用系统自带的光标位图，手机上看到的就和电脑上那个箭头一模一样，
    连 I 形光标、手形、调整大小的箭头都会跟着变。
    """
    if not hcursor:
        return None
    cached = _CUR_CACHE.get(int(hcursor))
    if cached:
        return cached

    ii = ICONINFO()
    if not user32.GetIconInfo(wt.HANDLE(hcursor), ctypes.byref(ii)):
        return None
    hdc = user32.GetDC(None)
    try:
        if not ii.hbmColor:
            return None
        bm = BITMAP()
        if not gdi32.GetObjectW(wt.HBITMAP(ii.hbmColor), ctypes.sizeof(BITMAP), ctypes.byref(bm)):
            return None
        w, h = int(bm.bmWidth), int(bm.bmHeight)
        if w <= 0 or h <= 0 or w > 256 or h > 256:
            return None

        hdr = BITMAPINFOHEADER()
        hdr.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        hdr.biWidth = w
        hdr.biHeight = -h                     # 负数 = 自上而下
        hdr.biPlanes = 1
        hdr.biBitCount = 32
        hdr.biCompression = 0                 # BI_RGB
        hdr.biSizeImage = w * h * 4
        buf = ctypes.create_string_buffer(w * h * 4)
        if not gdi32.GetDIBits(hdc, wt.HBITMAP(ii.hbmColor), 0, h, buf,
                              ctypes.byref(hdr), 0):
            return None

        src = bytes(buf)
        has_alpha = any(src[3::4])
        if not has_alpha and ii.hbmMask:
            # 老式单色光标不带 alpha，用掩码算：掩码位 1 = 透明
            mstride = ((w + 31) // 32) * 4
            mhdr = BITMAPINFOHEADER()
            mhdr.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            mhdr.biWidth = w
            mhdr.biHeight = -h
            mhdr.biPlanes = 1
            mhdr.biBitCount = 1
            mhdr.biCompression = 0
            mhdr.biSizeImage = mstride * h
            mbuf = ctypes.create_string_buffer(mstride * h)
            if not gdi32.GetDIBits(hdc, wt.HBITMAP(ii.hbmMask), 0, h, mbuf,
                                  ctypes.byref(mhdr), 0):
                return None
            mask = bytes(mbuf)
            out = bytearray(src)
            for y in range(h):
                row = y * mstride
                for x in range(w):
                    bit = (mask[row + (x >> 3)] >> (7 - (x & 7))) & 1
                    out[(y * w + x) * 4 + 3] = 0 if bit else 255
            src = bytes(out)

        # BGRA → RGBA
        rgba = bytearray(src)
        rgba[0::4], rgba[2::4] = src[2::4], src[0::4]
        png = _png(w, h, bytes(rgba))
        res = (w, h, int(ii.xHotspot), int(ii.yHotspot), png)
        if len(_CUR_CACHE) > 8:
            _CUR_CACHE.clear()
        _CUR_CACHE[int(hcursor)] = res
        return res
    finally:
        user32.ReleaseDC(None, hdc)
        if ii.hbmMask:
            gdi32.DeleteObject(wt.HBITMAP(ii.hbmMask))
        if ii.hbmColor:
            gdi32.DeleteObject(wt.HBITMAP(ii.hbmColor))


def cursor_state():
    """兼容旧接口：(nx, ny, visible)。"""
    info = cursor_info()
    if not info:
        return None
    return (info["x"], info["y"], info["vis"])


class InputInjector:
    """把客户端发来的 JSON 事件翻译成真实键鼠动作。

    线程安全：所有方法只调 SendInput，无内部锁需求。但 down/up 状态会
    记录下来，断线时要 release_all()，不然 Ctrl 会一直卡住。
    """

    def __init__(self, speed: float = 1.0):
        self.speed = speed
        self._rem_x = 0.0
        self._rem_y = 0.0
        self._rem_w = 0.0
        self._edge_since = 0.0     # 开始贴边往外推的时刻，见 _wrap_cursor
        self._edge_px = 0          # 贴边之后没消化的位移，攒着算「推得够不够狠」
        self._held_keys: set[int] = set()
        self._held_buttons: set[str] = set()
        self.modifier = {"shift": False, "ctrl": False, "alt": False, "win": False}

    # ---------- 鼠标 ----------
    def move_abs(self, nx: float, ny: float) -> None:
        w, h = screen_size()
        x = max(0, min(w - 1, int(nx * w)))
        y = max(0, min(h - 1, int(ny * h)))
        self._rem_x = self._rem_y = 0.0
        user32.SetCursorPos(x, y)

    def move_rel(self, dx: float, dy: float, wrap: bool = False) -> None:
        self._rem_x += dx * self.speed
        self._rem_y += dy * self.speed
        mx, my = int(self._rem_x), int(self._rem_y)
        prev = cursor_pos() if wrap else None
        if mx or my:
            self._rem_x -= mx
            self._rem_y -= my
            # 用相对移动（不是 SetCursorPos）：游戏走 Raw Input 时也能收到位移，
            # 靠光标位置差读鼠标的也能收到，两条路都不断。
            _send(_mouse(MOUSEEVENTF_MOVE, mx, my))
        if wrap:
            self._wrap_cursor(prev, mx, my)

    def _wrap_cursor(self, prev: tuple[int, int] | None, mx: int, my: int) -> None:
        """光标被顶死在屏幕边上、而且一直在往外推，才把它搬回来。

        手机拖动区是一直发相对位移的，推到屏幕边就再也走不动、视角跟着卡死。
        搬到中间之后位移还能接着给，画面一直能转。Raw Input 的游戏（我的世界
        默认）只认位移、不认坐标，搬指针在它眼里等于什么都没发生，不会跳视角。

        两个条件同时满足才搬，缺一个都不动：

        - **贴了够久**：连续 0.25 秒都在边上往外推。快手甩到边上停住只停一两帧，
          以前那种「连续两帧就搬」在 60 fps 下只要 33 ms，甩一下正好划到边就跳；
        - **推得够狠**：贴边之后没消化的位移攒够 200 px。只是轻轻蹭到边、慢慢
          挪到边上停住的，攒不到这个数。

        搬的时候只把「撞墙那条轴」拉回正中，另一条轴原地不动——只往下推视角时
        横坐标不该跳。
        """
        pos = cursor_pos()
        if not prev or not pos:
            self._edge_since = 0.0
            self._edge_px = 0
            return
        moved_x = pos[0] - prev[0]
        moved_y = pos[1] - prev[1]
        vx, vy, vw, vh = virtual_rect()
        if vw <= 0 or vh <= 0:
            self._edge_since = 0.0
            self._edge_px = 0
            return
        # 相对位移经过系统指针加速后会变，所以「实际走的明显少于请求的」就算顶住了
        stuck_x = mx != 0 and abs(moved_x) < max(2, abs(mx) * 0.5)
        stuck_y = my != 0 and abs(moved_y) < max(2, abs(my) * 0.5)
        # 光「走不动」不够，还得真站在那条边上（系统把指针卡死在边界就是差 1 个像素）
        at_x = (mx < 0 and pos[0] <= vx + 1) or (mx > 0 and pos[0] >= vx + vw - 2)
        at_y = (my < 0 and pos[1] <= vy + 1) or (my > 0 and pos[1] >= vy + vh - 2)
        hit_x = stuck_x and at_x
        hit_y = stuck_y and at_y
        if not (hit_x or hit_y):
            self._edge_since = 0.0
            self._edge_px = 0
            return

        now = time.time()
        if not self._edge_since:
            self._edge_since = now
        # 这一帧请求了却没走掉的那部分，就是「还想往外走多远」
        if hit_x:
            self._edge_px += max(0, abs(mx) - abs(moved_x))
        if hit_y:
            self._edge_px += max(0, abs(my) - abs(moved_y))

        if now - self._edge_since < 0.25 or self._edge_px < 200:
            return

        self._edge_since = 0.0
        self._edge_px = 0
        x = vx + vw // 2 if hit_x else pos[0]
        y = vy + vh // 2 if hit_y else pos[1]
        user32.SetCursorPos(x, y)

    def button(self, name: str, down: bool) -> None:
        pair = _BUTTONS.get(name)
        if not pair:
            return
        flag = pair[0] if down else pair[1]
        if down:
            if name in self._held_buttons:
                return
            self._held_buttons.add(name)
        else:
            self._held_buttons.discard(name)
        _send(_mouse(flag))

    def click(self, name: str = "l") -> None:
        self.button(name, True)
        self.button(name, False)

    def wheel(self, delta: float, horizontal: bool = False) -> None:
        self._rem_w += delta
        n = int(self._rem_w)
        if not n:
            return
        self._rem_w -= n
        _send(_mouse(MOUSEEVENTF_HWHEEL if horizontal else MOUSEEVENTF_WHEEL,
                      data=n * WHEEL_DELTA))

    # ---------- 键盘 ----------
    _MODS = {
        "Shift": (0x10, "shift"), "Control": (0x11, "ctrl"),
        "Alt": (0x12, "alt"), "Meta": (0x5B, "win"),
    }

    def key_named(self, name: str, down: bool) -> None:
        if name in self._MODS:
            vk, attr = self._MODS[name]
            self.modifier[attr] = down
            _send(_key_vk(vk, down))
            return
        vk = VK_TABLE.get(name)
        if vk is None:
            return
        if down:
            if vk in self._held_keys:
                return
            self._held_keys.add(vk)
        else:
            self._held_keys.discard(vk)
        _send(_key_vk(vk, down, extended=vk in (0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E)))

    def key_char(self, ch: str, down: bool) -> None:
        """单字符按键。带 Ctrl/Alt/Win 时走虚拟键码，否则走 Unicode 直打。

        为什么两种都留：Unicode 直打不挑键盘布局、能出中文，但游戏里的
        Raw Input 收不到；组合键必须用虚拟键码，不然 Ctrl+C 无效果。
        """
        if len(ch) != 1:
            return
        combo = self.modifier["ctrl"] or self.modifier["alt"] or self.modifier["win"]
        if not combo and 0x20 <= ord(ch) <= 0x7E:
            self.type_text(ch)
            return
        vk_shift = user32.VkKeyScanW(ctypes.c_wchar(ch))
        if vk_shift == -1:
            self.type_text(ch)
            return
        vk = vk_shift & 0xFF
        need_shift = bool(vk_shift >> 8 & 0x01)
        shift_down = need_shift and not self.modifier["shift"]
        if shift_down:
            _send(_key_vk(0x10, True))
        if down:
            if vk not in self._held_keys:
                self._held_keys.add(vk)
                _send(_key_vk(vk, True))
        else:
            if vk in self._held_keys:
                self._held_keys.discard(vk)
                _send(_key_vk(vk, False))
        if shift_down:
            _send(_key_vk(0x10, False))

    def key_raw(self, name: str, down: bool) -> None:
        """游戏按键：发虚拟键码，不走 Unicode。

        key_char 用的是 Unicode 直打，游戏里的 Raw Input 收不到，
        按 W 角色不走；摇杆和手柄按键都得走虚拟键码。
        """
        vk = vk_of(name)
        if not vk:
            return
        if down:
            if vk in self._held_keys:
                return
            self._held_keys.add(vk)
        else:
            if vk not in self._held_keys:
                return                  # 没按过就别乱发抬起
            self._held_keys.discard(vk)
        _send(_key_vk(vk, down, extended=vk in _EXTENDED_VK))

    def type_text(self, text: str) -> None:
        if not text:
            return
        for ch in text:
            units = [ord(ch)] if ord(ch) <= 0xFFFF else [
                int.from_bytes(ch.encode("utf-16-le")[i:i + 2], "little") for i in (0, 2)
            ]
            events = []
            for u in units:
                events.append(_key_unicode(u, True))
            for u in reversed(units):
                events.append(_key_unicode(u, False))
            _send(*events)

    def hotkey(self, combo: str) -> bool:
        """按一串组合键，比如 ctrl+shift+s、alt+f4、f12、printscreen。

        顺序：修饰键先按、主键最后按，抬起反着来。中间留 30 ms 是因为
        很多游戏一帧扫一次键状态，按了立刻抬会当成没按过。
        """
        parts = [p.strip() for p in (combo or "").replace(" ", "").split("+") if p.strip()]
        if not parts:
            return False
        mods, keys = [], []
        for p in parts:
            vk = vk_hot(p)
            if not vk:
                continue
            (mods if p.lower() in _HOT_MODS else keys).append(vk)
        if not keys:
            return False
        seq = mods + keys
        for vk in seq:
            _send(_key_vk(vk, True, extended=vk in _EXTENDED_VK))
        time.sleep(0.03)
        for vk in reversed(seq):
            _send(_key_vk(vk, False, extended=vk in _EXTENDED_VK))
        return True

    def release_all(self) -> None:
        for b in list(self._held_buttons):
            self.button(b, False)
        for vk in list(self._held_keys):
            _send(_key_vk(vk, False))
        self._held_keys.clear()
        for name, (vk, attr) in self._MODS.items():
            if self.modifier[attr]:
                self.modifier[attr] = False
                _send(_key_vk(vk, False))

    # ---------- 事件入口 ----------
    def handle(self, msg: dict) -> None:
        k = msg.get("k")
        if k == "m":
            self.move_abs(msg.get("x", 0), msg.get("y", 0))
        elif k in ("mm", "rel"):
            self.move_rel(msg.get("dx", 0), msg.get("dy", 0), bool(msg.get("wrap")))
        elif k in ("d", "u", "c"):
            name = str(msg.get("b", "l"))[:1]
            if k == "c":
                self.click(name)
            else:
                self.button(name, k == "d")
        elif k == "w":
            self.wheel(float(msg.get("d", 0)), bool(msg.get("h")))
        elif k in ("kd", "ku"):
            c = msg.get("c", "")
            if not isinstance(c, str) or not c:
                return
            down = k == "kd"
            if msg.get("raw"):
                # 摇杆 / 手柄按键：直发虚拟键码
                self.key_raw(c, down)
            elif len(c) == 1:
                self.key_char(c, down)
            else:
                self.key_named(c, down)
        elif k == "t":
            self.type_text(str(msg.get("s", "")))
        elif k == "hk":
            self.hotkey(str(msg.get("c", "")))
        elif k == "release":
            self.release_all()
        elif k == "speed":
            self.speed = float(msg.get("v", 1.0))
