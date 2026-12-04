# -*- coding: utf-8 -*-
"""贴边回中自检：甩到边上不许跳，一直往外推才搬。

把 cursor_pos / virtual_rect / user32.SetCursorPos / _send 全换成假实现，
按近似 60 fps 喂 rel 帧，数「搬回正中」被触发的次数。
"""
import sys
import time

MOD = r"C:\Users\1\Desktop\游戏助手\mods\com.flint.yuanjing"
sys.path.insert(0, MOD)

import yj.inputwin as IW

W, H = 1920, 1080
cur = {"x": 0, "y": 0}
jumps = []            # 每次搬指针记一条 (x, y)
OK, NG = [], []


def check(name, cond, extra=""):
    (OK if cond else NG).append(name)
    print(("PASS  " if cond else "FAIL  ") + name + (("  " + extra) if extra else ""))


IW.cursor_pos = lambda: (cur["x"], cur["y"])
IW.virtual_rect = lambda: (0, 0, W, H)


class _FakeUser32:
    def SetCursorPos(self, x, y):
        cur["x"] = max(0, min(W - 1, int(x)))
        cur["y"] = max(0, min(H - 1, int(y)))
        jumps.append((cur["x"], cur["y"]))
        return 1


IW.user32 = _FakeUser32()


def fake_send(*events):
    """只认相对移动，1:1 落点并夹在屏幕内（模拟系统把指针顶死）。"""
    for ev in events:
        cur["x"] = max(0, min(W - 1, cur["x"] + ev.mi.dx))
        cur["y"] = max(0, min(H - 1, cur["y"] + ev.mi.dy))
    return True


IW._send = fake_send

inj = IW.InputInjector()


def reset(x, y):
    cur["x"], cur["y"] = x, y
    inj._rem_x = inj._rem_y = 0.0
    inj._edge_since = 0.0
    inj._edge_px = 0
    jumps.clear()


def feed(dx, dy, seconds):
    t0 = time.time()
    while time.time() - t0 < seconds:
        inj.move_rel(dx, dy, wrap=True)
        time.sleep(0.012)


# 1) 快手甩到右边：几帧内划到边就停，不许回中
reset(1500, 540)
for _ in range(3):
    inj.move_rel(300, 0, wrap=True)
check("甩一下到右边不回中", not jumps and cur["x"] >= W - 2, f"x={cur['x']} 搬了{len(jumps)}次")

# 2) 到边后接着往外推 0.6 秒（想继续转视角）→ 应当回中，且落在横向正中
reset(1500, 540)
feed(300, 0, 0.6)
横向正中 = [j for j in jumps if abs(j[0] - W // 2) <= 2]
check("一直往外推会回中", len(横向正中) >= 1, f"搬了{len(jumps)}次 {jumps[:3]}")

# 3) 只往下推到下边 → 纵向回中，横向原地不动
reset(1200, 900)
feed(0, 260, 0.6)
check("往下推只回纵向",
      all(abs(j[1] - H // 2) <= 2 and j[0] == 1200 for j in jumps) and len(jumps) >= 1,
      f"搬了{len(jumps)}次 {jumps[:3]}")

# 4) 屏幕中间正常拖：位置照常跟，一次都不许搬
reset(900, 500)
for i in range(20):
    inj.move_rel(40, 0, wrap=True)
    time.sleep(0.012)
check("中间拖动不回中", not jumps and cur["x"] == 900 + 40 * 20, f"x={cur['x']}")

# 5) 轻轻蹭到边就停（两帧，约 30 毫秒）→ 不搬
reset(1880, 540)
inj.move_rel(60, 0, wrap=True)
time.sleep(0.016)
inj.move_rel(60, 0, wrap=True)
check("蹭一下边不跳", not jumps and cur["x"] >= W - 2, f"x={cur['x']}")

# 6) 贴边但只是慢慢挪（每帧 4 px，约 330 px/s，0.5 秒攒不到 200）→ 不搬
reset(1919, 540)
feed(4, 0, 0.5)
check("贴边慢挪不搬", not jumps, f"搬了{len(jumps)}次 累计={inj._edge_px}")

# 7) 回中之后位移照常生效（人停手前的最后一帧不会白丢）
reset(1500, 540)
feed(300, 0, 0.6)
x_center = cur["x"]
before = len(jumps)
inj.move_rel(50, 0, wrap=True)
check("回中后位移继续有效",
      len(jumps) == before and cur["x"] == min(W - 1, x_center + 50), f"x={cur['x']}")

print()
print(f"{len(OK)} 通过，{len(NG)} 失败")
if NG:
    print("失败项：" + "、".join(NG))
    sys.exit(1)
