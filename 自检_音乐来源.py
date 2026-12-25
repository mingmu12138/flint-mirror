"""自检：播放源分类、主角选择、独占互斥。

三个 bug 都跟"这个源到底是不是音乐"有关，所以先把判定本身钉住：
    _is_music_source  视频客户端不能算音乐
    _pick             有音乐在放时，视频不抢主角
    _enforce_exclusive 不暂停非音乐的源
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.music import Hub, _EXCLUSIVE_EXES, _is_music_source  # noqa: E402

_fails = []


def check(name: str, got, want) -> None:
    ok = got == want
    print("%s %-46s → %r" % ("[OK]  " if ok else "[FAIL]", name, got))
    if not ok:
        _fails.append(name)
        print("        期望 %r" % (want,))


def src(kind, appid, app="", playing=True, peak=0.5, controllable=True):
    return {
        "sid": appid or app, "kind": kind, "appid": appid, "app": app,
        "playing": playing, "peak": peak, "controllable": controllable,
    }


class _Cfg:
    """假配置：独占开着，以音乐软件为主。"""
    music_exclusive = True
    music_exclusive_mode = "app"


def make_hub():
    h = Hub.__new__(Hub)
    h.cfg = _Cfg()
    h._excl_sid = ""
    h._paused = []
    h.control = lambda sid, action, arg=None: h._paused.append((sid, action))
    return h


def main() -> int:
    print("── 分类：什么算音乐 ──")
    check("QQ 音乐", _is_music_source(src("smtc", "QQMusic.exe", "QQ 音乐")), True)
    check("网易云（smtc）", _is_music_source(src("smtc", "cloudmusic.exe", "网易云音乐")), True)
    check("网易云（CDP）", _is_music_source(src("netease", "cloudmusic.exe", "网易云音乐")), True)
    check("酷我（KwService 出声）", _is_music_source(src("smtc", "KwService.exe", "酷我音乐")), True)
    check("酷狗", _is_music_source(src("smtc", "kugou.exe", "酷狗音乐")), True)
    check("燧镜内置", _is_music_source(src("builtin", "flint-mirror", "燧镜")), True)

    check("B站客户端", _is_music_source(src("smtc", "Bilibili.Desktop", "哔哩哔哩")), False)
    check("抖音", _is_music_source(src("smtc", "douyin.exe", "抖音")), False)
    check("浏览器", _is_music_source(src("smtc", "msedge.exe", "浏览器")), False)
    check("PotPlayer（放电影）", _is_music_source(src("smtc", "PotPlayerMini64.exe", "PotPlayer")), False)
    check("VLC", _is_music_source(src("smtc", "vlc.exe", "VLC")), False)
    check("手机音频接收", _is_music_source(src("proc", "AudioPlaybackConnector64.exe", "手机音频接收")), False)
    check("空源不崩", _is_music_source({}), False)
    check("None 不崩", _is_music_source(None), False)

    print("\n── 名单本身 ──")
    check("PotPlayer 不在互斥名单", "potplayer" in _EXCLUSIVE_EXES, False)
    check("VLC 不在互斥名单", "vlc" in _EXCLUSIVE_EXES, False)
    check("QQ 音乐还在", "qqmusic" in _EXCLUSIVE_EXES, True)

    print("\n── 主角：音乐优先 ──")
    video = src("smtc", "Bilibili.Desktop", "哔哩哔哩", peak=0.95)
    music = src("smtc", "QQMusic.exe", "QQ 音乐", peak=0.15)
    check("视频更响也不抢主角", Hub._pick([video, music])["sid"], music["sid"])
    check("只有视频时不上岛", Hub._pick([video]), {})
    check("都没在放 → 空", Hub._pick([dict(video, playing=False)]), {})
    # 游戏、语音软件音它也一样：名单外的一律不上岛。javaw.exe 是 JAVA 通用外壳，
    # 我的世界跑在上面，以前会显示成"Minecraft* 26.3"。
    game = src("proc", "javaw.exe", "javaw.exe", peak=0.6)
    check("我的世界不出台", Hub._pick([game]), {})
    check("游戏更响也压不过音乐", Hub._pick([game, music])["sid"], music["sid"])
    check("名单外置空后不崩", Hub._pick([]), {})
    loud = src("smtc", "kugou.exe", "酷狗音乐", peak=0.8)
    quiet = src("smtc", "QQMusic.exe", "QQ 音乐", peak=0.2)
    check("都是音乐时比音量", Hub._pick([quiet, loud])["sid"], loud["sid"])

    print("\n── 互斥：视频当主角时不暂停任何人 ──")
    h = make_hub()
    qq = src("smtc", "QQMusic.exe", "QQ 音乐", peak=0.3)
    h._enforce_exclusive([video, qq], video)
    check("B站为主角 → 不暂停 QQ 音乐", h._paused, [])

    print("\n── 互斥：音乐当主角时不碰视频 ──")
    h = make_hub()
    h._enforce_exclusive([video, qq], qq)
    check("QQ 音乐为主角 → 不暂停 B站", h._paused, [])

    print("\n── 互斥：音乐之间照常互斥 ──")
    h = make_hub()
    kugou = src("smtc", "kugou.exe", "酷狗音乐", peak=0.7)
    h._enforce_exclusive([kugou, qq], kugou)
    check("酷狗为主角 → 暂停 QQ 音乐", [p[0] for p in h._paused], [qq["sid"]])

    print("\n── 互斥：主角换回同一个不重复暂停 ──")
    h = make_hub()
    h._enforce_exclusive([kugou, qq], kugou)
    h._paused.clear()
    h._enforce_exclusive([kugou, qq], kugou)
    check("同一主角第二轮不再暂停", h._paused, [])

    print()
    if _fails:
        print("失败 %d 项：%s" % (len(_fails), "、".join(_fails)))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
