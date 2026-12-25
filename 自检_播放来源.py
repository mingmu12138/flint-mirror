"""自检：播放来源名单。

名单是"勾上才算音乐"的方向，出错的两个方向都要钉住：
    · 名单外 / 没勾的，绝对不能算音乐（否则又开始乱暂停视频）
    · 勾上的，必须立刻算音乐（否则用户以为设置生效了其实没生效）
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import music_sources as ms  # noqa: E402

_fails = []


def check(name, got, want=False) -> None:
    ok = got == want
    print("%s %-44s → %r" % ("[OK]  " if ok else "[FAIL]", name, got))
    if not ok:
        _fails.append(name)
        print("        期望 %r" % (want,))


def main() -> int:
    print("── 名单本身 ──")
    keys = [d["key"] for d in ms.DEFAULTS]
    check("条目不重复", len(keys) == len(set(keys)), True)
    check("音乐档 11 条", len([d for d in ms.DEFAULTS if d["group"] == ms.MUSIC]), 11)
    check("视频档 6 条", len([d for d in ms.DEFAULTS if d["group"] == ms.VIDEO]), 6)
    check("两栖 2 条", len([d for d in ms.DEFAULTS if d["group"] == ms.BOTH]), 2)
    check("每条都有中文名", all(d.get("name") for d in ms.DEFAULTS), True)
    check("每条都有分组", all(d.get("group") in (ms.MUSIC, ms.VIDEO, ms.BOTH)
                          for d in ms.DEFAULTS), True)

    print("\n── 匹配 ──")
    check("QQ 音乐 AUMID", ms.match("qqmusic.exe QQ 音乐"), "qqmusic")
    check("酷我伴生进程", ms.match("KwService.exe 酷我音乐"), "kwmusic")
    check("酷我主进程", ms.match("kwmusic.exe 酷我音乐"), "kwmusic")
    check("网易云 AUMID", ms.match("CloudMusic.exe 网易云音乐"), "cloudmusic")
    check("B站客户端", ms.match("Bilibili.Desktop 哔哩哔哩"), "bilibili")
    check("浏览器", ms.match("msedge.exe 浏览器"), "browser")
    check("空串", ms.match(""), "")
    check("不认识的东西", ms.match("oopz.exe Oopz"), "")
    check("手机音频接收", ms.match("AudioPlaybackConnector64.exe 手机音频接收"), "")

    print("\n── 默认判定 ──")
    check("QQ 音乐算音乐", ms.is_music("qqmusic.exe QQ 音乐"), True)
    check("B站不算音乐", ms.is_music("Bilibili.Desktop 哔哩哔哩"), False)
    check("PotPlayer 不算", ms.is_music("PotPlayerMini64.exe PotPlayer"), False)
    check("VLC 不算", ms.is_music("vlc.exe VLC"), False)
    check("未知来源不算", ms.is_music("oopz.exe Oopz"), False)
    check("空来源不算", ms.is_music(""), False)

    print("\n── 用户改过之后 ──")
    saved = {"potplayer": True, "bilibili": False, "qqmusic": False}
    check("勾上 PotPlayer 就算音乐", ms.is_music("potplayer.exe PotPlayer", saved), True)
    check("QQ 音乐被取消勾选", ms.is_music("qqmusic.exe QQ 音乐", saved), False)
    check("酷狗没被动过还是音乐", ms.is_music("kugou.exe 酷狗音乐", saved), True)
    check("视频档勾上变音乐",
          ms.is_music("Bilibili.Desktop 哔哩哔哩", {"bilibili": True}), True)

    print("\n── 分组渲染 ──")
    groups = ms.by_group()
    check("三组都在（未分类空时不出现）", [g[0] for g in groups],
          [ms.MUSIC, ms.VIDEO, ms.BOTH])
    rows = {g[0]: len(g[3]) for g in groups}
    check("音乐组行数", rows.get(ms.MUSIC), 11)
    check("视频组行数", rows.get(ms.VIDEO), 6)

    print("\n── 自动发现 ──")
    seen = {}
    srcs = [
        {"appid": "Oopz.exe", "app": "Oopz"},
        {"appid": "Unknown.NewPlayer", "app": "新播放器"},
        {"appid": "qqmusic.exe", "app": "QQ 音乐"},   # 名单里有，不该收
        {"appid": "", "app": ""},                      # 空，跳过
    ]
    added = ms.discover(srcs, seen, None, now=1000.0)
    check("收进两条", added, 2)
    check("名单内的没被收", "qqmusic.exe" in seen, False)
    check("空 appid 被跳过", "" in seen, False)
    unk = ms.unknown_entries(seen)
    check("未分类条目出现", len(unk), 2)
    check("未分类默认不管", all(u["on"] is False for u in unk), True)
    check("未分类能勾上",
          [u["on"] for u in ms.unknown_entries(seen, {"Oopz.exe": True})].count(True), 1)
    check("未分类排在最后", ms.by_group(seen)[-1][0], ms.UNKNOWN)

    print("\n── 自动发现的上限 ──")
    big = {}
    many = [{"appid": "app%d.exe" % i, "app": "x%d" % i} for i in range(60)]
    ms.discover(many, big, None, now=2000.0)
    check("最多留 40 条", len(big), 40)

    print("\n── exe 片段表 ──")
    pats = ms.exe_patterns()
    check("含 qqmusic", "qqmusic" in pats, True)
    check("不含 potplayer", "potplayer" in pats, False)
    check("勾上之后进表", "potplayer" in ms.exe_patterns_for({"potplayer": True}), True)

    print()
    if _fails:
        print("失败 %d 项：%s" % (len(_fails), "、".join(_fails)))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
