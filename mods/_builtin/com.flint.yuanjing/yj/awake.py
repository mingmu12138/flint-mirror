# -*- coding: utf-8 -*-
"""推流期间的屏幕守卫：不让电脑自己睡着，黑了就把它叫回来。

两件事，分开用：

- hold() / release()：SetThreadExecutionState 是「当前线程」的状态，
  采集线程在跑就一直按住显示器和系统，不因空闲进屏保、关屏幕；线程结束
  自动放开，所以只在有人在看的时候生效，平时不影响电脑正常休眠。
- kick()：给已经黑掉的显示器来一下。先 hold（把显示器空闲计时器清零，
  显示器会自己亮回来），再补一个 2px 的真实鼠标位移——屏保是独立进程，
  只认输入消息，不认计时器，得给它一点动静才会自己退场。
- locked()：锁屏检测。锁了就真没救（画面在 Winlogon 桌面上，抓不到也点不动），
  只能如实告诉手机那头。
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002

MOUSEEVENTF_MOVE = 0x0001

IS_WIN = sys.platform == "win32"
if IS_WIN:
    _k32 = ctypes.windll.kernel32
    _u32 = ctypes.windll.user32
else:                        # 非 Windows 上这些调用全是空操作
    _k32 = _u32 = None


def hold() -> bool:
    """按住「别睡」，对着当前线程生效，线程活着就一直有效。"""
    if not IS_WIN:
        return False
    try:
        return bool(_k32.SetThreadExecutionState(
            ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED))
    except Exception:
        return False


def hold_system() -> bool:
    """只按住「别睡」，不点亮屏幕：显示器该关还关，整机不会进睡眠。

    远镜服务开着期间用这个——手机要连的时候服务得活着，但没必要让屏幕
    整晚亮着烧面板。
    """
    if not IS_WIN:
        return False
    try:
        return bool(_k32.SetThreadExecutionState(
            ES_CONTINUOUS | ES_SYSTEM_REQUIRED))
    except Exception:
        return False


def release() -> bool:
    """松开，恢复系统默认的空闲休眠行为。"""
    if not IS_WIN:
        return False
    try:
        return bool(_k32.SetThreadExecutionState(ES_CONTINUOUS))
    except Exception:
        return False


def _nudge(px: int = 2) -> None:
    """真实鼠标位移 2px 再退回来，把屏保/息屏叫醒。光标等于没动。"""
    if not IS_WIN:
        return
    try:
        class _MI(ctypes.Structure):
            _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long),
                        ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),
                        ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]

        class _IN(ctypes.Structure):
            _fields_ = [("type", ctypes.c_ulong), ("mi", _MI)]

        def send(dx: int):
            ev = _IN()
            ev.type = 0
            ev.mi.dx, ev.mi.dy = dx, 0
            ev.mi.dwFlags = MOUSEEVENTF_MOVE
            _u32.SendInput(1, ctypes.byref(ev), ctypes.sizeof(ev))

        send(px)
        time.sleep(0.02)
        send(-px)
    except Exception:
        pass


def nudge(px: int = 2) -> None:
    """公开的叫醒动作：真实鼠标位移一下再退回原位（光标等于没动）。"""
    _nudge(px)


def kick(seconds: float = 8.0) -> None:
    """叫醒一次，然后按住 seconds 秒再放手。

    用临时线程而不是调用方线程：hold 是线程级的，长时间挂在事件循环
    那条线程上等于让电脑永远不睡，那是另一种毛病。
    """
    def run():
        hold()
        _nudge()
        time.sleep(seconds)
        release()

    try:
        threading.Thread(target=run, name="yj-awake-kick", daemon=True).start()
    except Exception:
        pass


def desktop_name() -> str:
    """当前输入桌面的名字：没锁是 "Default"，锁了是 "Winlogon"。"""
    if not IS_WIN:
        return "Default"
    h = _u32.OpenInputDesktop(0, False, 0x0100)   # DESKTOP_SWITCHDESKTOP
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(256)
        need = ctypes.c_ulong(0)
        if _u32.GetUserObjectInformationW(
                h, 2, buf, ctypes.sizeof(buf), ctypes.byref(need)):
            return buf.value
        return ""
    finally:
        _u32.CloseDesktop(h)


def locked() -> bool:
    """当前会话是不是锁屏了。

    锁屏后输入桌面会换成 Winlogon。这里按名字判断，**不能按「能不能打开」**：
    燧镜是提权跑的，管理员身份能打开 Winlogon 桌面，老判据会一直说「没锁」，
    手机端就对着黑屏干等，连「电脑锁了」这句话都收不到。
    """
    if not IS_WIN:
        return False
    name = desktop_name()
    if name:
        return name.lower() != "default"
    # 名字都拿不到：退回到「打不开就是锁了」
    try:
        h = _u32.OpenInputDesktop(0, False, 0x0100)
        if not h:
            return True
        _u32.CloseDesktop(h)
        return False
    except Exception:
        return False
