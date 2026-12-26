# -*- utf-8 -*-
"""远镜 · 外网地址：把用户粘进来的那一串，统一成 host + 端口。

隧道服务商各说各话，扔进来的形态五花八门：

    xxx.natfrp.cloud:12345
    https://xxx.natfrp.cloud:12345
    https://xxx.natfrp.cloud:12345/c/1234?t=abcdef
    http://100.64.1.2:8088/
    100.64.1.2:8088

这里只做一件事：把上面这些收敛成 (host, port)。认不出来就返回 None，
不猜、不补默认域名。

有一条刻意的取舍：粘进来的整条链接里如果带着 /c/<码>?t=<token>，
这两个**不用**。码和 token 必须是本机这一次生成的，用别人链接里的只会打不开。
"""

from __future__ import annotations

import re
from typing import Optional, Tuple

HTTPS_PORT = 443

_BAD_HOST = re.compile(r"[^A-Za-z0-9._\-]")
_IPV4 = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")


def _port(v) -> Optional[int]:
    try:
        p = int(str(v).strip())
    except (TypeError, ValueError):
        return None
    return p if 1 <= p <= 65535 else None


def parse(text: str) -> Optional[Tuple[str, int]]:
    """一串地址 → (host, port)。没写端口按 443 算（隧道给的域名通常是 https）。"""
    s = (text or "").strip()
    if not s:
        return None

    # 手机上复制过来的常见毛病：全角冒号、前后引号、多余空格
    s = s.replace("：", ":").replace("。", ".").strip("\"'“”‘’ \t\r\n")
    s = re.sub(r"^[A-Za-z][A-Za-z0-9+.\-]*://", "", s)   # 去协议头
    s = re.split(r"[/?#]", s, 1)[0].strip()               # 只留 authority
    if not s:
        return None

    if s.startswith("["):                                 # [::1]:8088
        end = s.find("]")
        if end < 0:
            return None
        host = s[1:end]
        rest = s[end + 1:]
        if rest and not rest.startswith(":"):
            return None
        port = _port(rest[1:]) if rest else HTTPS_PORT
        if port is None:
            return None
        if not host:
            return None
        return host, port

    if s.count(":") > 1:                                  # 裸 IPv6，没写端口
        return s, HTTPS_PORT

    if ":" in s:
        host, raw = s.rsplit(":", 1)
        port = _port(raw)
        if port is None:
            return None
    else:
        host, port = s, HTTPS_PORT

    host = host.strip().strip(".").lower()
    if not host or _BAD_HOST.search(host):
        return None
    if _IPV4.match(host):
        if any(int(x) > 255 for x in host.split(".")):
            return None
    return host, port


def build(text: str, code: str, token: str) -> str:
    """拼成本机可用的完整链接；地址认不出来就返回空串。"""
    got = parse(text)
    if got is None:
        return ""
    host, port = got
    if ":" in host and not host.startswith("["):
        host = "[" + host + "]"
    tail = "" if port == HTTPS_PORT else ":%d" % port
    return "https://%s%s/c/%s?t=%s" % (host, tail, code, token)


def display(text: str) -> str:
    """给界面看的一行：host:port，没填就是空。"""
    got = parse(text)
    if got is None:
        return ""
    host, port = got
    return host if port == HTTPS_PORT else "%s:%d" % (host, port)
