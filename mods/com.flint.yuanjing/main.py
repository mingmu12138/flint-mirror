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
import traceback
from pathlib import Path

_HOST = None
_SRV = None
_THREAD = None
_LOCK = threading.Lock()
_STATE = {"text": "未启用", "error": ""}

PORT = 8088   # 首选；被占用就往后顺延（独立版远镜常驻时也能一起跑）


# ---------------- 宿主钩子 ----------------
def on_load(host):
    global _HOST
    _HOST = host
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
    host.ui.register_page("flint_yuanjing", _build_page)
    for name in ("aiohttp", "cryptography", "dxcam", "segno"):
        try:
            __import__(name)
            host.log.info(f"依赖 {name} 可用")
        except Exception as e:
            host.log.error(f"依赖 {name} 不可用：{e}")
    if os.environ.get("YJ_AUTOSTART") == "1":
        try:
            _start()
            host.log.info("自检：已自动启动远镜服务")
        except Exception:
            host.log.error("自检：自动启动失败", exc=True)
    host.log.info("远镜载入完成（服务未启动，等用户点启用）")


def on_enable():
    if _HOST:
        _HOST.log.info("远镜已启用，等待打开界面页")


def on_disable():
    _stop()


def on_unload():
    _stop()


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


def _running() -> bool:
    return _SRV is not None and _THREAD is not None and _THREAD.is_alive()


def status() -> dict:
    """宿主来问一句：远镜开着没、整条链接是什么。

    手机连着燧镜那一页时点「远镜」，燧镜就把这份数据递过去，手机直接进画面，
    不用退出去再扫一次码。
    """
    srv = _SRV
    on = _running() and srv is not None
    try:
        from yj.settings import get as _get

        pub_host = str(_get("public_host", "") or "")
    except Exception:  # noqa: BLE001
        pub_host = ""
    return {
        "on": bool(on),
        "url": srv.url if on else "",
        "port": int(getattr(srv, "port", 0) or 0) if on else 0,
        "code": getattr(srv, "code", "") if on else "",
        # 外网那条：没启用服务就没有 code/token，链接也就拼不出来，
        # 但地址本身要能显示出来，方便用户进去改
        "public_host": pub_host,
        "public_url": srv.public_url if on else "",
        "wan_hits": int(getattr(srv, "wan_hits", 0)) if on else 0,
        "wan_ip": str(getattr(srv, "wan_last_ip", "")) if on else "",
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
    b_test = QtWidgets.QPushButton("测一下")
    b_test.setFixedWidth(76)
    wrow.addWidget(b_test)
    wl.addLayout(wrow)

    wrow2 = QtWidgets.QHBoxLayout()
    wrow2.setSpacing(6)
    b_wsave = QtWidgets.QPushButton("用这个地址出二维码")
    b_wcopy = QtWidgets.QPushButton("复制外网链接")
    wrow2.addWidget(b_wsave, 2)
    wrow2.addWidget(b_wcopy, 1)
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
        for b in (b_copy, b_code, b_stop, b_wcopy):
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
        import secrets

        srv = _SRV
        if srv is None:
            return
        srv.token = secrets.token_urlsafe(8)
        srv.code = f"{secrets.randbelow(10000):04d}"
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

    def on_hint_ok():
        hint_row.setVisible(False)
        try:
            ycfg.put("hint_seen", True)
        except Exception:  # noqa: BLE001
            pass

    b_lan.clicked.connect(lambda: pick("lan"))
    b_wan.clicked.connect(lambda: pick("wan"))
    b_wsave.clicked.connect(on_wsave)
    b_test.clicked.connect(on_wtest)
    b_wcopy.clicked.connect(on_wcopy)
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