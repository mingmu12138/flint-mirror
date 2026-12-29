"""节日与季节壁纸：判定今天该用哪张，以及改、还原 Windows 桌面壁纸。

两件事分开：
- 「软件窗口内的壁纸」由主窗口自己决定显示哪张，这里只负责挑图；
- 「电脑桌面壁纸」是改系统设置，只在用户显式打开时才动，关掉会还原原图。

节日按农历和节气算，表在 core/holidays.py，覆盖 2025-2045；
超出范围就只按季节走，不报错。
"""

from __future__ import annotations

import ctypes
import datetime as dt
import logging
from pathlib import Path
from typing import Optional, Tuple

from .store import app_dir

log = logging.getLogger("gamehub")

DIR_NAME = "wallpapers"
DEFAULT_KEY = "default"

# 主题 → 文件名。winter 专门指向雪景那张，冬至当天也用它。
FILES = {
    "default": "00_default.jpg",
    "chunjie": "01_chunjie.jpg",
    "yuanxiao": "02_yuanxiao.jpg",
    "qingming": "03_qingming.jpg",
    "duanwu": "04_duanwu.jpg",
    "qixi": "05_qixi.jpg",
    "zhongqiu": "06_zhongqiu.jpg",
    "guoqing": "07_guoqing.jpg",
    "chongyang": "08_chongyang.jpg",
    "dongzhi": "09_dongzhi.jpg",
    "spring": "10_spring.jpg",
    "summer": "11_summer.jpg",
    "autumn": "12_autumn.jpg",
    "winter": "09_dongzhi.jpg",
}

# 十二生肖图：鼠开始按顺序排，索引 = (年份 - 4) % 12
ZODIAC_FILES = [
    "zodiac_01_rat.jpg",
    "zodiac_02_ox.jpg",
    "zodiac_03_tiger.jpg",
    "zodiac_04_rabbit.jpg",
    "zodiac_05_dragon.jpg",
    "zodiac_06_snake.jpg",
    "zodiac_07_horse.jpg",
    "zodiac_08_goat.jpg",
    "zodiac_09_monkey.jpg",
    "zodiac_10_rooster.jpg",
    "zodiac_11_dog.jpg",
    "zodiac_12_pig.jpg",
]
ZODIAC_NAMES = ["鼠", "牛", "虎", "兔", "龙", "蛇", "马", "羊", "猴", "鸡", "狗", "猪"]

# 节日：键、称呼、日期来源、提前几天开始、节日后还留几天
# 日期来源写法：lunar:键 / term:键 / fixed:月-日
FESTIVALS = [
    ("chunjie", "春节", "lunar:chunjie", 3, 4),      # 除夕前 3 天起，到正月初五
    ("yuanxiao", "元宵节", "lunar:yuanxiao", 1, 0),
    ("qingming", "清明", "term:qingming", 1, 1),
    ("duanwu", "端午", "lunar:duanwu", 1, 0),
    ("qixi", "七夕", "lunar:qixi", 1, 0),
    ("zhongqiu", "中秋", "lunar:zhongqiu", 2, 0),
    ("guoqing", "国庆", "fixed:10-01", 1, 6),        # 9/30 到 10/7
    ("chongyang", "重阳", "lunar:chongyang", 0, 0),
    ("dongzhi", "冬至", "term:dongzhi", 1, 1),
]

# 季节：起始月、结束月（跨年的写两段）、键、称呼
SEASONS = [
    ((3, 5), "spring", "春天"),
    ((6, 8), "summer", "夏天"),
    ((9, 11), "autumn", "秋天"),
    ((12, 12), "winter", "冬天"),
    ((1, 2), "winter", "冬天"),
]


def wall_dir() -> Optional[Path]:
    """壁纸目录。打包后在 _internal\\assets\\wallpapers。"""
    for base in (app_dir(), Path(__file__).resolve().parent.parent):
        cand = base / "assets" / DIR_NAME
        if cand.is_dir():
            return cand
    return None


def zodiac_index(year: Optional[int] = None) -> int:
    year = year or dt.date.today().year
    return (year - 4) % 12


