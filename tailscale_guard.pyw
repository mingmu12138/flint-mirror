# -*- coding: utf-8 -*-
"""Tailscale 看门狗：掉线自动拉回来。

远镜的外网全靠 Tailscale。它会在网络切换、休眠唤醒、版本升级之后
自己变成 Stopped —— 电脑这边看着一切正常，手机那头却一直连不上，
最容易白查一晚上。

每 60 秒看一次后端状态，Stopped 就 up 回来。
不想让它管，在同目录放一个 no_ts_guard 空文件即可。

日志：D:\\燧镜\\mods_data\\com.flint.yuanjing\\ts_guard.log
"""
import json
import os
import subprocess
import time
from pathlib import Path

TS = Path(r"C:\Program Files\Tailscale\tailscale.exe")
DATA = Path(r"D:\燧镜\mods_data\com.flint.yuanjing")
LOG = DATA / "ts_guard.log"
FLAG = DATA / "no_ts_guard"
INTERVAL = 60

_CREATE_NO_WINDOW = 0x08000000


def log(msg: str) -> None:
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:  # noqa: BLE001
        pass


def run(args, timeout=120):
    return subprocess.run(
        [str(TS)] + args,
        capture_output=True,
        text=True,
        timeout=timeout,
        creationflags=_CREATE_NO_WINDOW,
    )


def backend_state() -> str:
    try:
        r = run(["status", "--json"], timeout=25)
        return json.loads(r.stdout or "{}").get("BackendState", "?")
    except Exception as e:  # noqa: BLE001
        return "error:" + type(e).__name__


_LOCK = None


def single_instance() -> bool:
    """只允许一份在跑，否则多份同时 up 会互相打断。"""
    global _LOCK
    import socket

    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", 47615))
        s.listen(1)
        _LOCK = s
        return True
    except OSError:
        try:
            s.close()
        except Exception:  # noqa: BLE001
            pass
        return False


def main() -> None:
    if not TS.exists():
        log("找不到 tailscale.exe，退出")
        return
    if not single_instance():
        log("已有一份在看守，本份退出")
        return
    log("看门狗启动")
    last = None
    while True:
        try:
            if FLAG.exists():
                time.sleep(INTERVAL)
                continue
            st = backend_state()
            if st != last:
                log("状态：" + st)
                last = st
            if st == "Stopped":
                log("掉了，尝试 up")
                try:
                    r = run(["up"], timeout=180)
                    after = backend_state()
                    log("up 之后：" + after + ("  " + (r.stderr or "").strip()[:200] if r.returncode else ""))
                    last = after
                except Exception as e:  # noqa: BLE001
                    log("up 失败：" + repr(e))
            elif st == "NeedsLogin":
                log("需要重新登录 Tailscale，看门狗管不了，请手动打开客户端")
        except Exception as e:  # noqa: BLE001
            log("异常：" + repr(e))
        time.sleep(INTERVAL)


if __name__ == "__main__":
    os.chdir(str(DATA)) if DATA.exists() else None
    main()
