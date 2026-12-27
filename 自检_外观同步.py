# -*- utf-8 -*-
"""手机页外观自检 —— 专治「局域网设好的壁纸，切到外网地址就没了」。

原因是浏览器把 localStorage 按地址分区：http://192.168.x.x:8848 和
http://100.x.x.x:8848 是两个站点，各存一份主题和壁纸，换个地址就全变默认。

现在主题 / 玻璃 / 壁纸存在电脑上（ui_skin.json + ui_wall.jpg），
手机页打开时先问电脑要，任何地址进来都是同一套。

这个脚本守四件事：
  1. 后端有 ui_load / ui_save，壁纸落成图片文件而不是塞进 json；
  2. /api/ui 与 /api/wall 两个接口在、要 token、能读能写；
  3. 页面首屏的 body class 由服务端注入（不闪）；
  4. 前端不再把主题 / 壁纸当下唯一的存放处。

用法：
    .\\.venv313\\Scripts\\python.exe -X utf8 自检_外观同步.py
"""

from __future__ import annotations

import base64
import json
import os
import re
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent
LAN = ROOT / "core" / "clipboard_lan.py"
sys.path.insert(0, str(ROOT))

fails: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    print(("  OK   " if ok else "  FAIL ") + name + (("  — " + detail) if detail else ""))
    if not ok:
        fails.append(name)
    return ok


def static_part(src: str) -> None:
    print("── 后端 ──")
    for fn in ("def ui_load(", "def ui_save(", "def _ui_write_skin(",
               "def _ui_path(", "def _ui_wall_path(", "def _ui_drop_wall("):
        check("有 " + fn.strip(), fn in src)
    check("壁纸单独落盘 UI_WALL", 'UI_WALL = "ui_wall.jpg"' in src)
    check("ui_save 会把 dataURL 解成字节", "b64decode" in src)
    check("ui_load 会告诉页面是否存过（saved）", '"saved": bool(d)' in src)

    print("\n── 接口 ──")
    check("GET /api/ui", 'if path == "/api/ui":' in src)
    check("GET /api/wall", 'if path == "/api/wall":' in src)
    check("wall 带强缓存", "immutable" in src)
    check("POST 写外观也走同一个地址", src.count('if path == "/api/ui":') >= 2)

    print("\n── 页面 ──")
    check("body 的 class 由服务端注入", '<body class="@@BODY@@">' in src)
    check("渲染时替换 @@BODY@@", '.replace("@@BODY@@", cls)' in src)
    check("前端走 /api/ui 而不是只读 localStorage", "/api/ui?t=" in src)
    check("前端有 uiPost", "function uiPost(" in src)
    left = re.findall(r'localStorage\.setItem\("(fm_\w+)"', src)
    check("不再往 localStorage 写主题 / 壁纸", not left, " ".join(left))
    check("还留着一次性的本地搬迁", 'localStorage.getItem("fm_wall")' in src)


def live_part() -> None:
    print("\n── 实机（随机端口，不碰真配置）──")
    tmp = tempfile.mkdtemp(prefix="flint_ui_")
    from PySide6 import QtCore

    from core import clipboard_lan as c

    _app = QtCore.QCoreApplication.instance() or QtCore.QCoreApplication([])  # noqa: F841
    old_dir = c._app_dir
    c._app_dir = lambda: Path(tmp)  # type: ignore[assignment]
    bridge = c.LanBridge(token="selftest-tk")
    srv = None
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", 0), c._make_handler(bridge))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = "http://127.0.0.1:%d" % srv.server_address[1]
        T = bridge.token

        def get(path: str):
            with urllib.request.urlopen(base + path, timeout=10) as r:
                return r.status, r.headers, r.read()

        def post(path: str, obj: dict):
            req = urllib.request.Request(
                base + path, data=json.dumps(obj).encode("utf-8"), method="POST",
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, r.read()

        _, _, raw = get("/api/ui?t=" + T)
        j = json.loads(raw)
        check("首次没存过 saved=false", j["ui"]["saved"] is False, str(j["ui"]))

        _, _, html = get("/?t=" + T)
        check("默认首页是深色 + 玻璃", '<body class="glass">' in html.decode("utf-8"))

        tiny = b"\xff\xd8\xff\xe0" + b"X" * 400 + b"\xff\xd9"
        dataurl = "data:image/jpeg;base64," + base64.b64encode(tiny).decode()
        _, raw = post("/api/ui?t=" + T, {"theme": "light", "glass": "0", "wall": dataurl})
        j = json.loads(raw)["ui"]
        check("写入后 saved=true", j["saved"] is True)
        check("写入后 theme=light", j["theme"] == "light")
        check("写入后 glass=0", j["glass"] == "0")
        check("写入后 wall=true", j["wall"] is True, "wallv=%s" % j["wallv"])
        wall = Path(tmp) / "ui_wall.jpg"
        check("壁纸落成图片", wall.exists() and wall.stat().st_size == len(tiny),
              "%d 字节" % (wall.stat().st_size if wall.exists() else -1))

        _, _, html = get("/?t=" + T)
        check("首页跟着变浅色", '<body class="light">' in html.decode("utf-8"))

        st, hd, blob = get("/api/wall?t=" + T)
        check("壁纸接口 200", st == 200)
        check("壁纸 Content-Type", hd.get("Content-Type") == "image/jpeg")
        check("壁纸字节一致", blob == tiny, "%d 字节" % len(blob))

        _, raw = post("/api/ui?t=" + T, {"wall": ""})
        j = json.loads(raw)["ui"]
        check("清空壁纸", j["wall"] is False and not wall.exists())

        try:
            get("/api/ui?t=wrong")
            check("错 token 被拒", False)
        except urllib.error.HTTPError as exc:
            check("错 token 被拒", exc.code == 403, "HTTP %d" % exc.code)

        print("\n── 地址无关 ──")
        data = json.loads((Path(tmp) / "ui_skin.json").read_text("utf-8"))
        check("配置里没有壁纸正文", "wall" not in data or len(str(data.get("wall"))) < 40,
              json.dumps({k: v for k, v in data.items() if k != "wall"}, ensure_ascii=False))
    finally:
        c._app_dir = old_dir  # type: ignore[assignment]
        if srv is not None:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:  # noqa: BLE001
                pass


def main() -> int:
    src = LAN.read_text(encoding="utf-8")
    static_part(src)
    try:
        live_part()
    except Exception as exc:  # noqa: BLE001
        check("实机部分能跑起来", False, repr(exc))

    print()
    if fails:
        print("失败 %d 项：%s" % (len(fails), "、".join(fails)))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
