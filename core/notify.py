"""提醒落点：用户选了"轻提示 / 重要提示"之后，这一次到底显示在哪。

托盘常驻的软件最小化之后，用户看不见窗口里那行提示。所以提醒必须先判
"用户现在在干什么"，再决定落在哪：

    osd     浮层，左上角飘一下，不抢焦点、鼠标能穿过去（复用 AudioOSD）
    inline  写在主窗口内的提示条上
    notify  系统通知（Qt showMessage）
    badge   只点亮托盘角标，不弹任何东西

用户的档位只有三档（见 notify_catalog）：轻提示 / 重要提示 / 关闭。
这里只负责"落在哪"，不负责"要不要"。

    轻提示  → osd
    重要提示 → 窗口看得见就 inline，看不见就 notify
    关闭    → 不显示

唯一的例外是全屏：前台是全屏程序（游戏、全屏视频、演示）时，任何弹窗都是
打扰，一律降成 badge，等用户退出来自己看。

判定全屏用两个判据，都为真才算：
    1. SHQueryUserNotificationState —— windows 自己判断"该不该弹通知"的官方
       接口，专注助手就靠它。覆盖独占全屏、D3D 全屏、演示模式。
    2. 前台窗口矩形 ≈ 所在显示器的完整矩形 —— 兜住无边框窗口化的游戏
       （《三角洲》这类默认就是无边框窗口化，判据 1 有时返回"可打扰"）。

纯 ctypes + 标准库，不依赖 Qt，方便脱开界面单测。
"""

from __future__ import annotations

import ctypes
import sys
import time
from typing import Dict, Optional

IS_WIN = sys.platform == "win32"

# 落点
LEVEL_OSD = "osd"
LEVEL_INLINE = "inline"
LEVEL_NOTIFY = "notify"
LEVEL_BADGE = "badge"
LEVEL_OFF = "off"

# 用户档位（和 notify_catalog 保持一致）
LIGHT = "light"
IMPORTANT = "important"
OFF = "off"

# SHQueryUserNotificationState 的返回值
QUNS_NOT_PRESENT = 1
QUNS_BUSY = 2
QUNS_RUNNING_D3D_FULL_SCREEN = 3
QUNS_PRESENTATION_MODE = 4
QUNS_ACCEPTS_NOTIFICATIONS = 5
QUNS_QUIET_TIME = 6
QUNS_APP = 7

# 这些状态下都不该弹东西
_QUIET_STATES = frozenset((
    QUNS_NOT_PRESENT,
    QUNS_BUSY,
    QUNS_RUNNING_D3D_FULL_SCREEN,
    QUNS_PRESENTATION_MODE,
    QUNS_QUIET_TIME,
    QUNS_APP,
))

# 桌面和任务栏永远不算"全屏程序"
_SHELL_CLASSES = frozenset((
    "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
))

# 窗口矩形和显示器矩形差这么点就算齐平
_EDGE_TOL = 2


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", ctypes.c_ulong),
    ]


def user_notification_state() -> int:
    """windows 自己的结论：现在能不能打扰用户。

    拿不到（非 windows、调用失败）一律当"可以打扰"，宁可多问一句也别静默
    吞掉提示。
    """
    if not IS_WIN:
        return QUNS_ACCEPTS_NOTIFICATIONS
    try:
        state = ctypes.c_int(0)
        hr = ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
        if hr != 0:
            return QUNS_ACCEPTS_NOTIFICATIONS
        return int(state.value)
    except Exception:  # noqa: BLE001
        return QUNS_ACCEPTS_NOTIFICATIONS


def _window_class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    ctypes.windll.user32.GetClassNameW(hwnd, buf, 256)
    return buf.value or ""


def _frame_rect(hwnd: int) -> Optional[_RECT]:
    """窗口的可见外框。

    不能用 GetWindowRect：win10 以后无边框窗口外面还挂着一圈看不见的阴影边距，
    GetWindowRect 会把那圈算进去，结果比屏幕还大。DWM 的扩展框才是眼睛看到的。
    """
    rect = _RECT()
    try:
        dwm = ctypes.windll.dwmapi
        dwm.DwmGetWindowAttribute.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong,
        ]
        hr = dwm.DwmGetWindowAttribute(
            ctypes.c_void_p(hwnd), 9,  # DWMWA_EXTENDED_FRAME_BOUNDS
            ctypes.byref(rect), ctypes.sizeof(rect),
        )
        if hr == 0:
            return rect
    except Exception:  # noqa: BLE001
        pass
    try:
        if ctypes.windll.user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rect)):
            return rect
    except Exception:  # noqa: BLE001
        pass
    return None


