# -*- coding: utf-8 -*-
"""远镜 · 燧镜模组

把「手机看电脑」装进燧镜：模组卡片菜单里多一项界面页，点开才起服务。
默认不占端口，用户点「启用远镜」才开始监听；「停止」或停用模组就收干净。
"""
from __future__ import annotations

import asyncio
import os
import sys
import threading
import time
import traceback
from pathlib import Path

_HOST = None
_SRV = None
_THREAD = None
_LOCK = threading.Lock()
_STATE = {"text": "未启用", "error": ""}

PORT = 8088   # 首选；被占用就往后顺延（独立版远镜常驻时也能一起跑）

# 宿主重复扫描时会把同一个模组 exec 好几遍，每份都起一次服务，
# 结果 8088 / 8089 / 8090 三份并存，各自一套连接码和 token，
# 窗口里显示的备用码可能属于另一份，照着输就报码不对。
# 这里只认第一份：后面几份把自己的 on_load 转给第一份去做，
# 于是页面、服务、连接码全都还是同一个，端口也就只有一个了。
_INST_KEY = "flint_yuanjing.instance"
_SELF = sys.modules.get(__name__)
_FIRST = sys.modules.get(_INST_KEY)
_DUP = _FIRST is not None and _FIRST is not _SELF
if not _DUP:
    sys.modules[_INST_KEY] = _SELF if _SELF is not None else object()


# ---------------- 宿主钩子 ----------------
_LOADED = False


def on_load(host):
    global _HOST, _LOADED
    _HOST = host
    if _DUP:
        # 复用第一份：它会重新注册一次页面（同 key 覆盖，指向同一份状态），
        # 不会起第二个服务。
        try:
            _FIRST.on_load(host)
            host.log.info("远镜重复载入，已复用同一份实例（端口不重复占）")
        except Exception:
            try:
                host.log.error("远镜复用第一份失败", exc=True)
            except Exception:
                pass
        return
    root = Path(__file__).resolve().parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    os.environ["YJ_RES"] = str(root / "assets")
    os.environ["YJ_DATA"] = str(host.paths.data_dir)
    os.environ["YJ_HOST_DIR"] = str(Path(sys.executable).resolve().parent)
    try:
        host.paths.data_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    # 页面每次都注册：同一个 key 覆盖，指向的还是同一份状态，重复注册无害。
    host.ui.register_page("flint_yuanjing", _build_page)
    if _LOADED:
        # 宿主又扫了一遍。服务该不该在跑，第一次加载时已经定过了，
        # 这里再动就把用户手动「停止」的服务又拉起来了。
        return
    _LOADED = True
    for name in ("aiohttp", "cryptography", "dxcam", "segno"):
        try:
            __import__(name)
            host.log.info(f"依赖 {name} 可用")
        except Exception as e:
            host.log.error(f"依赖 {name} 不可用：{e}")
    # 加载完就把服务挂起来。用户已经在模组里启用过远镜，手机那头随时可能来连；
    # 如果非要他先点开窗口再点「启用」，人走开了、窗口关了，8088 就是空的，
    # 手机那边只会一直连不上（浏览器报「网页拒绝了您的访问」）。
    # 不想让它常驻，窗口里点「停止」即可，本次运行就不会再自己起来。
    try:
        _start()
        srv = _SRV
        url = getattr(srv, "url", "") if srv is not None else ""
        host.log.info(f"远镜随模组自动启动：{url}（端口 {getattr(srv, 'port', '?')}）")
    except Exception:
        host.log.error("远镜自动启动失败", exc=True)
    host.log.info("远镜载入完成")


def on_enable():
    if _HOST:
        _HOST.log.info("远镜已启用，等待打开界面页")


def on_disable():
    _stop()


def on_unload():
    _stop()
    if not _DUP:
        try:
            sys.modules.pop(_INST_KEY, None)
        except Exception:
            pass


# ---------------- 服务生命周期 ----------------
def _on_state(text: str) -> None:
    _STATE["text"] = text
    if _HOST:
        try:
            _HOST.log.info(text)
        except Exception:
            pass


def _serve(srv) -> None:
    try:
        asyncio.run(srv.run())
    except Exception as e:
        _STATE["error"] = f"{type(e).__name__}: {e}"
        _STATE["text"] = "启动失败"
        if _HOST:
            _HOST.log.error(f"远镜服务起不来：{e}", exc=True)


def _pick_port() -> int:
    import socket

    for p in range(PORT, PORT + 12):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("0.0.0.0", p))
            return p
        except OSError:
            continue
        finally:
            s.close()
    return PORT


