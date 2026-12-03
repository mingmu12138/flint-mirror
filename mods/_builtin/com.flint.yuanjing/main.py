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
    return {
        "on": bool(on),
        "url": srv.url if on else "",
        "port": int(getattr(srv, "port", 0) or 0) if on else 0,
        "code": getattr(srv, "code", "") if on else "",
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

    w = QtWidgets.QWidget()
    w.setMinimumSize(500, 360)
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

    def refresh():
        srv = _SRV
        if srv is None or not _running():
            body.setVisible(False)
            start_btn.setVisible(True)
            if _STATE["error"]:
                start_btn.setText("启用失败，点此重试")
                status.setText(_STATE["error"])
            else:
                start_btn.setText("启用远镜")
            return

        body.setVisible(True)
        start_btn.setVisible(False)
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

    start_btn.clicked.connect(on_start)
    b_copy.clicked.connect(on_copy)
    b_code.clicked.connect(on_newcode)
    b_stop.clicked.connect(on_stop)

    timer = QtCore.QTimer(w)
    timer.timeout.connect(refresh)
    timer.start(900)
    QtCore.QTimer.singleShot(0, refresh)
    return w