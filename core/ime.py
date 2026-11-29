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
import re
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


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("rcMonitor", wt.RECT),
        ("rcWork", wt.RECT),
        ("dwFlags", wt.DWORD),
    ]


u32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
u32.MonitorFromWindow.restype = wt.HANDLE
u32.GetMonitorInfoW.argtypes = [wt.HANDLE, ctypes.POINTER(_MONITORINFO)]
u32.GetMonitorInfoW.restype = wt.BOOL
MONITOR_DEFAULTTONEAREST = 2

# 语言 ID 的低 16 位：0x0409 英语(美国)、0x0804 中文(简体)、0x0411 日语之类都按这个位置比对
LANG_EN_US = 0x0409
LANG_ZH_CN = 0x0804


# ---------------------------------------------------------------- 键盘布局
def layouts() -> list[int]:
    """系统里装了哪些键盘布局（HKL 句柄）。"""
    n = u32.GetKeyboardLayoutList(0, None)
    if n <= 0:
        return []
    arr = (ctypes.c_void_p * n)()
    got = u32.GetKeyboardLayoutList(n, arr)
    return [int(arr[i] or 0) for i in range(max(0, got))]


def _pair_from(allh: list[int]) -> tuple[int, int]:
    """从一堆 HKL 里挑出一对「能互相切」的：(英文, 中文)。

    挑法跟机器装什么语言无关，只看 HKL 的位：
    - 英文：先找真的 en-US（低 16 位 0x0409），再找「中文(简体) - 美式键盘」-
      那种也是直接打字母的美式键位，最后随便拿一个，保证英文这一头永远有东西发。
    - 中文：优先低 16 位是 0x0804 且带独立 IME 号的（微软拼音、搜狗这类），
      没有再退回任何 0x0804 布局。
    - 两头撞成同一个 HKL 就当作没有中文目标：发同一个布局过去等于没切，
      与其让用户以为切了，不如老老实实说切不了。
    """
    en = 0
    for h in allh:
        if (h & 0xFFFF) == LANG_EN_US:
            en = h
            break
    if not en:
        for h in allh:
            if (h & 0xFFFF) == LANG_ZH_CN and ((h >> 16) & 0xFFFF) == LANG_EN_US:
                en = h
                break
    if not en:
        for h in allh:
            if (h & 0xFFFF) == LANG_ZH_CN:
                en = h
                break
    if not en and allh:
        en = allh[0]

    cn = 0
    for h in allh:
        if (h & 0xFFFF) != LANG_ZH_CN:
            continue
        hi = (h >> 16) & 0xFFFF
        if (hi & 0xF000) != 0xE000:
            # 高位没有 IME 标志（0xE0xx）就是「中文(简体) - 美式键盘」这种默认布局，
            # 切过去照样只能打英文，先跳过，看有没有真输入法
            continue
        cn = h
        break
    if not cn:
        for h in allh:
            if (h & 0xFFFF) == LANG_ZH_CN:
                cn = h
                break
    if cn and cn == en:
        cn = 0
    return en, cn


def pick_english() -> int:
    """挑一个「打了就是英文字母」的布局。"""
    return _pair_from(layouts())[0]


def pick_chinese() -> int:
    """挑一个能打出候选的中文布局；机器上没有能切的中文布局就返回 0。"""
    return _pair_from(layouts())[1]


def hint() -> str:
    """本机为什么切不了 / 缺什么，直接能贴到界面上的大白话。"""
    allh = layouts()
    if not allh:
        return "系统里一个键盘布局都没读到"
    en, cn = _pair_from(allh)
    if not en:
        return "系统里没有英文键盘，也没有美式键位的中文布局"
    if not cn:
        try:
            names = installed_imes()
        except Exception:  # noqa: BLE001
            names = []
        if names:
            few = "、".join(names[:3]) + ("等" if len(names) > 3 else "")
            return (
                f"这台机器装了 {few}，但当前会话还没加载它的键盘布局 —— "
                "在任意窗口用一次这个输入法（或按一下 Win+Space），回来再看就能认到"
            )
        if len(allh) == 1:
            return (
                "系统里只有一个中文布局，切不出第二档 —— "
                "到「设置 → 时间和语言 → 语言」加一个「英语(美国)」，两个方向就都能切"
            )
        return "系统里没有中文输入法布局，只能切英文"
    return ""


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


