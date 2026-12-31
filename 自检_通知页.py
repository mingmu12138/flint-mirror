# -*- coding: utf-8 -*-
"""离屏自检：设置页「通知」那一页能不能正常建出来、三档下拉齐不齐。

不弹窗、不显示窗口，只把界面搭起来查结构。
    python 自检_通知页.py
"""
from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import gui  # noqa: E402
from core import notify_catalog as ncat  # noqa: E402

FAILED = []


def check(name, got, want):
    ok = got == want
    if not ok:
        FAILED.append(name)
    print(("[OK]  " if ok else "[FAIL]") + f"  {name:<26} → {got!r}")
    return ok


def main() -> int:
    app = gui.QtWidgets.QApplication.instance() or gui.QtWidgets.QApplication(sys.argv)

    # 1) 落点判定
    n = gui.ntf.Notifier()
    n._fs_ttl = 0  # 别缓存
    # 这台机器常年报 QUNS_BUSY（演示/勿扰），会把落点全压成角标；
    # 落点判定本身要能判，所以这里把全屏挡掉，只验档位映射。
    _real_fs = gui.ntf.in_fullscreen
    gui.ntf.in_fullscreen = lambda: False
    try:
        check("重要 + 看不见 → 系统通知", n.place("important", key="a", window_visible=False), "notify")
        n.forget("a")
        check("重要 + 看得见 → 窗口内", n.place("important", key="b", window_visible=True), "inline")
        check("轻提示 → 浮层", n.place("light", key="c", window_visible=True), "osd")
        check("关闭 → 什么都不做", n.place("off", key="d", window_visible=True), "off")
    finally:
        gui.ntf.in_fullscreen = _real_fs

    # 2) 清单
    check("条目数", len(ncat.ITEMS), 56)
    check("分组数", len(ncat.GROUPS), 10)
    check("三档文字", sorted(ncat.LEVEL_TEXT), ["important", "light", "off"])
    check("关键项不为空", len(ncat.CRITICAL) > 0, True)
    check("没有空名字", [i for i in ncat.ITEMS if not i[2].strip()], [])

    # 3) 主窗
    cfg0 = gui.Config()
    orig_levels = dict(getattr(cfg0, "notify_levels", {}) or {})
    w = gui.MainWindow(cfg0, gui.ProcessGuard(), gui.HotkeyManager())
    check("有 notify", callable(getattr(w, "notify", None)), True)
    check("有托盘通知", callable(getattr(w, "_tray_notify", None)), True)
    check("有录屏看门狗", callable(getattr(w, "_rec_watch", None)), True)
    check("有磁盘守卫", callable(getattr(w, "_disk_guard", None)), True)

    # 4) 通知页
    dlg = gui.SettingsDialog(w)
    check("栈里 10 页", dlg.stack.count(), 10)
    check("下拉条数", len(dlg._noti_boxes), len(ncat.ITEMS))
    first = ncat.ITEMS[0][0]
    check("第一条默认档", dlg._notify_level(first), ncat.DEFAULTS[first])

    # 5) 改档位落盘，再套预设刷回来
    dlg._on_notify_level("sys.disk", ncat.OFF)
    check("改档写进配置", gui.Config().notify_levels.get("sys.disk"), ncat.OFF)
    check("读回来是关", dlg._notify_level("sys.disk"), ncat.OFF)
    dlg._apply_notify_preset("标准（推荐）")
    check("标准回到默认", dlg._notify_level("sys.disk"), ncat.DEFAULTS["sys.disk"])
    dlg._apply_notify_preset("安静")
    check("安静档只留关键项", dlg._notify_level("sys.disk"), ncat.IMPORTANT)
    check("安静档非关键项关掉", dlg._notify_level("shot.full"), ncat.OFF)

    # 收尾：把通知设置还原成跑之前的样子
    cfg0.notify_levels = orig_levels
    try:
        cfg0.save()
    except Exception:  # noqa: BLE001
        pass

    dlg.deleteLater()
    w.close()
    app.quit()

    print()
    if FAILED:
        print(f"失败 {len(FAILED)} 项：" + "、".join(FAILED))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
