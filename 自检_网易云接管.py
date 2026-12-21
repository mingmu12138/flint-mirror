"""自检：网易云能不能被燧镜按动（DevTools 协议这条路）。

用法：.venv313\\Scripts\\python.exe -X utf8 自检_网易云接管.py
不弹窗（offscreen 平台），但不读也不改网易云的数据，只是点它自己的播放条按钮。
前置：网易云得带 --remote-debugging-port 启动，或者先跑 netease_takeover()。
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

hub.start()
deadline = time.time() + 8
while time.time() < deadline:
    app.processEvents()
    time.sleep(0.06)

st = hub.netease_status()
print("\n---- 网易云状态 ----")
print("  进程在跑: %s" % st["running"])
print("  已接通:   %s  (端口 %s)" % (st["connected"], st["port"] or "-"))
print("  页面状态: %s" % (st["state"] or "读不到"))

check("找到网易云进程", st["running"], "没开客户端")
check("接上了它的调试端口", st["connected"],
      "要先点音乐页的「接管网易云」" if st["running"] else "")

if not st["connected"]:
    print("\n接管后重跑一次即可。")
    sys.exit(0)

srcs = hub.sources()
act = hub.active() or {}
print("\n---- 认出来的源 ----")
for s in srcs:
    print("  [%-7s] %-12s playing=%-5s peak=%.3f pct=%.2f  %s — %s  可控=%s" % (
        s["kind"], s["app"], s["playing"], s["peak"], float(s.get("pct", -1)),
        s["title"] or "（无歌名）", s["artist"] or "", s["controllable"]))

check("当前源是网易云", (act.get("kind") or "") == "netease", act.get("kind", ""))
check("当前源可控", bool(act.get("controllable")))
check("当前源有歌名", bool(act.get("title")), act.get("title", ""))
check("当前源有封面链接", bool(act.get("cover_url")), (act.get("cover_url") or "")[:48])
check("三个键都能按", bool(act.get("can_play") and act.get("can_next")
                          and act.get("can_prev")))
check("进度能给到百分比（拿不准时为 -1）",
      isinstance(act.get("pct"), (int, float)))

# 灵动岛：展开态应该显示出歌名、进度、按钮可用
island = getattr(win, "island", None)
check("灵动岛拿到了中枢", island is not None and island.hub is hub)
if island is not None and act:
    island.refresh()
    check("灵动岛标题与当前源一致", island.tit.text() == (act.get("title") or ""),
          "岛=%r" % island.tit.text())
    check("外部源时音量滑块是禁用的", not island.vol.isEnabled())
    check("三个键是可点的", island.btn_play.isEnabled() and island.btn_next.isEnabled()
          and island.btn_prev.isEnabled())
    check("进度条按百分比显示", "%" in island.time_big.text() or island.time_big.text() == "",
          "时间文案=%r" % island.time_big.text())
    island._open = True
    island._apply_size()
    island.show()
    app.processEvents()
    time.sleep(0.35)
    app.processEvents()
    out = Path(__file__).resolve().parent / "_island_netease.png"
    island.grab().save(str(out))
    print("\n灵动岛截图: %s (%d B)" % (out.name, out.stat().st_size))

bar = getattr(win, "music_bar", None)
check("悬浮条拿到了中枢", bar is not None and getattr(bar, "hub", None) is hub)
if bar is not None:
    bar.sync()
    app.processEvents()
    check("悬浮条三个键是可点的",
          bar.btn_play.isEnabled() and bar.btn_next.isEnabled() and bar.btn_prev.isEnabled())

print("\n" + ("全部通过" if ok_all else "有失败项"))
sys.exit(0 if ok_all else 1)
