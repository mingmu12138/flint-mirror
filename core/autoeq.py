# -*- coding: utf-8 -*-
"""AutoEq 曲线库：按耳机型号取别人量好的曲线，插值到燧镜的十段。

数据来自 jaakkopasanen/AutoEq（MIT 许可），不是我们测的，只在本地做换算。

设计约束：
- 索引 851 KB，一次拉全量（4000+ 型号）存本地 7 天；单条曲线 1-2 KB，
  用到哪条下哪条，下过一次永久留着。不做「精选 N 个」的白名单 ——
  用户的耳机多半不在那几个热门里。
- 两个源：jsDelivr 走 CDN，国内一般通；raw.githubusercontent 作备。
  两个都失败就把异常抛给界面，让它显示人话，不要静默返回空列表。
- AutoEq 的结果是「相对目标曲线的偏差」，整条通常全为负值，峰值接近 0。
  直接灌进来会整体变小，所以先按峰值归零（形状不变），再按面板的
  ±12 dB 范围钳一次，被钳的段数一并报上去。
- 十段频点是 apo.EQ_FREQS，插值用对数频率等距，dB 上线性 —— 与 APO
  自己处理 GraphicEQ 的方式一致。
"""
from __future__ import annotations

import json
import logging
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from core import apo
from core.store import app_dir

log = logging.getLogger("gamehub")

# 主源 + 备源，按顺序试
INDEX_URLS: Tuple[str, ...] = (
    "https://cdn.jsdelivr.net/gh/jaakkopasanen/AutoEq@master/results/INDEX.md",
    "https://raw.githubusercontent.com/jaakkopasanen/AutoEq/master/results/INDEX.md",
)
CURVE_BASES: Tuple[str, ...] = (
    "https://cdn.jsdelivr.net/gh/jaakkopasanen/AutoEq@master/results/",
    "https://raw.githubusercontent.com/jaakkopasanen/AutoEq/master/results/",
)

INDEX_TTL = 7 * 86400      # 索引一周过期
INDEX_NAME = "index.json"
CURVE_SUFFIX = "GraphicEQ.txt"

# 中文名 → 库里的英文关键词。不写这张表，用户搜「雷蛇」一条都搜不到。
BRAND_ALIAS: Dict[str, str] = {
    "雷蛇": "razer", "罗技": "logitech", "赛睿": "steelseries", "海盗船": "corsair",
    "缤特力": "plantronics", "金士顿": "hyperx", "华硕": "asus", "微星": "msi",
    "漫步者": "edifier", "水月雨": "moondrop", "兴戈": "simgot", "飞傲": "fiio",
    "山灵": "shanling", "万魔": "1more", "达音科": "dunu", "海贝": "hiby",
    "锦瑟香也": "tfz", "觅声": "nicehck", "酷狗": "kugou", "网易": "netease",
    "小米": "xiaomi", "红米": "redmi", "华为": "huawei", "荣耀": "honor",
    "魅族": "meizu", "一加": "oneplus", "真我": "realme", "声阔": "soundcore",
    "安克": "soundcore", "倍思": "baseus", "绿联": "ugreen",
    "索尼": "sony", "森海塞尔": "sennheiser", "森海": "sennheiser",
    "铁三角": "audio-technica", "拜雅": "beyerdynamic", "拜亚动力": "beyerdynamic",
    "拜雅动力": "beyerdynamic", "飞利浦": "philips", "苹果": "apple",
    "三星": "samsung", "哈曼": "harman", "舒尔": "shure", "威士顿": "westone",
    "音特美": "etymotic", "松下": "panasonic", "杰伟世": "jvc",
    "海菲曼": "hifiman", "hifiman": "hifiman", "奥思特锐": "ostry",
    "蓝牙": "wireless", "无线": "wireless", "降噪": "anc", "黑鲨": "blackshark",
    "头戴": "", "入耳": "",
}

# 库里确实没有实测数据的牌子（基本是键鼠厂顺手做的耳机）。
# 值给几条结构相近、库里有数据的，让用户起码能先听着。
NO_DATA_BRANDS: Dict[str, Tuple[str, ...]] = {
    "迈从": ("HyperX Cloud II", "Razer BlackShark V2"),
    "mchose": ("HyperX Cloud II", "Razer BlackShark V2"),
    "vgn": ("HyperX Cloud II", "Razer BlackShark V2"),
    "狼蛛": ("HyperX Cloud II", "Razer BlackShark V2 X"),
    "ajazz": ("HyperX Cloud II", "Razer BlackShark V2 X"),
    "达尔优": ("HyperX Cloud II", "Logitech G Pro Gaming Headset"),
    "dareu": ("HyperX Cloud II", "Logitech G Pro Gaming Headset"),
    "雷柏": ("Razer BlackShark V2 X", "HyperX Cloud II"),
    "rapoo": ("Razer BlackShark V2 X", "HyperX Cloud II"),
    "黑爵": ("Razer BlackShark V2 X", "HyperX Cloud II"),
    "血手": ("Razer BlackShark V2", "Logitech G Pro Gaming Headset"),
    "bloody": ("Razer BlackShark V2", "Logitech G Pro Gaming Headset"),
    "西伯利亚": ("SteelSeries Arctis 1", "HyperX Cloud II"),
    "硕美科": ("HyperX Cloud II", "SteelSeries Arctis 3"),
    "雷神": ("Razer BlackShark V2", "SteelSeries Arctis 3"),
    "机械师": ("Logitech G Pro Gaming Headset", "Razer BlackShark V2 X"),
    "aula": ("Razer BlackShark V2 X", "HyperX Cloud II"),
    "keychron": ("HyperX Cloud II", "Logitech G Pro Gaming Headset"),
}

