# -*- coding: utf-8 -*-
"""按别人的播放器：走 UI 自动化点它自己的按钮。

为什么需要这一层：有的客户端既不注册系统媒体会话，也不响应系统媒体键
（实测酷狗：系统里查不到它的会话，VK_MEDIA_PLAY_PAUSE 发过去声卡峰值纹丝不动）。
它只认自己界面上那颗按钮，那就用 Windows 的 UI 自动化（UIA）摸到那颗按钮按下去。

只做三件事：找窗口 → 找名字对得上的按钮 → Invoke。不读内存、不注入、不 hook。
"""
from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
from ctypes import wintypes
from typing import List, Optional, Sequence

log = logging.getLogger(__name__)

SCOPE_DESC = 4
UIA_INVOKE_PATTERN = 10000
CT_BUTTON = 50000

_NAMES = {
    "play": ("播放", "开始播放", "继续播放", "Play"),
    "pause": ("暂停", "暂停播放", "Pause"),
    # toggle 先试暂停：能看到「暂停」说明正在放
    "toggle": ("暂停", "暂停播放", "Pause", "播放", "开始播放", "继续播放", "Play",
               "播放/暂停", "暂停/播放"),
    "next": ("下一首", "下一曲", "下一个", "下一首歌曲", "下一曲目", "Next"),
    "prev": ("上一首", "上一曲", "上一个", "上一首歌曲", "上一曲目", "Previous", "Prev"),
}

# 模糊匹配时不能碰的名字：这些按钮也叫「播放…」，但按下去不是放歌
_LOOSE_BLOCK = ("列表", "全部", "收藏", "歌单", "下载", "设置", "分享", "更多",
                "音量", "歌词", "评论", "推荐", "电台", "视频")

# 模糊匹配成功过的真实名字（「暂停 (空格)」这种），记下来下次走精确查询
_learned: dict = {}

_uia_failed = ""
_module_ready = False
_local = threading.local()


def _co_init() -> None:
    """子线程用 COM 前得先初始化，主线程由 comtypes 自己弄好了。"""
    try:
        import comtypes

        comtypes.CoInitializeEx(2)  # COINIT_APARTMENTTHREADED
    except Exception:  # noqa: BLE001
        pass


def _ensure_uia():
    """拿到「本线程」的 IUIAutomation。

    COM 对象带套间，跨线程用会静默失效（第一次这么踩过：主线程建好，
    后台线程拿去按，press 返回 True 但按钮根本没动）。所以类型库只生成一次，
    对象每个线程自己建一个。
    """
    global _uia_failed, _module_ready
    uia = getattr(_local, "uia", None)
    if uia is not None:
        return uia
    if _uia_failed:
        return None
    if not _module_ready:
        try:
            import comtypes.client

            # 打包后 site-packages 只读，comtypes 生成类型库要写目录，换到临时目录
            if getattr(sys, "frozen", False):
                import tempfile

                cache = os.path.join(tempfile.gettempdir(), "flint_uia")
                os.makedirs(cache, exist_ok=True)
                comtypes.client.gen_dir = cache
            comtypes.client.GetModule("UIAutomationCore.dll")
            _module_ready = True
        except Exception as exc:  # noqa: BLE001
            _uia_failed = str(exc)
            log.info("UI 自动化起不来，按按钮这条通道不可用：%s", exc)
            return None
    try:
        import comtypes.client
        from comtypes.gen import UIAutomationClient as UIA

        uia = comtypes.client.CreateObject(
            "{FF48DBA4-60EF-4201-AA87-54103EEF594E}", interface=UIA.IUIAutomation
        )
        _local.uia = uia
        return uia
    except Exception as exc:  # noqa: BLE001
        _uia_failed = str(exc)
        log.info("UI 自动化对象建不起来：%s", exc)
        return None


def warm() -> bool:
    """在后台线程里先把类型库备好（第一次要生成，几秒钟），并给本线程建一个对象。"""
    _co_init()
    return _ensure_uia() is not None


