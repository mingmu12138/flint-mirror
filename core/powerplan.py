# -*- utf-8 -*-
"""定时关机：把「几点关」这句话变成到点执行的动作。

只做三件事 —— 解析时间、守着计时、到点执行。不联网、不写注册表、不动系统策略。

安全边界是有意收窄的：

    · 只接 30 秒之后、24 小时以内的目标；超出这个范围直接拒
    · 到点前 60 秒先提示一次，那时还能撤
    · 真执行时用 `shutdown /t 30`，系统自己还留 30 秒，`shutdown /a` 能撤
    · 计划不写进配置，只活在这一场运行里 —— 免得隔天开机发现
      "昨天定的关机还在"，那种意外比忘记关机糟得多

界面那边只管调用，判断都留在这里，手机和电脑走同一套。
"""

from __future__ import annotations

import ctypes
import re
import subprocess
from datetime import datetime, timedelta
from typing import Optional, Tuple

MODES = {"off": "关机", "reboot": "重启", "sleep": "睡眠"}

MIN_AHEAD = 30          # 目标至少要比现在晚这么多秒
MAX_AHEAD = 24 * 3600   # 最多提前一天
WARN_AHEAD = 60         # 到点前多少秒给提示

_CN = {
    "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}

_CLOCK = re.compile(
    r"(?:(上午|下午|中午|晚上|夜里|凌晨|早上|傍晚)\s*)?"
    r"(\d{1,2}|[零一二两三四五六七八九十]{1,3})\s*[点:：]\s*"
    r"(半|\d{1,2}|[零一二两三四五六七八九十]{1,3})?\s*分?"
)
_HHMM = re.compile(r"(\d{1,2})\s*[:：]\s*(\d{1,2})")
_DUR = re.compile(
    r"(\d+(?:\.\d+)?|[零一二两三四五六七八九十]+)\s*个?\s*(小时|钟头|分钟|分)"
)


def _num(tok: str) -> Optional[int]:
    """阿拉伯数字或中文数字 → int；认不出来返回 None。"""
    tok = (tok or "").strip()
    if not tok:
        return None
    if tok.isdigit():
        return int(tok)
    if tok in _CN:
        return _CN[tok]
    # 十、十一、二十、二十三 这类
    if "十" in tok:
        head, _, tail = tok.partition("十")
        h = _CN.get(head, 0) if head else 1
        t = _CN.get(tail, 0) if tail else 0
        if head and head not in _CN:
            return None
        if tail and tail not in _CN:
            return None
        return h * 10 + t
    return None


def _clock_of(text: str, now: datetime) -> Optional[datetime]:
    """从「23:30」「11点半」「晚上11点」这类说法里解出时刻。"""
    low = (text or "").strip().replace("時", "点").replace("时", "点")

    m = _HHMM.search(low)
    word = ""
    if m:
        hh, mm = int(m.group(1)), int(m.group(2))
        # "08:05" 这种带前导零的是明确的 24 小时制，别再猜加 12
        if len(m.group(1)) == 2 and m.group(1).startswith("0"):
            word = "明确"
    else:
        m = _CLOCK.search(low)
        if not m:
            return None
        word = m.group(1) or ""
        hh = _num(m.group(2) or "")
        if hh is None:
            return None
        mm_raw = (m.group(3) or "").strip()
        if mm_raw == "半":
            mm = 30
        elif mm_raw:
            mm = _num(mm_raw)
            if mm is None:
                return None
        else:
            mm = 0
        # 12 小时制的口语：下午/晚上/夜里 加 12，凌晨/早上 保持
        if word in ("下午", "晚上", "夜里", "傍晚") and hh < 12:
            hh += 12
        elif word == "中午" and hh < 11:
            hh += 12

    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return None

    # 只说了时刻没说哪天：在今天和明天里找最近的那个未来时刻。
    # 另外，没带时段词的 1–12 点再补一个 +12 的候选 —— 晚上八点说「11点半」
    # 指的是 23:30，不是在说明天上午。
    hours = [hh]
    if not word and 1 <= hh <= 12:
        hours.append(hh + 12)

    best = None
    for h in hours:
        for day in (0, 1):
            at = (now + timedelta(days=day)).replace(
                hour=h, minute=mm, second=0, microsecond=0
            )
            if at <= now:
                continue
            if (at - now).total_seconds() > MAX_AHEAD:
                continue
            if best is None or at < best:
                best = at
    return best


def _dur_of(text: str, now: datetime) -> Optional[datetime]:
    """从「30 分钟后」「半小时后」「一个半小时」里解出目标时间。"""
    low = (text or "").strip()
    if not low:
        return None

    total = 0.0
    hit = False

    # 带「半」的说法先摘掉，剩下的再交给通用单位匹配
    for frag, secs in (("一个半小时", 5400), ("个半小时", 5400),
                       ("半个小时", 1800), ("半小时", 1800), ("半点", 1800)):
        if frag in low:
            total += secs
            hit = True
            low = low.replace(frag, " ", 1)
            break

    for m in _DUR.finditer(low):
        v = _num(m.group(1))
        if v is None:
            continue
        unit = m.group(2)
        total += v * (3600 if unit in ("小时", "钟头") else 60)
        hit = True

    if not hit or total <= 0:
        return None
    return now + timedelta(seconds=total)


def parse_when(text: str, now: Optional[datetime] = None) -> Tuple[Optional[datetime], str]:
    """一句话 → (目标时间, 说明)。解不出来时返回 (None, 原因)。

    先看时长，再看时刻 —— 「半小时后」里也带"时"字，顺序反了会解歪。
    """
    now = now or datetime.now()
    raw = (text or "").strip()
    if not raw:
        return None, "说个时间，比如 23:30、11点半、30分钟后"

    want_tomorrow = ("明天" in raw) or ("明早" in raw) or ("明晚" in raw)

    at = _dur_of(raw, now)
    if at is None:
        at = _clock_of(raw, now)
        if at is not None and want_tomorrow:
            base = now + timedelta(days=1)
            at = base.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)
            if at <= now + timedelta(seconds=MIN_AHEAD):
                at += timedelta(days=1)

    if at is None:
        return None, "没看懂这个时间，试试 23:30、11点半、30分钟后"

    gap = (at - now).total_seconds()
    if gap < MIN_AHEAD:
        return None, "时间太近了，至少留 30 秒"
    if gap > MAX_AHEAD:
        return None, "最多只能定到 24 小时以内"

    return at, _describe(at, now)


