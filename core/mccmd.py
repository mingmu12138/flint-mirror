# -*- coding: utf-8 -*-
"""MC 指令生成：快捷指令 / NBT 双语法 / 区域填充。

这一层只做一件事：把参数拼成一条正确的指令文本。
不读取游戏、不判断世界状态、不改存档 —— 拼完交给 input_send 去"按 Ctrl+V"。

语法分两套，因为 1.20.5 把 NBT 换成了「组件」：
  · modern（1.20.5+）：/give @p minecraft:diamond_sword[minecraft:custom_name='"名字"',minecraft:enchantments={levels:{...}}]
  · legacy（≤1.20.4）：/give @p minecraft:diamond_sword{display:{Name:'{"text":"名字"}'},Enchantments:[{id:...,lvl:..}]}
选错了游戏会直接报语法错误，所以界面上要能切。
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Sequence, Tuple

# Java 版 /fill 一次最多 32768 个方块（1.13+ 的硬限制）
FILL_LIMIT = 32768

# (显示名, 物品 id)
ITEMS: Tuple[Tuple[str, str], ...] = (
    ("钻石剑", "minecraft:diamond_sword"),
    ("下界合金剑", "minecraft:netherite_sword"),
    ("钻石镐", "minecraft:diamond_pickaxe"),
    ("下界合金镐", "minecraft:netherite_pickaxe"),
    ("钻石斧", "minecraft:diamond_axe"),
    ("弓", "minecraft:bow"),
    ("弩", "minecraft:crossbow"),
    ("箭", "minecraft:arrow"),
    ("盾牌", "minecraft:shield"),
    ("金苹果", "minecraft:golden_apple"),
    ("附魔金苹果", "minecraft:enchanted_golden_apple"),
    ("不死图腾", "minecraft:totem_of_undying"),
    ("末影珍珠", "minecraft:ender_pearl"),
    ("鞘翅", "minecraft:elytra"),
    ("三叉戟", "minecraft:trident"),
    ("钻石", "minecraft:diamond"),
    ("下界合金锭", "minecraft:netherite_ingot"),
    ("铁锭", "minecraft:iron_ingot"),
    ("绿宝石", "minecraft:emerald"),
    ("火药", "minecraft:gunpowder"),
    ("末影之眼", "minecraft:ender_eye"),
    ("命令方块", "minecraft:command_block"),
    ("屏障", "minecraft:barrier"),
    ("基岩", "minecraft:bedrock"),
    ("玻璃", "minecraft:glass"),
    ("火把", "minecraft:torch"),
    ("水桶", "minecraft:water_bucket"),
    ("岩浆桶", "minecraft:lava_bucket"),
)

# (显示名, 附魔 id, 最高等级)
ENCHANTS: Tuple[Tuple[str, str, int], ...] = (
    ("锋利", "minecraft:sharpness", 5),
    ("亡灵杀手", "minecraft:smite", 5),
    ("节肢杀手", "minecraft:bane_of_arthropods", 5),
    ("击退", "minecraft:knockback", 2),
    ("火焰附加", "minecraft:fire_aspect", 2),
    ("抢夺", "minecraft:looting", 3),
    ("耐久", "minecraft:unbreaking", 3),
    ("经验修补", "minecraft:mending", 1),
    ("保护", "minecraft:protection", 4),
    ("爆炸保护", "minecraft:blast_protection", 4),
    ("火焰保护", "minecraft:fire_protection", 4),
    ("摔落保护", "minecraft:feather_falling", 4),
    ("荆棘", "minecraft:thorns", 3),
    ("水下呼吸", "minecraft:respiration", 3),
    ("深海探索者", "minecraft:depth_strider", 3),
    ("迅捷潜行", "minecraft:swift_sneak", 3),
    ("灵魂疾行", "minecraft:soul_speed", 3),
    ("效率", "minecraft:efficiency", 5),
    ("时运", "minecraft:fortune", 3),
    ("精准采集", "minecraft:silk_touch", 1),
    ("力量", "minecraft:power", 5),
    ("无限", "minecraft:infinity", 1),
    ("冲击", "minecraft:punch", 2),
    ("穿透", "minecraft:piercing", 4),
    ("多重射击", "minecraft:multishot", 1),
    ("快速装填", "minecraft:quick_charge", 3),
    ("饵钓", "minecraft:lure", 3),
    ("海之眷顾", "minecraft:luck_of_the_sea", 3),
    ("忠诚", "minecraft:loyalty", 3),
    ("引雷", "minecraft:channeling", 1),
)

# (显示名, 方块 id)
BLOCKS: Tuple[Tuple[str, str], ...] = (
    ("空气", "minecraft:air"),
    ("石头", "minecraft:stone"),
    ("圆石", "minecraft:cobblestone"),
    ("泥土", "minecraft:dirt"),
    ("草方块", "minecraft:grass_block"),
    ("沙子", "minecraft:sand"),
    ("砂岩", "minecraft:sandstone"),
    ("橡木木板", "minecraft:oak_planks"),
    ("玻璃", "minecraft:glass"),
    ("荧石", "minecraft:glowstone"),
    ("海晶灯", "minecraft:sea_lantern"),
    ("萤石", "minecraft:shroomlight"),
    ("下界岩", "minecraft:netherrack"),
    ("水", "minecraft:water"),
    ("岩浆", "minecraft:lava"),
    ("屏障", "minecraft:barrier"),
    ("基岩", "minecraft:bedrock"),
    ("命令方块", "minecraft:command_block"),
    ("火把", "minecraft:torch"),
    ("羊毛", "minecraft:white_wool"),
)

# 快捷指令：group = world（世界/自己） / clean（清理，多半带危险）
QUICK: Tuple[Dict[str, object], ...] = (
    {"label": "切创造", "cmd": "/gamemode creative @s", "danger": False, "group": "world"},
    {"label": "切生存", "cmd": "/gamemode survival @s", "danger": False, "group": "world"},
    {"label": "切旁观", "cmd": "/gamemode spectator @s", "danger": False, "group": "world"},
    {"label": "白天", "cmd": "/time set day", "danger": False, "group": "world"},
    {"label": "黑夜", "cmd": "/time set night", "danger": False, "group": "world"},
    {"label": "正午", "cmd": "/time set noon", "danger": False, "group": "world"},
    {"label": "晴天", "cmd": "/weather clear", "danger": False, "group": "world"},
    {"label": "下雨", "cmd": "/weather rain", "danger": False, "group": "world"},
    {"label": "雷雨", "cmd": "/weather thunder", "danger": False, "group": "world"},
    {"label": "死亡不掉落·开", "cmd": "/gamerule keepInventory true", "danger": False, "group": "world"},
    {"label": "死亡不掉落·关", "cmd": "/gamerule keepInventory false", "danger": False, "group": "world"},
    {"label": "和平难度", "cmd": "/difficulty peaceful", "danger": True, "group": "world"},
    {"label": "普通难度", "cmd": "/difficulty normal", "danger": True, "group": "world"},
    {"label": "回满血", "cmd": "/effect give @s minecraft:instant_health 2 255 true",
     "danger": False, "group": "world"},
    {"label": "吃饱", "cmd": "/effect give @s minecraft:saturation 2 20 true",
     "danger": False, "group": "world"},
    {"label": "清掉落物", "cmd": "/kill @e[type=minecraft:item]", "danger": True, "group": "clean"},
    {"label": "清怪（不含玩家）", "cmd": "/kill @e[type=!minecraft:player]", "danger": True, "group": "clean"},
    {"label": "清空背包", "cmd": "/clear @s", "danger": True, "group": "clean"},
    {"label": "设重生点", "cmd": "/spawnpoint @s ~ ~ ~", "danger": False, "group": "clean"},
    {"label": "回世界中心高空", "cmd": "/tp @s 0 120 0", "danger": True, "group": "clean"},
    {"label": "存档同步刷盘", "cmd": "/save-all flush", "danger": False, "group": "clean"},
)

# 传人模板：tmpl 里的 {0} {1} 是空位，界面上弹小窗让人填名字 / 坐标
TP_TEMPLATES: Tuple[Dict[str, object], ...] = (
    {"label": "传我到 TA", "tmpl": "/tp @s {0}",
     "fields": (("目标玩家", "例：Steve；必须和游戏里一模一样，区分大小写"),)},
    {"label": "把 TA 拉过来", "tmpl": "/tp {0} @s",
     "fields": (("要拉过来的玩家", "例：Alex；区分大小写"),)},
    {"label": "传 TA 到另一个玩家", "tmpl": "/tp {0} {1}",
     "fields": (("被传送的玩家", "例：Alex"), ("目标玩家", "例：Steve"))},
    {"label": "传我到坐标", "tmpl": "/tp @s {0}",
     "fields": (("坐标 x y z", "例：120 64 -35；写 ~ ~ ~ 就是原地不动"),)},
    {"label": "传 TA 到坐标", "tmpl": "/tp {0} {1}",
     "fields": (("玩家", "例：Alex"), ("坐标 x y z", "例：120 64 -35"))},
    {"label": "看 TA 的坐标", "tmpl": "/data get entity {0} Pos",
     "fields": (("玩家", "例：Alex；结果会打在游戏聊天栏"),)},
    {"label": "把所有人拉过来", "tmpl": "/tp @a @s", "fields": ()},
    {"label": "传所有人到 TA", "tmpl": "/tp @a {0}",
     "fields": (("目标玩家", "例：Steve"),)},
)

# 搜索用的指令库：图上那两列之外，常用的都在这里，关键词能翻出来
EXTRA: Tuple[Dict[str, object], ...] = (
    # 时间 / 天气
    {"label": "时间·午夜", "cmd": "/time set midnight", "danger": False, "kw": "时间 午夜 半夜 time midnight"},
    {"label": "时间·加一小时", "cmd": "/time add 1000", "danger": False, "kw": "时间 加 一小时 time add"},
    {"label": "时间·查现在几点", "cmd": "/time query daytime", "danger": False, "kw": "时间 查询 白天 time query"},
    {"label": "天气·停雨", "cmd": "/weather clear", "danger": False, "kw": "天气 晴 停雨 weather clear"},
    # 游戏规则
    {"label": "规则·关昼夜循环", "cmd": "/gamerule doDaylightCycle false", "danger": False, "kw": "规则 昼夜 时间 停 gamerule daylight"},
    {"label": "规则·开昼夜循环", "cmd": "/gamerule doDaylightCycle true", "danger": False, "kw": "规则 昼夜 时间 开 gamerule daylight"},
    {"label": "规则·关天气变化", "cmd": "/gamerule doWeatherCycle false", "danger": False, "kw": "规则 天气 变化 gamerule weather"},
    {"label": "规则·不再刷怪", "cmd": "/gamerule doMobSpawning false", "danger": False, "kw": "规则 刷怪 生成 gamerule mobspawn"},
    {"label": "规则·恢复刷怪", "cmd": "/gamerule doMobSpawning true", "danger": False, "kw": "规则 刷怪 恢复 gamerule mobspawn"},
    {"label": "规则·苦力怕不破坏地形", "cmd": "/gamerule mobGriefing false", "danger": False, "kw": "规则 苦力怕 爆炸 地形 gamerule griefing"},
    {"label": "规则·火不蔓延", "cmd": "/gamerule doFireTick false", "danger": False, "kw": "规则 火 蔓延 gamerule fire"},
    {"label": "规则·自然回血", "cmd": "/gamerule naturalRegeneration true", "danger": False, "kw": "规则 回血 生命 gamerule regen"},
    {"label": "规则·关自然回血", "cmd": "/gamerule naturalRegeneration false", "danger": False, "kw": "规则 回血 关 gamerule regen"},
    {"label": "规则·死了立刻复活", "cmd": "/gamerule doImmediateRespawn true", "danger": False, "kw": "规则 复活 死亡 gamerule respawn"},
    {"label": "规则·作物生长快", "cmd": "/gamerule randomTickSpeed 30", "danger": False, "kw": "规则 作物 生长 速度 gamerule tick"},
    {"label": "规则·作物生长恢复正常", "cmd": "/gamerule randomTickSpeed 3", "danger": False, "kw": "规则 作物 生长 恢复 gamerule tick"},
    {"label": "规则·关指令回显", "cmd": "/gamerule sendCommandFeedback false", "danger": False, "kw": "规则 指令 回显 刷屏 gamerule feedback"},
    {"label": "规则·关死亡提示", "cmd": "/gamerule showDeathMessages false", "danger": False, "kw": "规则 死亡 提示 gamerule death"},
    {"label": "规则·方块掉落", "cmd": "/gamerule doTileDrops false", "danger": False, "kw": "规则 方块 掉落 gamerule tile"},
    {"label": "规则·关方块爆炸破坏", "cmd": "/gamerule blockExplosionDropDecay false", "danger": False, "kw": "规则 爆炸 方块 掉落 gamerule blockexplosion"},
    {"label": "规则·不生成幻翼", "cmd": "/gamerule doInsomnia false", "danger": False, "kw": "规则 幻翼 失眠 gamerule insomnia"},
    {"label": "规则·不生成巡逻队", "cmd": "/gamerule doPatrolSpawning false", "danger": False, "kw": "规则 掠夺者 巡逻 gamerule patrol"},
    {"label": "规则·不生成流浪商人", "cmd": "/gamerule doTraderSpawning false", "danger": False, "kw": "规则 流浪商人 交易 gamerule trader"},
    {"label": "规则·关坠落伤害", "cmd": "/gamerule fallDamage false", "danger": False, "kw": "规则 摔 坠落 伤害 gamerule fall"},
    {"label": "规则·关火焰伤害", "cmd": "/gamerule fireDamage false", "danger": False, "kw": "规则 火 燃烧 伤害 gamerule fire"},
    {"label": "规则·关溺水伤害", "cmd": "/gamerule drowningDamage false", "danger": False, "kw": "规则 水 溺水 伤害 gamerule drown"},
    {"label": "规则·关冰冻伤害", "cmd": "/gamerule freezeDamage false", "danger": False, "kw": "规则 冰 冻 伤害 gamerule freeze"},
    {"label": "规则·实体挤堆上限", "cmd": "/gamerule maxEntityCramming 0", "danger": False, "kw": "规则 实体 挤压 gamerule cramming"},
    {"label": "规则·鞘翅不触发移动检测", "cmd": "/gamerule disableElytraMovementCheck true", "danger": False, "kw": "规则 鞘翅 飞行 gamerule elytra"},
    {"label": "规则·关进度播报", "cmd": "/gamerule announceAdvancements false", "danger": False, "kw": "规则 成就 进度 gamerule advancement"},
    {"label": "规则·看当前所有规则", "cmd": "/gamerule", "danger": False, "kw": "规则 列表 查询 gamerule"},
    # 效果
    {"label": "效果·速度 II", "cmd": "/effect give @s minecraft:speed 300 1 true", "danger": False,
     "kw": "效果 速度 跑 speed 药水"},
    {"label": "效果·跳跃提升 II", "cmd": "/effect give @s minecraft:jump_boost 300 1 true", "danger": False,
     "kw": "效果 跳跃 跳高 jump 药水"},
    {"label": "效果·力量 II", "cmd": "/effect give @s minecraft:strength 300 1 true", "danger": False,
     "kw": "效果 力量 攻击 strength 药水"},
    {"label": "效果·抗性提升 IV", "cmd": "/effect give @s minecraft:resistance 300 3 true", "danger": False,
     "kw": "效果 抗性 减伤 resistance 药水"},
    {"label": "效果·生命恢复 II", "cmd": "/effect give @s minecraft:regeneration 60 1 true", "danger": False,
     "kw": "效果 回血 生命恢复 regeneration 药水"},
    {"label": "效果·伤害吸收 IV", "cmd": "/effect give @s minecraft:absorption 300 3 true", "danger": False,
     "kw": "效果 吸收 护盾 absorption 药水"},
    {"label": "效果·夜视", "cmd": "/effect give @s minecraft:night_vision 600 0 true", "danger": False,
     "kw": "效果 夜视 看见 night vision 药水"},
    {"label": "效果·水下呼吸", "cmd": "/effect give @s minecraft:water_breathing 300 0 true", "danger": False,
     "kw": "效果 水下 呼吸 water 药水"},
    {"label": "效果·抗火", "cmd": "/effect give @s minecraft:fire_resistance 300 0 true", "danger": False,
     "kw": "效果 抗火 岩浆 fire 药水"},
    {"label": "效果·隐身", "cmd": "/effect give @s minecraft:invisibility 60 0 true", "danger": False,
     "kw": "效果 隐身 invisibility 药水"},
    {"label": "效果·发光轮廓", "cmd": "/effect give @s minecraft:glowing 60 0 true", "danger": False,
     "kw": "效果 发光 轮廓 glowing 药水"},
    {"label": "效果·缓降", "cmd": "/effect give @s minecraft:slow_falling 60 0 true", "danger": False,
     "kw": "效果 缓降 落地 slow falling 药水"},
    {"label": "效果·急迫 II", "cmd": "/effect give @s minecraft:haste 300 1 true", "danger": False,
     "kw": "效果 挖 速度 急迫 haste 药水"},
    {"label": "效果·幸运", "cmd": "/effect give @s minecraft:luck 300 1 true", "danger": False,
     "kw": "效果 幸运 钓鱼 luck 药水"},
    {"label": "效果·全部清掉", "cmd": "/effect clear @s", "danger": True, "kw": "效果 清除 药水 clear"},
    # 位置 / 传送
    {"label": "传送·原地站住", "cmd": "/tp @s ~ ~ ~", "danger": False, "kw": "传送 卡位 tp"},
    {"label": "传送·回出生点", "cmd": "/tp @s 0 65 0", "danger": True, "kw": "传送 出生点 主城 tp spawn"},
    {"label": "设重生点·脚下", "cmd": "/spawnpoint @s ~ ~ ~", "danger": False, "kw": "重生 复活点 spawnpoint"},
    {"label": "设世界出生点", "cmd": "/setworldspawn ~ ~ ~", "danger": False, "kw": "世界 出生点 setworldspawn"},
    {"label": "找村庄", "cmd": "/locate structure minecraft:village", "danger": False, "kw": "找 村庄 坐标 locate village"},
    {"label": "找要塞", "cmd": "/locate structure minecraft:stronghold", "danger": False, "kw": "找 要塞 末地 locate stronghold"},
    {"label": "找下界要塞", "cmd": "/locate structure minecraft:fortress", "danger": False, "kw": "找 下界 要塞 locate fortress"},
    {"label": "找古城", "cmd": "/locate structure minecraft:ancient_city", "danger": False, "kw": "找 古城 深暗 locate city"},
    # 方块 / 区域
    {"label": "放一个方块·石头", "cmd": "/setblock ~ ~-1 ~ minecraft:stone", "danger": False,
     "kw": "方块 放置 石头 setblock"},
    {"label": "抹掉一个方块", "cmd": "/setblock ~ ~-1 ~ minecraft:air", "danger": True,
     "kw": "方块 删 空气 setblock air"},
    {"label": "区域填平·空气", "cmd": "/fill ~-3 ~-1 ~-3 ~3 ~-1 ~3 minecraft:air", "danger": True,
     "kw": "区域 填充 挖 清 fill air"},
    {"label": "区域填·石头", "cmd": "/fill ~-3 ~-1 ~-3 ~3 ~-1 ~3 minecraft:stone", "danger": True,
     "kw": "区域 填充 石头 fill"},
    {"label": "复制这块区域", "cmd": "/clone ~-3 ~-1 ~-3 ~3 ~-1 ~3 ~ ~5 ~", "danger": True,
     "kw": "复制 区域 克隆 clone"},
    # 实体
    {"label": "自杀", "cmd": "/kill @s", "danger": True, "kw": "自杀 死 kill 自己"},
    {"label": "吸掉落物到脚下", "cmd": "/tp @e[type=minecraft:item] @s", "danger": False,
     "kw": "吸 物品 掉落 传送 tp item"},
    {"label": "召唤闪电", "cmd": "/summon minecraft:lightning_bolt ~ ~ ~", "danger": True,
     "kw": "召唤 闪电 雷 summon lightning"},
    {"label": "召唤 TNT", "cmd": "/summon minecraft:tnt ~ ~ ~", "danger": True,
     "kw": "召唤 tnt 爆炸 summon"},
    {"label": "放盔甲架", "cmd": "/summon minecraft:armor_stand ~ ~ ~", "danger": False,
     "kw": "盔甲架 展示 summon armor"},
    {"label": "放船", "cmd": "/summon minecraft:boat ~ ~ ~", "danger": False, "kw": "船 载具 summon boat"},
    # 物品 / 经验
    {"label": "给钻石×64", "cmd": "/give @s minecraft:diamond 64", "danger": False,
     "kw": "物品 给 钻石 give diamond"},
    {"label": "给下界合金锭×16", "cmd": "/give @s minecraft:netherite_ingot 16", "danger": False,
     "kw": "物品 给 下界合金 give netherite"},
    {"label": "给经验 100", "cmd": "/xp add @s 100", "danger": False, "kw": "经验 等级 xp"},
    {"label": "给经验 1000", "cmd": "/xp add @s 1000", "danger": False, "kw": "经验 等级 一大笔 xp"},
    # 难度
    {"label": "难度·困难", "cmd": "/difficulty hard", "danger": True, "kw": "难度 困难 difficulty"},
    # 其它
    {"label": "发一条公告", "cmd": "/title @a title {\"text\":\"公告\"}", "danger": False,
     "kw": "公告 提示 屏幕 title"},
    {"label": "放音效·经验到账", "cmd": "/playsound minecraft:entity.experience_orb.pickup master @s", "danger": False,
     "kw": "音效 声音 playsound"},
    {"label": "粒子·烟花", "cmd": "/particle minecraft:firework ~ ~1 ~ 0.2 0.2 0.2 0 20", "danger": False,
     "kw": "粒子 特效 particle"},
)


def _uniq(items):
    """同一条指令（cmd 一样）只留第一次出现的那条。"""
    seen = set()
    out = []
    for q in items:
        c = str(q.get("cmd", ""))
        if c in seen:
            continue
        seen.add(c)
        out.append(q)
    return tuple(out)


# 搜索框翻的是 QUICK + EXTRA
SEARCH: Tuple[Dict[str, object], ...] = _uniq(QUICK + EXTRA)

# 自由输入的指令按前缀判危险：这些一动就是删东西 / 传人 / 停服
DANGER_PREFIXES = (
    "/kill", "/clear", "/fill", "/setblock",
    "/ban", "/op", "/deop", "/stop", "/difficulty", "/forceload",
    "/clone", "/data merge", "/summon",
)


def normalize_name(name: str) -> str:
    """自定义名字里的引号要处理：单引号换成全角，双引号转义。

    NBT 那套把名字包在单引号里，名字里再有单引号会把 SNBT 撕开；
    组件那套名字是 JSON 字符串，双引号必须转义。
    """
    text = str(name or "").strip()
    text = text.replace("\\", "").replace("'", "’")
    text = text.replace('"', '\\"')
    text = text.replace("{", "").replace("}", "")
    return text[:64]


def _enchant_pairs(enchants: Iterable[Tuple[str, int]]) -> List[Tuple[str, int]]:
    out: List[Tuple[str, int]] = []
    for eid, lvl in enchants:
        try:
            lvl = int(lvl)
        except (TypeError, ValueError):
            continue
        if lvl <= 0:
            continue
        out.append((str(eid), min(255, lvl)))
    return out


def give_command(target: str = "@s", item_id: str = "minecraft:diamond_sword",
                 count: int = 1, custom_name: str = "",
                 enchants: Sequence[Tuple[str, int]] = (),
                 modern: bool = True) -> str:
    """拼 /give。modern=True 是 1.20.5+ 的组件语法，False 是旧 NBT 语法。"""
    target = (target or "@s").strip() or "@s"
    item = (item_id or "minecraft:stone").strip()
    try:
        count = max(1, min(640, int(count)))
    except (TypeError, ValueError):
        count = 1
    name = normalize_name(custom_name)
    pairs = _enchant_pairs(enchants)

    if modern:
        parts: List[str] = []
        if name:
            parts.append('minecraft:custom_name=\'"%s"\'' % name)
        if pairs:
            levels = ",".join('"%s":%d' % (eid, lvl) for eid, lvl in pairs)
            parts.append("minecraft:enchantments={levels:{%s}}" % levels)
        if parts:
            return "/give %s %s[%s] %d" % (target, item, ",".join(parts), count)
        return "/give %s %s %d" % (target, item, count)

    nbt: List[str] = []
    if name:
        nbt.append("display:{Name:'{\"text\":\"%s\",\"italic\":false}'}" % name)
    if pairs:
        items = ",".join('{id:"%s",lvl:%d}' % (eid, lvl) for eid, lvl in pairs)
        nbt.append("Enchantments:[%s]" % items)
    if nbt:
        return "/give %s %s{%s} %d" % (target, item, ",".join(nbt), count)
    return "/give %s %s %d" % (target, item, count)


def _num(text: str, default: int = 0) -> int:
    try:
        return int(str(text).strip())
    except (TypeError, ValueError):
        return default


def parse_box(text: str) -> Optional[List[int]]:
    """把「x y z」或「x,y,z」解析成三个整数；不合规返回 None。"""
    raw = str(text or "").replace(",", " ").replace("，", " ").split()
    if len(raw) != 3:
        return None
    try:
        return [int(raw[0]), int(raw[1]), int(raw[2])]
    except (TypeError, ValueError):
        return None


def box_volume(a: Sequence[int], b: Sequence[int]) -> int:
    if len(a) < 3 or len(b) < 3:
        return 0
    dx = abs(int(b[0]) - int(a[0])) + 1
    dy = abs(int(b[1]) - int(a[1])) + 1
    dz = abs(int(b[2]) - int(a[2])) + 1
    return dx * dy * dz


def fill_command(p1: Sequence[int], p2: Sequence[int], block: str,
                 old_block: str = "", mode: str = "fill") -> str:
    """mode=fill → /fill（带 replace 过滤）；mode=replace → WorldEdit //replace。"""
    x1, y1, z1 = (int(v) for v in list(p1)[:3])
    x2, y2, z2 = (int(v) for v in list(p2)[:3])
    new = (block or "minecraft:stone").strip()
    old = (old_block or "").strip()
    if mode == "replace":
        # //replace <原方块> <新方块>；范围由你手里那把木斧选区决定
        if old:
            return "//replace %s %s" % (old, new)
        return "//replace %s" % new
    if old:
        return "/fill %d %d %d %d %d %d %s replace %s" % (x1, y1, z1, x2, y2, z2, new, old)
    return "/fill %d %d %d %d %d %d %s" % (x1, y1, z1, x2, y2, z2, new)


