# -*- coding: utf-8 -*-
"""燧镜宣传片 v3：真实录屏 + 手机端 + 快节奏剪辑（1080x1920 / 30fps / 约 33 秒）"""
import os, sys, math, subprocess
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = r"C:\Users\1\Desktop\游戏助手\宣传片\v3"
FRAMES = os.path.join(ROOT, "frames")
SHOTS = os.path.join(ROOT, "shots")
OUT = r"C:\Users\1\Desktop\游戏助手\宣传片\燧镜宣传片_v3.mp4"
BGM = os.path.join(ROOT, "bgm.wav")
FF = r"D:\燧镜\mods_data\com.flint.platform_video\bin\ffmpeg.exe"

W, H, FPS = 1080, 1920, 30
REG = r"C:\Windows\Fonts\msyh.ttc"
BOLD = r"C:\Windows\Fonts\msyhbd.ttc"

INK = (14, 26, 46)
MID = (104, 120, 140)
BLUE = (18, 92, 235)
SKY = (86, 152, 255)
WHITE = (255, 255, 255)

_fc = {}
def font(size, bold=False):
    k = (size, bold)
    if k not in _fc:
        _fc[k] = ImageFont.truetype(BOLD if bold else REG, size)
    return _fc[k]

def tw(d, s, f):
    return d.textbbox((0, 0), s, font=f)[2]

def ease_out(t):
    t = min(max(t, 0.0), 1.0)
    return 1 - (1 - t) ** 3

def ease_io(t):
    t = min(max(t, 0.0), 1.0)
    return 0.5 - 0.5 * math.cos(math.pi * t)

# ---------------- 背景 ----------------
_base = None
_glow = None

def build_bg():
    global _base, _glow
    img = Image.new("RGB", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    for y in range(H):
        k = (y / H) ** 1.1
        d.line([(0, y), (W, y)], fill=(int(255 - 22 * k), int(255 - 14 * k), 255))
    _base = img

    small = 128
    m = Image.new("L", (small, small), 0)
    px = m.load()
    half = small / 2
    for y in range(small):
        for x in range(small):
            dx = (x - half) / half
            dy = (y - half) / half
            dd = math.sqrt(dx * dx + dy * dy)
            if dd < 1:
                b = (1 - dd) ** 2.2
                e = 1.0 if dd <= 0.90 else max(0.0, 1 - (dd - 0.90) / 0.10)
                px[x, y] = int(255 * b * e)
    m = m.resize((1100, 1100), Image.BICUBIC).filter(ImageFilter.GaussianBlur(120))
    glow = Image.new("RGB", (1100, 1100), (216, 231, 255)).convert("RGBA")
    glow.putalpha(m)
    _glow = glow

def bg(glow=0.55, cx=540, cy=860):
    img = _base.convert("RGBA")
    g = _glow.copy()
    a = min(max(glow, 0.0), 1.0) * 0.8
    g.putalpha(g.getchannel("A").point(lambda v: int(v * a)))
    img.alpha_composite(g, (cx - 550, cy - 550))
    return img

# ---------------- 卡片：录屏 ----------------
def rec_frame(seg, idx):
    n = len(SEG_FILES[seg])
    i = min(max(idx, 0), n - 1)
    p = os.path.join(FRAMES, SEG_FILES[seg][i])
    return Image.open(p).convert("RGB")

def cardify(img, width, radius=26, pad=14, blur_boxes=None):
    w = width
    h = int(img.height * w / img.width)
    im = img.resize((w, h), Image.LANCZOS)
    if blur_boxes:
        for bx in blur_boxes:
            x0, y0, x1, y1 = [int(bx[k] * (w if k % 2 == 0 else h)) for k in range(4)]
            x0, y0 = max(0, x0), max(0, y0)
            x1, y1 = min(w, x1), min(h, y1)
            if x1 > x0 and y1 > y0:
                im.paste(im.crop((x0, y0, x1, y1)).filter(ImageFilter.GaussianBlur(14)), (x0, y0))
    canvas = Image.new("RGBA", (w + pad * 2 + 20, h + pad * 2 + 20), (0, 0, 0, 0))
    sh = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([pad + 6, pad + 16, pad + w + 6, pad + h + 24],
                                         radius=radius + 6, fill=(40, 92, 168, 110))
    sh = sh.filter(ImageFilter.GaussianBlur(22))
    canvas.paste(sh, (0, 0))
    ImageDraw.Draw(canvas).rounded_rectangle([pad - 4, pad - 4, pad + w + 4, pad + h + 4],
                                             radius=radius + 8, fill=(255, 255, 255, 250))
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=radius, fill=255)
    canvas.paste(im, (pad, pad), mask)
    return canvas