# - [HyperX Cloud II](./oratory1990/over-ear/HyperX%20Cloud%20II) by oratory1990
_LINE_RE = re.compile(r"^- \[(.+?)\]\(\./(.+?)\)\s+by\s+(.+?)(?:\s+on\s+(.+))?$")
_EQ_RE = re.compile(r"GraphicEQ:\s*(.+)$", re.MULTILINE)


# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------
def cache_dir() -> Path:
    return app_dir() / "cache" / "autoeq"


def curve_dir() -> Path:
    return cache_dir() / "curves"


def _ensure_dirs() -> None:
    for d in (cache_dir(), curve_dir()):
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:  # noqa: BLE001
            log.warning("AutoEq 缓存目录建不出来：%s", d)


# ---------------------------------------------------------------------------
# 网络
# ---------------------------------------------------------------------------
def _http_get(url: str, timeout: float = 20.0) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "FlintMirror/1.16 (AutoEq curve fetch)",
            "Accept": "*/*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _get_first(urls: Sequence[str], timeout: float = 20.0) -> Tuple[bytes, str]:
    """按顺序试源，返回 (内容, 用到的 URL)。全挂就抛最后一个异常。"""
    last: Optional[Exception] = None
    for url in urls:
        try:
            return _http_get(url, timeout), url
        except Exception as exc:  # noqa: BLE001
            last = exc
            log.info("AutoEq 源失败 %s：%s", url, exc)
    raise last if last else RuntimeError("没有可用的 AutoEq 源")


# ---------------------------------------------------------------------------
# 索引
# ---------------------------------------------------------------------------
def parse_index(text: str) -> List[dict]:
    """把 INDEX.md 解析成 [{name, path, source, rig}]。

    path 是解码后的 `source/rig/model`，拼曲线地址时再编码回去。
    """
    items: List[dict] = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("- ["):
            continue
        m = _LINE_RE.match(line)
        if not m:
            continue
        name = m.group(1).strip()
        path = urllib.parse.unquote(m.group(2).strip())
        source = m.group(3).strip()
        rig = (m.group(4) or "").strip()
        if not name or not path:
            continue
        items.append({"name": name, "path": path, "source": source, "rig": rig})
    return items


def load_index(force: bool = False) -> List[dict]:
    """磁盘索引优先；过期或 force 才联网。返回空列表只在没网且没缓存时。"""
    _ensure_dirs()
    path = cache_dir() / INDEX_NAME
    if not force and path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            ts = float(raw.get("ts") or 0)
            items = raw.get("items") or []
            if items and (time.time() - ts) < INDEX_TTL:
                return items
        except Exception:  # noqa: BLE001
            pass

    try:
        data, used = _get_first(INDEX_URLS, timeout=25.0)
        text = data.decode("utf-8", "replace")
        items = parse_index(text)
        if not items:
            raise RuntimeError("索引解析出 0 条")
        payload = {"ts": time.time(), "items": items}
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
        log.info("AutoEq 索引已更新：%d 条（%s）", len(items), used.split("/")[2])
        return items
    except Exception as exc:  # noqa: BLE001
        log.warning("AutoEq 索引拉取失败：%s", exc)
        # 有旧缓存就先用旧的，比空列表强
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            items = raw.get("items") or []
            if items:
                return items
        except Exception:  # noqa: BLE001
            pass
        raise


def _expand_query(query: str) -> List[str]:
    """把中文品牌名摊成库里的英文词。整串命中或某一段命中都算。"""
    q = (query or "").strip().lower()
    if not q:
        return [""]
    keys: List[str] = [q]
    whole = BRAND_ALIAS.get(q)
    if whole:
        keys.append(whole)
    for part in re.split(r"[\s,，/、]+", q):
        alias = BRAND_ALIAS.get(part)
        if alias:
            keys.append(alias)
    # 长的排前面，命中更具体的先上
    seen: List[str] = []
    for k in sorted(keys, key=len, reverse=True):
        if k and k not in seen:
            seen.append(k)
    return seen or [q]


