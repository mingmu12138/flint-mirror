"""EQ 面板的界面件：十根竖向滑杆 + 开关 + 预设。

这里只管画和收鼠标，不碰文件。值由外层交给 core/apo.py 落盘，
所以这个文件可以单独离屏渲染出来看效果。
"""
from __future__ import annotations

from typing import List, Sequence, Tuple

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, Signal

from core import apo

# 单段能拉的范围。再大就听不出是 EQ 还是爆音了，需要更多削减就用 preamp。
GAIN_MIN = -12.0
GAIN_MAX = 12.0


def _theme_color(name: str, fallback: str) -> str:
    """从当前皮肤取一个颜色，取不到就用兜底值。

    每次重绘都取一次：主题是字符串替换，开销可以忽略，但换肤后不用重建面板。
    """
    try:
        from core import theme as _theme

        value = _theme.render(f"@{name}")
        if isinstance(value, str) and value.startswith("#") and len(value) in (4, 7, 9):
            return value
    except Exception:  # noqa: BLE001
        pass
    return fallback


def fmt_freq(freq: float) -> str:
    """32 -> 32，1000 -> 1k，16000 -> 16k。"""
    if freq >= 1000:
        return f"{freq / 1000:g}k"
    return f"{freq:g}"


def fmt_gain(gain: float) -> str:
    """带正负号，一位小数，0 就写 0。"""
    if abs(gain) < 0.05:
        return "0"
    return f"{gain:+.1f}"


# 预设只写中性的听感描述，不写「FPS 增强」这类说法。
# 第一项「原版」不只是把十段归零，还会把开关一起关掉，等于什么都不做。
PRESETS: Tuple[Tuple[str, List[float]], ...] = (
    ("原版", [0.0] * 10),
    ("低频加强", [4.0, 3.5, 2.5, 1.0, 0.0, 0.0, 0.0, -0.5, -1.0, -1.5]),
    ("高频柔化", [0.0, 0.0, 0.0, 0.0, -0.5, -1.0, -1.5, -2.5, -3.5, -4.0]),
    ("人声靠前", [-2.0, -2.0, -1.0, 0.5, 2.0, 2.5, 2.0, 1.0, 0.0, -1.0]),
    ("脚步清晰", [-1.0, -0.5, 0.0, 0.5, 1.5, 2.0, 2.5, 3.0, 2.0, 0.5]),
    ("宽松通透", [1.5, 1.0, 0.0, -0.5, -0.5, 0.0, 1.0, 2.0, 2.5, 2.0]),
)