# ---------------- 手机外框 ----------------
def phone(img, sw=520, zoom=1.0, gx=0.0, gy=0.0, hl=None):
    sh = int(sw * img.height / img.width)
    screen = img.resize((sw, sh), Image.LANCZOS)
    bez = 16
    fw, fh = sw + bez * 2, sh + bez * 2
    frame = Image.new("RGBA", (fw, fh), (0, 0, 0, 0))
    d = ImageDraw.Draw(frame)
    d.rounded_rectangle([0, 0, fw - 1, fh - 1], radius=62, fill=(226, 233, 243, 255))
    d.rounded_rectangle([3, 3, fw - 4, fh - 4], radius=59, fill=(28, 33, 43, 255))
    # 刘海胶囊
    cw2, ch2 = int(sw * 0.30), 26
    d.rounded_rectangle([fw / 2 - cw2 / 2, 3 + 12, fw / 2 + cw2 / 2, 3 + 12 + ch2], radius=13, fill=(10, 12, 16, 255))
    # 侧键
    d.rounded_rectangle([fw - 1, int(fh * 0.22), fw + 3, int(fh * 0.34)], radius=3, fill=(200, 208, 220, 255))
    d.rounded_rectangle([-3, int(fh * 0.18), 1, int(fh * 0.28)], radius=3, fill=(200, 208, 220, 255))
    m = Image.new("L", (sw, sh), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, sw - 1, sh - 1], radius=46, fill=255)
    frame.paste(screen, (bez, bez), m)
    if hl is not None:
        band = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        bd = ImageDraw.Draw(band)
        gwd = 240
        x0 = int(-gwd + (sw + gwd * 2) * hl)
        for i in range(gwd):
            aa = int(58 * math.sin(math.pi * i / gwd))
            bd.line([(x0 + i, 0), (x0 + i + 200, sh)], fill=(255, 255, 255, aa))
        band = band.filter(ImageFilter.GaussianBlur(18))
        frame.paste(band, (bez, bez), Image.composite(band.getchannel("A"), Image.new("L", (sw, sh), 0), m))
    if zoom != 1.0:
        nw, nh = int(fw * zoom), int(fh * zoom)
        frame = frame.resize((nw, nh), Image.LANCZOS)
    if gx or gy:
        frame = ImageChops_offset(frame, int(gx), int(gy))
    return frame

def ImageChops_offset(img, dx, dy):
    out = Image.new("RGBA", img.size, (0, 0, 0, 0))
    out.paste(img, (dx, dy))
    return out

# ---------------- 文案 ----------------
SEG_FILES = {}
for tag in ("a", "b", "c", "d", "e"):
    SEG_FILES[tag] = sorted(f for f in os.listdir(FRAMES) if f.startswith(tag + "_"))

SCENES = [
    ("intro", 1.9, None),
    ("rec", 4.0, "a"),
    ("phone", 3.0, "p1"),
    ("rec", 3.4, "b"),
    ("home", 1.8, "home"),
    ("phone", 2.6, "p2"),
    ("rec", 2.2, "c"),
    ("rec", 3.0, "d"),
    ("phone", 2.4, "p3"),
    ("rec", 2.2, "e"),
    ("shot", 2.2, "epic"),
    ("phone", 2.2, "p5"),
    ("outro", 2.4, None),
]

TITLE = {
    "a": "分辨率，一键切",
    "b": "反作弊 · 准星 · 电源",
    "c": "模组，接口开放",
    "d": "一个播放器，四个平台",
    "e": "本地 Steam 库",
}
SUB = {
    "a": "1080p ↔ 1600×900，游戏里不用退出来改",
    "b": "内置小工具，随手就开 · 不注入、不改游戏文件",
    "c": "内置两个先能用 · 第三方 .sjmod 拖进来就装",
    "d": "网易云 · QQ · 酷狗 · 酷我",
    "e": "装了就能点启动，不用翻文件夹",
}
PHONE_TITLE = {
    "p1": "手机也能看电脑",
    "p2": "三角洲情报",
    "p3": "文件，直接互传",
    "p5": "外观也能换",
}
PHONE_SUB = {
    "p1": "CPU、内存、显卡温度 · 手机直接控电脑音乐",
    "p2": "今日密码、子弹价格、假账榜，一屏看完",
    "p3": "同一个 WiFi，手机电脑互传，不走公网",
    "p5": "深色 / 浅色 / 液态玻璃",
}

