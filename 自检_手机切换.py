# -*- coding: utf-8 -*-
"""自检：手机端 1.0.19 的外网探活与断网自动切换。

检查对象是源码关键字与数值，不启动 Android 运行时。
"""
import glob
import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, "_android", "app", "src", "com", "flint", "phone")
YJ = os.path.join(SRC, "YuanJingActivity.java")
MA = os.path.join(SRC, "MainActivity.java")
MF = os.path.join(ROOT, "_android", "app", "AndroidManifest.xml")

ok = 0
bad = []


def read(p):
    with io.open(p, "r", encoding="utf-8", errors="replace") as f:
        return f.read()


def check(name, cond, detail=""):
    global ok
    if cond:
        ok += 1
        print("[OK]   " + name)
    else:
        bad.append(name + ("  → " + detail if detail else ""))
        print("[FAIL] " + name + ("  → " + detail if detail else ""))


yj = read(YJ)
ma = read(MA)
mf = read(MF)


def num(text, key):
    m = re.search(r"\b" + key + r"\s*=\s*(\d+)", text)
    return int(m.group(1)) if m else -1


# ---------------- 远镜探活 ----------------
wan = num(yj, "PROBE_WAN_MS")
check("外网探活 ≥ 6000ms（原来 2500ms 必超）", wan >= 6000, "PROBE_WAN_MS=%d" % wan)

retry = num(yj, "PROBE_WAN_RETRY_MS")
check("外网失败后有一次重试且 ≥ 2000ms", retry >= 2000, "PROBE_WAN_RETRY_MS=%d" % retry)

lan = num(yj, "PROBE_LAN_MS")
check("局域网探活仍在 1200ms 量级", 500 <= lan <= 2000, "PROBE_LAN_MS=%d" % lan)

check("探活前判断是否在 WiFi 上", "isOnWifi()" in yj and "private boolean isOnWifi" in yj)
check("不在 WiFi 就跳过局域网探活", re.search(r"if\s*\(\s*wifi\s*&&\s*uLan", yj) is not None)
check("外网探活失败会再试一次", re.search(r"probe\(uWan,\s*PROBE_WAN_MS\)[\s\S]{0,200}PROBE_WAN_RETRY_MS", yj) is not None)
check("状态文案不再写死「1.2 秒不通再走外网」", "1.2 秒不通再走外网" not in yj)
check("已 import ConnectivityManager / NetworkInfo",
      "import android.net.ConnectivityManager;" in yj and "import android.net.NetworkInfo;" in yj)

# ---------------- 断网自动切换 ----------------
check("注册了系统网络变化回调", "registerNetworkCallback" in ma)
check("销毁时注销回调", "unregisterNetworkCallback" in ma)
check("onDestroy 调 stopNetWatch", re.search(r"onDestroy\(\)\s*\{[\s\S]{0,400}stopNetWatch\(\)", ma) is not None)
check("onCreate 调 startNetWatch", re.search(r"onCreate\(Bundle[\s\S]{0,900}startNetWatch\(\)", ma) is not None)
check("网络变化后延迟再选路（避开刚切换的瞬间）", "postDelayed" in ma and "maybeSwitchAddr()" in ma)

# backToConnect 不能再把 base 抹掉，否则下次打开不自动连
m = re.search(r"private void backToConnect\(\)\s*\{([\s\S]*?)\n    \}", ma)
body = m.group(1) if m else ""
check("backToConnect 保留 base（不再 remove）", 'remove("base")' not in body, "仍会清掉 base")
check("backToConnect 会自动重连", "autoConnect(" in body, "没有自动重连")
check("backToConnect 有重连防抖", "retrying" in body, "没有 retrying 保护")

check("连接页地址框预填上次地址", "lastAddr" in ma and "edUrl.setText(" in ma)
check("连接页说明提到外网/Tailscale", "Tailscale" in ma)

# ---------------- 版本 ----------------
vc = re.search(r'android:versionCode="(\d+)"', mf)
vn = re.search(r'android:versionName="([\d.]+)"', mf)
check("versionCode = 26", vc is not None and vc.group(1) == "26", vc.group(1) if vc else "缺")
check("versionName = 1.0.25", vn is not None and vn.group(1) == "1.0.25", vn.group(1) if vn else "缺")

apks = sorted(glob.glob(os.path.join(ROOT, "燧镜手机版_v*.apk")))
check("APK 已产出", bool(apks), apks[-1] if apks else "缺")

print("")
print("通过 %d 项，失败 %d 项" % (ok, len(bad)))
if bad:
    for b in bad:
        print("  - " + b)
    sys.exit(1)
