# -*- utf-8 -*-
"""自检：托盘角标点着的时候，正文能看、看过能撤。

两大类：
1. 静态（AST + 源码文本）：角标点亮、提示记录窗、菜单项、开面板引导
2. 行为（离屏跑真的 AppTray）：条数、悬停提示、上限、clear_badge 真的撤

跑法：python -X utf8 自检_提示记录.py（用工程的 .venv313）
"""
from __future__ import annotations

import ast
import io
import os
import re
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
    """按类取方法：AudioTray 也有 rebuild，别抓错人。"""
    for c in ast.walk(tree):
        if isinstance(c, ast.ClassDef) and c.name == cls_name:
            for n in c.body:
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name:
                    return n
    return None


# ---------------- 静态 ----------------
f_set = body(cls_func(g_tree, "AppTray", "set_badge"))
f_clear = body(cls_func(g_tree, "AppTray", "clear_badge"))
f_open = body(cls_func(g_tree, "AppTray", "_open_pending"))
f_rebuild = body(cls_func(g_tree, "AppTray", "rebuild"))
f_panel = body(func(g_tree, "show_panel"))
f_nudge = body(func(g_tree, "_nudge_pending"))

ok("set_badge 把正文记下来", "_pending.append(text)" in f_set)
ok("挂着的上限放到 30", "del self._pending[:-30]" in f_set)
ok("不再只留 4 条", "del self._pending[:-4]" not in f_set)
ok("提过的另存一份历史", "self._log.append(" in f_set)
ok("历史带时刻", 'time.strftime("%H:%M")' in f_set)
ok("历史上限 50 条", "del self._log[:-50]" in f_set)
ok("clear_badge 还在", "self._pending = []" in f_clear and "setIcon(app_icon())" in f_clear)
ok("撤角标不动历史", "_log" not in f_clear)

# 死代码检查：clear_badge 除了定义，必须有人真的调
ok("clear_badge 不再是死代码", "self.clear_badge()" in g_src,
   "定义 + 调用共 %d 处" % g_src.count("clear_badge"))
ok("提示记录窗看完就撤角标", 0 <= f_open.find("dlg.exec()") < f_open.find("self.clear_badge()"))
ok("提示记录窗列的是同一条队列", 'items = list(getattr(self, "_pending", []) or [])' in f_open)
ok("窗里给一条一条的正文", "for t in items:" in f_open and "box.addItem(str(t))" in f_open)
ok("一条都没有时说清楚", "没有未读。下次有提示，角标会再亮。" in f_open)
ok("窗里有最近提过那一段", '"最近提过"' in f_open)
ok("最近提过按时间倒着排", "for t in reversed(seen_items[-50:])" in f_open)
ok("一条没提过也说明白", "还没提过什么。" in f_open)
ok("窗放大了，两段都装得下", "dlg.resize(470, 520)" in f_open)
ok("窗的样式跟皮肤走", 'dlg.setStyleSheet(qss()' in f_open and "theme.render" in f_open)
ok("窗背景只补自己这一个", "QDialog { background: @bg-page; }" in f_open)

ok("菜单里有提示记录", '"提示记录 · %d 条没看" % unread' in f_rebuild)
ok("菜单入口常驻", '"提示记录（没有未读）"' in f_rebuild and "elif self._log:" in f_rebuild)
ok("一次都没提过也有入口", 'act_read = m.addAction("提示记录")' in f_rebuild)
ok("点菜单开窗", "self._open_pending" in f_rebuild)
ok("悬停提示保留未读段", '"有 %d 条提示没看（右键 → 提示记录）' in f_rebuild)
ok("悬停提示仍带状态", "目标档位" in f_rebuild and 'self.setToolTip(tip)' in f_rebuild)

ok("开面板会叫一句", "self._nudge_pending()" in f_panel)
ok("同一条数只叫一次", 'if n == getattr(self, "_pending_nudged", 0):' in f_nudge)
ok("叫的是托盘点右键", "托盘点右键" in f_nudge)
ok("没有未读就把计数归零", "self._pending_nudged = 0" in f_nudge)

ok("qss 里给窗内的列表定了样式", "QListWidget#PendingList {" in g_src)
ok("列表样式走皮肤变量", "background: @bg-sunken" in g_src and "color: @fg-1" in g_src)

# ---------------- 行为（离屏） ----------------
os.environ["QT_QPA_PLATFORM"] = "offscreen"
try:
    from PySide6 import QtWidgets, QtGui

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    import gui

    parent = QtWidgets.QWidget()
    cfg = type("C", (), {})()
    tray = gui.AppTray(parent, object(), cfg)

    ok("刚起来没有角标", tray.pending_count() == 0 and tray._badge == "")

    tray.set_badge(False, "普通一条")
    tray.set_badge(True, "重要一条")
    ok("两条都记下了", tray.pending_count() == 2, tray.pending_count())
    ok("重要那条标红", tray._badge == "critical")
    ok("悬停提示能读到正文", "普通一条" in tray.toolTip() and "重要一条" in tray.toolTip(),
       tray.toolTip()[:60])
    ok("悬停提示报了条数", "2 条提示没看" in tray.toolTip())
    ok("角标真的画上去了", tray.icon().cacheKey() != gui.app_icon().cacheKey())
    ok("历史也记下了", len(tray._log) == 2, len(tray._log))
    ok("历史带时刻", bool(re.match(r"\d\d:\d\d  ", tray._log[0])), tray._log[:1])

    for i in range(40):
        tray.set_badge(False, "第 %d 条" % i)
    ok("超过 30 条只留最近 30", tray.pending_count() == 30, tray.pending_count())
    ok("留的是最近的", "第 39 条" in tray.toolTip() and "第 0 条" not in tray.toolTip())

    # 看过就撤：把模态挡住，只验"关掉之后必须清干净"
    _real_exec = QtWidgets.QDialog.exec

    def _fake_exec(self):
        return 0

    QtWidgets.QDialog.exec = _fake_exec
    try:
        tray._open_pending()
    finally:
        QtWidgets.QDialog.exec = _real_exec
    ok("看过之后队列清空", tray.pending_count() == 0, tray.pending_count())
    ok("看过之后角标撤了", tray._badge == "")
    ok("看过之后图标回到原样", tray.icon().cacheKey() == gui.app_icon().cacheKey())
    ok("看过之后悬停提示复原", tray.toolTip() == gui.APP_NAME, tray.toolTip()[:40])
    ok("看过之后历史留着", len(tray._log) >= 40, len(tray._log))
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