class BandBar(QtWidgets.QWidget):
    """一根竖向滑杆：按住往上抬是加，往下拖是减，双击归零，滚轮微调。"""

    changed = Signal()

    TOP = 18.0       # 顶上留给数值字
    BOT_PAD = 10.0   # 底下留给刻度字，不然 -12 会被裁掉半截
    TRACK_W = 13.0
    KNOB_R = 7.5

    def __init__(self, freq: float, gain: float = 0.0, parent=None) -> None:
        super().__init__(parent)
        self.freq = float(freq)
        self._gain = max(GAIN_MIN, min(GAIN_MAX, float(gain)))
        self._hot = False
        self._dragging = False
        self._dim = False
        self.setFixedWidth(36)
        self.setMinimumHeight(140)
        self.setCursor(Qt.SizeVerCursor)
        self.setMouseTracking(True)

    # ---------- 值 ----------
    def gain(self) -> float:
        return self._gain

    def set_gain(self, value: float) -> None:
        v = max(GAIN_MIN, min(GAIN_MAX, float(value)))
        if abs(v - self._gain) < 1e-6:
            return
        self._gain = v
        self.update()
        self.changed.emit()

    def set_dim(self, dim: bool) -> None:
        """关掉 EQ 时整根压暗，但仍然能拖 —— 先调好再打开是正常操作。"""
        dim = bool(dim)
        if dim == self._dim:
            return
        self._dim = dim
        self.update()

    # ---------- 坐标换算 ----------
    def _top_bot(self) -> Tuple[float, float]:
        return self.TOP, max(self.TOP + 8.0, self.height() - self.BOT_PAD)

    def _y_of(self, gain: float) -> float:
        top, bot = self._top_bot()
        mid = (top + bot) / 2.0
        half = (bot - top) / 2.0
        return mid - (gain / GAIN_MAX) * half

    def _gain_of(self, y: float) -> float:
        top, bot = self._top_bot()
        mid = (top + bot) / 2.0
        half = (bot - top) / 2.0
        return max(GAIN_MIN, min(GAIN_MAX, (mid - y) / half * GAIN_MAX))

    # ---------- 画 ----------
    def paintEvent(self, event) -> None:  # noqa: N802
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        if self._dim:
            p.setOpacity(0.42)
        accent = _theme_color("accent", "#20ffe0")
        neg = _theme_color("state-danger", "#ff6b6b")
        track = _theme_color("bg-raised", "#1a2230")
        idle = _theme_color("fg-3", "#7c8b98")
        w = float(self.width())
        top, bot = self._top_bot()
        mid = (top + bot) / 2.0
        cx = w / 2.0
        half_w = self.TRACK_W / 2.0

        # 滑槽
        p.setPen(Qt.NoPen)
        p.setBrush(QtGui.QColor(track))
        p.drawRoundedRect(QtCore.QRectF(cx - half_w, top, self.TRACK_W, bot - top), 5, 5)

        # 从零线往当前值填充
        gy = self._y_of(self._gain)
        if abs(self._gain) >= 0.05:
            rect_top = min(mid, gy)
            rect_h = abs(mid - gy)
            grad = QtGui.QLinearGradient(0, mid, 0, gy)
            col = QtGui.QColor(accent if self._gain > 0 else neg)
            c_top = QtGui.QColor(col)
            c_top.setAlpha(255)
            c_bot = QtGui.QColor(col)
            c_bot.setAlpha(110)
            grad.setColorAt(0.0, c_bot)
            grad.setColorAt(1.0, c_top)
            p.setBrush(QtGui.QBrush(grad))
            p.drawRoundedRect(QtCore.QRectF(cx - half_w, rect_top, self.TRACK_W, rect_h), 5, 5)

        # 零线：每根只画自己这三十来像素，拼起来是一条断不掉的横线
        pen = QtGui.QPen(QtGui.QColor(255, 255, 255, 52))
        pen.setWidth(1)
        p.setPen(pen)
        p.drawLine(QtCore.QPointF(0, mid + 0.5), QtCore.QPointF(w, mid + 0.5))

        # 拖动块
        rad = self.KNOB_R + (1.5 if (self._hot or self._dragging) else 0.0)
        p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 120), 1))
        knob = QtGui.QColor(accent if self._gain >= 0 else neg)
        if not (self._hot or self._dragging):
            knob.setAlpha(200)
        p.setBrush(knob)
        p.drawEllipse(QtCore.QPointF(cx, gy), rad, rad)

        # 数值
        if self._hot or self._dragging or abs(self._gain) >= 0.05:
            fnt = self.font()
            fnt.setPointSizeF(8.0)
            p.setFont(fnt)
            p.setPen(QtGui.QColor(accent if (self._hot or self._dragging) else idle))
            p.drawText(
                QtCore.QRectF(-6.0, 0.0, w + 12.0, self.TOP - 2.0),
                int(Qt.AlignHCenter | Qt.AlignVCenter),
                fmt_gain(self._gain),
            )

    # ---------- 鼠标 ----------
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._dragging = True
            self.set_gain(self._gain_of(event.position().y()))
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._dragging and (event.buttons() & Qt.LeftButton):
            self.set_gain(self._gain_of(event.position().y()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._dragging = False
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.set_gain(0.0)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event) -> None:  # noqa: N802
        step = 0.5 if (event.modifiers() & Qt.ShiftModifier) == 0 else 0.1
        delta = 1.0 if event.angleDelta().y() > 0 else -1.0
        self.set_gain(self._gain + delta * step)
        event.accept()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hot = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hot = False
        self.update()
        super().leaveEvent(event)


class ScaleColumn(QtWidgets.QWidget):
    """左边那列 dB 刻度：+12 / 0 / -12。

    跟竖杠共用同一套上下边距，所以零线是接得上的一条。
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedWidth(26)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        w = float(self.width())
        top = BandBar.TOP
        bot = max(top + 8.0, self.height() - BandBar.BOT_PAD)
        mid = (top + bot) / 2.0
        half = (bot - top) / 2.0

        fnt = self.font()
        fnt.setPointSizeF(8.0)
        p.setFont(fnt)
        p.setPen(QtGui.QColor(_theme_color("fg-3", "#5b6675")))
        for gain, label in ((GAIN_MAX, f"+{GAIN_MAX:g}"), (0.0, "0"), (GAIN_MIN, f"{GAIN_MIN:g}")):
            y = mid - (gain / GAIN_MAX) * half
            p.drawText(
                QtCore.QRectF(0.0, y - 7.0, w - 6.0, 14.0),
                int(Qt.AlignRight | Qt.AlignVCenter),
                label,
            )


class IconButton(QtWidgets.QAbstractButton):
    """小图标按钮：线条自绘，颜色跟皮肤走，跟面板里那些竖杠是一个画法。

    目前只有两个：书签（存预设）、垃圾桶（删预设）。
    """

    def __init__(self, kind: str, tip: str = "", parent=None) -> None:
        super().__init__(parent)
        self._kind = kind
        self._hot = False
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFixedSize(28, 26)
        if tip:
            self.setToolTip(tip)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hot = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hot = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        r = QtCore.QRectF(self.rect())
        live = self.isEnabled()
        accent = _theme_color("accent", "#20ffe0")

        if live and self._hot:
            wash = QtGui.QColor(accent)
            wash.setAlpha(30)
            p.setPen(Qt.NoPen)
            p.setBrush(wash)
            p.drawRoundedRect(r.adjusted(1.0, 0.0, -1.0, 0.0), 7, 7)

        if not live:
            col = QtGui.QColor(_theme_color("fg-off", "#48525f"))
        else:
            col = QtGui.QColor(accent if self._hot else _theme_color("fg-2", "#8090a0"))

        # 24 x 24 的网格，缩到 16px 画，线宽用 cosmetic 保持不跟着缩
        path = QtGui.QPainterPath()
        if self._kind == "save":
            path.moveTo(7.0, 3.6)
            path.lineTo(17.0, 3.6)
            path.lineTo(17.0, 20.4)
            path.lineTo(12.0, 15.8)
            path.lineTo(7.0, 20.4)
            path.closeSubpath()
        else:  # trash
            path.moveTo(4.8, 7.0)
            path.lineTo(19.2, 7.0)
            path.moveTo(9.6, 7.0)
            path.lineTo(9.6, 4.4)
            path.lineTo(14.4, 4.4)
            path.lineTo(14.4, 7.0)
            path.moveTo(6.8, 7.0)
            path.lineTo(7.9, 20.2)
            path.lineTo(16.1, 20.2)
            path.lineTo(17.2, 7.0)

        pen = QtGui.QPen(col)
        pen.setWidthF(1.7)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        pen.setCosmetic(True)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)

        side = 16.0
        p.translate((r.width() - side) / 2.0, (r.height() - side) / 2.0)
        p.scale(side / 24.0, side / 24.0)
        p.drawPath(path)


class EqPanel(QtWidgets.QWidget):
    """十条竖杠 + 开关 + 预设。外面接 changed 就能拿到值。"""

    changed = Signal()
    preset_save = Signal()        # 点了「存」：把当前十段存成一条
    preset_delete = Signal(int)   # 点了「删」：删自定义列表里的第几条
    model_pick = Signal()         # 点了「型号」：去 AutoEq 库里挑一条

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        # QWidget 默认不画样式表背景；调音窗口要在壁纸上垫一层，得先允许它画
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.bars: List[BandBar] = []
        self._labs: List[QtWidgets.QLabel] = []
        self._custom: List[dict] = []
        self._mute = False

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        head = QtWidgets.QHBoxLayout()
        head.setSpacing(10)
        self.switch = QtWidgets.QCheckBox("启用")
        self.switch.setCursor(Qt.PointingHandCursor)
        self.switch.toggled.connect(self._on_switch)
        head.addWidget(self.switch)

        self.hint = QtWidgets.QLabel("")
        self.hint.setObjectName("Small")
        head.addWidget(self.hint)
        head.addStretch(1)

        self.btn_model = QtWidgets.QPushButton("型号")
        self.btn_model.setObjectName("Mini")
        self.btn_model.setCursor(Qt.PointingHandCursor)
        self.btn_model.setToolTip("从 AutoEq 曲线库里按型号套一条（别人用仪器量出来的）")
        self.btn_model.clicked.connect(lambda: self.model_pick.emit())
        head.addWidget(self.btn_model)

        self.preset = QtWidgets.QComboBox()
        # 全局 QSS 给 QComboBox 压了 min-width，这里单独解开再定宽
        self.preset.setStyleSheet("QComboBox { min-width: 0px; padding: 7px 8px; }")
        self.preset.setFixedWidth(136)
        self.preset.setCursor(Qt.PointingHandCursor)
        self.preset.activated.connect(self._on_preset)
        head.addWidget(self.preset)

        self.btn_save = IconButton("save", "把当前这十段存成一个预设，下次直接选")
        self.btn_save.clicked.connect(lambda: self.preset_save.emit())
        head.addWidget(self.btn_save)

        self.btn_del = IconButton("trash", "删掉当前选中的自定义预设")
        self.btn_del.setEnabled(False)
        self.btn_del.clicked.connect(self._on_delete)
        head.addWidget(self.btn_del)

        self.btn_flat = QtWidgets.QPushButton("拉平")
        self.btn_flat.setObjectName("Mini")
        self.btn_flat.setCursor(Qt.PointingHandCursor)
        self.btn_flat.setToolTip("十段全部归零")
        self.btn_flat.clicked.connect(lambda: self.set_values([0.0] * apo.EQ_BANDS, notify=True))
        head.addWidget(self.btn_flat)
        root.addLayout(head)

        self._rebuild_preset()

        row = QtWidgets.QHBoxLayout()
        row.setSpacing(2)
        row.setContentsMargins(0, 0, 0, 0)

        # 最左边那列刻度：底下垫个「dB」占位，高度才和竖杠列对得上
        scale_col = QtWidgets.QVBoxLayout()
        scale_col.setSpacing(4)
        scale_col.setContentsMargins(0, 0, 2, 0)
        scale_col.addWidget(ScaleColumn(), 1)
        db_lab = QtWidgets.QLabel("dB")
        db_lab.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        db_lab.setObjectName("Small")
        scale_col.addWidget(db_lab, 0)
        self._labs.append(db_lab)
        row.addLayout(scale_col, 0)

        for freq in apo.EQ_FREQS:
            col = QtWidgets.QVBoxLayout()
            col.setSpacing(4)
            col.setContentsMargins(0, 0, 0, 0)

            bar = BandBar(freq)
            bar.changed.connect(self._on_bar)
            col.addWidget(bar, 1)

            lab = QtWidgets.QLabel(fmt_freq(freq))
            lab.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
            lab.setObjectName("Small")
            col.addWidget(lab, 0)
            self._labs.append(lab)

            row.addLayout(col, 1)
            self.bars.append(bar)
        root.addLayout(row, 1)

        self._paint_state(self.switch.isChecked())

    # ---------- 预设 ----------
    def set_custom(self, presets: Sequence[dict], select: str = "") -> None:
        """把配置文件里的自定义预设交进来，重建下拉。select 是按名字找回选中项。"""
        cleaned: List[dict] = []
        for p in presets or []:
            if not isinstance(p, dict):
                continue
            name = str(p.get("name") or "").strip()
            if not name:
                continue
            cleaned.append({"name": name, "bands": list(p.get("bands") or [])})
        self._custom = cleaned
        self._rebuild_preset(select)

    def custom(self) -> List[dict]:
        return [{"name": p["name"], "bands": list(p["bands"])} for p in self._custom]

    def current_preset(self) -> str:
        """当前停在哪条自定义预设上，没有就空串。"""
        d = self._current_data()
        if isinstance(d, tuple) and d[0] == "c":
            i = int(d[1])
            if 0 <= i < len(self._custom):
                return self._custom[i]["name"]
        return ""

    def _current_data(self):
        idx = self.preset.currentIndex()
        return self.preset.itemData(idx) if idx >= 0 else None

    def _rebuild_preset(self, select: str = "") -> None:
        data = self._current_data()
        self._mute = True
        self.preset.clear()
        self.preset.addItem("预设…", ("none", -1))
        for i, (name, _vals) in enumerate(PRESETS):
            self.preset.addItem(name, ("b", i))
        if self._custom:
            self.preset.insertSeparator(self.preset.count())
            for i, p in enumerate(self._custom):
                self.preset.addItem(p["name"], ("c", i))

        # 选中项：先按名字找，找不到就沿用原来那项，都没有就回到占位
        want = -1
        if select:
            for i in range(self.preset.count()):
                d = self.preset.itemData(i)
                if isinstance(d, tuple) and d[0] == "c" and self._custom[int(d[1])]["name"] == select:
                    want = i
                    break
        if want < 0 and data is not None:
            for i in range(self.preset.count()):
                if self.preset.itemData(i) == data:
                    want = i
                    break
        self.preset.setCurrentIndex(max(0, want))
        self._mute = False
        self._sync_del()

    def _sync_del(self) -> None:
        d = self._current_data()
        self.btn_del.setEnabled(isinstance(d, tuple) and d[0] == "c")

    def _on_delete(self) -> None:
        d = self._current_data()
        if isinstance(d, tuple) and d[0] == "c":
            self.preset_delete.emit(int(d[1]))

    # ---------- 值 ----------
    def values(self) -> List[float]:
        return [round(b.gain(), 1) for b in self.bars]

    def set_values(self, values: Sequence[float], notify: bool = False) -> None:
        vals = list(values or [])
        for i, bar in enumerate(self.bars):
            g = vals[i] if i < len(vals) else 0.0
            blocker = QtCore.QSignalBlocker(bar)
            bar.set_gain(g)
            del blocker
        self.update()
        if notify:
            self.changed.emit()

    def is_on(self) -> bool:
        return bool(self.switch.isChecked())

    def set_on(self, on: bool) -> None:
        blocker = QtCore.QSignalBlocker(self.switch)
        self.switch.setChecked(bool(on))
        del blocker
        self._paint_state(bool(on))

    def set_hint(self, text: str) -> None:
        self.hint.setText(text or "")

    # ---------- 槽 ----------
    def _on_switch(self, on: bool) -> None:
        self._paint_state(bool(on))
        self.changed.emit()

    def _paint_state(self, on: bool) -> None:
        for bar in self.bars:
            bar.set_dim(not on)
        col = _theme_color("fg-2", "#8090a0") if on else _theme_color("fg-off", "#48525f")
        for lab in self._labs:
            lab.setStyleSheet(f"color:{col};")

    def _on_bar(self) -> None:
        # 手一碰就不再是某个预设了，把名字撤掉、下拉也回到占位，免得挂着旧名字
        if self.hint.text():
            self.hint.setText("")
        if not self._mute and self.preset.currentIndex() > 0:
            self._mute = True
            self.preset.setCurrentIndex(0)
            self._mute = False
            self._sync_del()
        self.changed.emit()

    def _on_preset(self, index: int) -> None:
        if self._mute:
            return
        data = self.preset.itemData(index)
        if not isinstance(data, tuple):
            return
        kind, idx = data
        if kind == "b" and 0 <= int(idx) < len(PRESETS):
            name, vals = PRESETS[int(idx)]
            self.set_values(vals)
            if int(idx) == 0:
                # 「原版」：连开关也关掉，真的让 APO 什么都不做
                self.set_on(False)
        elif kind == "c" and 0 <= int(idx) < len(self._custom):
            preset = self._custom[int(idx)]
            name = preset["name"]
            self.set_values(preset["bands"])
        else:
            return
        self._paint_state(self.is_on())
        self.hint.setText(name)
        self._sync_del()
        self.changed.emit()
