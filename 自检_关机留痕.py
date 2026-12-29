# -*- utf-8 -*-
"""关机 / 重启 / 睡眠的留痕自检。

不真关机：execute() 里那句 Popen 被替身接住，只验证它有没有记下来。
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core import powerplan as pp                     # noqa: E402
from core.clipboard_lan import _src_label            # noqa: E402

FAIL = 0


def check(ok: bool, title: str, note: str = "") -> None:
    global FAIL
    if not ok:
        FAIL += 1
    print(("  OK   " if ok else "  FAIL ") + title + (("  — " + str(note)) if note else ""))


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="flint_audit_")
    log = os.path.join(tmp, "audit.log")
    pp._log_path = lambda: __import__("pathlib").Path(log)

    def lines():
        if not os.path.exists(log):
            return []
        with open(log, encoding="utf-8") as fh:
            return [ln.rstrip("\n").split("\t") for ln in fh if ln.strip()]

    print("[1/4] 定计划")
    plan = pp.Plan(None)
    ok = plan.set(datetime.now() + timedelta(minutes=30), "off", "局域网", "365017")
    check(ok, "设得上")
    rows = lines()
    check(len(rows) == 1, "只写了一行", len(rows))
    check(rows[0][1] == "set", "动作是 set", rows[0][1])
    check(rows[0][2] == "关机", "模式记成中文", rows[0][2])
    check(rows[0][3] == "局域网", "来源记下来了", rows[0][3])
    check(rows[0][4] == "365017", "连接码记下来了", rows[0][4])
    check(len(rows[0]) == 6, "六列", len(rows[0]))
    check(len(rows[0][0]) == 19 and rows[0][0][4] == "-", "第一列是时间", rows[0][0])

    print("[2/4] 定不了的也要留痕")
    before = len(lines())
    ok = plan.set(datetime.now() + timedelta(seconds=5), "off", "Tailscale", "888888")
    check(not ok, "太近的拒了")
    rows = lines()
    check(len(rows) == before + 1, "写了一条", len(rows) - before)
    check(rows[-1][1] == "reject", "动作是 reject", rows[-1][1])
    check(rows[-1][4] == "888888", "被拒的连接码也记了", rows[-1][4])

    print("[3/4] 撤掉")
    before = len(lines())
    had = plan.cancel("公网", "999999")
    check(had, "撤到了")
    rows = lines()
    check(len(rows) == before + 1, "写了一条", len(rows) - before)
    check(rows[-1][1] == "cancel", "动作是 cancel", rows[-1][1])
    check(rows[-1][3] == "公网", "撤的来源用本次的", rows[-1][3])
    before = len(lines())
    plan.cancel()
    check(len(lines()) == before, "没计划可撤时不写")

    print("[4/4] 到点动手（Popen 打桩，不真关）")
    before = len(lines())
    with mock.patch("subprocess.Popen") as popen:
        ok = pp.execute("reboot", "Tailscale", "123456")
    check(ok, "返回成功")
    check(popen.called, "确实发了 shutdown 命令")
    argv = popen.call_args[0][0] if popen.call_args else []
    check(argv[:2] == ["shutdown", "/r"], "用的是 /r", argv[:2])
    rows = lines()
    check(len(rows) == before + 1, "写了一条", len(rows) - before)
    check(rows[-1][1] == "fire", "动作是 fire", rows[-1][1])
    check(rows[-1][2] == "重启", "模式是重启", rows[-1][2])
    check(rows[-1][5] == "ok", "结果是 ok", rows[-1][5])

    print("[5] 来源分档")
    cases = [("127.0.0.1", "本机"), ("192.168.1.5", "局域网"), ("10.0.0.8", "局域网"),
             ("100.98.120.8", "Tailscale"), ("8.8.8.8", "公网"), ("", "-")]
    for ip, want in cases:
        got = _src_label(ip)
        check(got == want, "%s → %s" % (ip or "空", want), got)

    print("")
    print("全部通过" if FAIL == 0 else "有 %d 项没过" % FAIL)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