def _start():
    global _SRV, _THREAD
    with _LOCK:
        if _SRV is not None and _THREAD is not None and _THREAD.is_alive():
            return _SRV
        # 常驻进程已经守住了 8088：认它的，别再起第二份顺延到 8089。
        # 两份服务虽然是同一套码，但端口不同，界面显示的地址会跟实际用的对不上。
        if _external_alive():
            _STATE["text"] = "远镜在常驻服务里跑着（8088）"
            _STATE["error"] = ""
            try:
                _HOST.log.info("8088 已有远镜在跑（常驻服务），不再起第二份")
            except Exception:  # noqa: BLE001
                pass
            return None
        from yj.inputwin import InputInjector
        from yj.server import RemoteServer

        srv = RemoteServer(port=_pick_port(), fps=60, bitrate=6_000_000)
        inj = InputInjector()
        srv.on_input = inj.handle
        srv.on_state = _on_state
        _SRV = srv
        _STATE["error"] = ""
        _THREAD = threading.Thread(target=_serve, args=(srv,), name="yuanjing-serve", daemon=True)
        _THREAD.start()
        try:
            _HOST.log.info(f"远镜服务已起：{srv.url}（端口 {srv.port}）")
        except Exception:  # noqa: BLE001
            pass
        return srv


def _stop():
    global _SRV, _THREAD
    with _LOCK:
        srv, _SRV = _SRV, None
        _THREAD = None
    if srv is not None:
        try:
            srv.shutdown()
        except Exception:
            pass
    _STATE["text"] = "已停止"
    _STATE["error"] = ""


_EXT_TTL = 3.0
_EXT_CACHE = {"t": 0.0, "v": False}


def _external_alive() -> bool:
    """8088 上是不是已经有远镜在跑（常驻进程起的）。

    模组只在打开「模组」页那一刻才被加载，人一走服务就断；
    所以另有一个常驻进程守着 8088。这里把它认出来，别再起第二份顺延到 8089。
    手机页会频繁来问状态，所以结果缓存几秒，别每次都真发一次请求。
    """
    import json
    import ssl
    import time as _t
    import urllib.request

    now = _t.time()
    if now - _EXT_CACHE["t"] < _EXT_TTL:
        return bool(_EXT_CACHE["v"])

    ok = False
    try:
        from yj.config import APP_KEY

        ctx = ssl._create_unverified_context()
        url = f"https://127.0.0.1:{PORT}/api/token?k={APP_KEY}"
        with urllib.request.urlopen(url, timeout=2.0, context=ctx) as r:
            ok = bool(json.loads(r.read().decode("utf-8")).get("ok"))
    except Exception:  # noqa: BLE001
        ok = False

    _EXT_CACHE["t"] = _t.time()
    _EXT_CACHE["v"] = ok
    return ok


def _running() -> bool:
    return _SRV is not None and _THREAD is not None and _THREAD.is_alive()


def status() -> dict:
    """宿主来问一句：远镜开着没、整条链接是什么。

    手机连着燧镜那一页时点「远镜」，燧镜就把这份数据递过去，手机直接进画面，
    不用退出去再扫一次码。
    """
    srv = _SRV
    running = _running() and srv is not None
    ext = (not running) and _external_alive()
    on = running or ext
    try:
        from yj.settings import get as _get

        pub_host = str(_get("public_host", "") or "")
        kept_code = str(_get("code", "") or "")
        kept_token = str(_get("token", "") or "")
    except Exception:  # noqa: BLE001
        pub_host, kept_code, kept_token = "", "", ""

    if running:
        lan_url = srv.url
        try:
            wan_url = srv.public_url or ""
        except Exception:  # noqa: BLE001
            wan_url = ""
        port = int(getattr(srv, "port", 0) or 0)
        code = getattr(srv, "code", "") or ""
        hits = int(getattr(srv, "wan_hits", 0))
        wip = str(getattr(srv, "wan_last_ip", ""))
    else:
        lan_url = ""
        wan_url = ""
        if ext:
            # 常驻那份读写的是同一份 settings，码和 token 一模一样，两条链接都拼得出来
            try:
                from yj import publicurl
                from yj.config import lan_ip

                if kept_code and kept_token:
                    try:
                        lan_url = f"https://{lan_ip()}:{PORT}/c/{kept_code}?t={kept_token}"
                    except Exception:  # noqa: BLE001
                        lan_url = ""
                    if pub_host:
                        wan_url = publicurl.build(pub_host, kept_code, kept_token)
            except Exception:  # noqa: BLE001
                pass
        port = PORT if ext else 0
        code = kept_code if ext else ""
        hits = 0
        wip = ""

    return {
        "on": bool(on),
        # 局域网那条永远更快（几毫秒），优先给它；外网那条只用来兜底。
        # 反过来会出事：在家也拿隧道地址连，隧道不一定直连，很可能绕到国外中继，
        # 画面就成了几百毫秒的幻灯片。
        "url": lan_url or wan_url,
        "lan_url": lan_url,
        "port": port,
        "code": code,
        # 外网那条：没启用服务就没有 code/token，链接也就拼不出来，
        # 但地址本身要能显示出来，方便用户进去改
        "public_host": pub_host,
        "public_url": wan_url,
        "wan_hits": hits,
        "wan_ip": wip,
    }


