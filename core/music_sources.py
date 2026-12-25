"""播放来源名单：哪个软件算"在放音乐"。

音乐中枢原来靠 `music.py` 里一张写死的进程名元组判断，加一个播放器就得改代码、
发版本。这里把它搬成数据：一条记录 = 一个软件 = 一个开关，同软件的多个进程名
用 `alias` 承载，界面上只出现一行。

判定方向是"名单内才算"，不是"名单外排除"。新装的软件没在名单里，结果是不被管，
最坏只是"没被控制"；反过来做成排除表的话，新软件会被当成音乐、被独占暂停，
那是"正在看视频突然停了"。所以未知来源一律按非音乐处理。

名单分三组（只影响展示分组，不影响判定）：

    music  音乐软件，默认开
    video  视频软件，默认关 —— 勾上等于"把这个视频软件当音乐管"
    both   两栖播放器（电影、音乐都放），默认关

自动发现：见 `discover()`。跑的时候把系统里出现、但名单里没有的来源收进来，
用户可以在设置页把它们勾上，也可以一直不管 —— 不管就等于永远不碰它。
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

MUSIC = "music"
VIDEO = "video"
BOTH = "both"

GROUPS: Tuple[Tuple[str, str, str], ...] = (
    (MUSIC, "音乐软件", "勾上的才会参与独占、才能抢主角、才进音乐卡片"),
    (VIDEO, "视频软件", "默认不管：放视频时既不暂停别人，也不会被别人暂停"),
    (BOTH, "两栖播放器", "放电影居多，默认不管；主要用它听歌就勾上"),
)
GROUP_TEXT: Dict[str, str] = {g[0]: g[1] for g in GROUPS}
GROUP_DESC: Dict[str, str] = {g[0]: g[2] for g in GROUPS}

UNKNOWN = "unknown"
UNKNOWN_TEXT = "未分类"
UNKNOWN_DESC = "系统里见过、名单里没有的来源；默认不管，勾上才算音乐"

# key 是稳定主键，写进配置；alias 只用来匹配，界面上不出现。
# 顺序就是设置页里的顺序。
DEFAULTS: Tuple[Dict, ...] = (
    # ---------------- 音乐 ----------------
    {"key": "cloudmusic", "name": "网易云音乐", "group": MUSIC, "on": True,
     "alias": ("netease",)},
    {"key": "qqmusic", "name": "QQ 音乐", "group": MUSIC, "on": True,
     "alias": ("qqmusic", "qqmusiclite")},
    {"key": "kugou", "name": "酷狗音乐", "group": MUSIC, "on": True,
     "alias": ("kugou", "kgmusic")},
    {"key": "kwmusic", "name": "酷我音乐", "group": MUSIC, "on": True,
     "alias": ("kuwo", "kwservice", "kwmusic")},
    {"key": "spotify", "name": "Spotify", "group": MUSIC, "on": True,
     "alias": ("spotify",)},
    {"key": "foobar", "name": "foobar2000", "group": MUSIC, "on": True,
     "alias": ("foobar",)},
    {"key": "musicbee", "name": "MusicBee", "group": MUSIC, "on": True,
     "alias": ("musicbee",)},
    {"key": "zunemusic", "name": "媒体播放器", "group": MUSIC, "on": True,
     "alias": ("zunemusic", "media.player", "music.ui")},
    {"key": "aimp", "name": "AIMP", "group": MUSIC, "on": True,
     "alias": ("aimp",)},
    {"key": "groove", "name": "Groove 音乐", "group": MUSIC, "on": True,
     "alias": ("groove",)},
    # 汽水音乐：只做客户端识别，不建专用对接模块。真实进程名按已知的客户端
    # 家族名先填，装上客户端后从「未分类」里确认一次再校正 alias。
    {"key": "qishui", "name": "汽水音乐", "group": MUSIC, "on": True,
     "alias": ("qishui", "sodamusic", "soda")},

    # ---------------- 视频 ----------------
    {"key": "bilibili", "name": "哔哩哔哩", "group": VIDEO, "on": False,
     "alias": ("bilibili", "bililive")},
    {"key": "douyin", "name": "抖音", "group": VIDEO, "on": False,
     "alias": ("douyin", "aweme")},
    {"key": "iqiyi", "name": "爱奇艺", "group": VIDEO, "on": False,
     "alias": ("iqiyi", "qyclient")},
    {"key": "youku", "name": "优酷", "group": VIDEO, "on": False,
     "alias": ("youku",)},
    {"key": "qqlive", "name": "腾讯视频", "group": VIDEO, "on": False,
     "alias": ("qqlive", "tencentvideo")},
    {"key": "browser", "name": "浏览器", "group": VIDEO, "on": False,
     "alias": ("msedge", "chrome", "firefox", "brave", "opera", "vivaldi")},

    # ---------------- 两栖 ----------------
    {"key": "potplayer", "name": "PotPlayer", "group": BOTH, "on": False,
     "alias": ("potplayer",)},
    {"key": "vlc", "name": "VLC", "group": BOTH, "on": False,
     "alias": ("vlc",)},
)

_BY_KEY: Dict[str, Dict] = {d["key"]: d for d in DEFAULTS}

# 只认这些长度以上的片段，免得 "soda"、"vlc" 之类短词在长串里乱撞
_MIN_PAT = 3


def record(key: str) -> Optional[Dict]:
    return _BY_KEY.get(key)


def name_of(key: str) -> str:
    rec = _BY_KEY.get(key)
    return rec["name"] if rec else key


def _patterns(rec: Dict) -> List[str]:
    out = [str(rec.get("key") or "")]
    out.extend(str(a) for a in (rec.get("alias") or ()))
    return [p.lower() for p in out if len(p) >= _MIN_PAT]


def match(tag: str, extra: Optional[Sequence[Dict]] = None) -> str:
    """`appid + 应用名` 的小写串 → 命中的 key；没命中返回空串。

    取最长命中，避免短片段抢先（"kwmusic" 与 "kwservice" 同属一条，谁长都对）。
    """
    low = (tag or "").lower()
    if not low:
        return ""
    best, best_len = "", 0
    for rec in list(DEFAULTS) + list(extra or ()):
        for pat in _patterns(rec):
            if pat in low and len(pat) > best_len:
                best, best_len = str(rec["key"]), len(pat)
    return best


def is_on(key: str, saved: Optional[Dict[str, bool]] = None) -> bool:
    """这个来源现在算不算音乐：存过的优先，否则取默认。"""
    if not key:
        return False
    if saved and key in saved:
        return bool(saved[key])
    rec = _BY_KEY.get(key)
    return bool(rec and rec.get("on"))


def is_music(tag: str, saved: Optional[Dict[str, bool]] = None,
             extra: Optional[Sequence[Dict]] = None) -> bool:
    """一句话回答"这个来源算不算在放音乐"。名单外的答案是不算。"""
    return is_on(match(tag, extra), saved)


def default_on() -> Dict[str, bool]:
    """出厂状态：只把默认开的那几条写出来，其余靠默认值。"""
    return {d["key"]: bool(d["on"]) for d in DEFAULTS if d["on"]}


def unknown_entries(seen: Optional[Dict[str, Dict]],
                    saved: Optional[Dict[str, bool]] = None) -> List[Dict]:
    """发现过、但名单里还没有的来源，按最后一次见到的时间倒序。

    它们以 `seen` 里的 appid 作 key 出现在设置页，勾上就写进 `saved`，
    判定链不用为它们单独加逻辑。
    """
    out: List[Dict] = []
    for key, meta in (seen or {}).items():
        if not key or key in _BY_KEY:
            continue
        meta = meta or {}
        out.append({
            "key": key,
            "name": str(meta.get("name") or meta.get("app") or key),
            "group": UNKNOWN,
            "on": is_on(key, saved),
            "alias": (),
            "last": float(meta.get("last") or 0.0),
            "count": int(meta.get("count") or 0),
        })
    out.sort(key=lambda d: (-d["last"], d["name"]))
    return out


def all_entries(seen: Optional[Dict[str, Dict]] = None,
                saved: Optional[Dict[str, bool]] = None) -> List[Dict]:
    """设置页要渲染的全部条目：先三组固定名单，再未分类。"""
    out: List[Dict] = []
    for d in DEFAULTS:
        item = dict(d)
        item["on"] = is_on(d["key"], saved)
        out.append(item)
    out.extend(unknown_entries(seen, saved))
    return out


def by_group(seen: Optional[Dict[str, Dict]] = None,
             saved: Optional[Dict[str, bool]] = None) -> List[Tuple[str, str, str, List[Dict]]]:
    """分组展开：[(group, 组名, 组说明, [条目...]), ...]，空组不返回。"""
    items = all_entries(seen, saved)
    out: List[Tuple[str, str, str, List[Dict]]] = []
    for gid, title, desc in GROUPS:
        rows = [i for i in items if i["group"] == gid]
        if rows:
            out.append((gid, title, desc, rows))
    rows = [i for i in items if i["group"] == UNKNOWN]
    if rows:
        out.append((UNKNOWN, UNKNOWN_TEXT, UNKNOWN_DESC, rows))
    return out


def exe_patterns() -> Tuple[str, ...]:
    """所有"算音乐"的片段，给别处按 exe 名兜底匹配时用。

    只返回默认开的那些；用户在设置里改过之后，请用 `exe_patterns_for(saved)`。
    """
    out: List[str] = []
    for d in DEFAULTS:
        if d["on"]:
            out.extend(_patterns(d))
    return tuple(out)


def exe_patterns_for(saved: Optional[Dict[str, bool]] = None) -> Tuple[str, ...]:
    out: List[str] = []
    for d in DEFAULTS:
        if is_on(d["key"], saved):
            out.extend(_patterns(d))
    return tuple(out)


_MAX_SEEN = 40


def discover(sources: Sequence[Dict], seen: Dict[str, Dict],
             saved: Optional[Dict[str, bool]] = None,
             now: Optional[float] = None) -> int:
    """把系统里出现、名单里没有的来源收进 `seen`。返回新增条数。

    只收"有名字"的：appid 或进程名都没有的跳过。上限 40 条，超了按最后见到
    时间丢最旧的，免得一个长跑实例攒成几百条噪点。
    """
    import time as _t

    stamp = _t.time() if now is None else float(now)
    added = 0
    for src in sources or ():
        if not isinstance(src, dict):
            continue
        appid = str(src.get("appid") or "").strip()
        app = str(src.get("app") or "").strip()
        tag = ("%s %s" % (appid, app)).lower()
        if not tag.strip():
            continue
        if match(tag):
            continue
        key = appid or app
        if not key:
            continue
        cur = seen.get(key)
        if cur is None:
            seen[key] = {"app": app[:60], "name": (app or appid)[:60],
                         "count": 1, "last": stamp}
            added += 1
        else:
            cur["count"] = int(cur.get("count") or 0) + 1
            cur["last"] = stamp
    if len(seen) > _MAX_SEEN:
        drop = sorted(seen.items(), key=lambda kv: float((kv[1] or {}).get("last") or 0))
        for key, _ in drop[: len(seen) - _MAX_SEEN]:
            seen.pop(key, None)
    return added
