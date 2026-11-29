# -*- utf-8 -*-
"""激活码：纯本地校验，不联网、不找服务器。

码长这样：FM-XXXX-XXXX-XXXX
  · 前 8 位是内容，第 1 位定档位（0 支持者 / 1 开山 / 2 内测员），后 7 位随机
  · 后 4 位是 sha256(内容 + 固定盐) 折出来的校验位，改一个字符就对不上

作者自己生成：python -m core.license            # 支持者
             python -m core.license beta        # 或 elder / supporter
"""
from __future__ import annotations

import hashlib
import re
import secrets

SALT = "flint-mirror-2026-lic-local-only"
# 字母里去掉了 I / O，念给人听的时候不至于跟 1 / 0 听岔
ALPHABET = "0123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
TIERS = {
    "0": ("supporter", "支持者"),
    "1": ("elder", "开山"),
    "2": ("beta", "内测员"),
}
_KEYS = {v[0]: k for k, v in TIERS.items()}


def _sig(payload: str, n: int = 4) -> str:
    h = hashlib.sha256((payload + SALT).encode("utf-8")).hexdigest()
    out = []
    for i in range(n):
        out.append(ALPHABET[int(h[i * 2:i * 2 + 2], 16) % len(ALPHABET)])
    return "".join(out)


def normalize(code: str) -> str:
    s = re.sub(r"[^0-9A-Za-z]", "", (code or "")).upper()
    if s.startswith("FM"):
        s = s[2:]
    return s


def tidy(code: str) -> str:
    """回填输入框用：统一成 FM-XXXX-XXXX-XXXX 的样子。"""
    raw = normalize(code)
    if len(raw) != 12:
        return (code or "").strip().upper()
    return "FM-" + "-".join(raw[i:i + 4] for i in range(0, 12, 4))


def make(tier: str = "supporter") -> str:
    t = _KEYS.get(tier, "0")
    payload = t + "".join(secrets.choice(ALPHABET) for _ in range(7))
    raw = payload + _sig(payload)
    return "FM-" + "-".join(raw[i:i + 4] for i in range(0, 12, 4))


def check(code: str) -> str:
    """对得上返回档位名（supporter / elder / beta），对不上返回空串。"""
    raw = normalize(code)
    if len(raw) != 12:
        return ""
    payload, sig = raw[:8], raw[8:]
    if sig != _sig(payload):
        return ""
    if payload[0] not in TIERS:
        return ""
    return TIERS[payload[0]][0]


def title_of(code: str) -> str:
    raw = normalize(code)
    if len(raw) != 12 or raw[8:] != _sig(raw[:8]):
        return ""
    return TIERS.get(raw[0], ("", ""))[1]


if __name__ == "__main__":
    import sys

    arg = (sys.argv[1] if len(sys.argv) > 1 else "supporter").strip().lower()
    k = make(arg)
    print(k, "->", title_of(k) or "（校验不过）")