def zodiac_name(year: Optional[int] = None) -> str:
    return ZODIAC_NAMES[zodiac_index(year)]


def zodiac_file(year: Optional[int] = None) -> Optional[Path]:
    """当年生肖那张图，缺图返回 None。"""
    d = wall_dir()
    if d is None:
        return None
    p = d / ZODIAC_FILES[zodiac_index(year)]
    return p if p.is_file() else None


def file_for(key: str, day: Optional[dt.date] = None) -> Optional[Path]:
    """主题键 → 图片路径。春节那一档用当年生肖的图，缺图就回退到春节通用图。"""
    d = wall_dir()
    if d is None:
        return None
    if key == "chunjie":
        z = zodiac_file((day or dt.date.today()).year)
        if z is not None:
            return z
    name = FILES.get(key) or FILES[DEFAULT_KEY]
    p = d / name
    if p.is_file():
        return p
    alt = d / FILES[DEFAULT_KEY]
    return alt if alt.is_file() else None


def _from_table(src: str, year: int) -> Optional[dt.date]:
    from . import holidays

    kind, _, key = src.partition(":")
    if kind == "fixed":
        m, _, d = key.partition("-")
        try:
            return dt.date(year, int(m), int(d))
        except ValueError:
            return None
    table = holidays.LUNAR if kind == "lunar" else holidays.SOLAR_TERM
    row = table.get(year)
    if not row or key not in row:
        return None
    m, d = row[key]
    try:
        return dt.date(year, m, d)
    except ValueError:
        return None


def pick(day: Optional[dt.date] = None) -> Tuple[str, str]:
    """今天该用哪张：返回 (键, 称呼)。节日优先，其次季节，最后默认星空。"""
    day = day or dt.date.today()
    for key, name, src, pre, post in FESTIVALS:
        for year in (day.year, day.year - 1):
            # 春节这类跨年的节日，用前一年的表也算一遍
            d = _from_table(src, year)
            if d is None:
                continue
            if d - dt.timedelta(days=pre) <= day <= d + dt.timedelta(days=post):
                if key == "chunjie":
                    return key, f"春节 · {zodiac_name(day.year)}年"
                return key, name
    for (m0, m1), key, name in SEASONS:
        if m0 <= day.month <= m1:
            return key, name
    return DEFAULT_KEY, "星空"


# ---------------- 电脑桌面壁纸 ----------------

SPI_SETDESKWALLPAPER = 20
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDCHANGE = 0x02


def _reg() -> Tuple[object, object]:
    import winreg

    return winreg, winreg.HKEY_CURRENT_USER


def current_desktop() -> str:
    """读当前桌面壁纸路径，读不到给空串。"""
    try:
        winreg, hive = _reg()
        with winreg.OpenKey(hive, r"Control Panel\Desktop") as k:
            v, _ = winreg.QueryValueEx(k, "Wallpaper")
            return str(v or "")
    except OSError:
        return ""


def _style_fill() -> None:
    """壁纸铺法设成「填充」，不然 16:9 的图在不同比例的屏上会被拉变形。"""
    try:
        winreg, hive = _reg()
        with winreg.OpenKey(hive, r"Control Panel\Desktop", 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "WallpaperStyle", 0, winreg.REG_SZ, "10")
            winreg.SetValueEx(k, "TileWallpaper", 0, winreg.REG_SZ, "0")
    except OSError as exc:  # noqa: BLE001
        log.warning("壁纸铺法没设上：%s", exc)


def set_desktop(path: Optional[Path]) -> bool:
    """把桌面壁纸换成这张图。失败返回 False，调用方自己决定要不要提示。"""
    if path is None:
        return False
    try:
        if not Path(path).is_file():
            return False
        _style_fill()
        flags = SPIF_UPDATEINIFILE | SPIF_SENDCHANGE
        ok = ctypes.windll.user32.SystemParametersInfoW(
            SPI_SETDESKWALLPAPER, 0, str(path), flags
        )
        return bool(ok)
    except Exception as exc:  # noqa: BLE001
        log.warning("桌面壁纸没换成（%s）：%s", path, exc)
        return False
