# -*- utf-8 -*-
"""游戏模式 · 输入法：开模式时把游戏窗口的输入法切成英文，退出时放回原样。

做得很克制，只干这三件事：

1. 给「那个游戏窗口」发一条 WM_INPUTLANGCHANGEREQUEST —— 等于替它按了一下
   Win+Space。作用对象只是那个窗口的输入法上下文，别的窗口、系统默认输入法
   全都不动；不注入、不挂钩子、不改注册表。
2. 用 GetAsyncKeyState 轮询你设的那个「打字切换键」（默认 Enter）：只在游戏窗口
   在前台时才管，按一下切中文、再按一下切回英文 —— 就是开聊天框 / 发送的节奏。
3. 关模式时把进游戏前那个输入法原样发回去。

为什么不用 WH_KEYBOARD_LL 钩子：钩子回调里一旦出异常，整个系统的键盘都会卡住。
轮询只读按键状态，读错了顶多是这次没切，绝不会吞键、也不会让键盘失灵。

系统里一个英文布局都没有（只装了中文输入法）时，整块功能自动空转，日志说一句
就完事 —— 不报错、不挡你玩游戏。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes as wt

from PySide6 import QtCore

u32 = ctypes.WinDLL("user32", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_INPUTLANGCHANGEREQUEST = 0x0050
SM_CXSCREEN = 0
SM_CYSCREEN = 1

u32.GetKeyboardLayoutList.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
u32.GetKeyboardLayoutList.restype = ctypes.c_int
u32.GetKeyboardLayout.argtypes = [wt.DWORD]
u32.GetKeyboardLayout.restype = ctypes.c_void_p
u32.GetForegroundWindow.restype = wt.HWND
u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
u32.GetWindowThreadProcessId.restype = wt.DWORD
u32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
u32.PostMessageW.restype = wt.BOOL
u32.GetAsyncKeyState.argtypes = [ctypes.c_int]
u32.GetAsyncKeyState.restype = ctypes.c_short
u32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
u32.GetWindowRect.restype = wt.BOOL
u32.GetSystemMetrics.argtypes = [ctypes.c_int]
u32.GetSystemMetrics.restype = ctypes.c_int


# ---------------------------------------------------------------- 键盘布局
def layouts() -> list[int]:
    """系统里装了哪些键盘布局（HKL 句柄）。"""
    n = u32.GetKeyboardLayoutList(0, None)
    if n <= 0:
        return []
    arr = (ctypes.c_void_p * n)()
    got = u32.GetKeyboardLayoutList(n, arr)
    return [int(arr[i] or 0) for i in range(max(0, got))]


def pick_english() -> int:
    """挑一个「打了就是英文字母」的布局：优先真的 en-US，其次是中文输入法里那个美式键盘。"""
    allh = layouts()
    for h in allh:
        if (h & 0xFFFF) == 0x0409:
            return h
    for h in allh:
        if (h & 0xFFFF) == 0x0804 and ((h >> 16) & 0xFFFF) == 0x0409:
            return h
    return 0


def pick_chinese() -> int:
    """挑一个能打出候选的中文布局。

    微软拼音这类 IME 和「中文(简体) - 美式键盘」共用同一个 HKL（低 16 位 0x0804），
    光看 HKL 分不出谁是谁 —— 所以这里先找带独立 IME 号的布局（高位不是 0x0409/0x0804），
    找不到就退回 0x08040804：系统默认的微软拼音就挂在这个布局上，发过去能出候选。
    """
    allh = layouts()
    for h in allh:
        if (h & 0xFFFF) != 0x0804:
            continue
        hi = (h >> 16) & 0xFFFF
        if hi in (0x0409, 0x0804):
            continue
        return h
    for h in allh:
        if (h & 0xFFFF) == 0x0804:
            return h
    return 0


def layout_name(hkl: int) -> str:
    """布局的中文名字，给设置页显示「到底认到了什么」。"""
    if not hkl:
        return ""
    try:
        imm = ctypes.WinDLL("imm32", use_last_error=True)
        imm.ImmGetDescriptionW.argtypes = [ctypes.c_void_p, wt.LPWSTR, wt.UINT]
        imm.ImmGetDescriptionW.restype = wt.UINT
        buf = ctypes.create_unicode_buffer(128)
        n = imm.ImmGetDescriptionW(ctypes.c_void_p(hkl), buf, 128)
        return buf.value[:n] if n else ""
    except Exception:  # noqa: BLE001
        return ""


def describe() -> tuple[str, str]:
    """(英文键盘名, 中文输入法名)，没认到就是空串。"""
    en = pick_english()
    cn = pick_chinese()
    en_name = layout_name(en) or ("英语(美国)" if en else "")
    cn_name = layout_name(cn) or ("中文(简体)" if cn else "")
    return en_name, cn_name


def switch(hwnd: int, hkl: int) -> bool:
    """给这个窗口发一条切换请求（异步，不阻塞）。"""
    if not hwnd or not hkl:
        return False
    u32.PostMessageW(wt.HWND(hwnd), WM_INPUTLANGCHANGEREQUEST, 0, hkl)
    return True


def current(hwnd: int) -> int:
    """这个窗口现在用的布局。"""
    if not hwnd:
        return 0
    tid = u32.GetWindowThreadProcessId(wt.HWND(hwnd), None)
    if not tid:
        return 0
    return int(u32.GetKeyboardLayout(tid) or 0)


def fg_hwnd() -> int:
    return int(u32.GetForegroundWindow() or 0)


def pid_of(hwnd: int) -> int:
    pid = wt.DWORD(0)
    if not hwnd:
        return 0
    u32.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(pid))
    return int(pid.value)


def _proc_name(pid: int) -> str:
    if pid <= 0:
        return ""
    try:
        import psutil

        return str(psutil.Process(pid).name() or "").lower()
    except Exception:  # noqa: BLE001
        return ""


def _covers_screen(hwnd: int) -> bool:
    """窗口是不是几乎铺满整块屏 —— 无边框全屏的游戏都算。"""
    rect = wt.RECT()
    if not u32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(rect)):
        return False
    sw = u32.GetSystemMetrics(SM_CXSCREEN) or 1
    sh = u32.GetSystemMetrics(SM_CYSCREEN) or 1
    w = rect.right - rect.left
    h = rect.bottom - rect.top
    return w >= sw * 0.85 and h >= sh * 0.85


# ---------------------------------------------------------------- 监听器
class ImeWatcher(QtCore.QObject):
    """盯着前台窗口，只管游戏那个窗口的输入法。

    games_provider：无参函数，返回游戏进程名集合（小写、带 .exe）；
                    给空集合时退化成「前台窗口铺满屏幕就算游戏」。
    """

    def __init__(self, parent=None, key_vk: int = 0x0D) -> None:
        super().__init__(parent)
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._poll)
        self._key_vk = int(key_vk or 0x0D)
        self._running = False
        self._held = False          # 这个键这轮按键里已经处理过，别重复触发
        self._mode = ""             # "" 空 / "cn" / "en"
        self._cur_hwnd = 0
        self._orig_hkl = 0
        self._hkl_en = 0
        self._hkl_cn = 0
        self.games_provider = None
        self.self_names: set[str] = set()   # 自己、以及绝不该当成游戏的进程名

    # ------------------------------------------------------------ 开关
    def start(self) -> bool:
        """开始盯。返回 True 表示真的接管了（系统里有能切的布局）。"""
        self._hkl_en = pick_english()
        self._hkl_cn = pick_chinese()
        if not self._hkl_en:
            self._running = False
            return False
        self._running = True
        self._held = False
        self._mode = ""
        self._timer.start()
        return True

    def stop(self) -> None:
        """停掉，并把手里那个窗口的输入法放回去。"""
        self._timer.stop()
        self._running = False
        if self._cur_hwnd and self._orig_hkl:
            try:
                switch(self._cur_hwnd, self._orig_hkl)
            except Exception:  # noqa: BLE001
                pass
        self._cur_hwnd = 0
        self._orig_hkl = 0
        self._mode = ""
        self._held = False

    def set_key_vk(self, vk: int) -> None:
        self._key_vk = int(vk or 0x0D)
        self._held = False

    @property
    def running(self) -> bool:
        return self._running

    @property
    def mode(self) -> str:
        return self._mode

    def last_error(self) -> str:
        if not pick_english():
            return "系统里没找到英文键盘布局（控制面板 → 语言里加一个「英语(美国)」就行）"
        return ""

    # ------------------------------------------------------------ 判定
    def _is_game(self, hwnd: int) -> bool:
        if not hwnd:
            return False
        name = _proc_name(pid_of(hwnd))
        if name and name in self.self_names:
            return False
        games = set()
        if callable(self.games_provider):
            try:
                games = {str(g).strip().lower() for g in (self.games_provider() or [])}
            except Exception:  # noqa: BLE001
                games = set()
        if games:
            return name in games or any(g and g in name for g in games)
        # 没填名单：认「铺满整屏的窗口」，并且不是自己
        return _covers_screen(hwnd)

    # ------------------------------------------------------------ 轮询
    def _poll(self) -> None:
        try:
            hwnd = fg_hwnd()
            if not self._is_game(hwnd):
                if self._mode and self._cur_hwnd:      # 切出游戏了，把原布局还回去
                    try:
                        switch(self._cur_hwnd, self._orig_hkl)
                    except Exception:  # noqa: BLE001
                        pass
                self._mode = ""
                self._cur_hwnd = 0
                self._held = bool(u32.GetAsyncKeyState(self._key_vk) & 0x8000)
                return

            if hwnd != self._cur_hwnd:
                # 头一次在这个窗口上动手：先把它原来的布局存下来
                self._cur_hwnd = hwnd
                self._orig_hkl = current(hwnd) or self._hkl_cn
                self._mode = ""
                try:
                    switch(hwnd, self._hkl_en)
                except Exception:  # noqa: BLE001
                    pass
                self._mode = "en"
                return

            pressed = bool(u32.GetAsyncKeyState(self._key_vk) & 0x8000)
            if not pressed:
                self._held = False
                return
            if self._held:                              # 按住不放，等它松开
                return
            self._held = True
            self.toggle()
        except Exception:  # noqa: BLE001
            # 轮询里出什么事都不能把界面带崩
            pass

    def toggle(self) -> None:
        """切一下：英文 → 中文；中文 → 英文。"""
        if not self._running or not self._cur_hwnd:
            return
        if self._mode == "cn" and self._hkl_cn:
            want, mode = self._hkl_en, "en"
        elif self._hkl_cn:
            want, mode = self._hkl_cn, "cn"
        else:
            return
        if not want:
            return
        try:
            switch(self._cur_hwnd, want)
            self._mode = mode
        except Exception:  # noqa: BLE001
            pass