def ensure() -> dict:
    """手机那头要画面时调这个：没开就顺手开起来，然后把链接交出去。

    手机点一下就该有画面，不该让用户再回电脑上点一次「启用」。
    """
    if not _running():
        try:
            _start()
        except Exception:  # noqa: BLE001
            pass
    return status()


# ---------------- 界面页 ----------------
def _qr_pixmap(url: str, px: int = 168):
    from PySide6 import QtGui

    try:
        import io

        import segno

        buf = io.BytesIO()
        segno.make(url, error="m").save(buf, kind="png", scale=6, border=2)
        buf.seek(0)
        img = QtGui.QImage()
        if img.loadFromData(buf.getvalue(), "PNG"):
            return QtGui.QPixmap.fromImage(
                img.scaled(px, px, QtGui.Qt.KeepAspectRatio, QtGui.Qt.SmoothTransformation)
            )
    except Exception:
        pass
    return None


def _is_private_v4(ip: str) -> bool:
    parts = ip.split(".")
    if len(parts) != 4:
        return False
    try:
        a, b = int(parts[0]), int(parts[1])
    except ValueError:
        return False
    if a == 10:
        return True
    if a == 172 and 16 <= b <= 31:
        return True
    if a == 192 and b == 168:
        return True
    if a == 100 and 64 <= b <= 127:      # CGNAT：Tailscale 走这段
        return True
    if a == 169 and b == 254:
        return True
    return False


