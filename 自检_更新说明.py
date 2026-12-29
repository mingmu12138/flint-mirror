# -*- utf-8 -*-
"""查「更新日志」和「燧镜又更新啦」弹窗写的是不是本版。

两处同源，都读工程根的 CHANGELOG.md；内置 CHANGELOG 常量只是兜底。
build_installer.py 出安装包前会先跑本脚本，不过就不出包。
"""
import os
import re
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(r"C:\Users\1\Desktop\游戏助手")
sys.path.insert(0, str(ROOT))

from PySide6 import QtWidgets  # noqa: E402

app = QtWidgets.QApplication([])
import gui  # noqa: E402

fails = []


def check(name, ok, extra=""):
    print(("  OK   " if ok else "  FAIL ") + name + (("  — " + extra) if extra else ""))
    if not ok:
        fails.append(name)


print("[1/4] 版本号与更新日志")
ver = (ROOT / "version.txt").read_text(encoding="utf-8").strip()
check("version.txt 是 x.y.z", bool(re.fullmatch(r"\d+\.\d+\.\d+", ver)), ver)
check("APP_VERSION 与 version.txt 一致", gui.APP_VERSION.lstrip("vV") == ver, gui.APP_VERSION)
check("界面里读的就是工程根的 CHANGELOG.md", gui._log_md_file().resolve() == (ROOT / "CHANGELOG.md").resolve(),
      str(gui._log_md_file()))

data = gui._read_changelog()
check("CHANGELOG.md 能解析", bool(data), "%d 个版本" % len(data or []))
head_title, head_items = (data[0] if data else ("", []))
head_ver = (re.search(r"v(\d+\.\d+\.\d+)", head_title) or [None, ""])[1]
check("首条就是本版", head_ver == ver, head_title)
head_texts = [x for k, x in head_items if k == "t"]
check("首条有条目", len(head_texts) >= 1, "%d 条" % len(head_texts))


print("[2/4] 又更新啦弹窗取的内容")


class _FakeWin:
    _ver_pair = staticmethod(gui.MainWindow._ver_pair)


lines = gui.MainWindow._welcome_lines(_FakeWin())
check("弹窗能取到内容", bool(lines), "%d 条" % len(lines))
check("弹窗取的就是 CHANGELOG 首条", lines == head_texts, str(lines[:1])[:80])
check("弹窗内容不是内置旧常量",
      not (lines and lines == list(gui.CHANGELOG[0][1])),
      "内置首条是 %s" % (gui.CHANGELOG[0][0] if gui.CHANGELOG else "空"))


print("[3/4] 弹窗本体")
dlg = gui.UpdateWelcomeDialog(None, gui.APP_VERSION, lines)
labels = [w.text() for w in dlg.findChildren(QtWidgets.QLabel)]
check("能构造", dlg is not None, dlg.windowTitle())
check("标题写着当前版本", any(gui.APP_VERSION in x for x in labels), gui.APP_VERSION)
view = dlg.findChild(QtWidgets.QTextBrowser, "WelcomeLog")
body = view.toPlainText() if view else ""
check("正文有内容", bool(body.strip()), "%d 字" % len(body))
check("正文用的是本版条目", bool(body) and all(x[:12] in body for x in lines[:2]))
check("条目最多显示 5 条", body.count("· ") <= 5, "%d 条" % body.count("· "))


print("[4/4] 什么时候弹")
pop = gui._welcome_should_pop
check("首次安装不弹", pop("", "v1.22.1") is False)
check("补丁版不弹（1.22.0 → 1.22.1）", pop("v1.22.0", "v1.22.1") is False)
check("小版本升要弹（1.21.0 → 1.22.0）", pop("v1.21.0", "v1.22.0") is True)
check("大版本升要弹（1.22.0 → 2.0.0）", pop("v1.22.0", "v2.0.0") is True)
check("装的比上次旧不弹", pop("v1.22.1", "v1.22.0") is False)
check("同版本不弹", pop("v1.22.1", "v1.22.1") is False)

print()
if fails:
    print("失败 %d 项：%s" % (len(fails), "、".join(fails)))
    sys.exit(1)
print("全部通过")
