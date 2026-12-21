"""自检：音乐设置小页与网易云自动接管。

用法：.venv313\\Scripts\\python.exe -X utf8 自检_音乐设置.py
不弹窗（offscreen 平台），不碰网易云进程，只验界面结构与互斥判定。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6 import QtWidgets  # noqa: E402

app = QtWidgets.QApplication([])

from core.store import Config, ProcessGuard  # noqa: E402
import core.store as store  # noqa: E402
import gui  # noqa: E402

# 整个自检只写临时存档，不碰用户真正的配置
import tempfile  # noqa: E402

_tmp = Path(tempfile.gettempdir()) / "_flint_music_selftest.json"
store.config_path = lambda: _tmp

ok_all = True


def check(name, cond, detail=""):
    global ok_all
    mark = "PASS" if cond else "FAIL"
    if not cond:
        ok_all = False
    print("[%s] %s %s" % (mark, name, detail))


cfg = Config()
cfg.music_exclusive = False
cfg.music_exclusive_mode = "app"
cfg.netease_auto = True
win = gui.MainWindow(cfg, ProcessGuard(), ProcessGuard())

# ---------- 配置字段
check("配置有独占模式字段", hasattr(cfg, "music_exclusive_mode"), cfg.music_exclusive_mode)
check("配置有自动接管字段", getattr(cfg, "netease_auto", None) is True)
import json  # noqa: E402

cfg.music_exclusive_mode = "flint"
cfg.netease_auto = False
cfg.save()
d = json.loads(_tmp.read_text(encoding="utf-8"))
check("独占模式会写进存档", d.get("music_exclusive_mode") == "flint",
      str(d.get("music_exclusive_mode")))
check("自动接管会写进存档", d.get("netease_auto") is False, str(d.get("netease_auto")))

# ---------- 音乐页：两个按钮没了，齿轮在
mp = None
for w in win.findChildren(QtWidgets.QWidget):
    if type(w).__name__ == "MusicPage":
        mp = w
        break
check("找到音乐页", mp is not None)
check("音乐页去掉了独占按钮", not hasattr(mp, "chk_excl"))
check("音乐页去掉了接管按钮", not hasattr(mp, "btn_netease"))
check("音乐页有设置齿轮", getattr(mp, "btn_mset", None) is not None)

# ---------- 设置页：多了一个「音乐」
dlg = gui.SettingsDialog(win)
titles = [dlg.nav.item(i).text() for i in range(dlg.nav.count())]
check("设置里有音乐页", "音乐" in titles, str(titles))
check("音乐页排在音频后面", titles.index("音乐") == titles.index("音频") + 1)
check("导航与页面数一致", dlg.nav.count() == dlg.stack.count(),
      "%d / %d" % (dlg.nav.count(), dlg.stack.count()))

check("音乐页有独占开关", hasattr(dlg, "chk_excl"))
check("音乐页有独占对象单选", hasattr(dlg, "rd_excl_app") and hasattr(dlg, "rd_excl_flint"))
check("音乐页有自动接管勾选", hasattr(dlg, "chk_nee_auto"))
check("音乐页有立即接管按钮", hasattr(dlg, "btn_nee_take"))
check("音乐页有状态行", hasattr(dlg, "lbl_nee"))

dlg.goto("音乐")
check("goto 能直达音乐页", dlg.nav.currentRow() == titles.index("音乐"),
      dlg.nav.currentItem().text() if dlg.nav.currentItem() else "")
check("跳到音乐页时右侧也跟着换", dlg.stack.currentIndex() == titles.index("音乐"),
      str(dlg.stack.currentIndex()))

# 独占关掉时两个单选是灰的
dlg.chk_excl.setChecked(False)
check("独占关着时单选禁用", not dlg.rd_excl_app.isEnabled())
dlg.chk_excl.setChecked(True)
check("独占开了单选可用", dlg.rd_excl_app.isEnabled())
check("打开独占会写配置", cfg.music_exclusive is True)

dlg.rd_excl_flint.setChecked(True)
check("选燧镜为主会写配置", cfg.music_exclusive_mode == "flint", cfg.music_exclusive_mode)
dlg.rd_excl_app.setChecked(True)
check("选音乐软件为主会写配置", cfg.music_exclusive_mode == "app", cfg.music_exclusive_mode)

dlg.chk_nee_auto.setChecked(False)
check("关自动接管会写配置", cfg.netease_auto is False)
dlg.chk_nee_auto.setChecked(True)
check("开自动接管会写配置", cfg.netease_auto is True)

dlg.close()

# ---------- 互斥判定：两种模式各管一半
hub = getattr(win, "music_hub", None)
check("中枢在", hub is not None)


def _src(sid, kind, playing=True):
    return {"sid": sid, "kind": kind, "playing": playing, "controllable": True,
            "app": sid, "peak": 0.5}


srcs = [_src("builtin", "builtin"), _src("netease:cdp", "netease")]
paused = []
_orig = hub.control
hub.control = lambda sid, action, arg=None: paused.append((sid, action)) or True

cfg.music_exclusive = True
cfg.music_exclusive_mode = "app"
paused.clear()
hub._excl_sid = ""
hub._enforce_exclusive(srcs, srcs[1])          # 音乐软件出声
check("音乐软件为主：燧镜被按停", ("builtin", "pause") in paused, str(paused))
paused.clear()
hub._excl_sid = ""
hub._enforce_exclusive(srcs, srcs[0])          # 燧镜出声
check("音乐软件为主：燧镜出声不动别人", paused == [], str(paused))

cfg.music_exclusive_mode = "flint"
paused.clear()
hub._excl_sid = ""
hub._enforce_exclusive(srcs, srcs[0])          # 燧镜出声
check("燧镜为主：音乐软件被按停", ("netease:cdp", "pause") in paused, str(paused))
paused.clear()
hub._excl_sid = ""
hub._enforce_exclusive(srcs, srcs[1])          # 音乐软件出声
check("燧镜为主：音乐软件出声不动燧镜", paused == [], str(paused))

cfg.music_exclusive = False
paused.clear()
hub._excl_sid = ""
hub._enforce_exclusive(srcs, srcs[1])
check("独占关了完全不动", paused == [], str(paused))

hub.control = _orig

# ---------- 自动接管：只认「在响」
cfg.music_exclusive = False
cfg.netease_auto = True
hub._auto_hits = 0
hub._auto_tries = 0
hub._taking_over = False
hub._started_at = 0.0
hub._netease_peak = 0.0
called = []
hub.netease_takeover = lambda: called.append(1) or True
for _ in range(8):
    hub._maybe_auto_takeover(True)
check("安静时不自动接管", called == [], str(called))

hub._netease_peak = 0.5
hub._auto_hits = 0
for _ in range(3):
    hub._maybe_auto_takeover(True)
check("连响 3 轮先不动手", called == [], "hits=%d" % hub._auto_hits)
hub._maybe_auto_takeover(True)
check("连响 4 轮才接管", len(called) == 1, str(called))

cfg.netease_auto = False
called.clear()
hub._auto_hits = 0
for _ in range(6):
    hub._maybe_auto_takeover(True)
check("关掉自动接管就不再动", called == [], str(called))

cfg.netease_auto = True
called.clear()
hub._auto_tries = 2
hub._auto_hits = 0
for _ in range(6):
    hub._maybe_auto_takeover(True)
check("两次失败后收手", called == [], str(called))
hub.reset_auto_takeover()
check("重置后又能接管", hub._auto_tries == 0)

print("\n结果：", "全部通过" if ok_all else "有失败项")
sys.exit(0 if ok_all else 1)
