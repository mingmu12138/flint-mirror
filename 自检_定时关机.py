"""定时关机的自检：时间解析对不对、护栏有没有、到点是不是真发、手机路由在不在。

不真的关机 —— 执行那一步在这里被换成记账，谁调了、调的是什么模式，都能看见。
"""

from __future__ import annotations

import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from PySide6 import QtCore  # noqa: E402

from core import powerplan as P  # noqa: E402

_fails = []


def check(name: str, got, want) -> None:
    ok = got == want
    print("%s %-46s → %r" % ("[OK]  " if ok else "[FAIL]", name, got))
    if not ok:
        _fails.append(name)
        print("        期望 %r" % (want,))


NOW = datetime(2026, 12, 27, 20, 0, 0)


def test_parse() -> None:
    print("\n── 时间解析（基准 2026-12-27 20:00）──")
    cases = [
        ("23:30", "12-27 23:30"),
        ("23：30", "12-27 23:30"),
        ("晚上11点半", "12-27 23:30"),
        ("11点半", "12-27 23:30"),      # 晚上八点说「11点半」= 今晚 23:30
        ("9点", "12-27 21:00"),
        ("明天7点", "12-28 07:00"),
        ("凌晨1点", "12-28 01:00"),
        ("30分钟后", "12-27 20:30"),
        ("半小时后", "12-27 20:30"),
        ("半个小时", "12-27 20:30"),
        ("一个半小时", "12-27 21:30"),
        ("90分钟", "12-27 21:30"),
        ("2小时后", "12-27 22:00"),
        ("二小时", "12-27 22:00"),
        ("08:05", "12-28 08:05"),       # 带前导零 = 明确 24 小时制
    ]
    for text, want in cases:
        at, _ = P.parse_when(text, NOW)
        got = at.strftime("%m-%d %H:%M") if at else None
        check("解 %s" % text, got, want)


def test_guard() -> None:
    print("\n── 护栏 ──")
    at, why = P.parse_when("", NOW)
    check("空字符串拒掉", at, None)
    check("空字符串有话说", bool(why), True)

    at, why = P.parse_when("明天晚上11点", NOW)
    check("超 24 小时拒掉", at, None)

    # 差 15 秒：就在眼前，但不够 30 秒的缓冲，不该接
    at, why = P.parse_when("20:00", datetime(2026, 12, 27, 19, 59, 45))
    check("太近的拒掉", at, None)
    check("太近也有提示", "30 秒" in why, True)

    at, why = P.parse_when("20:01", NOW)
    check("一分钟后就接", at is not None, True)

    at, why = P.parse_when("111", NOW)
    check("看不懂的说法拒绝", at, None)


def test_mode() -> None:
    print("\n── 模式识别 ──")
    check("关我电脑 → 关机", P.parse_mode("11点关我电脑"), "off")
    check("11点重启 → 重启", P.parse_mode("11点重启"), "reboot")
    check("1点睡眠 → 睡眠", P.parse_mode("1点睡眠"), "sleep")
    check("默认关机", P.parse_mode("11点"), "off")


def test_plan() -> None:
    print("\n── 计划状态机 ──")
    app = QtCore.QCoreApplication.instance() or QtCore.QCoreApplication([])

    fired = []
    real_execute = P.execute
    P.execute = lambda mode, *a: fired.append(mode) or True   # 不真关机，只记账
    try:
        plan = P.Plan()
        check("一开始没计划", plan.state()["on"], False)

        # 护栏：太近的元素塞不进去
        check("太近的设不进去", plan.set(datetime.now() + timedelta(seconds=5)), False)
        check("一天以外的设不进去", plan.set(datetime.now() + timedelta(days=2)), False)

        check("正常能设", plan.set(datetime.now() + timedelta(hours=1), "off"), True)
        st = plan.state()
        check("状态说开着", st["on"], True)
        check("模式跟着走", st["mode"], "off")
        check("剩余时间在 3500–3610 秒之间", 3500 <= st["left"] <= 3610, True)

        # 同一时刻只允许一个：再设一次就顶掉前一个
        check("再设一个顶掉旧的", plan.set(datetime.now() + timedelta(hours=2), "reboot"), True)
        check("模式换成重启", plan.state()["mode"], "reboot")

        check("撤得掉", plan.cancel(), True)
        check("撤完就空", plan.state()["on"], False)
        check("空的时候再撤不算有", plan.cancel(), False)

        # 到点：把目标时间压到 1 秒后，靠事件循环走过去
        plan.set(datetime.now() + timedelta(hours=1), "sleep")
        plan._at = datetime.now() + timedelta(seconds=1)
        end = time.time() + 3.0
        while time.time() < end and not fired:
            app.processEvents()
            time.sleep(0.05)
        check("到点执行了", fired, ["sleep"])
        check("执行完计划清空", plan.state()["on"], False)
    finally:
        P.execute = real_execute


def test_wiring() -> None:
    print("\n── 接线（源码层面）──")
    lan = (ROOT / "core" / "clipboard_lan.py").read_text(encoding="utf-8")
    gui = (ROOT / "gui.py").read_text(encoding="utf-8")
    check("HTTP 有 /api/power", 'path == "/api/power"' in lan, True)
    check("手机页面有电源卡", 'id="pwhint"' in lan, True)
    check("手机页面有直说时间", 'id="pwin"' in lan, True)
    check("手机页面有取消", 'id="pwoff"' in lan, True)
    check("bridge 上挂了 power", "self.power = None" in lan, True)
    check("主窗口建了计时器", "self.power = powerplan.Plan(self)" in lan or
          "self.power = powerplan.Plan(self)" in gui, True)
    check("桥拿到的是同一个", "self.lan.power = getattr(self.win, \"power\", None)" in gui, True)
    # ToolsCard 比 Plan 先构造，上面那行拿到的是 None；必须有人事后补挂
    check("计时器建好后补挂给桥", "self.tools_card.lan.power = self.power" in gui, True)
    check("手机页面有常驻提示", 'id="pwisle"' in lan, True)
    check("托盘有入口", "set_power_plan(30, \"off\")" in gui, True)
    check("到点前有提示", 'notify("phone.power_soon"' in gui, True)

    act = (ROOT / "_android" / "app" / "src" / "com" / "flint" / "phone"
           / "YuanJingActivity.java")
    if act.is_file():
        src = act.read_text(encoding="utf-8", errors="replace")
        check("手机页面由电脑端提供（APK 不用重打）",
              "web.loadUrl(" in src.replace(" ", ""), True)
    else:
        print("   （没找到 YuanJingActivity.java，跳过）")


def main() -> int:
    test_parse()
    test_guard()
    test_mode()
    test_plan()
    test_wiring()

    print()
    if _fails:
        print("失败 %d 项：%s" % (len(_fails), "、".join(_fails)))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
