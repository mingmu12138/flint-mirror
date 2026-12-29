# -*- utf-8 -*-
"""手画图标跟不跟皮肤：主页那四格、状态栏音频图标、模组方块。

这些图标是画进 pixmap 的，样式表管不到。切皮肤时如果不重画，
就会一直留着上一个主题的主色 —— 看得见，但改配置改不掉。
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6 import QtGui, QtWidgets   # noqa: E402

import gui                              # noqa: E402
from core import theme                  # noqa: E402

ok = fail = 0


def check(label, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  [OK] {label}")
    else:
        fail += 1
        print(f"  [!!] {label}  {detail}")


def dominant(pm) -> str:
    """pixmap 里出现最多的不透明颜色，用来判断图标线条是什么色。"""
    img = pm.toImage()
    tally = {}
    for y in range(0, img.height()):
        for x in range(0, img.width()):
            c = img.pixelColor(x, y)
            if c.alpha() < 160:
                continue
            k = c.name()
            tally[k] = tally.get(k, 0) + 1
    if not tally:
        return ""
    return max(tally.items(), key=lambda kv: kv[1])[0]


app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

themes = [t for t in theme.available() if t.colors.get("accent")]
check("主题列表读得到", len(themes) >= 2, f"只有 {len(themes)} 套")
if len(themes) < 2:
    print("\n主题不够两套，跳过")
    sys.exit(1)

a, b = themes[0], themes[1]
accent_a = a.colors.get("accent", "").lower()
accent_b = b.colors.get("accent", "").lower()
check("两套主题主色不同", accent_a != accent_b, f"{accent_a} / {accent_b}")

print("\n== 主页四格 ==")
cards = {}
theme.set_current(a.key)
for title, kind in (("连接手机", "phone"), ("文件互传", "share"),
                    ("手机投屏", "cast"), ("远镜", "far")):
    cards[title] = gui.ToolCard(title, kind)
    got = dominant(cards[title].icon.pixmap())
    check(f"{title} 起手就是本主题主色", got == accent_a, f"画出来 {got}，主色 {accent_a}")

print("\n== 切皮肤后重画 ==")
theme.set_current(b.key)
gui.apply_theme()
for title, card in cards.items():
    got = dominant(card.icon.pixmap())
    check(f"{title} 跟着变成 {accent_b}", got == accent_b, f"还是 {got}")

print("\n== 方块入口 ==")
theme.set_current(a.key)
tile = gui.ToolTile("测试", "clip", size=72)
check("ToolTile 起手是本主题主色", dominant(tile.icon.pixmap()) == accent_a,
      dominant(tile.icon.pixmap()))
theme.set_current(b.key)
gui.apply_theme()
check("ToolTile 切皮肤后跟着变", dominant(tile.icon.pixmap()) == accent_b,
      dominant(tile.icon.pixmap()))

print("\n== 状态栏音频图标 ==")
theme.set_current(a.key)
icon_a = gui.audio_icon_pixmap("头戴式耳机", 22)
check("耳机图标起手是本主题主色", dominant(icon_a.pixmap(22, 22)) == accent_a,
      dominant(icon_a.pixmap(22, 22)))
sw_a = dominant(gui.audio_switch_icon("头戴式耳机", 24).pixmap(24, 24))
theme.set_current(b.key)
sw_b = dominant(gui.audio_switch_icon("头戴式耳机", 24).pixmap(24, 24))
check("切换图标两端颜色不同", sw_a != sw_b, f"{sw_a} / {sw_b}")

print("\n== 告警色不跟着跑 ==")
theme.set_current(a.key)
warn = dominant(gui.audio_icon_pixmap("头戴式耳机", 22, warn=True).pixmap(22, 22))
check("设备告警仍是橙色", warn == "#ff8a6b", warn)

print("\n== 注册表不攒垃圾 ==")
n = len(gui._DRAWN_ICONS)
del cards, tile
import gc

gc.collect()
gui.apply_theme()
check("对象销毁后注册表自己瘦下来", len(gui._DRAWN_ICONS) < n,
      f"{n} → {len(gui._DRAWN_ICONS)}")

print(f"\n通过 {ok} 项，失败 {fail} 项")
sys.exit(1 if fail else 0)
