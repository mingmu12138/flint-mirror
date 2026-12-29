# -*- utf-8 -*-
"""延迟埋点的一致性自检。

埋点横跨三处：手机页面的 JS、服务端的 WS 处理、桌面面板的显示。
任何一处字段名对不上，面板就永远是「等手机那侧报到」，而且不会报错。
所以这里只查「三家说的是不是同一套词」，不真起推流。
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
MOD = os.path.join(ROOT, "mods", "_builtin", "com.flint.yuanjing")
DEV = os.path.join(ROOT, "mods", "com.flint.yuanjing")
PAGE = os.path.join(MOD, "assets", "web", "index.html")
SRV = os.path.join(MOD, "yj", "server.py")
MAIN = os.path.join(MOD, "main.py")

FAIL = 0


def check(ok, title, note=""):
    global FAIL
    if not ok:
        FAIL += 1
    print(("  OK   " if ok else "  FAIL ") + title + (("  — " + str(note)) if note else ""))


def read(p):
    with open(p, encoding="utf-8") as fh:
        return fh.read()


def main() -> int:
    page, srv, main_src = read(PAGE), read(SRV), read(MAIN)

    print("[1/4] 手机页：测得出、报得出")
    check('k: "ping"' in page, "会发 ping")
    check('m.type === "pong"' in page, "认 pong（视频通道）")
    check(page.count('m.type === "pong"') >= 2, "输入通道也认 pong", page.count('m.type === "pong"'))
    check("recvQ.push(got)" in page, "收到帧记时刻")
    check("recvQ.shift()" in page, "画出来时取时刻")
    check("decSum" in page and "gapSum" in page, "本地段与帧间隔都在累加")
    check('k: "lag"' in page, "会把本机那段报给电脑")
    for key in ("fps", "dec", "gap", "rtt", "q", "mbps"):
        check(("%s:" % key) in page, "上报里有 %s" % key)

    print("[2/4] 页面代码本身没写坏")
    # 抓 <script> 里最后一段能整体解析的括号配平：粗查但能抓住手滑删括号
    start = page.rfind("<script>")
    end = page.rfind("</script>")
    body = page[start:end]
    for pair in ("{}", "()", "[]"):
        op, cl = pair
        check(body.count(op) == body.count(cl), "括号%s 配平" % pair,
              "%d / %d" % (body.count(op), body.count(cl)))
    check("function handleBinary" in page and "function draw" in page, "两个入口都还在")

    print("[3/4] 服务端：收得下、回得了")
    check('obj.get("k") == "ping"' in srv, "视频通道认 ping")
    check('obj.get("k") == "lag"' in srv, "收 lag 数据")
    check('"type": "pong"' in srv, "会回 pong，且带回原时间戳")
    check('"t": obj.get("t")' in srv, "pong 里的 t 是原样带回的")
    check("self._enc_ms" in srv, "算了电脑这段耗时")
    check("self._last_feed" in srv, "记了喂帧时刻")
    check("self.lag" in srv, "留了存上报的位子")
    check(srv.count('obj.get("k") == "ping"') >= 2, "两条通道都认 ping",
          srv.count('obj.get("k") == "ping"'))

    print("[4/4] 面板：读的字段和上报的对得上")
    check("getattr(srv, \"lag\", None)" in main_src, "面板读 lag")
    check('info.get("dec")' in main_src, "面板读 dec")
    check('info.get("rtt")' in main_src, "面板读 rtt")
    check('info.get("fps")' in main_src, "面板读 fps")
    check('info.get("gap")' in main_src, "面板读 gap")
    check("_lag_at" in main_src, "面板看数据新不新")
    check('diag.setText' in main_src, "面板真会写这行字")

    print("[5] 两份模组源码一致")
    for rel in ("main.py", os.path.join("yj", "server.py"), os.path.join("assets", "web", "index.html")):
        a = read(os.path.join(MOD, rel))
        b = read(os.path.join(DEV, rel))
        check(a == b, "一致 %s" % rel.replace("\\", "/"))
    for rel in ("manifest.json",):
        a = json.loads(read(os.path.join(MOD, rel)))
        b = json.loads(read(os.path.join(DEV, rel)))
        check(a.get("version") == b.get("version"), "版本号两边相同", a.get("version"))

    print("")
    print("全部通过" if FAIL == 0 else "有 %d 项没过" % FAIL)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
