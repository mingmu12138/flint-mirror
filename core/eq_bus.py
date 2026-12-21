# -*- coding: utf-8 -*-
"""模组共享 EQ 的总线。

模组不该直接碰 flint.txt：一个模组重写整份文件，别的模组那一段就没了，
主 EQ 也会被冲掉。所以模组只声明「我要在某设备上额外抬/压哪几段」，
由这里汇总成一份交给 apo 写盘。

叠加语义就是 APO 自己的规则：同一设备段里多条 GraphicEQ 会级联相加。
所以 Preamp 必须按「主 EQ + 所有模组」的合成曲线重算，这一步在
apo.build_profile_text 里做 —— 这边只负责把它们按设备归堆。

键是 (模组 id, 模组自己起的 key)：同一个模组反复 claim 同一个 key 是覆盖，
不是叠加，方便模组在自己的定时任务里反复刷新同一个频段。
"""
from __future__ import annotations

import threading
from typing import Callable, Dict, List, Optional, Tuple

EQ_BANDS = 10
# 单个频段给到 ±18 已经够狠（AutoEq 的极限也在 ±12 上下），再大就是拿它当音量滑条
GAIN_LIMIT = 18.0

_lock = threading.Lock()
_claims: Dict[Tuple[str, str], dict] = {}
_listener: Optional[Callable[[], None]] = None


def _clean_gain(value: object, default: float = 0.0) -> float:
    try:
        v = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if v != v:            # NaN
        return default
    return max(-GAIN_LIMIT, min(GAIN_LIMIT, round(v, 1)))


def set_listener(fn: Optional[Callable[[], None]]) -> None:
    """宿主注册：claim/release 之后该重写配置了，叫一声。"""
    global _listener
    with _lock:
        _listener = fn


def _fire() -> None:
    with _lock:
        fn = _listener
    if fn is None:
        return
    try:
        fn()
    except Exception:  # noqa: BLE001
        # 重写配置失败不该把模组的调用链带崩
        pass


def post(mod_id: str, key: str, bands: List[float], device: str = "") -> Tuple[bool, str]:
    """模组声明一段 EQ。同 (mod_id, key) 覆盖。device 空 = 所有设备都叠。"""
    mid = str(mod_id or "").strip()
    k = str(key or "").strip()
    if not mid or not k:
        return False, "模组 id 和 key 都不能为空"
    if len(k) > 64:
        return False, "key 太长（最多 64 字符）"
    rows = list(bands or [])
    if len(rows) != EQ_BANDS:
        return False, f"频段数必须是 {EQ_BANDS}，收到 {len(rows)}"

    dev = " ".join(str(device or "").split())
    clean = [_clean_gain(v) for v in rows]
    with _lock:
        _claims[(mid, k)] = {"bands": clean, "device": dev, "label": mid, "vst": ""}
    _fire()
    return True, "已生效"


def post_vst(mod_id: str, key: str, dll: str, device: str = "") -> Tuple[bool, str]:
    """声明一段 VST 插件。返回 (ok, reason)，失败原因要能直接给用户看。

    dll 传宿主托管目录里的绝对路径（模组自己那份由 apo.vst_install 校验后
    复制进去），这里只负责记账，不碰文件。
    """
    mid = str(mod_id or "").strip()
    k = str(key or "").strip()
    if not mid or not k:
        return False, "模组 id 和 key 都不能为空"
    if len(k) > 64:
        return False, "key 太长（最多 64 字符）"
    path = str(dll or "").strip().strip('"')
    if not path:
        return False, "没有指定插件文件"

    dev = " ".join(str(device or "").split())
    with _lock:
        prev = dict(_claims.get((mid, k)) or {})
        # 只挂插件时不带曲线：留空列表，build_profile_text 就不会写 GraphicEQ
        prev["bands"] = list(prev.get("bands") or [])
        prev["device"] = dev
        prev["label"] = mid
        prev["vst"] = path
        _claims[(mid, k)] = prev
    _fire()
    return True, "已生效"


def release(mod_id: str, key: str) -> bool:
    """撤掉一段。没有也算成功（幂等）。"""
    with _lock:
        had = _claims.pop((str(mod_id or "").strip(), str(key or "").strip()), None) is not None
    if had:
        _fire()
    return had


def release_mod(mod_id: str) -> int:
    """撤掉某个模组的全部声明。模组停用/卸载时必须调，不然它走了 EQ 还留着。"""
    mid = str(mod_id or "").strip()
    with _lock:
        keys = [k for k in _claims if k[0] == mid]
        for k in keys:
            _claims.pop(k, None)
    if keys:
        _fire()
    return len(keys)


def by_device() -> Dict[str, List[dict]]:
    """按设备归堆，直接喂给 apo.build_profile_text 的 extras。"""
    with _lock:
        snapshot = list(_claims.items())
    out: Dict[str, List[dict]] = {}
    for (mid, key), item in snapshot:
        out.setdefault(item["device"], []).append({
            "label": f"{item['label']}/{key}",
            "bands": list(item["bands"]),
            "vst": str(item.get("vst") or ""),
        })
    return out


def summary() -> str:
    """给界面看的一行话，没有就返回空串。"""
    with _lock:
        mods = sorted({mid for (mid, _k) in _claims})
    if not mods:
        return ""
    if len(mods) == 1:
        return f"模组 {mods[0]} 正在叠加"
    return f"{len(mods)} 个模组正在叠加（{'、'.join(mods)}）"


def count() -> int:
    with _lock:
        return len(_claims)


def has(mod_id: str, key: str) -> bool:
    with _lock:
        return (str(mod_id or "").strip(), str(key or "").strip()) in _claims
