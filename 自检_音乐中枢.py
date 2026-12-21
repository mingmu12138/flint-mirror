"""自检：正在播放中枢能不能把「此刻在出声的那个」认出来，并喂到灵动岛上。

用法：.venv313\\Scripts\\python.exe -X utf8 自检_音乐中枢.py
不弹窗、不抢焦点（offscreen 平台），只读系统状态，不发任何控制命令。
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6 import QtWidgets  # noqa: E402

app = QtWidgets.QApplication([])

from core.store import Config, ProcessGuard  # noqa: E402
import gui  # noqa: E402

ok_all = True


def check(name, cond, detail=""):
    global ok_all
    mark = "PASS" if cond else "FAIL"
    if not cond:
        ok_all = False
    print("[%s] %s %s" % (mark, name, detail))


cfg = Config()
guard = ProcessGuard()
win = gui.MainWindow(cfg, guard, guard)

hub = getattr(win, "music_hub", None)
check("中枢已挂到主窗口", hub is not None)
if hub is None:
    sys.exit(1)
check("系统媒体会话可用", hub.available, "winrt 读不到" if not hub.available else "")
check("音频峰值可用", hub.audio_available, "pycaw 读不到" if not hub.audio_available else "")

# 直接起，不等那个 1.2 秒的延迟
hub.start()
deadline = time.time() + 6
while time.time() < deadline:
    app.processEvents()
    time.sleep(0.06)

srcs = hub.sources()
act = hub.active()
print("\n---- 认出来的源 ----")
if not srcs:
    print("  （一个都没有）")
for s in srcs:
    print("  [%-7s] %-12s playing=%-5s peak=%.3f  %s%s%s" % (
        s["kind"], s["app"], s["playing"], s["peak"],
        ("《%s》" % s["title"]) if s["title"] else "（无歌名）",
        (" — %s" % s["artist"]) if s["artist"] else "",
        "" if s["controllable"] else "  [只看不控]",
    ))
print("  → 当前源: %s\n" % (
    ("%s / %s" % (act.get("app"), act.get("title"))) if act else "无"))

check("枚举到在播的源", len(srcs) > 0, "%d 个" % len(srcs))
check("挑出了当前源", bool(act.get("sid")), act.get("sid", ""))
check("当前源有歌名", bool(act.get("title")), act.get("title", ""))

island = getattr(win, "island", None)
check("灵动岛拿到了中枢", island is not None and island.hub is hub)
if island is not None and act:
    same = island.tit.text() == (act.get("title") or "")
    check("灵动岛标题与当前源一致", same,
          "岛=%r 源=%r" % (island.tit.text(), act.get("title")))
    check("灵动岛知道自己是不是外部源",
          island._external == ((act.get("kind") or "") != "builtin"),
          "external=%s kind=%s" % (island._external, act.get("kind")))
    check("外部源时音量滑块是禁用的",
          (island.vol.isEnabled() is False) if island._external else True)

bar = getattr(win, "music_bar", None)
check("悬浮条拿到了中枢", bar is not None and bar.hub is hub)

win.close()
print()
print("全部通过" if ok_all else "存在失败项")
sys.exit(0 if ok_all else 1)
