# -*- coding: utf-8 -*-
"""认出当前输出设备接的是哪副耳机，再喂给 AutoEq 型号库出候选。

Windows 不会告诉我们 3.5mm 口上插的是什么 —— 模拟信号没有握手，声卡只知道
「有个东西在响」。能识别的只有两条路：

- USB：设备自己报 VID/PID，端点全名里通常带品牌
- 蓝牙：系统里存着设备名，很多就是型号本身（Xiaomi Buds 3 Pro）

所以这里只做「能给多少给多少」，拿不到就返回空，让上层退回上次选过的型号。

不预置 VID/PID 对照表：厂商分 PID 很随性（HyperX 一堆型号共用同一段），
硬编码只会猜错，还会随着新品不断失效。改成把用户第一次选的结果写进
hwmap.json，同一副耳机插回来直接用，越用越准。

设计约束：
- 只读注册表，不装驱动、不调 SetupAPI、不要管理员。
- hwid 里不能带实例号（`8&2473ED31&0&0000` 每次重插会变），否则「记住」
  第二次就失效。USB 用总线 + VID/PID，板载用总线 + 设备节点路径（去掉末段）。
- 板载声卡（HDAUDIO）和虚拟设备（VB-Audio、Steam Streaming）自动清空型号词：
  它们的名字是芯片名，拿去搜只会给出误导候选。
"""
from __future__ import annotations

import json
import logging
import re
import time
import winreg
from pathlib import Path
from typing import Dict, Optional

log = logging.getLogger("gamehub")

_MM = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render"
# 设备接口路径，形如 {1}.USB\VID_03F0&PID_0B92&MI_00\8&2473ED31&0&0000
_IFACE = "{b3f8fa53-0004-438e-9003-51a46e139bfc},2"
# 端点那层的短描述，如「头戴式耳机」
_DESC = "{a45c254e-df1c-4efd-8020-67d146a850e0},2"

_GUID_RE = re.compile(r"\{[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\}")
# USB 写 VID_03F0，蓝牙写 VID&000102B0，两种都要认
_VID_RE = re.compile(r"VID[_&]([0-9A-Fa-f]{4})")
_PID_RE = re.compile(r"PID[_&]([0-9A-Fa-f]{4})")

# 端点名外壳，是 Windows 按用途加的，不是型号
_SHELLS = ("头戴式耳机", "耳机", "扬声器", "麦克风", "数字输出", "显示器",
           "Headphones", "Headset", "Speakers", "Speaker", "Microphone", "Mic",
           "Digital Output", "Display")
# 驱动层尾巴，AutoEq 库里的型号名不会带这些
_TAILS = ("virtual surround sound", "surround sound", "gaming headset", "gaming headphone",
          "handsfree", "hands-free", "hands free", "stereo", "a2dp", "snk", "hfp",
          "usb audio", "high definition audio", "audio", "device", "driver")

# 这些总线的名字不代表耳机，别拿去搜
_NO_MODEL_BUS = ("HDAUDIO", "ROOT", "SWD", "")
# 清洗完只剩这些泛词的，等于没认出来
_TOO_GENERIC = {
    "usb", "usb audio", "usb audio device", "audio", "audio device", "bluetooth",
    "wireless", "headset", "headphones", "speaker", "speakers", "device", "default",
    "digital", "line", "aux",
}


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------
def _props(guid: str) -> Dict[str, str]:
    path = rf"{_MM}\{guid}\Properties"
    out: Dict[str, str] = {}
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path)
    except OSError:
        return out
    try:
        count = winreg.QueryInfoKey(key)[1]
        for i in range(count):
            try:
                name, val, typ = winreg.EnumValue(key, i)
            except OSError:
                break
            if typ != winreg.REG_SZ or not isinstance(val, str):
                continue
            low = name.lower()
            if low == _IFACE.lower():
                out["iface"] = val
            elif low == _DESC.lower():
                out["desc"] = val
    finally:
        try:
            winreg.CloseKey(key)
        except OSError:
            pass
    return out


# ---------------------------------------------------------------------------
# 名字清洗
# ---------------------------------------------------------------------------
def clean_name(name: str, desc: str = "") -> str:
    """`头戴式耳机 (HyperX Virtual Surround Sound)` → `HyperX`。

    括号里才是驱动名；没有括号就剥掉「扬声器 / 耳机」这类用途前缀。
    只去掉**结尾**的驱动尾巴，免得把 Studio、Audio-Technica 中间的字切坏。
    """
    s = (name or "").strip()
    if not s:
        return ""
    # 找「空格 + 左括号」，不能按第一个括号切：`Realtek(R) Audio` 里
    # 第一个括号在 Realtek 前面，按它切会得到半截 `Realtek(R`
    cut_at = s.rfind(" (")
    if cut_at >= 0:
        inner = s[cut_at + 2:].strip()
        if inner.endswith(")"):
            inner = inner[:-1].strip()
        if len(inner) >= 2:
            s = inner
    else:
        low = s.lower()
        for shell in _SHELLS:
            pre = shell.lower() + " "
            if low.startswith(pre):
                s = s[len(shell):].strip()
                break
        s = s.strip(" -_·")
    s = re.sub(r"(?i)\((?:r|tm|c)\)", "", s).strip()
    for tail in _TAILS:
        pat = re.compile(r"(?i)(?:^|[\s\-_])" + re.escape(tail) + r"$")
        cut = pat.sub("", s).strip(" -_·")
        if cut:
            s = cut
    s = s.strip()
    # 剩下的太泛就拿去搜也没意义（`USB Audio Device` 会剩 `USB`）
    if s.lower() in _TOO_GENERIC:
        return ""
    return s



