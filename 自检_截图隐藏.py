# -*- utf-8 -*-
"""自检：截图时燧镜要不要让开。

两大类：
1. 静态（AST + 源码文本）：结构、开关接线、菜单与设置页同步
2. 行为（离屏跑真的 shot_region）：抓屏那一刻窗口必须已经不可见

跑法：python -X utf8 自检_截图隐藏.py（用工程的 .venv313）
"""
from __future__ import annotations

import ast
import io
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
GUI = ROOT / "gui.py"
STO = ROOT / "core" / "store.py"

PASS, FAIL = [], []


def ok(name, cond, note=""):
    (PASS if cond else FAIL).append(name + (("  " + str(note)) if note else ""))


def load(p):
    return io.open(p, encoding="utf-8", newline="").read().replace("\r\n", "\n")


g_src = load(GUI)
s_src = load(STO)
g_tree = ast.parse(g_src)
s_tree = ast.parse(s_src)
g_lines = g_src.splitlines()


def func(tree, name):
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name:
            return n
    return None


def body(node):
    return "\n".join(g_lines[node.lineno - 1:node.end_lineno]) if node else ""


# ---------------- 静态 ----------------
ann = [n for n in ast.walk(s_tree) if isinstance(n, ast.AnnAssign)
       and getattr(n.target, "attr", None) == "shot_hide"]
ok("配置里有 shot_hide", bool(ann))
ok("配置默认开", bool(ann) and isinstance(ann[0].value, ast.Constant) and ann[0].value.value is True)
ok("读配置时兜底 True", 'raw.get("shot_hide", True)' in s_src)
ok("写配置时带上", '"shot_hide": self.shot_hide,' in s_src)

need = ["shot_full", "_do_full_shot", "shot_region", "_do_region_shot",
        "_region_cancel", "_region_done", "set_shot_hide", "_sync_shot_hide_act"]
missing = [n for n in need if func(g_tree, n) is None]
ok("八个方法齐全", not missing, missing)

f_full = body(func(g_tree, "shot_full"))
f_region = body(func(g_tree, "shot_region"))
f_doreg = body(func(g_tree, "_do_region_shot"))
f_cancel = body(func(g_tree, "_region_cancel"))
f_set = body(func(g_tree, "set_shot_hide"))

ok("全屏截图看开关", 'getattr(self.cfg, "shot_hide", True)' in f_full)
ok("全屏截图先藏再抓", 0 <= f_full.find("self.hide()") < f_full.find("_do_full_shot"))
ok("框选里不再先抓屏", "grab_screen" not in f_region)
ok("框选先藏再抓", 0 <= f_region.find("self.hide()") < f_region.find("_do_region_shot"))
ok("框选等桌面重绘 260ms", "QTimer.singleShot(260" in f_region)
ok("底图在窗口之外抓", "capture.grab_screen()" in f_doreg)
ok("抓完底图才建选区", 0 <= f_doreg.find("grab_screen") < f_doreg.find("RegionPicker"))
ok("抓屏失败把窗口放回来", "self.show()" in f_doreg)
ok("取消后抢回焦点", "self.raise_()" in f_cancel and "self.activateWindow()" in f_cancel)
ok("开关写进配置", "self.cfg.shot_hide" in f_set and "self.cfg.save()" in f_set)
ok("菜单重勾不触发信号", "blockSignals(True)" in body(func(g_tree, "_sync_shot_hide_act")))

ok("菜单有勾选项", '"全屏截图时隐藏燧镜"' in g_src)
ok("勾选项可勾", "act_hide.setCheckable(True)" in g_src)
ok("勾选接到 set_shot_hide", "act_hide.toggled.connect(self.set_shot_hide)" in g_src)
ok("菜单弹出时照配置重勾", "shot_menu.aboutToShow.connect(self._sync_shot_hide_act)" in g_src)
ok("设置页有同一开关", 'QCheckBox("全屏截图前先隐藏燧镜窗口")' in g_src)
ok("设置页接到主窗", "self.chk_shot_hide.toggled.connect(self.win.set_shot_hide)" in g_src)