def search(items: Sequence[dict], query: str, limit: int = 200) -> List[dict]:
    """按名字搜：忽略大小写和空格，中文品牌名自动转成英文再搜。"""
    keys = _expand_query(query)
    if keys == [""] or not (query or "").strip():
        return list(items)[:limit]
    hit: List[Tuple[int, int, int, dict]] = []
    for it in items:
        low = it["name"].lower().replace(" ", "")
        cnt = 0
        pos = -1
        for k in keys:
            p = low.find(k.replace(" ", ""))
            if p >= 0:
                cnt += 1
                if pos < 0 or p < pos:
                    pos = p
        if cnt == 0:
            continue
        # 同时命中多个词的排前面：「雷蛇 黑鲨」要先把 BlackShark 顶上来
        hit.append((-cnt, 0 if pos == 0 else 1, len(low), it))
    hit.sort(key=lambda t: (t[0], t[1], t[2]))
    return [t[3] for t in hit[:limit]]


def no_data_brand(query: str) -> Optional[str]:
    """搜的是库里没数据的牌子就返回那个牌子，否则 None。"""
    q = (query or "").strip().lower()
    if not q:
        return None
    for brand in NO_DATA_BRANDS:
        if brand in q:
            return brand
    return None


def near_items(items: Sequence[dict], query: str) -> List[dict]:
    """库里没这家时，拿几条结构相近的顶上（按 NO_DATA_BRANDS 里写的名字找）。"""
    brand = no_data_brand(query)
    if not brand:
        return []
    want = NO_DATA_BRANDS.get(brand, ())
    by_name: Dict[str, dict] = {}
    for it in items:
        low = it["name"].lower()
        if low in by_name:
            continue
        for name in want:
            if low == name.lower():
                by_name[low] = it
    order = [n.lower() for n in want]
    return [by_name[n] for n in order if n in by_name]


# ---------------------------------------------------------------------------
# 单条曲线
# ---------------------------------------------------------------------------
def curve_cache_path(item: dict) -> Path:
    safe = re.sub(r"[^0-9A-Za-z]+", "_", item.get("path", ""))[:80]
    tail = re.sub(r"[^0-9A-Za-z]+", "_", item.get("name", ""))[:40]
    return curve_dir() / f"{safe}__{tail}.txt"


def fetch_curve(item: dict, force: bool = False) -> str:
    """拿一条曲线原文，返回 `GraphicEQ: 20 -3.2; 21 -3.3; ...` 那一行。"""
    _ensure_dirs()
    path = curve_cache_path(item)
    if not force and path.exists():
        try:
            return path.read_text(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    rel = urllib.parse.quote(item["path"], safe="/")
    fname = urllib.parse.quote(f'{item["name"]} {CURVE_SUFFIX}')
    urls = [base + rel + "/" + fname for base in CURVE_BASES]
    data, used = _get_first(urls, timeout=20.0)
    text = data.decode("utf-8", "replace")
    try:
        tmp = path.with_suffix(".txt.tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
    except Exception:  # noqa: BLE001
        log.warning("AutoEq 曲线缓存写不进去：%s", path)
    log.info("AutoEq 取到 %s（%s）", item.get("name"), used.split("/")[2])
    return text


def parse_graphiceq(text: str) -> List[Tuple[float, float]]:
    """`GraphicEQ: 20 -3.2; 21 -3.3` → [(20.0, -3.2), (21.0, -3.3)]。"""
    m = _EQ_RE.search(text or "")
    if not m:
        return []
    points: List[Tuple[float, float]] = []
    for chunk in m.group(1).split(";"):
        parts = chunk.strip().split()
        if len(parts) < 2:
            continue
        try:
            points.append((float(parts[0]), float(parts[1])))
        except ValueError:
            continue
    points.sort(key=lambda p: p[0])
    return points


def to_bands(points: Sequence[Tuple[float, float]], freqs: Sequence[int] = apo.EQ_FREQS) -> List[float]:
    """按对数频率线性插值到十段；超出两端就取端点值。"""
    pts = list(points)
    if not pts:
        return [0.0] * len(freqs)
    out: List[float] = []
    for f in freqs:
        if f <= pts[0][0]:
            out.append(pts[0][1])
            continue
        if f >= pts[-1][0]:
            out.append(pts[-1][1])
            continue
        for i in range(len(pts) - 1):
            f0, g0 = pts[i]
            f1, g1 = pts[i + 1]
            if f0 <= f <= f1:
                if f1 <= f0:
                    out.append(g0)
                else:
                    t = (math.log(f) - math.log(f0)) / (math.log(f1) - math.log(f0))
                    out.append(g0 + (g1 - g0) * t)
                break
    return out


def pick_bands(item: dict, lo: float = -12.0, hi: float = 12.0) -> Tuple[List[float], int]:
    """取一条型号的十段增益，返回 (值, 被钳掉的段数)。

    先按峰值归零：AutoEq 的曲线整体是负的，不挪回来等于把音量默默调小。
    """
    text = fetch_curve(item)
    points = parse_graphiceq(text)
    if not points:
        raise RuntimeError("这条曲线是空的：" + str(item.get("name")))
    raw = to_bands(points)
    peak = max(raw) if raw else 0.0
    shifted = [v - peak for v in raw]
    clipped = 0
    fixed: List[float] = []
    for v in shifted:
        if v < lo:
            v = lo
            clipped += 1
        elif v > hi:
            v = hi
            clipped += 1
        fixed.append(round(v, 1))
    return fixed, clipped
