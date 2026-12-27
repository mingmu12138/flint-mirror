# -*- utf-8 -*-
"""防火墙自检 —— 专治「同一 WiFi 能连、外网回来的手机连不上」。

规则以前只写 remoteip=localsubnet。ZeroTier / Tailscale 这类虚拟网卡分到的
10.x、172.x 在部分 Windows 上不算「本地子网」，规则看着在、外面的人却进不来。
现在放行范围是私有网段全开，公网仍然挡住。

这个脚本守三件事：范围常量没被改窄、加规则的命令真的用了这个常量、
以及 firewall_ok() 会检查范围而不只看规则在不在。

用法：
    .\\.venv313\\Scripts\\python.exe -X utf8 自检_防火墙.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LAN = ROOT / "core" / "clipboard_lan.py"

fails: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    print(("  OK   " if ok else "  FAIL ") + name + (("  — " + detail) if detail else ""))
    if not ok:
        fails.append(name)
    return ok


def main() -> int:
    src = LAN.read_text(encoding="utf-8")

    print("── 放行范围 ──")
    m = re.search(r'^FW_REMOTE\s*=\s*"([^"]*)"', src, re.M)
    remote = m.group(1) if m else ""
    check("FW_REMOTE 有定义", bool(remote), remote)
    for seg in ("localsubnet", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
                "100.64.0.0/10"):
        check("范围包含 " + seg, seg in remote)
    check("没有放开到 any", "any" not in remote.lower())

    print("\n── 加规则的命令 ──")
    adds = re.findall(r'protocol=(?:TCP|UDP)\s+localport=\{[^}]+\}\s+profile=any\s+remoteip=([^"\\]+)', src)
    check("找到两条 add 命令", len(adds) == 2, str(len(adds)))
    check("两条都用 FW_REMOTE", all(a.strip() == "{FW_REMOTE}" for a in adds), " | ".join(adds))
    check("没有残留写死的 localsubnet",
          'remoteip=localsubnet"' not in src and "remoteip=localsubnet'" not in src)

    print("\n── 判定函数 ──")
    check("有 _rule_covers", "def _rule_covers(" in src)
    ok_body = src.split("def firewall_ok()", 1)[-1].split("\ndef ", 1)[0]
    check("firewall_ok 检查范围", "_rule_covers" in ok_body)

    print("\n── 实机状态（仅提示，不算失败）──")
    try:
        sys.path.insert(0, str(ROOT))
        from core import clipboard_lan as c

        print("     当前规则覆盖私有网段：", c._rule_covers(c.FW_RULE))
        print("     firewall_ok()：", c.firewall_ok())
    except Exception as exc:  # noqa: BLE001
        print("     查不了实机状态：", exc)

    print()
    if fails:
        print("失败 %d 项：%s" % (len(fails), "、".join(fails)))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
