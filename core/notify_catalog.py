"""提醒项总表：设置页照着这张表渲染，代码里只按 id 查档位。

把"哪件事要不要提醒"从代码里抽出来之后，加功能只需要在这里加一行，
不用再去 gui.py 里到处找 toast。

只有三档，不多给：

    light      轻提示 —— 浮层，在软件外也看得见，两秒自己散
    important  重要提示 —— 系统通知；失败类自动变常驻，不用另选一档
    off        关闭提示 —— 完全不提

托盘角标不属于用户选项：发"重要提示"的时候顺带点亮，用来兜住
"通知一闪而过没看见"这种情况。失败类的常驻由 CRITICAL 决定。

默认值的原则：会丢东西、会让人以为生效其实没生效的，默认重要提示；
操作完想确认一下的，默认轻提示；只是状态、或者别处已经显示了的，默认关闭。
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

LIGHT = "light"
IMPORTANT = "important"
OFF = "off"

LEVELS = (LIGHT, IMPORTANT, OFF)

LEVEL_TEXT = {
    LIGHT: "轻提示",
    IMPORTANT: "重要提示",
    OFF: "关闭提示",
}

# 分组：id 前缀、显示名、说明
GROUPS: Tuple[Tuple[str, str, str], ...] = (
    ("shot", "截图", "截完看不到结果，是最容易白干的一类"),
    ("rec", "录屏", "开没开、存没存，必须知道"),
    ("replay", "回放缓冲", "写盘失败会直接丢素材"),
    ("disp", "显示", "分辨率和画面设置"),
    ("audio", "音频", "输出设备与均衡器"),
    ("input", "输入与自动化", "连点、宏、规则"),
    ("phone", "手机联动", "手机在远端操作电脑"),
    ("sys", "系统维护", "更新、授权、模组、磁盘"),
    ("state", "状态变化", "只是状态，默认不提"),
    ("quiet", "明确不提", "有别的显示通道，或者太频繁"),
)

# (id, 分组, 名称, 默认档, 说明)
ITEMS: Tuple[Tuple[str, str, str, str, str], ...] = (
    # ---------------- 截图 ----------------
    ("shot.full", "shot", "全屏截图成功", LIGHT, "按 Ctrl+Alt+S 之后图存哪了"),
    ("shot.region", "shot", "框选截图成功", LIGHT, "框完自动保存"),
    ("shot.delay", "shot", "延时截图开始", LIGHT, "3 秒倒计时，先让人让开"),
    ("shot.fail", "shot", "截图失败", IMPORTANT, "抓屏异常、磁盘写不进"),
    ("shot.tolan", "shot", "截图已同步到手机", OFF, "手机端会自己显示，别重复"),

    # ---------------- 录屏 ----------------
    ("rec.start", "rec", "开始录屏", LIGHT, "带计时，确认真的在录"),
    ("rec.stop", "rec", "停止并保存", LIGHT, "带文件名和大小"),
    ("rec.fail", "rec", "录屏启动失败", IMPORTANT, "编码器被占、权限不足"),
    ("rec.broken", "rec", "录制中异常中断", IMPORTANT, "磁盘满、设备消失"),
    ("rec.long", "rec", "录制超过 30 分钟", LIGHT, "提醒别忘了停"),

    # ---------------- 回放 ----------------
    ("replay.on", "replay", "开启回放缓冲", LIGHT, "开了才有素材"),
    ("replay.off", "replay", "关闭回放缓冲", LIGHT, "关了就存不下刚才那段"),
    ("replay.save", "replay", "保存最近 10 分钟", LIGHT, "Ctrl+Alt+B"),
    ("replay.fail", "replay", "回放写盘失败", IMPORTANT, "磁盘满或目录不可写，会直接丢素材"),
    ("replay.auto", "replay", "进游戏自动开启回放", LIGHT, "开一次就行，别反复说"),

    # ---------------- 显示 ----------------
    ("disp.ok", "disp", "分辨率切换成功", LIGHT, "换成多少、比例多少"),
    ("disp.fail", "disp", "分辨率切换失败", IMPORTANT, "驱动不支持、模式不存在"),
    ("disp.stretch", "disp", "嘉豪模式开关", LIGHT, "4:3 拉满去黑边"),
    ("disp.hz", "disp", "刷新率变化", OFF, "一般跟随分辨率，不用单独提"),

    # ---------------- 音频 ----------------
    ("audio.switch", "audio", "切换音频输出", OFF, "设备名已经走浮层显示，不重复"),
    ("audio.ab", "audio", "切到指定 A / B", IMPORTANT, "这个没有浮层，失败要能看见"),
    ("audio.eq_fail", "audio", "EQ / APO 写入失败", IMPORTANT, "失败会让人以为音效生效了"),
    ("audio.preset", "audio", "EQ 预设切换", OFF, "自己点的，知道在干嘛"),
    ("audio.volume", "audio", "音量 / 静音变化", OFF, "太频繁，纯噪音"),

    # ---------------- 输入与自动化 ----------------
    ("input.click", "input", "连点开 / 停", LIGHT, "鼠标状态在软件外看不见"),
    ("input.click_err", "input", "连点异常停止", LIGHT, "目标窗口没了"),
    ("input.macro", "input", "宏录制开始 / 结束", LIGHT, "录的时候人可能在游戏里"),
    ("input.rule", "input", "自动化规则触发", OFF, "有副作用的规则才需要开"),
    ("input.macro_run", "input", "宏回放执行中", OFF, "状态类"),

    # ---------------- 手机联动 ----------------
    ("phone.shot", "phone", "手机请求截屏", IMPORTANT, "手机在远端操作电脑，电脑这边得有反应"),
    ("phone.rec", "phone", "手机请求录屏", IMPORTANT, "同理"),
    ("phone.action", "phone", "手机下发动作指令", IMPORTANT, "同理"),
    ("phone.clip", "phone", "手机推送剪贴板 / 链接", LIGHT, "轻提示，不打断"),
    ("phone.power", "phone", "手机端定了定时关机", LIGHT, "定完回一句，让人心里有数"),
    ("phone.power_soon", "phone", "定时关机快到了", IMPORTANT, "到点前 60 秒，这时候还能撤"),
    ("phone.power_done", "phone", "关机指令已发出", IMPORTANT, "系统还留 30 秒，shutdown /a 能撤回来"),
    ("phone.cast", "phone", "投屏连接 / 断开", LIGHT, "断开了得知道为什么没画面"),
    ("phone.audio", "phone", "手机音频接收连接 / 断开", LIGHT, "蓝牙那路进来没有"),
    ("phone.yuanjing_wan", "phone", "远镜有人从外网连进来", IMPORTANT, "不认识的 IP 摸到远镜就得让你知道"),

    # ---------------- 系统维护 ----------------
    ("sys.update", "sys", "有新版本", IMPORTANT, "每天最多一次"),
    ("sys.hotkey", "sys", "热键被占用", IMPORTANT, "注册冲突，键没生效"),
    ("sys.disk", "sys", "磁盘空间不足", IMPORTANT, "影响录屏和回放"),

    # ---------------- 状态类 ----------------
    ("state.fps", "state", "帧率悬浮窗开关", OFF, ""),
    ("state.pwd", "state", "每日密码悬浮窗", OFF, ""),
    ("state.cross", "state", "准星 overlay", OFF, ""),
    ("state.ace", "state", "反作弊优化状态", OFF, ""),
    ("state.filter", "state", "显示器滤镜", OFF, ""),
    ("state.replay", "state", "回放缓冲运行中", OFF, ""),
    ("state.music", "state", "音乐播放状态", OFF, ""),
    ("state.link", "state", "手机 / 投屏连接", OFF, ""),
    ("state.devaudio", "state", "当前音频设备", OFF, ""),

    # ---------------- 明确不提 ----------------
    ("quiet.track", "quiet", "音乐切歌", OFF, "灵动岛和悬浮条已经在显示"),
    ("quiet.clip", "quiet", "剪贴板每条内容", OFF, "太频繁"),
    ("quiet.realtime", "quiet", "网速 / 帧率 / 温度", OFF, "实时数值看悬浮窗"),
    ("quiet.click", "quiet", "连点的每一次点击", OFF, "会疯"),
    ("quiet.hotkey", "quiet", "热键注册成功", OFF, "成功不用报"),
)

GROUP_NAMES: Dict[str, str] = {g[0]: g[1] for g in GROUPS}
GROUP_DESC: Dict[str, str] = {g[0]: g[2] for g in GROUPS}

DEFAULTS: Dict[str, str] = {item[0]: item[3] for item in ITEMS}
_NAMES: Dict[str, str] = {item[0]: item[2] for item in ITEMS}
_DESCS: Dict[str, str] = {item[0]: item[4] for item in ITEMS}

# 数据安全相关：关掉会有实际损失，设置页上标出来，也决定"重要提示"是否常驻
CRITICAL = frozenset((
    "shot.fail",
    "rec.fail",
    "rec.broken",
    "replay.fail",
    "audio.eq_fail",
    "sys.disk",
    "phone.shot",
    "phone.rec",
    "phone.action",
))


def item_name(key: str) -> str:
    return _NAMES.get(key, key)


def item_desc(key: str) -> str:
    return _DESCS.get(key, "")


def items_of(group: str) -> List[Tuple[str, str, str, str, str]]:
    return [i for i in ITEMS if i[1] == group]


def level_of(key: str, saved: Optional[Dict[str, str]] = None) -> str:
    """查某条该用哪一档：用户存过的优先，否则用默认。"""
    if saved and key in saved:
        val = saved[key]
        if val in LEVELS:
            return val
    return DEFAULTS.get(key, OFF)


def is_critical(key: str) -> bool:
    """关掉会有实际损失的那几条。"""
    return key in CRITICAL


def is_sticky(key: str, level: str) -> bool:
    """这条提醒该不该常驻：重要提示 + 数据安全相关。"""
    return level == IMPORTANT and key in CRITICAL


# 三套预设
PRESET_NAMES = ("标准（推荐）", "安静", "全部关闭")

PRESETS: Dict[str, Dict[str, str]] = {
    # 空 = 全走默认
    "标准（推荐）": {},
    # 能关的都关，只留数据安全那几条
    "安静": {k: (IMPORTANT if k in CRITICAL else OFF) for k in DEFAULTS},
    "全部关闭": {k: OFF for k in DEFAULTS},
}


def apply_preset(name: str, saved: Dict[str, str]) -> Dict[str, str]:
    """把一套预设写进配置。返回新字典，不改原对象。"""
    out = dict(saved or {})
    preset = PRESETS.get(name)
    if preset is None:
        return out
    if not preset:
        for key, default in DEFAULTS.items():
            out[key] = default
        return out
    for key, val in preset.items():
        out[key] = val
    return out


def unknown_keys(saved: Dict[str, str]) -> List[str]:
    """配置里存在、但总表里已经没有的 key（升级后残留）。"""
    return [k for k in (saved or {}) if k not in _NAMES]
