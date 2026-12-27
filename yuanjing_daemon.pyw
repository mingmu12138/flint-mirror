# -*- coding: utf-8 -*-
"""远镜常驻服务：不开燧镜窗口，手机也能连上 8088。

燧镜自己的远镜只在你进「模组」页、点过「启用远镜」之后才起服务，
窗口一关就没了 —— 手机那头永远是一扇关着的门。

这个脚本把同一套服务（同一份 settings.json，所以连接码和 token 完全一样，
证书也存在同一个目录里）挂在后台常驻，开机自启。
燧镜里那个模组起来时会先探 8088，发现已经有人就直接用这一个。

日志：D:\\燧镜\\mods_data\\com.flint.yuanjing\\daemon.log
"""
import os
import sys
import time
import socket
import traceback
from pathlib import Path

APP_DIR = Path(r"D:\燧镜")
MOD_DIR = APP_DIR / "mods" / "_builtin" / "com.flint.yuanjing"
DATA_DIR = APP_DIR / "mods_data" / "com.flint.yuanjing"
LOG = DATA_DIR / "daemon.log"
PORT = 8088

os.environ["YJ_RES"] = str(MOD_DIR / "assets")
os.environ["YJ_DATA"] = str(DATA_DIR)
os.environ["YJ_HOST_DIR"] = str(APP_DIR)


def log(msg: str) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:  # noqa: BLE001
        pass


def port_taken(port: int = PORT) -> bool:
    s = None
    try:
        s = socket.create_connection(("127.0.0.1", port), timeout=1.2)
        return True
    except Exception:  # noqa: BLE001
        return False
    finally:
        if s is not None:
            try:
                s.close()
            except Exception:  # noqa: BLE001
                pass


def main() -> int:
    if port_taken():
        log("8088 已经有服务在跑（燧镜模组或另一个常驻），本次不起，退出")
        return 0

    sys.path.insert(0, str(MOD_DIR))
    import asyncio
    from yj.server import RemoteServer

    srv = RemoteServer(port=PORT)
    srv.on_state = lambda s: log("[state] " + str(s))
    log("常驻启动：https://127.0.0.1:%s/c/%s?t=%s" % (srv.port, srv.code, srv.token))
    asyncio.run(srv.run())
    log("常驻结束")
    return 0


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001
        log("崩了：\n" + traceback.format_exc())
        raise
