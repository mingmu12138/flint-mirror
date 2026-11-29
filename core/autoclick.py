"""鼠标连点器：后台线程按固定频率在当前位置点头。

定位是「替你按住鼠标」——不移动光标、不找窗口、不注入，只发真实鼠标事件，
所以前台是游戏也是在游戏里点。频率只保证比手稳，50 次/秒封顶；
再快多数游戏也接不住，按帧处理的一帧只认一次。
"""

from __future__ import annotations

import threading
from typing import Optional

BUTTON_LABEL = {"left": "左键", "right": "右键", "middle": "中键"}
MAX_CPS = 50.0
MIN_CPS = 1.0
# 按下和抬起之间留的缝：太小部分游戏会当成一次（没有按下沿）
PRESS_GAP = 0.012


class Clicker:
    """一次只跑一个线程；已经在点的时候再 start 算什么都不做。"""

    def __init__(self) -> None:
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._button = "left"
        self._cps = 10.0
        self._count = 0
        self._lock = threading.Lock()

    @property
    def is_running(self) -> bool:
        t = self._thread
        return t is not None and t.is_alive()

    @property
    def count(self) -> int:
        with self._lock:
            return self._count

    def state(self) -> str:
        if not self.is_running:
            return "没在点"
        return (
            f"{BUTTON_LABEL.get(self._button, self._button)} · "
            f"{self._cps:g} 次/秒 · 已点 {self.count}"
        )

    def start(self, button: str = "left", cps: float = 10.0) -> tuple[bool, str]:
        """开始点。返回 (是不是点起来了, 说给人听的一句)。"""
        if self.is_running:
            return True, "已经在点了"
        try:
            from core import input_send       # 延迟拿：非 Windows 上这模块根本导不进来
        except Exception as exc:              # noqa: BLE001
            return False, f"这台机器发不了鼠标事件（{exc}）"
        btn = str(button or "left")
        if btn not in BUTTON_LABEL:
            return False, "只支持左键 / 右键 / 中键"
        try:
            rate = float(cps)
        except (TypeError, ValueError):
            rate = 10.0
        rate = max(MIN_CPS, min(MAX_CPS, rate))
        self._button = btn
        self._cps = rate
        with self._lock:
            self._count = 0
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, args=(input_send, btn, rate),
            daemon=True, name="autoclick",
        )
        self._thread.start()
        return True, f"开始连点：{BUTTON_LABEL[btn]} {rate:g} 次/秒"

    def stop(self) -> bool:
        """停下。返回停之前是不是真的在点。"""
        was = self.is_running
        self._stop.set()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=1.0)
        self._thread = None
        return was

    def _loop(self, api, btn: str, cps: float) -> None:
        gap = 1.0 / cps
        press = min(PRESS_GAP, gap * 0.4)
        while not self._stop.is_set():
            if not api.mouse_event(btn, True):
                break
            if self._stop.wait(press):
                api.mouse_event(btn, False)   # 停下来时把按住的那一下抬起来，别卡在按下
                break
            api.mouse_event(btn, False)
            with self._lock:
                self._count += 1
            rest = gap - press
            if rest > 0 and self._stop.wait(rest):
                break