f_remote = body(func(g_tree, "shot_remote"))
ok("手机截屏没被改", "grab_foreground_window" in f_remote)
f_delay = body(func(g_tree, "shot_delayed"))
ok("延迟截图仍先藏", "self.hide()" in f_delay)

# ---------------- 行为（离屏） ----------------
os.environ["QT_QPA_PLATFORM"] = "offscreen"
behave_ok = False
try:
    from PySide6 import QtCore, QtGui, QtWidgets  # noqa: F401

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    import gui

    events = []

    class Fake:
        """只留截图用到的那几个口子，别把整个主窗拖起来。"""

        def __init__(self, hide_self=True):
            self.vis = True
            self._shot_restore = False
            self._picker = None
            # 定时器和选区回调拿的是真的 MainWindow 方法，只把 self 换掉
            self._do_region_shot = gui.MainWindow._do_region_shot.__get__(self)
            self._region_cancel = gui.MainWindow._region_cancel.__get__(self)
            self._region_done = gui.MainWindow._region_done.__get__(self)
            self.cfg = type("C", (), {"shot_hide": hide_self, "save": lambda self=None: None})()

        def isVisible(self):
            return self.vis

        def hide(self):
            events.append("hide")
            self.vis = False

        def show(self):
            events.append("show")
            self.vis = True

        def raise_(self):
            events.append("raise")

        def activateWindow(self):
            events.append("activate")

        def notify(self, *a, **k):
            events.append("notify")

        def _after_shot(self, *a, **k):
            events.append("after")

    def make_grab(fake):
        def grab():
            events.append("grab_hidden" if not fake.vis else "grab_visible")
            return QtGui.QPixmap(24, 24), QtCore.QRect(0, 0, 24, 24)

        return grab

    # 一、框选：先藏，再抓
    fake = Fake()
    gui.capture.grab_screen = make_grab(fake)
    gui.MainWindow.shot_region(fake)
    ok("框选当场就藏了", events[:1] == ["hide"], events[:3])
    end = QtCore.QElapsedTimer()
    end.start()
    while end.elapsed() < 700 and "grab_hidden" not in events:
        app.processEvents()
        QtCore.QThread.msleep(10)
    ok("底图抓的是没有自己的屏幕", "grab_hidden" in events and "grab_visible" not in events, events[:4])
    picker = getattr(fake, "_picker", None)
    ok("拉起了选区遮罩", picker is not None)
    if picker is not None:
        picker.close()
    gui.MainWindow._region_cancel(fake)
    ok("取消后窗口回来", "show" in events and fake.vis is True, events)
    ok("回来时抢焦点", "raise" in events and "activate" in events)

    # 二、抓屏失败：窗口也要回来
    events.clear()
    fake2 = Fake()

    def boom():
        raise OSError("屏幕抓不了")

    gui.capture.grab_screen = boom
    gui.MainWindow.shot_region(fake2)
    end.restart()
    while end.elapsed() < 700 and "show" not in events:
        app.processEvents()
        QtCore.QThread.msleep(10)
    ok("抓屏失败会提示", "notify" in events, events)
    ok("抓屏失败窗口还回来", fake2.vis is True and "show" in events, events)

    behave_ok = True
except Exception as exc:  # noqa: BLE001
    ok("离屏行为验证", False, "%s: %s" % (type(exc).__name__, str(exc)[:120]))

for p in PASS:
    print("[PASS]", p)
for f in FAIL:
    print("[FAIL]", f)
print()
if FAIL:
    print("失败 %d 项 / 共 %d 项" % (len(FAIL), len(PASS) + len(FAIL)))
    sys.exit(1)
print("全部通过（%d 项）" % len(PASS))