def _describe(at: datetime, now: datetime) -> str:
    """给人看的一句话：今天 23:30 / 明天 09:00。"""
    if at.date() == now.date():
        day = "今天"
    elif at.date() == (now + timedelta(days=1)).date():
        day = "明天"
    else:
        day = at.strftime("%m-%d")
    return "%s %s" % (day, at.strftime("%H:%M"))


def parse_mode(text: str) -> str:
    """从一句话里认出要关机、重启还是睡眠；认不出按关机。"""
    low = (text or "").lower()
    if any(k in low for k in ("重启", "重开机", "reboot", "restart")):
        return "reboot"
    if any(k in low for k in ("睡眠", "休眠", "sleep")):
        return "sleep"
    return "off"


# ---------------------------------------------------------------------------
# 留痕
# ---------------------------------------------------------------------------
def _log_path():
    """audit.log 与 security.log 同级，都在数据目录下。"""
    try:
        from core.store import app_dir

        return app_dir() / "audit.log"
    except Exception:  # noqa: BLE001
        return None


def _audit(action: str, mode: str = "", source: str = "", code: str = "",
           result: str = "") -> None:
    """关机 / 重启 / 睡眠留一行痕。

    这三件事不可撤销（系统那 30 秒的撤销窗口一过就没了），要事后能回答
    「谁、从哪条路、什么时候、让这台机器关掉」。只记四类事件：

        set     定下计划（含目标时刻与模式）
        cancel  撤掉计划
        fire    到点动手了
        error   动手失败

    字段固定六列、Tab 分隔：时间、动作、模式、来源、连接码、结果。
    不记就不写文件，写失败也不影响动作本身。
    """
    p = _log_path()
    if p is None:
        return
    try:
        line = "%s\t%s\t%s\t%s\t%s\t%s\n" % (
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            action,
            MODES.get(mode, mode or "-"),
            source or "-",
            code or "-",
            result or "-",
        )
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# 执行
# ---------------------------------------------------------------------------
def abort_pending() -> None:
    """撤掉系统层面已经开始的关机倒计时（`shutdown /t` 那段）。"""
    try:
        subprocess.run(["shutdown", "/a"], capture_output=True, timeout=8)
    except Exception:  # noqa: BLE001
        pass


