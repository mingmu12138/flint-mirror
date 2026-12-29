# -*- utf-8 -*-
"""壁纸轮换自检：不建窗口、不动桌面，只对判定层和素材完整性做检查。

跑法：.venv313\\Scripts\\python.exe -X utf8 自检_壁纸轮换.py
"""
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import wallpaper as wp  # noqa: E402

ok = 0
bad = []


def check(name, cond, extra=""):
    global ok
    if cond:
        ok += 1
        print(f"[PASS] {name} {extra}")
    else:
        bad.append(name)
        print(f"[FAIL] {name} {extra}")


# 1. 素材完整性：13 张主题 + 12 张生肖
d = wp.wall_dir()
check("壁纸目录存在", d is not None, str(d))
missing = [n for n in set(wp.FILES.values()) | set(wp.ZODIAC_FILES) if not (d / n).is_file()]
check("23 张图齐全", not missing, f"缺 {missing}" if missing else "13 主题 + 12 生肖")

# 2. 每个主题都能取到图
for key in wp.FILES:
    p = wp.file_for(key, dt.date(2026, 7, 15))
    check(f"主题取图 {key}", p is not None and p.is_file(), p.name if p else "None")

# 3. 2025-2045 春节当天：图必须是当年生肖，且称呼带生肖
zok = 0
for y in range(2025, 2046):
    row = __import__("core.holidays", fromlist=["LUNAR"]).LUNAR.get(y)
    if not row:
        continue
    m, dd = row["chunjie"]
    day = dt.date(y, m, dd)
    key, label = wp.pick(day)
    p = wp.file_for(key, day)
    want = wp.ZODIAC_FILES[(y - 4) % 12]
    if key == "chunjie" and p is not None and p.name == want and wp.zodiac_name(y) in label:
        zok += 1
    else:
        bad.append(f"春节 {y}")
        print(f"[FAIL] 春节 {y} → {key} / {label} / {p.name if p else None}，应为 {want}")
check("2025-2045 春节选对生肖", zok >= 20, f"{zok} 年")

# 4. 全年逐日不报错，且节日都能命中
seen = {}
day = dt.date(2026, 1, 1)
while day.year == 2026:
    key, _ = wp.pick(day)
    seen[key] = seen.get(key, 0) + 1
    p = wp.file_for(key, day)
    if p is None:
        bad.append(str(day))
    day += dt.timedelta(days=1)
check("2026 全年逐日有图", not [b for b in bad if b.startswith("2026-")])
fest = [k for k, _, _, _, _ in wp.FESTIVALS]
check("2026 九个节日全命中", all(k in seen for k in fest), str({k: seen.get(k, 0) for k in fest}))
check("2026 三季都有", all(k in seen for k in ("spring", "summer", "autumn")),
      str({k: seen.get(k, 0) for k in ("spring", "summer", "autumn")}))

# 5. 春节窗口边界
check("春节前 4 天不算", wp.pick(dt.date(2026, 2, 13))[0] != "chunjie", wp.pick(dt.date(2026, 2, 13))[0])
check("春节前 3 天算", wp.pick(dt.date(2026, 2, 14))[0] == "chunjie")
check("正月初五仍算", wp.pick(dt.date(2026, 2, 21))[0] == "chunjie")
check("正月初六结束", wp.pick(dt.date(2026, 2, 22))[0] != "chunjie", wp.pick(dt.date(2026, 2, 22))[0])

# 6. 表外年份不崩
check("2049 年不崩", wp.pick(dt.date(2049, 3, 3))[0] in wp.FILES)
check("2019 年不崩", wp.pick(dt.date(2019, 8, 1))[0] in wp.FILES)

print()
if bad:
    print(f"失败 {len(bad)} 项：{bad}")
    sys.exit(1)
print(f"全部通过（{ok} 项）")