def fill_advice(volume: int, mode: str = "fill") -> Tuple[bool, str]:
    """返回 (能不能直接发, 提示文字)。"""
    if mode == "replace":
        return True, "WorldEdit 不限体积，但得先拿木斧选好区域"
    if volume > FILL_LIMIT:
        return False, "这块 %d 格，超过 /fill 一次 %d 格的上限——拆成几次填，或者换 //replace" % (
            volume, FILL_LIMIT)
    if volume > 20000:
        return True, "%d 格，离上限 %d 不远了，游戏会卡一下" % (volume, FILL_LIMIT)
    return True, "%d 格" % volume


def is_dangerous(cmd: str) -> Tuple[bool, str]:
    """自由输入的指令该不该先问一句。"""
    text = " " + (cmd or "").strip().lower() + " "
    if not text.strip().startswith("/"):
        # 不带斜杠的多半是聊天内容，不拦
        return False, ""
    for pre in DANGER_PREFIXES:
        if text.lstrip().startswith(pre):
            return True, "这条会真的改动世界 / 踢人 / 停服"
    # 传送只挪玩家位置，不动方块、不删东西，不用拦
    if " tp " in text:
        return False, ""
    for word in (" kill ", " clear ", " fill ", " setblock ", " stop "):
        if word in text:
            return True, "里面带 %s" % word.strip()
    return False, ""