def execute(mode: str, source: str = "", code: str = "") -> bool:
    """真的动手。用了 30 秒的缓冲，这 30 秒里 `shutdown /a` 还能救回来。"""
    mode = mode if mode in MODES else "off"
    ok = False
    try:
        if mode == "sleep":
            # 0=不休眠到磁盘，1=允许待机，0=不强制
            ok = bool(ctypes.windll.powrprof.SetSuspendState(0, 1, 0))
        else:
            flag = "/r" if mode == "reboot" else "/s"
            note = "燧镜：%s" % MODES[mode]
            subprocess.Popen(
                ["shutdown", flag, "/t", "30", "/c", note],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            ok = True
    except Exception:  # noqa: BLE001
        ok = False
    _audit("fire" if ok else "error", mode, source, code,
           "ok" if ok else "调用失败")
    return ok


def preview(text: str, now: Optional[datetime] = None) -> Tuple[Optional[datetime], str, str]:
    """手机端想先确认再定：返回 (时间, 说明, 模式)。"""
    at, why = parse_when(text, now)
    return at, why, parse_mode(text)


# ---------------------------------------------------------------------------
# 计时
# ---------------------------------------------------------------------------
from PySide6 import QtCore  # noqa: E402  （纯解析部分不依赖 Qt，放这儿免得顶层耦合）


class Plan(QtCore.QObject):
    """一次只守一个计划。

    同一时刻只允许一个 —— 两个计划互相打架，到点了到底关不关，
    与其定义优先级，不如直接不让它出现。
    """

    changed = QtCore.Signal()     # 设了、撤了、执行完了
    warn = QtCore.Signal(int)     # 到点前提示，参数是剩余秒数
    fire = QtCore.Signal(str)     # 到点动手了，参数是模式

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._at: Optional[datetime] = None
        self._mode = "off"
        self._warned: set = set()
        self._source = ""      # 这个计划是谁定的：桌面 / 局域网 / Tailscale / 公网
        self._code = ""        # 手机那边用的是哪一枚连接码
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._tick)
        # 秒表常驻，不在 set/cancel 里启停 —— 手机端是从 HTTP 线程调进来的，
        # 跨线程去 start/stop 一个 QTimer 会踩到 Qt 的线程规则。
        # 这里只让它在主线程读时间，每次空转成本可以忽略。
        self._timer.start()

    # -- 查 ----------------------------------------------------------------
    @property
    def active(self) -> bool:
        return self._at is not None

    def left(self) -> int:
        if self._at is None:
            return 0
        return max(0, int((self._at - datetime.now()).total_seconds()))

    def state(self) -> dict:
        if self._at is None:
            return {"on": False, "mode": self._mode, "left": 0}
        return {
            "on": True,
            "at": self._at.strftime("%Y-%m-%d %H:%M"),
            "at_text": _describe(self._at, datetime.now()),
            "left": self.left(),
            "mode": self._mode,
            "mode_text": MODES.get(self._mode, "关机"),
        }

    # -- 改 ----------------------------------------------------------------
    def set(self, at: datetime, mode: str = "off", source: str = "",
            code: str = "") -> bool:
        gap = (at - datetime.now()).total_seconds()
        if gap < MIN_AHEAD or gap > MAX_AHEAD:
            _audit("reject", mode, source, code, "超出可定范围")
            return False
        self._at = at
        self._mode = mode if mode in MODES else "off"
        self._source = source or ""
        self._code = str(code or "")
        self._warned.clear()
        _audit("set", self._mode, self._source, self._code,
               at.strftime("%Y-%m-%d %H:%M"))
        self.changed.emit()
        return True

    def cancel(self, source: str = "", code: str = "") -> bool:
        had = self._at is not None
        if had:
            # 谁撤的不一定等于谁定的，优先记这一次的来路
            _audit("cancel", self._mode, source or self._source,
                   code or self._code, "撤销")
        self._at = None
        self._warned.clear()
        abort_pending()          # 万一已经进了系统那 30 秒倒计时，一并撤
        if had:
            self.changed.emit()
        return had

    # -- 走秒 --------------------------------------------------------------
    def _tick(self) -> None:
        at = self._at
        if at is None:
            return
        left = (at - datetime.now()).total_seconds()
        if left > 0:
            for mark in (WARN_AHEAD, 10):
                if left <= mark and mark not in self._warned:
                    self._warned.add(mark)
                    self.warn.emit(mark)
            return
        mode = self._mode
        src, code = self._source, self._code
        self._at = None
        execute(mode, src, code)
        self.fire.emit(mode)
        self.changed.emit()

