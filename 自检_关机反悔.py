# -*- utf-8 -*-
"""自检：定时关机在电脑端能反悔。

三件事：
1. 静态：倒计时条接在窗口底栏、撤销键连到 cancel_power_plan、60 秒有小窗、全屏不弹
2. 行为（离屏）：小窗文案说到点上，按「撤销计划」真的撤、并且收窗
3. 退路：托盘右键那一条还在

跑法：python -X utf8 自检_关机反悔.py（用工程的 .venv313）
"""
from __future__ import annotations

import ast
import io
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
GUI = ROOT / "gui.py"

PASS, FAIL = [], []


def ok(name, cond, note=""):
    (PASS if cond else FAIL).append(name + (("  " + str(note)) if note else ""))


def load(p):
    return io.open(p, encoding="utf-8", newline="").read().replace("\r\n", "\n")


g_src = load(GUI)
g_tree = ast.parse(g_src)
g_lines = g_src.splitlines()


def func(tree, name):
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name:
            return n
    return None


def body(node):
    return "\n".join(g_lines[node.lineno - 1:node.end_lineno]) if node else ""


def cls_func(tree, cls_name, name):
    for c in ast.walk(tree):
        if isinstance(c, ast.ClassDef) and c.name == cls_name:
            for n in c.body:
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name:
                    return n
    return None


# ---------------- 静态 ----------------
f_warn_init = body(cls_func(g_tree, "_PowerWarnWin", "__init__"))
f_undo = body(cls_func(g_tree, "_PowerWarnWin", "_on_undo"))
f_show = body(func(g_tree, "_show_power_warn"))
f_hide = body(func(g_tree, "_hide_power_warn"))
f_onwarn = body(func(g_tree, "_on_power_warn"))
f_refresh = body(func(g_tree, "_refresh_power_bar"))
f_changed = body(func(g_tree, "_on_power_changed"))
f_cancel = body(func(g_tree, "cancel_power_plan"))
f_build_ui = body(cls_func(g_tree, "MainWindow", "_build_ui"))
f_tray_rebuild = body(cls_func(g_tree, "AppTray", "rebuild"))

ok("小窗是个独立置顶窗", "_PowerWarnWin" in g_src
   and "WindowStaysOnTopHint" in f_warn_init)
ok("小窗不进任务栏、不抢焦点", "WA_ShowWithoutActivating" in f_warn_init)
ok("小窗给的是两个明确的选择", '"撤销计划"' in f_warn_init and '"就按计划走"' in f_warn_init)
ok("撤销键真去撤计划", "self.win.cancel_power_plan()" in f_undo)
ok("按下撤销先收窗", f_undo.find("self.hide()") < f_undo.find("cancel_power_plan"))
ok("60 秒那次才叫小窗", "self._show_power_warn(" in f_onwarn)
ok("真全屏才不弹窗挡人", "ntf.foreground_fullscreen()" in f_show)
ok("叫出来贴屏幕角上", "self.power_warn.pop_up()" in f_show)
ok("收窗有单独一条路", "w.hide()" in f_hide)

ok("倒计时条挂在窗口底栏", "self.power_bar" in f_build_ui and "foot.addWidget(self.power_bar)" in f_build_ui)
ok("底栏那个撤销键连到计划", "self.power_undo.clicked.connect(self.cancel_power_plan)" in f_build_ui)
ok("倒计时每秒刷一次", "self._power_timer.setInterval(1000)" in f_build_ui)
ok("倒计时读的是同一个计划", "self.power.state()" in f_refresh)
ok("剩多久写清楚了", '"还剩 %d 分 %02d 秒"' in f_refresh and '"还剩 %d 秒"' in f_refresh)
ok("没计划就收起来", "bar.setVisible(False)" in f_refresh)
ok("有计划才亮出来", "bar.setVisible(True)" in f_refresh)
ok("计划一变就刷倒计时", "self._refresh_power_bar()" in f_changed)
ok("撤计划时顺手收小窗", "self._hide_power_warn()" in f_cancel)
ok("托盘右键那条退路还在", '"取消这个计划"' in f_tray_rebuild)

# ---------------- 行为（离屏） ----------------
os.environ["QT_QPA_PLATFORM"] = "offscreen"
try:
    from PySide6 import QtWidgets

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    import gui

    class _FakeWin:
        def __init__(self):
            self.cancelled = 0

        def cancel_power_plan(self):
            self.cancelled += 1

    fake = _FakeWin()
    w = gui._PowerWarnWin(fake)
    w.set_text("重启", "今天 23:30", 60)
    ok("小窗标题说清是什么", "1 分钟重启" in w.head.text(), w.head.text())
    ok("小窗带上定在几点", "今天 23:30" in w.sub.text(), w.sub.text())
    ok("小窗给了撤销的路", w.undo.text() == "撤销计划")

    w.pop_up()
    ok("叫得出来", w.isVisible())

    w.undo.click()
    ok("按撤销真的撤了", fake.cancelled == 1, fake.cancelled)
    ok("按撤销之后窗收起来", not w.isVisible())

    w.pop_up()
    w.ok.click()
    ok("按「就按计划走」只收窗，不动计划", fake.cancelled == 1 and not w.isVisible(),
       fake.cancelled)
except Exception as exc:  # noqa: BLE001
    ok("离屏行为验证", False, "%s: %s" % (type(exc).__name__, str(exc)[:140]))

for p in PASS:
    print("[PASS]", p)
for f in FAIL:
    print("[FAIL]", f)
print()
if FAIL:
    print("失败 %d 项 / 共 %d 项" % (len(FAIL), len(PASS) + len(FAIL)))
    sys.exit(1)
print("全部通过（%d 项）" % len(PASS))