# ---------------------------------------------------------------- 装了哪些输入法
# 市面上搜狗、讯飞、QQ、百度这些第三方输入法都是 TSF 输入法，不注册键盘布局，
# GetKeyboardLayoutList 里根本看不到它们 —— 只有真的用过一次才会生成对应 HKL。
# 想"认得出装了什么"，只能读注册表：
#   1. 用户语言配置里启用了哪些（Control Panel\International\User Profile）
#   2. TSF 输入法注册表（CTF\TIP）里的显示名
#   3. 老式 IMM 输入法（Windows NT\CurrentVersion\IMM\IME）
LANG_ZH = (0x00000804, 0x00000404, 0x00000C04)
_GUID_RE = re.compile(r"\{[0-9A-Fa-f-]+\}")
# 系统内置那几个显示名是英文的，翻成中文；第三方输入法自己就是中文名，原样用
_NAME_MAP = {
    "microsoft pinyin": "微软拼音",
    "microsoft wubi": "微软五笔",
    "microsoft changjie": "微软仓颉",
    "microsoft quick": "微软速成",
    "microsoft bopomofo": "微软注音",
    "microsoft new phonetic": "微软新注音",
    "chinese simplified - us keyboard": "中文(简体) - 美式键盘",
}


def _clean_name(v) -> str:
    """注册表里的显示名有时是资源引用（'@%SystemRoot%\\system32\\x.dll,-123'），
    这种没法给人看，当没读到，让后面几级随便哪个能读的顶上。"""
    s = str(v or "").strip()
    if not s or s.startswith("@") or s.startswith("%") or ".dll" in s.lower():
        return ""
    return s


def _nice(name: str) -> str:
    name = _clean_name(name)
    if not name:
        return ""
    return _NAME_MAP.get(name.lower(), name)


def _tip_desc(clsid: str, lang: str, guid: str) -> str:
    """TSF 输入法的显示名：先查用户级，再查机器级和 32 位视图。"""
    import winreg

    for hive, base in (
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\CTF\TIP"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\CTF\TIP"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\CTF\TIP"),
    ):
        try:
            k = winreg.OpenKey(
                hive, base + "\\" + clsid + "\\LanguageProfile\\" + lang + "\\" + guid
            )
        except Exception:  # noqa: BLE001
            continue
        for val in ("Description", "Display Description", "Default"):
            try:
                v, _t = winreg.QueryValueEx(k, val)
            except Exception:  # noqa: BLE001
                continue
            nm = _clean_name(v)
            if nm:
                return _nice(nm)
    return ""


def _split_entry(nm: str):
    """'0804:{clsid}{guid}' → (langid, clsid, guid)；不是简体中文输入法条目就 None。"""
    if ":" not in nm:
        return None
    langid, rest = nm.split(":", 1)
    if langid.lower() != "0804":
        return None
    esc = _GUID_RE.findall(rest)
    if len(esc) < 2:
        return None
    return langid.lower(), esc[0], esc[1]


def _profile_imes() -> list[str]:
    """用户语言配置里真正启用的输入法（最准的一份）。"""
    import winreg

    out: list[str] = []
    try:
        root = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Control Panel\International\User Profile"
        )
    except Exception:  # noqa: BLE001
        return out
    for i in range(winreg.QueryInfoKey(root)[0]):
        try:
            lang = winreg.EnumKey(root, i)
        except Exception:  # noqa: BLE001
            continue
        try:
            sk = winreg.OpenKey(root, lang)
        except Exception:  # noqa: BLE001
            continue
        for j in range(winreg.QueryInfoKey(sk)[1]):
            try:
                nm, _val, _t = winreg.EnumValue(sk, j)
            except Exception:  # noqa: BLE001
                continue
            ent = _split_entry(nm)
            if not ent:
                continue
            langid, clsid, guid = ent
            name = _tip_desc(clsid, "0x0000" + langid, guid)
            if name:
                out.append(name)
    try:
        winreg.CloseKey(root)
    except Exception:  # noqa: BLE001
        pass
    return out