# ---------------------------------------------------------------------------
# 探测
# ---------------------------------------------------------------------------
def _split_iface(iface: str):
    """`{1}.USB\\VID_..&PID_..\\8&..` → ("USB", "VID_..&PID_..\\8&..")。"""
    body = re.sub(r"^\{\d+\}\.", "", iface or "")
    parts = [p for p in body.split("\\") if p]
    bus = parts[0].upper() if parts else ""
    return bus, parts


def _hwid(bus: str, parts, vid: str, pid: str, clean: str) -> str:
    """稳定标识：同一副耳机重插、换口都要认得出，换另一副耳机要区分开。"""
    if bus.startswith("BTH"):
        # 蓝牙的 VID/PID 是厂商级的（小米一堆设备共用），只有名字能区分
        return f"{bus}\\{clean}".upper() if clean else ""
    if vid and pid:
        return f"{bus}\\{vid}:{pid}".upper()
    # 板载 / 虚拟：去掉末段实例号，剩下的节点路径代表这块声卡
    if len(parts) >= 3:
        return "\\".join([bus] + parts[1:-1]).upper()
    return "\\".join([bus] + parts[1:]).upper() if len(parts) > 1 else ""


def probe(dev_id: str, name: str = "") -> dict:
    """给一个端点 ID，返回识别结果。永远不抛异常，认不出就返回空字段。"""
    info: dict = {
        "dev_id": dev_id or "",
        "name": name or "",
        "bus": "",
        "vid": "",
        "pid": "",
        "hwid": "",
        "clean": "",
        "known": None,
        "why": "",
    }
    m = _GUID_RE.search(dev_id or "")
    if not m:
        info["why"] = "拿不到端点 GUID"
        return info
    props = _props(m.group(0))
    iface = props.get("iface") or ""
    if not iface:
        info["why"] = "注册表里没有设备路径"
        return info

    bus, parts = _split_iface(iface)
    vm = _VID_RE.search(iface)
    pm = _PID_RE.search(iface)
    vid = vm.group(1).upper() if vm else ""
    pid = pm.group(1).upper() if pm else ""
    clean = clean_name(info["name"], props.get("desc") or "")

    info["bus"] = bus
    info["vid"] = vid
    info["pid"] = pid
    info["hwid"] = _hwid(bus, parts, vid, pid, clean)

    if bus in _NO_MODEL_BUS:
        # 板载口上插什么都看不出来；虚拟设备更谈不上型号
        info["clean"] = ""
        info["why"] = "板载模拟口，系统看不到插的是哪副耳机"
    elif not clean:
        info["why"] = "系统给了设备名，但里面没有型号"
    else:
        info["clean"] = clean
        info["why"] = "蓝牙设备名就是型号" if bus.startswith("BTH") else "USB 设备自带硬件 ID"

    info["known"] = recall(info["hwid"]) if info["hwid"] else None
    return info


def describe(info: dict) -> str:
    """给界面用的一行人话。设备名单独一行，后面的识别结论换行，免得挤成一长串。"""
    name = info.get("name") or "当前设备"
    bus = info.get("bus") or ""
    vid, pid = info.get("vid") or "", info.get("pid") or ""
    known = info.get("known") or {}
    tag = f"{bus} {vid}:{pid}".strip() if vid and pid else bus
    if known.get("name"):
        tail = f"上次用的是 {known['name']}"
    elif not info.get("clean"):
        tail = info.get("why") or "认不出型号"
    else:
        tail = f"按「{info['clean']}」筛"
    return f"{name}\n{tag} —— {tail}" if tag else f"{name}\n{tail}"


# ---------------------------------------------------------------------------
# 本地记忆：hwid → 用户选过的型号
# ---------------------------------------------------------------------------
def _map_path() -> Path:
    from core import autoeq

    return autoeq.cache_dir() / "hwmap.json"


def _load() -> Dict[str, dict]:
    try:
        data = json.loads(_map_path().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    return data if isinstance(data, dict) else {}


def recall(hwid: str) -> Optional[dict]:
    if not hwid:
        return None
    rec = _load().get(hwid)
    if isinstance(rec, dict) and rec.get("name"):
        return rec
    return None


def remember(hwid: str, item: dict) -> None:
    """把「这台硬件 → 这个型号」记住。写不进去只记日志，不影响套曲线。"""
    if not hwid or not isinstance(item, dict) or not item.get("name"):
        return
    path = _map_path()
    data = _load()
    data[hwid] = {
        "name": item.get("name"),
        "path": item.get("path") or "",
        "source": item.get("source") or "",
        "rig": item.get("rig") or "",
        "ts": int(time.time()),
    }
    # 别无限长，留最近的 60 条
    if len(data) > 60:
        keep = sorted(data.items(), key=lambda kv: -(kv[1].get("ts") or 0))[:60]
        data = dict(keep)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)
        log.info("耳机型号已记住：%s → %s", hwid, item.get("name"))
    except Exception as exc:  # noqa: BLE001
        log.info("耳机型号记忆写不进去：%s", exc)


def forget(hwid: str) -> None:
    if not hwid:
        return
    data = _load()
    if hwid not in data:
        return
    data.pop(hwid, None)
    try:
        path = _map_path()
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)
    except Exception:  # noqa: BLE001
        pass