def _local_ip_list():
    """本机的私有网段地址，带适配器名。

    用户填外网框时最常卡在「我该填哪个」—— 与其让他去 ipconfig 里翻，
    不如把候选列出来，ZeroTier / Tailscale 的排最前，一眼就能挑。
    """
    import re
    import subprocess

    try:
        raw = subprocess.run(
            ["ipconfig"], capture_output=True, timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except Exception:
        return []
    txt = raw.decode("gbk", "ignore") or raw.decode("utf-8", "ignore")
    out, cur = [], ""
    for line in txt.splitlines():
        s = line.strip()
        if s.endswith(":") and ("适配器" in s or "adapter" in s.lower()):
            cur = s.rstrip(":").strip()
            continue
        m = re.search(r"IPv4[^:：]*[:：]\s*([0-9]{1,3}(?:\.[0-9]{1,3}){3})", s)
        if not m:
            continue
        ip = m.group(1)
        if ip.startswith("127.") or not _is_private_v4(ip):
            continue
        if any(ip == x[1] for x in out):
            continue
        out.append((cur or "未知适配器", ip))

    def rank(item):
        name, ip = item
        low = name.lower()
        score = 0
        if "zerotier" in low or "tailscale" in low or "frp" in low:
            score -= 3
        if ip.startswith("100."):
            score -= 2
        elif ip.startswith("10."):
            score -= 1
        return score

    out.sort(key=rank)
    return out


def _pick_local_ip(parent, port: int):
    """从候选里挑一条，返回「地址:端口」；取消返回 None。"""
    from PySide6 import QtWidgets

    cands = _local_ip_list()
    if not cands:
        QtWidgets.QMessageBox.information(
            parent, "没找到",
            "本机没读到可用的内网地址。\n如果隧道软件还没装，先点右上角「?」看怎么弄。",
        )
        return None

    dlg = QtWidgets.QDialog(parent)
    dlg.setWindowTitle("取本机地址")
    dlg.resize(580, 320)
    v = QtWidgets.QVBoxLayout(dlg)
    v.setContentsMargins(14, 12, 14, 12)
    v.setSpacing(8)

    tip = QtWidgets.QLabel(
        "下面这些是本机的内网地址。隧道软件（Tailscale / ZeroTier 等）的那一条通常排在最前。\n"
        "选错了手机连不上，但不会弄坏别的东西，随时可以回来换。"
    )
    tip.setWordWrap(True)
    tip.setStyleSheet("font-size:11px;")
    v.addWidget(tip)

    lst = QtWidgets.QListWidget()
    for name, ip in cands:
        it = QtWidgets.QListWidgetItem(f"{ip}:{port}    ·    {name}")
        it.setData(0x0100, f"{ip}:{port}")
        lst.addItem(it)
    lst.setCurrentRow(0)
    v.addWidget(lst, 1)

    foot = QtWidgets.QHBoxLayout()
    foot.addStretch(1)
    b_ok = QtWidgets.QPushButton("用这条")
    b_ok.setDefault(True)
    b_cancel = QtWidgets.QPushButton("取消")
    foot.addWidget(b_ok)
    foot.addWidget(b_cancel)
    v.addLayout(foot)

    picked = {"v": None}

    def take():
        it = lst.currentItem()
        if it is not None:
            picked["v"] = it.data(0x0100)
        dlg.accept()

    b_ok.clicked.connect(take)
    b_cancel.clicked.connect(dlg.reject)
    lst.itemDoubleClicked.connect(lambda _it: take())
    dlg.exec()
    return picked["v"]


def _wan_help(parent=None):
    """「?」：怎么弄一条能让手机在外面连进来的通道。

    不写进 README 就完了 —— 大多数人不会去翻仓库。这里把步骤摊开，
    防火墙那条命令做成可复制，省得手打。
    """
    from PySide6 import QtCore, QtGui, QtWidgets

    dlg = QtWidgets.QDialog(parent)
    dlg.setWindowTitle("手机在外面也能连")
    dlg.resize(620, 640)
    outer = QtWidgets.QVBoxLayout(dlg)
    outer.setContentsMargins(18, 16, 18, 14)
    outer.setSpacing(10)

    head = QtWidgets.QLabel("手机在外面也能连")
    f = head.font()
    f.setPointSize(14)
    f.setBold(True)
    head.setFont(f)
    outer.addWidget(head)

    sub = QtWidgets.QLabel(
        "燧镜不提供通道，也不代管账号 —— 这里只认一条你自己拿到的地址。\n"
        "下面这套用 Tailscale 组一张私有网：两台设备登同一个账号，就自动在同一张网里，"
        "不用建网络，也不用去控制台勾授权。"
    )
    sub.setWordWrap(True)
    outer.addWidget(sub)

    # 内容可能比窗口高，套一层滚动
    scroll = QtWidgets.QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
    inner = QtWidgets.QWidget()
    box = QtWidgets.QVBoxLayout(inner)
    box.setContentsMargins(0, 0, 6, 0)
    box.setSpacing(14)

    steps = [
        ("1  ·  两端装上 Tailscale",
         "电脑：pkgs.tailscale.com 下 Windows 版，装完托盘里有个图标。\n"
         "手机：应用商店搜 Tailscale；商店里没有的话，去 pkgs.tailscale.com/stable/ "
         "拿最新的 tailscale-android-universal-版本号.apk 直接装。"),
        ("2  ·  两端登同一个账号",
         "电脑：命令行跑 tailscale up，会给一条登录链接，浏览器打开登一下。\n"
         "手机：打开 App 点 Sign in，登同一个账号。\n"
         "两边必须是同一个账号，才会落在同一张网里。"),
        ("3  ·  看两端都在线",
         "电脑：tailscale status，会列出两台设备，各有一个 100 开头的地址。\n"
         "手机：App 里那个开关拨到 Connected，设备列表里两台都是绿点。"),
        ("4  ·  把电脑的地址填进上面的框",
         "电脑上跑 tailscale ip -4，拿到形如 100.x.x.x 的地址。"
         "按「地址:8848」填进「外网地址」，点「用这个地址出二维码」，"
         "页面顶部切到「在外 · 外网」。"),
        ("5  ·  连不上时再放行端口",
         "燧镜的「放行防火墙」已经包含 Tailscale 用的 100.64.0.0/10 网段，一般不用手动加。"
         "如果还是连不上，用管理员权限的 PowerShell 跑："),
    ]

    for title, body in steps:
        t = QtWidgets.QLabel(title)
        ft = t.font()
        ft.setBold(True)
        t.setFont(ft)
        box.addWidget(t)

        b = QtWidgets.QLabel(body)
        b.setWordWrap(True)
        box.addWidget(b)

        if title.startswith("5"):
            cmd = QtWidgets.QLineEdit(
                'netsh advfirewall firewall add rule name="FlintMirror YuanJing 8088" '
                "dir=in action=allow protocol=TCP localport=8088"
            )
            cmd.setReadOnly(True)
            cmd.setCursorPosition(0)
            cmd.setStyleSheet("font-family: Consolas, monospace; font-size: 12px;")
            box.addWidget(cmd)
            port = QtWidgets.QLabel("端口不是 8088 的话，改成远镜面板上显示的那个数字。")
            port.setWordWrap(True)
            box.addWidget(port)

    # 备选方案收起来。ZeroTier 在运营商级 NAT（多数手机流量）下打洞成功率很低，
    # 但别人网络环境不同、也有人已经在用，所以不删，只是降到折叠里。
    alt = QtWidgets.QPushButton("备选：用 ZeroTier（点开看）")
    alt.setCheckable(True)
    alt.setFlat(True)
    alt.setCursor(QtCore.Qt.PointingHandCursor)
    alt.setStyleSheet("text-align:left; border:none; padding:6px 0; font-weight:600;")
    box.addWidget(alt)

    alt_box = QtWidgets.QWidget()
    alt_lay = QtWidgets.QVBoxLayout(alt_box)
    alt_lay.setContentsMargins(0, 0, 0, 0)
    alt_lay.setSpacing(8)
    alt_box.setVisible(False)

    alt_steps = [
        ("两端装上 ZeroTier",
         "电脑和手机各装一个（zerotier.com，免费版够用）。"),
        ("建一个网络，记下编号",
         "手机或电脑浏览器打开 my.zerotier.com → Create A Network，"
         "页面顶部那串 16 位十六进制字符就是网络编号。"),
        ("两端加入同一个编号",
         "电脑：右键托盘图标 → Join Network，粘编号。\n"
         "手机：ZeroTier App 右上 + → 粘编号 → 打开那一行的开关，允许 VPN 授权。"),
        ("回控制台勾授权（最容易漏）",
         "my.zerotier.com 那个网络页面往下滚到 Members，两条设备最左边的 Auth 都要勾上。"
         "不勾的话，两端都显示 ONLINE，但互相不通。"),
        ("把电脑在网里的地址填进上面的框",
         "形如 10.x.x.x，按「地址:端口」填进「外网地址」。"),
    ]
    for alt_title, alt_body in alt_steps:
        at = QtWidgets.QLabel("· " + alt_title)
        aft = at.font()
        aft.setBold(True)
        at.setFont(aft)
        alt_lay.addWidget(at)
        ab = QtWidgets.QLabel(alt_body)
        ab.setWordWrap(True)
        alt_lay.addWidget(ab)

    alt_warn = QtWidgets.QLabel(
        "注意：ZeroTier 在运营商级 NAT（多数手机流量）下打洞成功率很低，"
        "常见现象是两端都显示在线、但互相 ping 不通。这种情况只有上面那套 Tailscale 走得通。"
    )
    alt_warn.setWordWrap(True)
    alt_lay.addWidget(alt_warn)
    box.addWidget(alt_box)

    def _toggle_alt(on):
        alt_box.setVisible(bool(on))
        alt.setText("收起 ZeroTier" if on else "备选：用 ZeroTier（点开看）")

    alt.toggled.connect(_toggle_alt)

    faq = QtWidgets.QLabel(
        "<b>这个地址别人能用吗？</b><br>"
        "不能。它是你这张私有网里的地址，不在你网里的设备根本路由不到，"
        "连超时都算轻的。<br><br>"
        "<b>地址会变吗？</b><br>"
        "Tailscale 的 100.x 地址是跟着设备走的，一般不变；换设备、重新登录账号才会变。"
        "局域网地址由路由器分配，偶尔会变。<br><br>"
        "<b>别人也想用这个功能怎么办？</b><br>"
        "他自己装、自己建账号、填他自己的地址。燧镜不共用账号，也不碰任何人的隧道进程。"
    )
    faq.setWordWrap(True)
    box.addWidget(faq)
    box.addStretch(1)

    scroll.setWidget(inner)
    outer.addWidget(scroll, 1)

    foot = QtWidgets.QHBoxLayout()
    foot.addStretch(1)
    ok = QtWidgets.QPushButton("知道了")
    ok.setMinimumWidth(96)
    ok.clicked.connect(dlg.accept)
    foot.addWidget(ok)
    outer.addLayout(foot)
    return dlg


def _build_page():
    from PySide6 import QtCore, QtGui, QtWidgets

    from yj import publicurl
    from yj import settings as ycfg

    w = QtWidgets.QWidget()
    w.setMinimumSize(560, 640)
    lay = QtWidgets.QVBoxLayout(w)
    lay.setContentsMargins(16, 14, 16, 14)
    lay.setSpacing(10)

    title = QtWidgets.QLabel("远镜 · 手机看电脑")
    f = title.font()
    f.setPointSize(15)
    f.setBold(True)
    title.setFont(f)
    lay.addWidget(title)

    tip = QtWidgets.QLabel("同一 WiFi 下，手机打开燧镜 App 扫这一个码就直接进去，不用再输码；\n手填地址时才用下面那串备用码。")
    tip.setWordWrap(True)
    lay.addWidget(tip)

    # 二维码看哪一条：在家走局域网，出门走外网。一次只扫一个，别让人对着两个码犹豫
    seg2w = QtWidgets.QWidget()
    seg2 = QtWidgets.QHBoxLayout(seg2w)
    seg2.setContentsMargins(0, 0, 0, 0)
    seg2.setSpacing(8)
    b_lan = QtWidgets.QPushButton("在家 · 局域网")
    b_wan = QtWidgets.QPushButton("在外 · 外网")
    for b in (b_lan, b_wan):
        b.setCheckable(True)
        b.setMinimumHeight(30)
        seg2.addWidget(b, 1)
    b_lan.setChecked(True)
    # 问号就在二维码上方：想在外面连的人，第一个动作是「这怎么弄」
    b_help = QtWidgets.QPushButton("?")
    b_help.setFixedSize(30, 30)
    b_help.setToolTip("手机在外面怎么连？点开看步骤")
    b_help.clicked.connect(lambda: _wan_help(w).exec())
    seg2.addWidget(b_help)
    lay.addWidget(seg2w)

    # 未启用时的大按钮
    start_btn = QtWidgets.QPushButton("启用远镜")
    start_btn.setMinimumHeight(56)
    f2 = start_btn.font()
    f2.setPointSize(13)
    start_btn.setFont(f2)
    lay.addWidget(start_btn)

    # 启用后的主体：左二维码，右地址
    body = QtWidgets.QWidget()
    hb = QtWidgets.QHBoxLayout(body)
    hb.setContentsMargins(0, 0, 0, 0)
    hb.setSpacing(14)

    qr = QtWidgets.QLabel()
    qr.setFixedSize(180, 180)
    qr.setAlignment(QtGui.Qt.AlignCenter)
    qr.setStyleSheet("background: #ffffff; border-radius: 8px;")
    hb.addWidget(qr)

    right = QtWidgets.QVBoxLayout()
    right.setSpacing(6)
    addr = QtWidgets.QLabel("—")
    fa = addr.font()
    fa.setPointSize(13)
    fa.setBold(True)
    addr.setFont(fa)
    addr.setTextInteractionFlags(QtGui.Qt.TextSelectableByMouse)
    right.addWidget(addr)

    code = QtWidgets.QLabel("备用码 —")
    fc = code.font()
    fc.setPointSize(12)
    fc.setBold(False)
    code.setFont(fc)
    code.setStyleSheet("color: #7b8494;")
    code.setTextInteractionFlags(QtGui.Qt.TextSelectableByMouse)
    right.addWidget(code)

    status = QtWidgets.QLabel("等待手机连接")
    status.setWordWrap(True)
    status.setStyleSheet("color: #9aa4b2;")
    right.addWidget(status)

    # 延迟分解：手机连上来之后每两秒报一次它那一侧的数字，这里只显示最新一份。
    # 三段分开写，是为了让人一眼看出慢在链路还是慢在本机处理。
    diag = QtWidgets.QLabel("")
    diag.setWordWrap(True)
    diag.setStyleSheet("color: #6b7280; font-size: 11px;")
    right.addWidget(diag)
    right.addStretch(1)
    hb.addLayout(right, 1)
    lay.addWidget(body)

    # ---------------- 外网访问 ----------------
    # 只认一个地址：谁来提供都行（樱花 / 花生壳 / frp / Tailscale），
    # 燧镜不代管账号、不内置任何客户端。
    wan = QtWidgets.QWidget()
    wl = QtWidgets.QVBoxLayout(wan)
    wl.setContentsMargins(0, 8, 0, 0)
    wl.setSpacing(6)

    wttl = QtWidgets.QHBoxLayout()
    wcap = QtWidgets.QLabel("外网地址")
    fc0 = wcap.font()
    fc0.setBold(True)
    wcap.setFont(fc0)
    wttl.addWidget(wcap)
    wstate = QtWidgets.QLabel("")
    wstate.setStyleSheet("color:#7b8494; font-size:11px;")
    wttl.addWidget(wstate, 1)
    wl.addLayout(wttl)

    wrow = QtWidgets.QHBoxLayout()
    wrow.setSpacing(6)
    wink = QtWidgets.QLineEdit()
    wink.setPlaceholderText("xxx.natfrp.cloud:12345")
    wink.setText(str(ycfg.get("public_host", "") or ""))
    wrow.addWidget(wink, 1)
    b_pick = QtWidgets.QPushButton("取本机")
    b_pick.setFixedWidth(76)
    b_pick.setToolTip("列出这台电脑的内网地址，挑隧道软件给的那一条")
    wrow.addWidget(b_pick)
    b_test = QtWidgets.QPushButton("测一下")
    b_test.setFixedWidth(76)
    wrow.addWidget(b_test)
    wl.addLayout(wrow)

    wrow2 = QtWidgets.QHBoxLayout()
    wrow2.setSpacing(6)
    b_wsave = QtWidgets.QPushButton("用这个地址出二维码")
    b_wcopy = QtWidgets.QPushButton("复制外网链接")
    b_wapp = QtWidgets.QPushButton("复制 App 直连")
    b_wapp.setToolTip("发到聊天里点一下，直接进 App 的远镜，不用扫码")
    wrow2.addWidget(b_wsave, 2)
    wrow2.addWidget(b_wcopy, 1)
    wrow2.addWidget(b_wapp, 1)
    wl.addLayout(wrow2)

    wtip = QtWidgets.QLabel(
        "不填就只在家里的 WiFi 用。想在外面连，去任一家隧道服务开个端口映射，"
        "把它给你的「域名:端口」粘这儿。走 TCP 隧道，不要用 HTTP 隧道。"
    )
    wtip.setWordWrap(True)
    wtip.setStyleSheet("color:#7b8494; font-size:11px;")
    wl.addWidget(wtip)
    lay.addWidget(wan)

    # 只出一次的提示：新出现的东西会被看一眼，常驻的灰字会被自动忽略
    hint_row = QtWidgets.QWidget()
    hr = QtWidgets.QHBoxLayout(hint_row)
    hr.setContentsMargins(0, 0, 0, 0)
    hint_txt = QtWidgets.QLabel("外网这件事燧镜不代管：账号你自己注册，隧道你自己开，这里只填地址。")
    hint_txt.setWordWrap(True)
    hint_txt.setStyleSheet("color:#3b82f6; font-size:11px;")
    b_hint_ok = QtWidgets.QPushButton("知道了")
    b_hint_ok.setFixedSize(64, 24)
    hr.addWidget(hint_txt, 1)
    hr.addWidget(b_hint_ok)
    lay.addWidget(hint_row)
    try:
        if ycfg.get("hint_seen", False):
            hint_row.setVisible(False)
    except Exception:  # noqa: BLE001
        pass

    row = QtWidgets.QHBoxLayout()
    row.setSpacing(8)
    b_copy = QtWidgets.QPushButton("复制地址")
    b_code = QtWidgets.QPushButton("换个码")
    b_stop = QtWidgets.QPushButton("停止")
    for b in (b_copy, b_code, b_stop):
        row.addWidget(b)
    lay.addLayout(row)
    lay.addStretch(1)

    seg = QtWidgets.QLabel("只认 App：浏览器打开会被拒，这是有意的。")
    seg.setStyleSheet("color: #6b7280; font-size: 11px;")
    seg.setWordWrap(True)
    lay.addWidget(seg)

    which = ["lan"]          # 二维码看哪一条：lan / wan
    last_host = [None]       # 外网那行状态的脏检查，免得每秒把「测通了」冲掉

    def refresh():
        srv = _SRV
        live = srv is not None and _running()

        b_lan.setVisible(live)
        b_wan.setVisible(live)
        seg2w.setVisible(live)
        body.setVisible(live)
        start_btn.setVisible(not live)
        # 没启用就别让人点这些：点了没反应比灰着更让人犯嘀咕
        for b in (b_copy, b_code, b_stop, b_wcopy, b_wapp):
            b.setEnabled(live)

        host = publicurl.display(wink.text())
        if host != last_host[0]:
            last_host[0] = host
            wstate.setText(("已填 · " + host) if host else "没填，只在本机用")

        if not live:
            if _STATE["error"]:
                start_btn.setText("启用失败，点此重试")
                status.setText(_STATE["error"])
            else:
                start_btn.setText("启用远镜")
            return

        if which[0] == "wan":
            url = srv.public_url
            if not url:
                addr.setText("还没填外网地址")
                code.setText("备用码 %s" % srv.code)
                status.setText("填上「域名:端口」，这里就出外网的码")
                qr.setPixmap(QtGui.QPixmap())
                qr.setText("先填外网地址\n再出码")
                return
        else:
            url = srv.url

        addr.setText(url.split("/c/")[0].replace("https://", ""))
        code.setText(f"备用码 {srv.code}")
        if srv.client_count:
            status.setText(f"已连接 {srv.client_count} 台 · 正在推流")
        else:
            status.setText("等待手机连接 · 有连接才开始采集")
        if _STATE["error"]:
            status.setText(_STATE["error"])

        # 延迟分解：电脑这段（采集编码）和手机那段（解码绘制）各测各的，
        # 链路用手机发的往返时间折半。三段加起来就是端到端的大概。
        info = getattr(srv, "lag", None) or {}
        enc = getattr(srv, "_enc_ms", None)
        enc_txt = ("电脑 %.0fms" % enc) if enc is not None else "电脑 —"
        if srv.client_count and info and (time.time() - float(getattr(srv, "_lag_at", 0) or 0)) <= 8:
            dec = float(info.get("dec") or 0)
            rtt = float(info.get("rtt") or 0)
            half = rtt / 2.0
            diag.setText(
                "延迟  %s · 链路 %.0fms · 手机 %.1fms → 端到端≈%.0fms"
                "（%.0ffps，帧间隔 %.1fms）"
                % (enc_txt, half, dec, (enc or 0) + half + dec,
                   float(info.get("fps") or 0), float(info.get("gap") or 0))
            )
        elif srv.client_count:
            diag.setText("延迟  %s · 等手机那侧报到（旧版页面不会报）" % enc_txt)
        else:
            diag.setText("")
        pix = _qr_pixmap(url, 168)
        if pix is not None:
            qr.setPixmap(pix)
        else:
            qr.setText("二维码\n生成失败")

    def on_start():
        try:
            _start()
        except Exception as e:
            _STATE["error"] = f"{type(e).__name__}: {e}"
            if _HOST:
                _HOST.log.error("启用远镜失败", exc=True)
        refresh()

    def on_stop():
        _stop()
        refresh()

    def on_copy():
        srv = _SRV
        if srv is None:
            return
        QtWidgets.QApplication.clipboard().setText(
            srv.url.split("/c/")[0].replace("https://", "")
        )
        status.setText("地址已复制到剪贴板")

    def on_newcode():
        srv = _SRV
        if srv is None:
            return
        srv.rotate_creds()
        refresh()
        status.setText("换了新码，手机要重新扫一次")

    # ---------------- 外网那几个按钮 ----------------
    class ProbeSig(QtCore.QObject):
        finished = QtCore.Signal(bool)

    class Probe(QtCore.QRunnable):
        """只做 TCP 握手，不发任何 HTTP 请求。

        远镜是「有连接才开始采集」，发一个请求过去就等于让电脑开始推流，
        探测本身会把画面拉起来 —— 所以这里只连端口，连上就断。
        """

        def __init__(self, host: str, port: int):
            super().__init__()
            self.host = host
            self.port = port

        def run(self) -> None:
            import socket

            ok = False
            try:
                with socket.create_connection((self.host, self.port), timeout=1.5):
                    ok = True
            except OSError:
                ok = False
            probe_sig.finished.emit(ok)

    probe_sig = ProbeSig()
    probe_sig.finished.connect(
        lambda ok: wstate.setText(
            ("通了 · " + (last_host[0] or ""))
            if ok
            else ("连不上 · " + (last_host[0] or "") + " · 隧道开了吗")
        )
    )

    def pick(name):
        which[0] = name
        b_lan.setChecked(name == "lan")
        b_wan.setChecked(name == "wan")
        refresh()

    def on_wsave():
        host = publicurl.display(wink.text())
        if not host:
            wstate.setText("这串认不出来 · 填 域名:端口")
            return
        wink.setText(host)
        last_host[0] = host
        try:
            ycfg.put("public_host", host)
        except Exception:  # noqa: BLE001
            pass
        srv = _SRV
        if srv is not None:
            try:
                srv.set_public_host(host)
            except Exception:  # noqa: BLE001
                pass
        pick("wan")
        wstate.setText(
            ("地址存好了 · " + host)
            if (_SRV is not None and _running())
            else ("地址存好了 · 点上面启用就出码")
        )

    def on_wtest():
        host = publicurl.display(wink.text())
        if not host:
            wstate.setText("先填 域名:端口")
            return
        h, _, p = host.partition(":")
        try:
            port = int(p) if p else 443
        except ValueError:
            port = 443
        last_host[0] = host
        wstate.setText("在连 " + host + " …")
        QtCore.QThreadPool.globalInstance().start(Probe(h, port))

    def on_wcopy():
        srv = _SRV
        url = srv.public_url if (srv is not None and _running()) else ""
        if not url:
            wstate.setText("先启用远镜 —— 链接里的码是现生成的")
            return
        QtWidgets.QApplication.clipboard().setText(url)
        wstate.setText("外网链接已复制")

    def on_wapp():
        srv = _SRV
        url = srv.public_url if (srv is not None and _running()) else ""
        if not url:
            wstate.setText("先启用远镜 —— 链接里的码是现生成的")
            return
        import urllib.parse

        QtWidgets.QApplication.clipboard().setText(
            "flint://yj?u=" + urllib.parse.quote(url, safe="")
        )
        wstate.setText("App 直连链接已复制 · 发到聊天里点一下就进")

    def on_hint_ok():
        hint_row.setVisible(False)
        try:
            ycfg.put("hint_seen", True)
        except Exception:  # noqa: BLE001
            pass

    def on_wpick():
        port = getattr(_SRV, "port", PORT) or PORT
        got = _pick_local_ip(w, port)
        if got:
            wink.setText(got)
            on_wsave()

    b_lan.clicked.connect(lambda: pick("lan"))
    b_wan.clicked.connect(lambda: pick("wan"))
    b_wsave.clicked.connect(on_wsave)
    b_test.clicked.connect(on_wtest)
    b_pick.clicked.connect(on_wpick)
    b_wcopy.clicked.connect(on_wcopy)
    b_wapp.clicked.connect(on_wapp)
    b_hint_ok.clicked.connect(on_hint_ok)

    start_btn.clicked.connect(on_start)
    b_copy.clicked.connect(on_copy)
    b_code.clicked.connect(on_newcode)
    b_stop.clicked.connect(on_stop)

    timer = QtCore.QTimer(w)
    timer.timeout.connect(refresh)
    timer.start(900)
    QtCore.QTimer.singleShot(0, refresh)
    return w