def _all_tip_imes() -> list[str]:
    """机器上登记的全部中文输入法（不区分有没有被启用）。"""
    import winreg

    out: list[str] = []
    for hive, base in (
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\CTF\TIP"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\CTF\TIP"),
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\CTF\TIP"),
    ):
        try:
            root = winreg.OpenKey(hive, base)
        except Exception:  # noqa: BLE001
            continue
        for i in range(winreg.QueryInfoKey(root)[0]):
            try:
                clsid = winreg.EnumKey(root, i)
                lp = winreg.OpenKey(root, clsid + "\\LanguageProfile")
            except Exception:  # noqa: BLE001
                continue
            for j in range(winreg.QueryInfoKey(lp)[0]):
                try:
                    lang = winreg.EnumKey(lp, j)
                    lk = winreg.OpenKey(lp, lang)
                except Exception:  # noqa: BLE001
                    continue
                if lang.lower() != "0x00000804":
                    continue
                for q in range(winreg.QueryInfoKey(lk)[0]):
                    try:
                        guid = winreg.EnumKey(lk, q)
                    except Exception:  # noqa: BLE001
                        continue
                    name = _tip_desc(clsid, lang, guid)
                    if name:
                        out.append(name)
        try:
            winreg.CloseKey(root)
        except Exception:  # noqa: BLE001
            pass
    return out


def _imm_imes() -> list[str]:
    """老式 IMM 输入法（.ime 文件那种，Win7 时代留下的）。"""
    import winreg

    out: list[str] = []
    try:
        root = winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows NT\CurrentVersion\IMM\IME"
        )
    except Exception:  # noqa: BLE001
        return out
    for i in range(winreg.QueryInfoKey(root)[0]):
        try:
            sub = winreg.EnumKey(root, i)
            sk = winreg.OpenKey(root, sub)
        except Exception:  # noqa: BLE001
            continue
        for val in ("Description", "Default"):
            try:
                v, _t = winreg.QueryValueEx(sk, val)
            except Exception:  # noqa: BLE001
                continue
            nm = _clean_name(v)
            if nm:
                out.append(_nice(nm))
                break
    try:
        winreg.CloseKey(root)
    except Exception:  # noqa: BLE001
        pass
    return out


def installed_imes() -> list[str]:
    """这台机器上装的中文输入法名字，去重保序。

    用户真正启用过的排前面，然后才是装了没启用的；第三方输入法（搜狗 / 讯飞 /
    QQ / 百度）只要装了就一定能在这里露名字，跟它注不注册键盘布局无关。
    """
    seen: list[str] = []
    for src in (_profile_imes(), _all_tip_imes(), _imm_imes()):
        for nm in src:
            nm = str(nm or "").strip()
            if not nm or nm in seen:
                continue
            # 「中文(简体) - 美式键盘」这类是键盘布局不是输入法，不算进去
            if "美式键盘" in nm or "us keyboard" in nm.lower():
                continue
            seen.append(nm)
    return seen


def describe() -> tuple[str, str]:
    """(英文键盘名, 中文输入法名)，没认到就是空串。

    名字取不到时按语言 ID 给个兜底串，界面上不会出现空括号。
    """
    en, cn = _pair_from(layouts())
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
    """窗口是不是几乎铺满它所在的那块屏 —— 无边框全屏的游戏都算。

    比的是窗口所在显示器的尺寸，不是主屏：多屏机器上游戏开在副屏也能认出来，
    缩放不一样也不会误判。
    """
    rect = wt.RECT()
    if not u32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(rect)):
        return False
    mi = _MONITORINFO()
    mi.cbSize = ctypes.sizeof(_MONITORINFO)
    mon = u32.MonitorFromWindow(wt.HWND(hwnd), MONITOR_DEFAULTTONEAREST)
    if mon and u32.GetMonitorInfoW(mon, ctypes.byref(mi)):
        area = mi.rcMonitor
    else:
        area = wt.RECT()
        area.right = u32.GetSystemMetrics(SM_CXSCREEN) or 1
        area.bottom = u32.GetSystemMetrics(SM_CYSCREEN) or 1
    w = rect.right - rect.left
    h = rect.bottom - rect.top
    aw = max(1, area.right - area.left)
    ah = max(1, area.bottom - area.top)
    return w >= aw * 0.85 and h >= ah * 0.85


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
        self._hkl_en, self._hkl_cn = _pair_from(layouts())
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

    @property
    def can_chinese(self) -> bool:
        """这台机器上有没有第二个能切过去的中文布局。"""
        return bool(self._hkl_cn)

    def last_error(self) -> str:
        return hint()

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
