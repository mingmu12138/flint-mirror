# -*- utf-8 -*-
"""验证远镜「?」帮助改成 Tailscale 主推后：能构造、折叠能开合、文案对。"""
import importlib.util
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(r"C:\Users\1\Desktop\游戏助手")
sys.path.insert(0, str(ROOT))

from PySide6 import QtWidgets  # noqa: E402

app = QtWidgets.QApplication([])
spec = importlib.util.spec_from_file_location(
    "yjmain", ROOT / "mods" / "_builtin" / "com.flint.yuanjing" / "main.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

fails = []


def check(name, ok, extra=""):
    print(("  OK   " if ok else "  FAIL ") + name + (("  — " + extra) if extra else ""))
    if not ok:
        fails.append(name)


dlg = m._wan_help(None)
labels = [w.text() for w in dlg.findChildren(QtWidgets.QLabel)]
joined = "\n".join(labels)

check("对话框能构造", dlg is not None, dlg.windowTitle())
check("主推 Tailscale", "Tailscale" in joined)
check("第一步是装 Tailscale", any("两端装上 Tailscale" in x for x in labels))
check("五步齐全", all(any(("%d  ·" % i) in x for x in labels) for i in range(1, 6)))
check("没有单独的 ZeroTier 主步骤", not any(x.startswith("1  ·  两端装上 ZeroTier") for x in labels))
check("还留着防火墙命令", any(w.text().startswith("netsh advfirewall") for w in dlg.findChildren(QtWidgets.QLineEdit)))

btns = [b for b in dlg.findChildren(QtWidgets.QPushButton) if "ZeroTier" in b.text()]
check("有 ZeroTier 折叠按钮", len(btns) == 1, btns[0].text() if btns else "none")
alt = btns[0] if btns else None

# 找折叠面板：alt 所在容器里那个带 layout 的兄弟 QWidget
host = alt.parentWidget()
alt_box = [w for w in host.children()
           if isinstance(w, QtWidgets.QWidget) and w is not host and w.layout() is not None
           and any("两端装上 ZeroTier" in (c.text() if isinstance(c, QtWidgets.QLabel) else "")
                   for c in w.findChildren(QtWidgets.QLabel))]
check("找到折叠面板", len(alt_box) == 1, str(len(alt_box)))
ab = alt_box[0] if alt_box else None

if ab is not None:
    check("默认收起", ab.isHidden())
    alt.setChecked(True)
    check("点开后展开", not ab.isHidden())
    check("按钮文字变成收起", "收起" in alt.text(), alt.text())
    alt.setChecked(False)
    check("再点收回", ab.isHidden() and "点开看" in alt.text(), alt.text())

faq = [x for x in labels if "这个地址别人能用吗" in x]
check("FAQ 改成中性表述", bool(faq) and "ZeroTier" not in faq[0])

print()
print("失败 %d 项：%s" % (len(fails), "、".join(fails)) if fails else "全部通过")
