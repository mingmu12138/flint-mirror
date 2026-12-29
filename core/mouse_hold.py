"""看真实鼠标按键什么时候被按住、什么时候松开。

给「长按连点」用：按住开始点，松手就停。

为什么不装全局鼠标钩子：钩子拦在所有程序前面，回调里出一次异常整只鼠标都跟
着卡。Raw Input 只报硬件事件，不拦任何东西 —— 而且自己用 SendInput 发出去的
那些点击根本不会回灌进来，所以「按住」这个状态不会被连点自己点出来的假按下
带跑偏（这是 GetAsyncKeyState 轮询做不到的）。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

from PySide6 import QtCore, QtWidgets

WM_INPUT = 0x00FF
RID_INPUT = 0x10000003
RIDEV_INPUTSINK = 0x00000100
RIDEV_REMOVE = 0x00000001
RIM_TYPEMOUSE = 0

# 按键 -> (按下标志位, 松开标志位)
BUTTON_FLAGS = {
    "left": (0x0001, 0x0002),
    "right": (0x0004, 0x0008),
    "middle": (0x0010, 0x0020),
}


class _BtnUnion(ctypes.Union):
    class _Parts(ctypes.Structure):
        _fields_ = [("usButtonFlags", wintypes.USHORT),
                    ("usButtonData", wintypes.USHORT)]

    _anonymous_ = ("parts",)
    _fields_ = [("ulButtons", wintypes.ULONG), ("parts", _Parts)]


class RAWMOUSE(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [
        ("usFlags", wintypes.USHORT),
        ("u", _BtnUnion),
        ("ulRawButtons", wintypes.ULONG),
        ("lLastX", wintypes.LONG),
        ("lLastY", wintypes.LONG),
        ("ulExtraInformation", wintypes.ULONG),
    ]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [
        ("dwType", wintypes.DWORD),
        ("dwSize", wintypes.DWORD),
        ("hDevice", wintypes.HANDLE),
        ("wParam", wintypes.WPARAM),
    ]


class RAWINPUT(ctypes.Structure):
    _fields_ = [("header", RAWINPUTHEADER), ("mouse", RAWMOUSE)]


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [
        ("usUsagePage", wintypes.USHORT),
        ("usUsage", wintypes.USHORT),
        ("dwFlags", wintypes.DWORD),
        ("hwndTarget", wintypes.HWND),
    ]


def _user32():
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.GetRawInputData.argtypes = [
        wintypes.HANDLE, wintypes.UINT, ctypes.c_void_p,
        ctypes.POINTER(wintypes.UINT), wintypes.UINT,
    ]
    u.GetRawInputData.restype = wintypes.UINT
    u.RegisterRawInputDevices.argtypes = [
        ctypes.POINTER(RAWINPUTDEVICE), wintypes.UINT, wintypes.UINT,
    ]
    u.RegisterRawInputDevices.restype = wintypes.BOOL
    return u


def supported() -> bool:
    """能不能用：非 Windows 或 ctypes 拿不到 user32 就是不能。"""
    try:
        _user32()
        return True
    except Exception:  # noqa: BLE001
        return False


class _MouseSink(QtWidgets.QWidget):
    """不显示的小窗，只为接 WM_INPUT。窗口可以隐藏，照样收得到。"""

    down = QtCore.Signal(int)      # 传按键标志位
    up = QtCore.Signal(int)

    def __init__(self) -> None:
        super().__init__(None)
        self.setAttribute(QtCore.Qt.WA_DontShowOnScreen, True)
        self.setWindowTitle("燧镜·长按监听")
        self._u = _user32()

    def nativeEvent(self, event_type, message):
        if event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            try:
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_INPUT:
                    self._read(msg.lParam)
            except Exception:  # noqa: BLE001
                pass
        return False, 0

    def _read(self, hraw) -> None:
        size = wintypes.UINT(0)
        self._u.GetRawInputData(
            hraw, RID_INPUT, None, ctypes.byref(size),
            ctypes.sizeof(RAWINPUTHEADER),
        )
        if size.value < ctypes.sizeof(RAWINPUT):
            return
        buf = RAWINPUT()
        got = self._u.GetRawInputData(
            hraw, RID_INPUT, ctypes.byref(buf), ctypes.byref(size),
            ctypes.sizeof(RAWINPUTHEADER),
        )
        if got == 0xFFFFFFFF or buf.header.dwType != RIM_TYPEMOUSE:
            return
        flags = int(buf.mouse.u.parts.usButtonFlags)
        if not flags:
            return
        self.down.emit(flags)
        self.up.emit(flags)


class HoldWatcher(QtCore.QObject):
    """盯住一个鼠标键：真按住发 held(True)，真松开发 held(False)。"""

    held = QtCore.Signal(bool)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._sink: _MouseSink | None = None
        self._button = "left"
        self._on = False

    # ------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return self._sink is not None

    def start(self, button: str = "left") -> tuple[bool, str]:
        if self._sink is not None:
            self._button = str(button or "left")
            return True, "已经在听"
        if not supported():
            return False, "这台机器收不到鼠标硬件消息"
        btn = str(button or "left")
        if btn not in BUTTON_FLAGS:
            return False, "只支持左键 / 右键 / 中键"
        if QtWidgets.QApplication.instance() is None:
            return False, "界面还没起来"

        sink = _MouseSink()
        try:
            hwnd = int(sink.winId())
        except Exception as exc:  # noqa: BLE001
            sink.deleteLater()
            return False, f"窗口建不起来（{exc}）"

        dev = RAWINPUTDEVICE()
        dev.usUsagePage = 0x01          # generic desktop
        dev.usUsage = 0x02              # mouse
        dev.dwFlags = RIDEV_INPUTSINK   # 前台不是燧镜也照收
        dev.hwndTarget = hwnd
        u = _user32()
        if not u.RegisterRawInputDevices(
            ctypes.byref(dev), 1, ctypes.sizeof(RAWINPUTDEVICE)
        ):
            err = ctypes.get_last_error()
            sink.deleteLater()
            return False, f"鼠标消息登记失败（错误码 {err}）"

        sink.down.connect(self._on_flags)
        sink.up.connect(self._on_flags)
        self._sink = sink
        self._button = btn
        self._on = False
        return True, "按住开始点，松手就停"

    def stop(self) -> None:
        sink, self._sink = self._sink, None
        if sink is None:
            return
        try:
            dev = RAWINPUTDEVICE()
            dev.usUsagePage = 0x01
            dev.usUsage = 0x02
            dev.dwFlags = RIDEV_REMOVE
            dev.hwndTarget = None
            _user32().RegisterRawInputDevices(
                ctypes.byref(dev), 1, ctypes.sizeof(RAWINPUTDEVICE)
            )
        except Exception:  # noqa: BLE001
            pass
        try:
            sink.deleteLater()
        except Exception:  # noqa: BLE001
            pass
        self._on = False

    # ------------------------------------------------------------------
    def _on_flags(self, flags: int) -> None:
        down_bit, up_bit = BUTTON_FLAGS.get(self._button, (0x0001, 0x0002))
        if flags & down_bit and not self._on:
            self._on = True
            self.held.emit(True)
        elif flags & up_bit and self._on:
            self._on = False
            self.held.emit(False)
