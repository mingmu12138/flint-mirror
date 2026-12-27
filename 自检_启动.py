# -*- utf-8 -*-
"""启动自检 —— 专治「打包成功了，装上一启动就崩」。

两条独立的线：

1. 归属检查（静态）。`MainWindow` 的类体里凡是 `self._xxx` 的引用，方法名必须真的
   定义在 `MainWindow` 上。v1.19.0 的崩就是这条：`_tick_yj_wan` 被写在 `ToolsCard`
   里，`_build_ui` 却拿 `self._tick_yj_wan` 去 connect，构造期直接 AttributeError。

2. 真启动（动态）。跑一次 `launcher.py --shot`，**必须**产出一张 50 KB 以上的 PNG。
   以前只看退出码 —— 异常框弹完进程照样返回 0，这条线就是这么漏掉的。

用法：
    .\\.venv313\\Scripts\\python.exe -X utf8 自检_启动.py
    加 --slow 会再多跑一次 14 秒的常驻检查（验证 6 秒轮询定时器真在转）
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
GUI = ROOT / "gui.py"
PY = ROOT / ".venv313" / "Scripts" / "python.exe"

fails: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    print(("  OK   " if ok else "  FAIL ") + name + (("  — " + detail) if detail else ""))
    if not ok:
        fails.append(name)
    return ok


# ---------------------------------------------------------------- 1. 归属检查
def scan_owners(tree: ast.Module) -> dict[str, list[str]]:
    """方法名 -> 定义在哪些类里。"""
    owners: dict[str, list[str]] = {}
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    owners.setdefault(sub.name, []).append(node.name)
    return owners


def self_attrs(cls: ast.ClassDef) -> tuple[set[str], set[str]]:
    """类里引用过的 self._xxx，以及类里给它赋过值的 self._xxx。"""
    used: set[str] = set()
    assigned: set[str] = set()
    for node in ast.walk(cls):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.value.id == "self" and node.attr.startswith("_"):
                used.add(node.attr)
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if (
                    isinstance(tgt, ast.Attribute)
                    and isinstance(tgt.value, ast.Name)
                    and tgt.value.id == "self"
                ):
                    assigned.add(tgt.attr)
    return used, assigned


def check_ownership() -> None:
    print("[1/3] 方法归属")
    src = GUI.read_text(encoding="utf-8")
    tree = ast.parse(src)

    owners = scan_owners(tree)
    mw = next(
        (n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "MainWindow"),
        None,
    )
    if not check("找到 MainWindow 类", mw is not None):
        return

    own = {
        n.name
        for n in mw.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    used, assigned = self_attrs(mw)

    # 模块级名字（函数、常量、导入的模块别名）也算有主
    module_names = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            module_names.add(node.name)
        elif isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name):
                    module_names.add(tgt.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            module_names.add(node.target.id)

    known = own | assigned | module_names
    print(f"       MainWindow 方法 {len(own)}，self._ 引用 {len(used)}")

    misplaced = []
    for name in sorted(used):
        if name in known:
            continue
        where = owners.get(name)
        if where:  # 别的类里有，MainWindow 上没有 —— 就是这次的形状
            misplaced.append((name, where))

    if not check("没有把别处类的方法当自己的用", not misplaced):
        for name, where in misplaced:
            print(f"       self.{name} 定义在 {', '.join(where)}，MainWindow 里没有")

    # 顺便把定时器连的方法单独点名，这类名字最容易写错
    timer_links = []
    for node in ast.walk(mw):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "connect"
            and node.args
            and isinstance(node.args[0], ast.Attribute)
            and isinstance(node.args[0].value, ast.Name)
            and node.args[0].value.id == "self"
        ):
            timer_links.append(node.args[0].attr)

    bad_links = [
        n
        for n in timer_links
        # 只查自定义方法（下划线开头）。show / hide / close / showMinimized
        # 这类是 QWidget 自己的槽，不在任何类里定义，属正常
        if n.startswith("_") and n not in known
    ]
    check(
        f"connect() 的目标都在 MainWindow 上（{len(timer_links)} 处）",
        not bad_links,
        ", ".join(bad_links),
    )


# ---------------------------------------------------------------- 2. 模组两份一致
MOD_PAIRS = ("main.py", "yj/server.py", "yj/publicurl.py", "yj/settings.py")


def check_mod_source() -> None:
    """开发副本与打包源必须是同一份。

    远镜有两份源码：`mods\\com.flint.yuanjing`（开发时改的）和
    `mods\\_builtin\\com.flint.yuanjing`（`build_dist.py` 真正打包读的）。
    v1.19.0 只改了前者，装出来的远镜还是旧版，页面上根本没有外网地址框。
    """
    print("[2/3] 模组两份一致")
    dev = ROOT / "mods" / "com.flint.yuanjing"
    builtin = ROOT / "mods" / "_builtin" / "com.flint.yuanjing"
    if not check("两个目录都在", dev.is_dir() and builtin.is_dir(), f"{dev} / {builtin}"):
        return

    bad = []
    for rel in MOD_PAIRS:
        a, b = dev / rel, builtin / rel
        if not a.exists():
            bad.append(f"{rel}（开发副本缺）")
            continue
        if not b.exists():
            bad.append(f"{rel}（打包源缺）")
            continue
        if hashlib.md5(a.read_bytes()).hexdigest() != hashlib.md5(b.read_bytes()).hexdigest():
            bad.append(rel)

    check(f"关键文件一致（{len(MOD_PAIRS)} 个）", not bad, "、".join(bad))

    # manifest 版本也得对得上，不然分不出新旧
    try:
        v1 = json.loads((dev / "manifest.json").read_text(encoding="utf-8"))["version"]
        v2 = json.loads((builtin / "manifest.json").read_text(encoding="utf-8"))["version"]
        check(f"manifest 版本一致（{v1}）", v1 == v2, f"{v1} vs {v2}")
    except (OSError, ValueError, KeyError) as exc:
        check("manifest 可读", False, str(exc))


# ---------------------------------------------------------------- 3. 真启动
def check_boot() -> None:
    print("[3/3] 真启动")
    if not PY.exists():
        check(".venv313 可用", False, str(PY))
        return
    shot = Path(tempfile.gettempdir()) / "_selftest_boot.png"
    shot.unlink(missing_ok=True)

    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["PYTHONUTF8"] = "1"
    # 用户机器上通常开着一个真的燧镜。不换锁的话，自检实例抢不到单实例锁，
    # 会静默退出 —— 退出码 0、也没有图，看上去像崩溃。两样都换掉。
    env["FLINT_MUTEX_NAME"] = "Local\\FlintMirror.SelfTest"
    env["FLINT_CMD_FILE"] = "flintmirror_selftest_command.json"
    try:
        proc = subprocess.run(
            [str(PY), "-X", "utf8", str(ROOT / "launcher.py"), "--shot", str(shot)],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
    except subprocess.TimeoutExpired:
        check("启动不超时", False, "180 秒还没退出")
        return

    tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-6:]
    if tail:
        print("       输出末尾：" + " | ".join(tail))

    # 退出码只是参考，不作为判据 —— 崩溃进程也可能返回 0
    if not check("截图文件已生成", shot.exists(), str(shot)):
        return
    size = shot.stat().st_size
    check(f"截图不是空图（{size / 1024:.0f} KB）", size > 50 * 1024)


# ---------------------------------------------------------------- 3. 常驻（可选）
def check_live() -> None:
    print("[慢] 常驻 14 秒，看 6 秒轮询有没有炸")
    script = Path(tempfile.gettempdir()) / "_selftest_live.py"
    script.write_text(
        f'''
import os, sys, traceback
os.chdir(r"{ROOT}")
sys.path.insert(0, r"{ROOT}")
from PySide6 import QtCore, QtWidgets
import gui
app = QtWidgets.QApplication(sys.argv)
w = gui.MainWindow(gui.Config(), gui.ProcessGuard(), gui.HotkeyManager())
w.show()
state = {{"n": 0}}
real = w._tick_yj_wan
def counted():
    state["n"] += 1
    real()
w._yj_wan_timer.timeout.disconnect()
w._yj_wan_timer.timeout.connect(counted)
def done():
    print("TICKS", state["n"])
    os._exit(0 if state["n"] >= 1 else 1)
QtCore.QTimer.singleShot(14000, done)
sys.exit(app.exec())
''',
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    try:
        proc = subprocess.run(
            [str(PY), "-X", "utf8", str(script)],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
    except subprocess.TimeoutExpired:
        check("常驻 14 秒不挂", False, "超时")
        return
    out = (proc.stdout or "") + (proc.stderr or "")
    ticks = [ln for ln in out.splitlines() if ln.startswith("TICKS ")]
    n = int(ticks[0].split()[1]) if ticks else 0
    check(f"6 秒轮询真的在转（触发 {n} 次）", n >= 1, "" if ticks else out.strip()[-300:])
    script.unlink(missing_ok=True)


def main() -> int:
    print(f"燧镜启动自检  {ROOT}\n")
    check_ownership()
    print()
    check_mod_source()
    print()
    check_boot()
    if "--slow" in sys.argv:
        print()
        check_live()
    print()
    if fails:
        print(f"没过：{len(fails)} 项 —— " + "、".join(fails))
        return 1
    print("全过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