def windows_of(pid: int) -> List[int]:
    """这个进程所有带标题的顶层窗口，可见的排前面。

    缩在托盘里的客户端主窗口是隐藏的，但控件树照样在，照样能按，
    所以隐藏窗口不丢，只是排在后面。
    """
    u = ctypes.WinDLL("user32", use_last_error=True)
    seen: List[int] = []
    hidden: List[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if u.GetWindowTextLengthW(hwnd) <= 0:
            return True
        owner = wintypes.DWORD(0)
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if int(owner.value) == pid:
            (seen if u.IsWindowVisible(hwnd) else hidden).append(int(hwnd))
        return True

    u.EnumWindows(cb, 0)
    return seen + hidden


def _press_element(el) -> bool:
    try:
        pat = el.GetCurrentPattern(UIA_INVOKE_PATTERN)
        pat.QueryInterface(_invoke_iface()).Invoke()
        return True
    except Exception:  # noqa: BLE001
        pass
    try:
        pat = el.GetCurrentPattern(UIA_INVOKE_PATTERN)
        pat.Invoke()
        return True
    except Exception as exc:  # noqa: BLE001
        log.debug("按这个控件没按动：%s", exc)
        return False


_invoke_cls = []


def _invoke_iface():
    if not _invoke_cls:
        from comtypes.gen import UIAutomationClient as UIA

        _invoke_cls.append(UIA.IUIAutomationInvokePattern)
    return _invoke_cls[0]


UIA_NAME_PROP = 30005
UIA_CONTROL_TYPE_PROP = 30003


def _find_button(uia, root, name: str):
    """按名字 + 控件类型让 UIA 自己筛，别把整个树拉回来一个个读属性。

    实测：把窗口里 115 个 button 逐个读 CurrentName，跨进程一次 60ms，
    一次按键要 8 秒多；交给条件查只在匹配的节点上回来，几十毫秒。
    """
    cond = uia.CreateAndCondition(
        uia.CreatePropertyCondition(UIA_NAME_PROP, name),
        uia.CreatePropertyCondition(UIA_CONTROL_TYPE_PROP, CT_BUTTON),
    )
    try:
        arr = root.FindAll(SCOPE_DESC, cond)
        n = int(arr.Length)
    except Exception:  # noqa: BLE001
        return None
    if n <= 0:
        return None
    try:
        return arr.GetElement(0)
    except Exception:  # noqa: BLE001
        return None


def _squash(text: str) -> str:
    return (text or "").replace(" ", "").replace("\u3000", "").replace("/", "").replace("／", "")


def _loose_ok(name: str) -> bool:
    """模糊匹配时只认短名字，且躲开「播放列表」这种同前缀的别的按钮。"""
    if not name or len(name) > 12:
        return False
    return not any(b in name for b in _LOOSE_BLOCK)


def _scan_buttons(uia, root, limit: int = 400):
    """把窗口里的按钮名字捞回来（服务端只按类型筛，回来才读名字）。"""
    cond = uia.CreatePropertyCondition(UIA_CONTROL_TYPE_PROP, CT_BUTTON)
    try:
        arr = root.FindAll(SCOPE_DESC, cond)
        total = int(arr.Length)
    except Exception:  # noqa: BLE001
        return []
    out = []
    for i in range(min(total, limit)):
        try:
            el = arr.GetElement(i)
            nm = (el.CurrentName or "").strip()
        except Exception:  # noqa: BLE001
            continue
        if nm and _loose_ok(nm):
            out.append((nm, el))
    return out


def _find_button_loose(uia, root, names: Sequence[str]):
    """精确名字对不上时，按「包含」找一颗像样的按钮。

    别台电脑上的客户端版本、皮肤、语言不一样，按钮名字常常是「暂停 (空格)」
    或者干脆叫「播放/暂停」，精确查询一条都命中不了。这一步慢（要把按钮名字
    读回来），所以只在精确查询全落空时做，命中的真名字记进 _learned，下次走精确。
    """
    keys = [_squash(n) for n in names if n]
    if not keys:
        return None
    for nm, el in _scan_buttons(uia, root):
        flat = _squash(nm)
        for k in keys:
            if k and k in flat:
                return nm, el
    return None


def press(pid: int, action: str, wants: Optional[Sequence[str]] = None) -> bool:
    """在 pid 的窗口里找按钮按一下。返回是否真按到了。"""
    if not pid:
        return False
    if wants:
        names = tuple(wants)
    else:
        names = tuple(_NAMES.get(action, ())) + tuple(
            n for n in _learned.get(action, ()) if n not in _NAMES.get(action, ()))
    if not names:
        return False
    _co_init()
    uia = _ensure_uia()
    if uia is None:
        return False
    hwnds = windows_of(pid)
    if not hwnds:
        log.debug("pid %s 没有带标题的窗口，按不了", pid)
        return False
    for idx, hwnd in enumerate(hwnds):
        try:
            root = uia.ElementFromHandle(hwnd)
        except Exception:  # noqa: BLE001
            continue
        for want in names:   # 按名字优先级来：toggle 先找「暂停」
            el = _find_button(uia, root, want)
            if el is None:
                continue
            if _press_element(el):
                log.info("按到了：%s → 「%s」", action, want)
                return True
        if idx < 2:          # 模糊匹配要读一整窗按钮名字，只对前两个窗口做
            got = _find_button_loose(uia, root, names)
            if got is not None:
                real, el = got
                if _press_element(el):
                    _learned.setdefault(action, [])
                    if real not in _learned[action]:
                        _learned[action].insert(0, real)
                    log.info("按到了：%s → 模糊命中「%s」", action, real)
                    return True
    log.info("窗口里没找到能按的「%s」按钮", "/".join(names))
    return False


def can_press(pid: int, action: str = "toggle") -> bool:
    """不按，只问这个进程里有没有对得上的按钮。"""
    if not pid:
        return False
    _co_init()
    uia = _ensure_uia()
    if uia is None:
        return False
    names = _NAMES.get(action, ())
    for hwnd in windows_of(pid):
        try:
            root = uia.ElementFromHandle(hwnd)
        except Exception:  # noqa: BLE001
            continue
        for want in names:
            if _find_button(uia, root, want) is not None:
                return True
    return False
