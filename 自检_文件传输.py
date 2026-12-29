# -*- utf-8 -*-
"""手机传文件那条路：文件名不合法必须拒，合法名必须落进接收目录。"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(r"C:\Users\1\Desktop\游戏助手")
sys.path.insert(0, str(ROOT))

from core import clipboard_lan as cl  # noqa: E402

fails = []


def check(name, ok, extra=""):
    print(("  OK   " if ok else "  FAIL ") + name + (("  — " + extra) if extra else ""))
    if not ok:
        fails.append(name)


tmp = Path(tempfile.mkdtemp(prefix="yj_recv_"))
recv = tmp / "收到"
recv.mkdir()
share = tmp / "分享"
share.mkdir()

print("[1/3] 该拒的一律拒")
bad = [
    "../evil.txt", "..\\evil.txt", "..", ".", "",
    "C:\\Windows\\evil.txt", "C:/Windows/evil.txt", "/etc/passwd",
    "a/../../b.txt", "sub/evil.txt", "sub\\evil.txt",
    "....//evil.txt", "..%2Fevil.txt",
]
for raw in bad:
    got = cl._safe_target(recv, raw)
    check("拒绝 %r" % raw, got is None, str(got))

print("[2/3] 该收的照收")
good = {
    "截图.png": "截图.png",
    "my file.txt": "my file.txt",
    "a.b.c.zip": "a.b.c.zip",
    "  report.pdf  ": "report.pdf",
    "草稿.docx.": "草稿.docx",
    "x" * 300: None,  # 超长由调用方截断，这里只看它落在目录里
}
for raw, want in good.items():
    got = cl._safe_target(recv, raw)
    ok = got is not None and Path(got).parent == recv
    if want:
        ok = ok and Path(got).name == want
    check("接受 %r → %s" % (raw[:20], Path(got).name[:20] if got else "None"), ok)

long_name = "x" * 300 + ".txt"
got = cl._safe_target(recv, long_name)
check("超长名被截到 120 以内并留着扩展名",
      got is not None and len(Path(got).name) <= 120 and Path(got).name.endswith(".txt"),
      "%d 字" % (len(Path(got).name) if got else 0))

print("[3/3] 真的写不出来越界文件")
probe = [
    "../pwned.txt",
    "..\\pwned.txt",
    str(tmp / "outside.txt"),
    "C:\\Windows\\pwned.txt",
]
for raw in probe:
    got = cl._safe_target(recv, raw)
    if got is not None:
        Path(got).write_text("x", encoding="utf-8")
check("上级目录没多出文件", not (tmp / "pwned.txt").exists())
check("系统目录没被碰（只可能写进 recv）", not Path("C:\\Windows\\pwned.txt").exists())
check("接收目录内文件数没变", len(list(recv.iterdir())) == 0, "%d 个" % len(list(recv.iterdir())))

print()
if fails:
    print("失败 %d 项：%s" % (len(fails), "、".join(fails)))
    sys.exit(1)
print("全部通过")
