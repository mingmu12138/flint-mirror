"""自检：壁纸底纹铺到工具窗口。

用法：.venv313\\Scripts\\python.exe -X utf8 自检_壁纸底纹.py
不弹窗（offscreen 平台），不碰用户配置，只验层在不在、跟着开关收放。

验的是「同一张壁纸」这件事：主窗口和工具窗口用的是同一个 ArtLayer 实现，
开关一动五个窗口一起变。
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from PySide6 import QtWidgets  # noqa: E402

app = QtWidgets.QApplication([])

import core.store as store  # noqa: E402
from core.store import Config, ProcessGuard  # noqa: E402
from core.hotkey import HotkeyManager  # noqa: E402
from core import artbg, filterwin, mcwin  # noqa: E402
import gui  # noqa: E402

# 读真实 config.json，但全程不调 cfg.save()：只改内存里的 art_show / art_file，
# 用户存档一个字节都不变。把 config_path 重定向到临时文件会让 Config 走
# 「副本恢复」分支反复重试，离屏下能把主窗口构造拖住好几分钟，所以不重定向。

ok_all = True


def check(name, cond, detail=""):
    global ok_all
    mark = "PASS" if cond else "FAIL"
    if not cond:
        ok_all = False
    print("[%s] %s %s" % (mark, name, detail))


ART = ROOT / "图标.png"
cfg = Config()
cfg.art_show = bool(ART.is_file())
cfg.art_file = str(ART)
# 毛玻璃外观 + 0 模糊：走的是真机同一条路径，但不用等高斯模糊渲染
cfg.window_mode = "glass"
cfg.art_blur = 0

# ---------- 同一个实现
check("gui.ArtLayer 就是 core.artbg.ArtLayer", gui.ArtLayer is artbg.ArtLayer)
check("Backdrop 有 refresh", hasattr(artbg.Backdrop, "refresh"))
check("测试图在", ART.is_file(), str(ART))

win = gui.MainWindow(cfg, ProcessGuard(), HotkeyManager())
win.resize(1280, 820)
win.show()
app.processEvents()
win.refresh_art()

# ---------- 五个窗口
click = gui.AutoClickWindow(win)
click.show()
mac = gui.MacroDialog(win)
mac.show()
flt = filterwin.FilterWindow(cfg)
flt.resize(900, 680)
flt.show()
mc = mcwin.MCWindow(cfg)
mc.resize(1020, 740)
mc.show()
# 跟真机上一样挂到主窗口上：_sync_tool_backdrops 是按这三个属性找窗口的。
# 键鼠宏在真机上是模态局部变量（MacroDialog(win).exec()），没人替它同步，
# 它每次打开都现建现贴，所以只验层，不验跟随
win.click_win = click
win.filter_win = flt
win.mc_win = mc
for _ in range(5):
    app.processEvents()

WIN_LIST = (("鼠标连点", click), ("键鼠宏", mac), ("显示器滤镜", flt), ("MC 指令台", mc))
SYNC_LIST = (("鼠标连点", click), ("显示器滤镜", flt), ("MC 指令台", mc))

for name, obj in WIN_LIST:
    bd = getattr(obj, "backdrop", None)
    check("%s 挂了壁纸层" % name, isinstance(bd, artbg.Backdrop))
    if bd is not None:
        got = bd.refresh()
        check("%s 壁纸贴上" % name, got, "%dx%d" % (obj.width(), obj.height()))
        check("%s 层跟窗口同尺寸" % name,
              bd.layer.width() == obj.width() and bd.layer.height() == obj.height())
        check("%s 层不吃鼠标" % name, bd.layer.testAttribute(artbg.QtCore.Qt.WA_TransparentForMouseEvents))

# ---------- 关掉壁纸，挂在主窗口上的三个一起收
# 走 refresh_art 里挂的那条同步钩子。refresh_art 本身会顺带整套换皮（apply_theme），
# 离屏下要跑十几分钟，那部分属于既有逻辑，不在这里重复验
cfg.art_show = False
win._sync_tool_backdrops()
for _ in range(3):
    app.processEvents()
for name, obj in SYNC_LIST:
    bd = getattr(obj, "backdrop", None)
    check("%s 壁纸层收到" % name, bd is not None and not bd.layer.isVisible())

# ---------- 再打开，一起回来
cfg.art_show = True
win._sync_tool_backdrops()
for _ in range(3):
    app.processEvents()
for name, obj in SYNC_LIST:
    bd = getattr(obj, "backdrop", None)
    check("%s 壁纸层回来" % name, bd is not None and bd.layer.isVisible())

# ---------- 三角洲情报页：不再有实色把壁纸挡死
dp = win.delta_page if hasattr(win, "delta_page") else None
check("三角洲情报页就在主窗口栈里", dp is not None)
if dp is not None:
    tabs_qss = dp.tabs.styleSheet()
    check("三角洲页签容器半透明", "rgba(11,15,21" in tabs_qss)
    check("三角洲页签按钮半透明", "rgba(21,27,36" in tabs_qss)

# ---------- 换图当场生效
if ART.is_file():
    other = ROOT / "assets" / "icon.png"
    if other.is_file():
        cfg.art_file = str(other)
        win._sync_tool_backdrops()
        bad = [(n, bd._key) for n, o in SYNC_LIST
               for bd in (getattr(o, "backdrop"),)
               if not (bd._key and bd._key[0] == str(other))]
        check("换图后工具窗口跟着换", not bad, str(bad)[:300])

print()
print("全部通过" if ok_all else "有失败项")
raise SystemExit(0 if ok_all else 1)
