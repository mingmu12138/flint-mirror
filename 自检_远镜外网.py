"""远镜外网的自检：地址认得对不对、配置存得住、外网连入数得清。

只碰纯逻辑 —— 不起服务、不开端口、不发一个包。
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent
MOD = ROOT / "mods" / "com.flint.yuanjing"
sys.path.insert(0, str(MOD))
os.environ["YJ_DATA"] = tempfile.mkdtemp(prefix="yj_")
os.environ["YJ_RES"] = str(MOD / "assets")

from yj import publicurl as P  # noqa: E402
from yj import settings as S  # noqa: E402

_fails = []


def check(name: str, got, want) -> None:
    ok = got == want
    print("%s %-44s → %r" % ("[OK]  " if ok else "[FAIL]", name, got))
    if not ok:
        _fails.append(name)
        print("        期望 %r" % (want,))


def test_parse() -> None:
    print("\n── 地址解析（宽容：协议头、方括号、全角冒号、带路径都认）──")
    cases = [
        ("xxx.natfrp.cloud:12345", ("xxx.natfrp.cloud", 12345)),
        ("https://xxx.natfrp.cloud:12345", ("xxx.natfrp.cloud", 12345)),
        ("https://xxx.natfrp.cloud:12345/c/1234?t=abc", ("xxx.natfrp.cloud", 12345)),
        ("  http://192.168.1.7:8088/  ", ("192.168.1.7", 8088)),
        ("192.168.1.7:8088", ("192.168.1.7", 8088)),
        ("100.64.1.2:8088", ("100.64.1.2", 8088)),      # Tailscale 的段
        ("xxx.natfrp.cloud", ("xxx.natfrp.cloud", 443)),
        ("https://xxx.natfrp.cloud", ("xxx.natfrp.cloud", 443)),
        ("xxx.natfrp.cloud：12345", ("xxx.natfrp.cloud", 12345)),   # 中文冒号
        ("[::1]:8088", ("::1", 8088)),
        ("", None),
        ("   ", None),
        ("abc def", None),
        ("http://", None),
        ("1.2.3.999:80", None),
        ("xxx.natfrp.cloud:99999", None),
    ]
    for text, want in cases:
        check(repr(text), P.parse(text), want)


def test_build() -> None:
    print("\n── 拼链接：码和口令永远用本机的 ──")
    check("带端口", P.build("a.cloud:12345", "1234", "tok"),
          "https://a.cloud:12345/c/1234?t=tok")
    check("443 不显端口", P.build("a.cloud:443", "1234", "tok"),
          "https://a.cloud/c/1234?t=tok")
    check("空地址不出链接", P.build("", "1234", "tok"), "")
    check("地址里的旧码被丢掉",
          P.build("https://a.cloud:12345/c/9999?t=old", "1234", "tok"),
          "https://a.cloud:12345/c/1234?t=tok")
    check("display", P.display("https://a.cloud:12345/c/1?t=2"), "a.cloud:12345")
    check("display 空", P.display(""), "")


def test_settings() -> None:
    print("\n── 配置读写 ──")
    check("初始为空", S.load().get("public_host"), "")
    check("put 成功", S.put("public_host", "a.cloud:12345"), True)
    check("get 读回来", S.get("public_host"), "a.cloud:12345")
    check("hint_seen 默认 False", S.get("hint_seen", False), False)
    check("文件落在数据目录", Path(S.path()).name, "settings.json")
    S.put("public_host", "")
    check("清空也存得住", S.get("public_host"), "")


def test_wan_count() -> None:
    print("\n── 外网连入的记账 ──")
    try:
        from yj.server import RemoteServer
    except Exception as e:  # noqa: BLE001
        print("   （导不进 server，跳过：%s）" % (e,))
        return
    # __new__ 绕开 __init__：要测的是记账，不是起服务
    srv = RemoteServer.__new__(RemoteServer)
    srv.public_host = "a.cloud:12345"
    srv.wan_hits = 0
    srv.wan_last_ip = ""
    srv._wan_last = {}

    def req(host: str, ip: str = "127.0.0.1"):
        return SimpleNamespace(host=host, remote=ip)

    srv._note_wan(req("192.168.1.7:8088"))
    check("局域网 Host 不记", srv.wan_hits, 0)

    srv._note_wan(req("a.cloud:12345"))
    check("外网 Host 记一笔", srv.wan_hits, 1)
    check("记下是谁", srv.wan_last_ip, "127.0.0.1")

    srv._note_wan(req("a.cloud:12345"))
    check("同一台五分钟内不重复", srv.wan_hits, 1)

    srv._note_wan(req("a.cloud:12345", "10.0.0.9"))
    check("另一台算新的", srv.wan_hits, 2)

    srv.public_host = ""
    srv._note_wan(req("a.cloud:12345", "8.8.8.8"))
    check("没填外网地址就不记", srv.wan_hits, 2)

    srv.public_host = "a.cloud:12345"
    srv._note_wan(SimpleNamespace(host="", remote="1.2.3.4"))
    check("Host 空着不崩", srv.wan_hits, 2)


def test_wiring() -> None:
    print("\n── 接线（页面和宿主都得有这几处）──")
    page = (MOD / "main.py").read_text(encoding="utf-8")
    for name, needle in [
        ("页面有在家/在外", '在外 · 外网'),
        ("页面有地址输入", "xxx.natfrp.cloud:12345"),
        ("页面有测一下", 'b_test = QtWidgets.QPushButton("测一下")'),
        ("status 带外网地址", '"public_host": pub_host'),
        ("status 带连入数", '"wan_hits"'),
        ("首次提示只出一次", 'ycfg.put("hint_seen", True)'),
        ("探测只握手不请求", "create_connection"),
    ]:
        check(name, needle in page, True)

    srv = (MOD / "yj" / "server.py").read_text(encoding="utf-8")
    check("服务认 public_url", "def public_url" in srv, True)
    check("服务能改地址", "def set_public_host" in srv, True)

    gui = (ROOT / "gui.py").read_text(encoding="utf-8")
    check("宿主有轮询", "_tick_yj_wan" in gui, True)
    check("走中枢的重通知", 'notify("phone.yuanjing_wan"' in gui, True)

    cat = (ROOT / "core" / "notify_catalog.py").read_text(encoding="utf-8")
    check("清单里有这一条", '"phone.yuanjing_wan"' in cat, True)


def main() -> int:
    test_parse()
    test_build()
    test_settings()
    test_wan_count()
    test_wiring()

    print()
    if _fails:
        print("失败 %d 项：%s" % (len(_fails), "、".join(_fails)))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
