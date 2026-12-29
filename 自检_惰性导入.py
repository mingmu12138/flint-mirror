# -*- utf-8 -*-
"""惰性模块的两条底线：顶层的名字真是惰性壳，且导入那一刻不会去碰它。

碰了就等于没惰性（还会把首次使用的延迟提前到启动），而且可能引出循环导入。
"""
import ast
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(r"C:\Users\1\Desktop\游戏助手")
sys.path.insert(0, str(ROOT))

from PySide6 import QtWidgets  # noqa: E402

app = QtWidgets.QApplication([])
import gui  # noqa: E402

LAZY = ["ace", "audioout", "autoeq", "crosshair", "recorder",
        "music", "musicapi", "clipboard_lan", "scrcpy_tool"]
fails = []


def check(name, ok, extra=""):
    print(("  OK   " if ok else "  FAIL ") + name + (("  — " + extra) if extra else ""))
    if not ok:
        fails.append(name)


print("[1/2] 顶层名字都是惰性壳")
for name in LAZY:
    obj = getattr(gui, name, None)
    check("%-13s 是 _LazyModule" % name, isinstance(obj, gui._LazyModule),
          type(obj).__name__)

print("[2/2] 导入那一刻不碰这些名字")
tree = ast.parse((ROOT / "gui.py").read_text(encoding="utf-8"))
hits = []


def walk(node):
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue  # 函数体导入时不执行
        if isinstance(child, ast.Name) and child.id in LAZY \
                and isinstance(child.ctx, ast.Load):
            hits.append((child.lineno, child.id))
        if isinstance(child, ast.Attribute) and isinstance(child.value, ast.Name):
            if child.value.id in LAZY and isinstance(child.ctx, ast.Load):
                hits.append((child.lineno, child.value.id))
        walk(child)


walk(tree)
check("模块级/类体里没有引用", not hits,
      "、".join("%s:%d" % (n, ln) for ln, n in hits[:6]))

print()
if fails:
    print("失败 %d 项：%s" % (len(fails), "、".join(fails)))
    sys.exit(1)
print("全部通过")
