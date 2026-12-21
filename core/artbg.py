# -*- coding: utf-8 -*-
"""壁纸底纹：让工具窗口跟主窗口用同一张壁纸。

主窗口的壁纸是铺满整窗的一层，卡片半透明透上来。工具页点开的那些独立
窗口（鼠标连点、键鼠宏、MC 指令台、显示器滤镜）原来各写一个死底色，
切过去就是另一套观感。这里给它们补同一层底：同一个文件、同一份模糊、
同一个 tint，尺寸按各自的窗口算。

接入只有一行：

    self.backdrop = artbg.Backdrop(self, cfg)

窗口变尺寸、重新显示时它自己重算。窗口自己的 background 要用 rgba 写，
写成 #0b1117 这种实色就把底下整层糊死了。
"""

from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from . import artwork
from . import theme as _theme


class ArtLayer(QtWidgets.QWidget):
    """整窗铺满的壁纸层。

    老老实实铺满整个矩形，圆角由窗口自己的 setMask 统一裁；
    壁纸要是自己再裁一次，四角就会露出下面的底色，反而像没铺满。
    不用 QLabel 是因为它的 1 位蒙版边缘是硬的，还会被分层窗口吃掉。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(QtCore.Qt.WA_NoSystemBackground, True)
        self._pm = None
        self._radius = 0.0

    # 接口跟 QLabel 对齐，外面照旧 setPixmap / clear / pixmap
    def setPixmap(self, pm) -> None:  # noqa: N802
        self._pm = pm
        if pm is not None and not pm.isNull():
            self.resize(pm.size())
        self.update()

    def pixmap(self):
        return self._pm

    def clear(self) -> None:
        self._pm = None
        self.update()

    def set_radius(self, radius) -> None:
        r = max(0.0, float(radius or 0))
        if abs(r - self._radius) > 0.1:
            self._radius = r
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._pm is None or self._pm.isNull():
            return
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        if self._radius > 0.5:
            path = QtGui.QPainterPath()
            path.addRoundedRect(
                QtCore.QRectF(0.0, 0.0, float(self.width()), float(self.height())),
                self._radius,
                self._radius,
            )
            p.setClipPath(path)
        p.drawPixmap(self.rect(), self._pm)
        p.end()


class Backdrop(QtCore.QObject):
    """给宿主窗口铺一层壁纸底，跟着 cfg 走。

    opacity 是整张图的不透明度。窗口越小、字越密，越要压一点，
    不然壁纸的亮部会把控件顶得看不清。
    """

    def __init__(self, host, cfg, opacity: float = 0.38, radius: float = 0.0) -> None:
        super().__init__(host)
        self.host = host
        self.cfg = cfg
        self.opacity = float(opacity)
        self._radius = float(radius)
        self._key = None
        self._pm = None
        self.layer = ArtLayer(host)
        self.layer.setObjectName("ArtBg")
        self.layer.hide()
        self.layer.lower()
        host.installEventFilter(self)

    # ------------------------------------------------------------------
    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        if obj is self.host and ev.type() in (
            QtCore.QEvent.Resize,
            QtCore.QEvent.Show,
            QtCore.QEvent.Polish,
        ):
            self.refresh()
        return False

    def _path(self):
        cfg = self.cfg
        if cfg is None or not bool(getattr(cfg, "art_show", False)):
            return None
        return artwork.resolve(str(getattr(cfg, "art_file", "") or ""))

    def refresh(self) -> bool:
        """重算并贴上壁纸；没开壁纸 / 没有图就整层收起来。返回是否贴上了。"""
        host = self.host
        w, h = host.width(), host.height()
        self.layer.setGeometry(0, 0, w, h)
        self.layer.set_radius(self._radius)

        cfg = self.cfg
        path = self._path()
        blur = 0
        mode = str(getattr(cfg, "window_mode", "classic") or "classic")
        if path is not None and mode in ("glass", "liquid"):
            # 跟主窗口一个规矩：只有毛玻璃 / 液态玻璃才把壁纸糊一下
            blur = max(0, int(getattr(cfg, "art_blur", 18) or 0))

        pm = None
        if path is not None and w > 8 and h > 8:
            key = (str(path), w, h, blur, self.opacity)
            if self._key == key and self._pm is not None:
                pm = self._pm
            else:
                pm = artwork.load(
                    path,
                    artwork.target_size(w, h),
                    opacity=self.opacity,
                    tint=_theme.current().value("bg-page", "#0e1015"),
                    blur=blur,
                )
                self._key = key
                self._pm = pm

        if pm is None or pm.isNull():
            self.layer.clear()
            self.layer.hide()
            return False

        self.layer.setPixmap(pm)
        self.layer.setGeometry(0, 0, w, h)
        self.layer.show()
        self.layer.lower()
        return True
