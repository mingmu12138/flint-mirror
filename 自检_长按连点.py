# -*- utf-8 -*-
"""长按连点：Raw Input 那条链跟界面接得对不对。

真按住鼠标这件事没法自动测，所以这里把「硬件报了什么事」这一层直接喂进去，
看状态机有没有按预期发 held(True) / held(False)；再用真窗口确认勾选框跟
「开始连点」按钮不会打架。
"""
import ctypes
import os
import sys

# 这条链要真的窗口句柄：离屏平台建不出 HWND，RegisterRawInputDevices 会报 87
os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6 import QtWidgets       # noqa: E402

from core import mouse_hold         # noqa: E402

ok = fail = 0


def check(label, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  [OK] {label}")
    else:
        fail += 1
        print(f"  [!!] {label}  {detail}")


print("== 结构对齐 ==")
check("RAWINPUTHEADER 40 位下 24 字节",
      ctypes.sizeof(mouse_hold.RAWINPUTHEADER) in (16, 24),
      str(ctypes.sizeof(mouse_hold.RAWINPUTHEADER)))
check("RAWINPUT 装得下一个鼠标事件",
      ctypes.sizeof(mouse_hold.RAWINPUT) >= 40,
      str(ctypes.sizeof(mouse_hold.RAWINPUT)))
check("鼠标结构的 flags 读在正确位置",
      mouse_hold.RAWMOUSE.u.offset == 4,
      str(mouse_hold.RAWMOUSE.u.offset))

print("\n== 三个键的位互不重叠 ==")
for name, (dn, up) in mouse_hold.BUTTON_FLAGS.items():
    check(f"{name} 的按下/松开位不同", dn != up and dn & up == 0, f"{dn:#06x}/{up:#06x}")
allb = []
for dn, up in mouse_hold.BUTTON_FLAGS.values():
    allb += [dn, up]
check("六个位没有重复", len(set(allb)) == 6, str(allb))

print("\n== 状态机 ==")
seen = []
w = mouse_hold.HoldWatcher()
w.held.connect(lambda v: seen.append(v))
w._button = "left"

w._on_flags(0x0001)          # 真按下
check("按下发一次", seen == [True], str(seen))
w._on_flags(0x0001)          # 按住期间系统可能重复报按下
check("按住不重复发", seen == [True], str(seen))
w._on_flags(0x0002)          # 松开
check("松开发一次", seen == [True, False], str(seen))
w._on_flags(0x0002)          # 再报一次松开
check("重复松开不发", seen == [True, False], str(seen))

seen.clear()
w._button = "right"
w._on_flags(0x0001)
check("换成右键后左键位不再算数", seen == [], str(seen))
w._on_flags(0x0004)
check("右键位才算", seen == [True], str(seen))
w._on_flags(0x0010)
check("中键位不算右键", seen == [True], str(seen))
w._on_flags(0x0008)
check("右键松开", seen == [True, False], str(seen))

print("\n== 连点器联动 ==")
from core import autoclick          # noqa: E402

clicker = autoclick.Clicker()
check("松手时停得掉（本来没开也不报错）", clicker.stop() is False)


class _Fake:
    """只够 ClickWin 建起来用：它要的东西就那么几样。"""

    def __init__(self):
        self.clicker = autoclick.Clicker()
        self.ac_btn_key = "left"
        self.ac_cps = 10.0
        self.ac_hold = False
        self.cfg = None
        self.notes = []

    def notify(self, key, title, body, warn=False):
        self.notes.append((key, title, body, warn))

    def set_ac_btn(self, key):
        self.ac_btn_key = str(key or "left")

    def set_ac_cps(self, n):
        self.ac_cps = float(n)

    def _refresh_click_tiles(self):
        pass


print("\n== 小窗 ==")
app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
try:
    fake = _Fake()
    win = __import__("gui").AutoClickWindow(fake)
    check("勾选框在", hasattr(win, "chk_hold"))
    check("默认不勾", win.chk_hold.isChecked() is False)
    check("默认按钮是「开始连点」", win.go_btn.text() == "开始连点", win.go_btn.text())
    check("默认按钮可点", win.go_btn.isEnabled() is True)

    win.chk_hold.setChecked(True)
    check("勾上后按钮变待命", win.go_btn.text() == "待命中", win.go_btn.text())
    check("待命时按钮不能再点", win.go_btn.isEnabled() is False)
    check("钩子装上了", win.watcher is not None and win.watcher.running)
    check("提示写在状态位", "按住左键" in win.badge.text(), win.badge.text())

    win.cmb_btn.setCurrentIndex(1)
    check("换键后仍在待命", win.watcher is not None and win.watcher._button == "right",
          getattr(win.watcher, "_button", ""))

    win.chk_hold.setChecked(False)
    check("取消勾选回到普通模式", win.go_btn.text() in ("开始连点", "停止"), win.go_btn.text())
    check("钩子卸掉了", win.watcher is None)

    win.chk_hold.setChecked(True)
    win.close()
    check("关窗顺手卸掉钩子", win.watcher is None)
except Exception as exc:  # noqa: BLE001
    check("小窗能建起来并跑通", False, f"{type(exc).__name__}: {exc}")

print(f"\n通过 {ok} 项，失败 {fail} 项")
sys.exit(1 if fail else 0)