def foreground_fullscreen() -> bool:
    """前台窗口是不是把所在显示器整个盖住了。"""
    if not IS_WIN:
        return False
    try:
        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        if not user32.IsWindowVisible(ctypes.c_void_p(hwnd)):
            return False
        if user32.IsIconic(ctypes.c_void_p(hwnd)):
            return False
        if _window_class(hwnd) in _SHELL_CLASSES:
            return False

        rect = _frame_rect(hwnd)
        if rect is None:
            return False

        user32.MonitorFromWindow.restype = ctypes.c_void_p
        hmon = user32.MonitorFromWindow(ctypes.c_void_p(hwnd), 2)  # NEAREST
        if not hmon:
            return False
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not user32.GetMonitorInfoW(ctypes.c_void_p(hmon), ctypes.byref(mi)):
            return False

        mon = mi.rcMonitor
        return (
            abs(rect.left - mon.left) <= _EDGE_TOL
            and abs(rect.top - mon.top) <= _EDGE_TOL
            and abs(rect.right - mon.right) <= _EDGE_TOL
            and abs(rect.bottom - mon.bottom) <= _EDGE_TOL
        )
    except Exception:  # noqa: BLE001
        return False


def in_fullscreen() -> bool:
    """现在是不是有个全屏程序占着屏幕。"""
    if not IS_WIN:
        return False
    if user_notification_state() in _QUIET_STATES:
        return True
    return foreground_fullscreen()


class Notifier:
    """决定这一次提醒显示在哪，以及要不要因为重复而省掉。

    用法：
        level = level_of(key, cfg.notify_levels)      # notify_catalog
        where = nt.place(level, key=key,
                         window_visible=win.isVisible())
        if where == nt.LEVEL_BADGE:
            tray.set_badge(critical=is_critical(key))
        elif where == nt.LEVEL_OSD:
            osd.show(title, sub, warn=critical)
        ...
    """

    def __init__(self, fullscreen_cache: float = 1.0) -> None:
        self._seen: Dict[str, float] = {}
        self._fs_cache = False
        self._fs_at = 0.0
        self._fs_ttl = max(0.0, float(fullscreen_cache))

    # ---------------------------------------------------------------- 全屏
    def fullscreen(self) -> bool:
        now = time.time()
        if self._fs_ttl and now - self._fs_at < self._fs_ttl:
            return self._fs_cache
        self._fs_cache = in_fullscreen()
        self._fs_at = now
        return self._fs_cache

    # ---------------------------------------------------------------- 落点
    def place(
        self,
        level: str,
        *,
        key: str = "",
        window_visible: bool = False,
        once: bool = True,
    ) -> str:
        """把用户选的档位落到具体手段上。

        key 用来去重：重要提示同一个 key 只发一次系统通知，之后只亮角标。
        轻提示不去重——它本来就是一闪而过的，多点几次也无所谓。
        """
        if level == OFF:
            return LEVEL_OFF
        if self.fullscreen():
            return LEVEL_BADGE
        if level == LIGHT:
            return LEVEL_OSD
        # 重要提示
        if window_visible:
            return LEVEL_INLINE
        if once and key and key in self._seen:
            return LEVEL_BADGE
        if key:
            self._seen[key] = time.time()
        return LEVEL_NOTIFY

    # ---------------------------------------------------------------- 记账
    def forget(self, key: str) -> None:
        self._seen.pop(key, None)

    def prune(self, ttl: float = 6 * 3600.0) -> None:
        """太久以前的记录清掉，免得长跑攒成一坨。"""
        if ttl <= 0:
            return
        cut = time.time() - ttl
        for k in [k for k, t in self._seen.items() if t < cut]:
            self._seen.pop(k, None)


def _main() -> None:
    """直接跑一次，看看这台机器现在被判成什么。"""
    st = user_notification_state()
    names = {
        QUNS_NOT_PRESENT: "不在（锁屏/屏保）",
        QUNS_BUSY: "忙（全屏程序/演示/远程）",
        QUNS_RUNNING_D3D_FULL_SCREEN: "D3D 全屏",
        QUNS_PRESENTATION_MODE: "演示模式",
        QUNS_ACCEPTS_NOTIFICATIONS: "可以打扰",
        QUNS_QUIET_TIME: "免打扰",
        QUNS_APP: "应用全屏",
    }
    print("系统通知状态：%s (%d)" % (names.get(st, "未知"), st))
    print("前台窗口全屏：%s" % ("是" if foreground_fullscreen() else "否"))
    print("结论：%s" % ("全屏，静默" if in_fullscreen() else "不放全屏，可弹提示"))


if __name__ == "__main__":
    _main()