TOTAL = sum(s[1] for s in SCENES)


def fit_title(d, s, size=54, maxw=980):
    f = font(size, True)
    while tw(d, s, f) > maxw and size > 30:
        size -= 2
        f = font(size, True)
    return f, size


def draw_head(frame, title, sub, alpha):
    d = ImageDraw.Draw(frame)
    f, _ = fit_title(d, title)
    a1 = int(255 * alpha)
    d.text(((W - tw(d, title, f)) / 2, 205), title, font=f, fill=(INK[0], INK[1], INK[2], a1))
    f2 = font(28)
    a2 = int(215 * alpha)
    d.text(((W - tw(d, sub, f2)) / 2, 1642), sub, font=f2, fill=(MID[0], MID[1], MID[2], a2))


def main():
    build_bg()
    proc = subprocess.Popen([FF, "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                             "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "medium",
                             "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                             OUT.replace(".mp4", "_silent.mp4")],
                            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    fi = 0
    for name, dur, key in SCENES:
        n = int(dur * FPS)
        for i in range(n):
            p = i / max(n - 1, 1)
            frame = bg(0.42 + 0.1 * math.sin(p * math.pi))

            if name == "intro":
                d = ImageDraw.Draw(frame)
                a = int(255 * min(1.0, max(0, (p - 0.04) / 0.3)))
                f = font(112, True)
                s1 = "燧 镜"
                d.text(((W - tw(d, s1, f)) / 2, 830), s1, font=f, fill=(INK[0], INK[1], INK[2], a))
                f2 = font(22)
                s2 = "F L I N T   M I R R O R"
                a2 = int(190 * min(1.0, max(0, (p - 0.22) / 0.3)))
                d.text(((W - tw(d, s2, f2)) / 2, 975), s2, font=f2, fill=(BLUE[0], BLUE[1], BLUE[2], a2))
                f3 = font(28)
                s3 = "给 Windows 玩家的一块控制台"
                a3 = int(210 * min(1.0, max(0, (p - 0.35) / 0.3)))
                d.text(((W - tw(d, s3, f3)) / 2, 1060), s3, font=f3, fill=(MID[0], MID[1], MID[2], a3))

            elif name == "rec":
                src = rec_frame(key, int(p * (len(SEG_FILES[key]) - 1)))
                blur = None
                cw = 860
                if key == "e":
                    blur = [(0.0, 0.16, 0.34, 0.27), (0.66, 0.16, 1.0, 0.27)]
                    cw = 820
                if key == "b":
                    cw = 860
                if key == "d":
                    src = src.crop((0, 46, 800, 780))
                card = cardify(src, cw, blur_boxes=blur)
                z = 1.0 + 0.035 * ease_out(p * 1.6)
                nw, nh = int(card.width * z), int(card.height * z)
                card = card.resize((nw, nh), Image.LANCZOS)
                x = (W - nw) // 2
                y = (H - nh) // 2 - 40
                a = ease_out((p) / 0.25)
                y += int((1 - a) * 26)
                frame.paste(card, (x, y), card)
                draw_head(frame, TITLE[key], SUB[key], min(1.0, p / 0.18))

            elif name == "phone":
                src = Image.open(os.path.join(SHOTS, key + ".png")).convert("RGB")
                z = 1.02 + 0.06 * ease_io(p)
                hl = (p * 1.2) if 0.05 < p < 0.75 else None
                ph = phone(src, 540, zoom=z, hl=hl)
                x = (W - ph.width) // 2
                a = ease_out(p / 0.28)
                y = 316 + int((1 - a) * 30)
                frame.paste(ph, (x, y), ph)
                draw_head(frame, PHONE_TITLE[key], PHONE_SUB[key], min(1.0, p / 0.18))

            elif name == "home":
                src = Image.open(os.path.join(SHOTS, "08_home.png")).convert("RGB")
                card = cardify(src, 820)
                z = 1.02 + 0.03 * p
                nw, nh = int(card.width * z), int(card.height * z)
                card = card.resize((nw, nh), Image.LANCZOS)
                px, py = (W - nw) // 2, (H - nh) // 2 - 40
                frame.paste(card, (px, py), card)
                # 游戏模式按钮高亮：home 图 800x780 内坐标 (0.712,0.078)-(0.820,0.128)
                iw, ih = 820 * z, 800 * z
                bx0 = px + 14 * z + 0.700 * iw
                by0 = py + 14 * z + 0.070 * ih
                bx1 = px + 14 * z + 0.832 * iw
                by1 = py + 14 * z + 0.136 * ih
                d2 = ImageDraw.Draw(frame)
                pulse = 0.55 + 0.45 * abs(math.sin(p * math.pi * 2.6))
                al = int(200 * min(1.0, p / 0.2) * pulse)
                d2.rounded_rectangle([bx0 - 8, by0 - 8, bx1 + 8, by1 + 8], radius=16,
                                     outline=(30, 120, 255, al), width=5)
                f4 = font(22, True)
                txt = "游戏模式"
                twd = tw(d2, txt, f4)
                ty = by1 + 26
                d2.rounded_rectangle([(bx0 + bx1) / 2 - twd / 2 - 16, ty, (bx0 + bx1) / 2 + twd / 2 + 16, ty + 44],
                                     radius=22, fill=(18, 92, 235, int(235 * min(1.0, p / 0.2))))
                d2.text(((bx0 + bx1) / 2 - twd / 2, ty + 7), txt, font=f4,
                        fill=(255, 255, 255, int(255 * min(1.0, p / 0.2))))
                draw_head(frame, "独立游戏模式", "点一下：壁纸收起 · 采集降频 · 电源拉满", min(1.0, p / 0.18))

            elif name == "shot":
                src = Image.open(os.path.join(SHOTS, "09_epic.png")).convert("RGB")
                card = cardify(src, 820)
                z = 1.0 + 0.03 * p
                nw, nh = int(card.width * z), int(card.height * z)
                card = card.resize((nw, nh), Image.LANCZOS)
                frame.paste(card, ((W - nw) // 2, (H - nh) // 2 - 60), card)
                draw_head(frame, "Epic 喜加一", "本周免费一屏看完 · 点按钮自己领", min(1.0, p / 0.18))

            else:  # outro
                d = ImageDraw.Draw(frame)
                a = int(255 * min(1.0, p * 3.4))
                f = font(112, True)
                s1 = "燧 镜"
                d.text(((W - tw(d, s1, f)) / 2, 830), s1, font=f, fill=(INK[0], INK[1], INK[2], a))
                f2 = font(30)
                s2 = "开源 · 免费 · 自带模组"
                a2 = int(220 * min(1.0, max(0, (p - 0.25) / 0.3)))
                d.text(((W - tw(d, s2, f2)) / 2, 985), s2, font=f2, fill=(MID[0], MID[1], MID[2], a2))
                f3 = font(24)
                s3 = "github.com/mingmu12138/flint-mirror"
                a3 = int(210 * min(1.0, max(0, (p - 0.4) / 0.3)))
                d.text(((W - tw(d, s3, f3)) / 2, 1045), s3, font=f3, fill=(BLUE[0], BLUE[1], BLUE[2], a3))

            # 快切白闪
            fl = 1.0
            if i < 2:
                fl = i / 2
            if i > n - 3:
                fl = (n - 1 - i) / 2
            if fl < 1.0:
                frame = Image.blend(Image.new("RGBA", (W, H), (255, 255, 255, 255)), frame, fl * 0.75)

            proc.stdin.write(frame.convert("RGB").tobytes())
            fi += 1
            if fi % 300 == 0:
                print("frame", fi, flush=True)

    proc.stdin.close()
    proc.wait()
    print("silent ok")

    silent = OUT.replace(".mp4", "_silent.mp4")
    subprocess.run([FF, "-y", "-i", silent, "-i", BGM, "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                    "-af", f"volume=0.75,afade=t=in:st=0:d=0.8,afade=t=out:st={TOTAL - 1.8}:d=1.8",
                    "-shortest", "-movflags", "+faststart", OUT], check=True)
    print("final", OUT, round(os.path.getsize(OUT) / 1048576, 2), "MB")


if __name__ == "__main__":
    main()
