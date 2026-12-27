# -*- utf-8 -*-
"""远镜 · 模组的几项设置，存在数据目录下的 settings.json。

只有几行东西，不值得上配置框架。写的时候先写临时文件再替换，
免得写到一半断电留下半个文件，下次读出来直接炸。
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict

from .config import app_dir

NAME = "settings.json"

_DEFAULTS: Dict[str, Any] = {
    "public_host": "",      # 外网地址，形如 xxx.natfrp.cloud:12345
    "hint_seen": False,     # 「外网地址」那行提示点掉过没，只出一次
    # 连接码和 token 要沿用：手机 App 里存的是带码带 token 的完整地址，
    # 每次启动换一套，等于让存下来的地址当场失效。
    "code": "",
    "token": "",
}


def path() -> Path:
    return app_dir() / NAME


def load() -> Dict[str, Any]:
    data = dict(_DEFAULTS)
    try:
        raw = path().read_text(encoding="utf-8")
        got = json.loads(raw)
        if isinstance(got, dict):
            for k in _DEFAULTS:
                if k in got:
                    data[k] = got[k]
    except (OSError, ValueError):
        pass
    return data


def save(data: Dict[str, Any]) -> bool:
    try:
        d = app_dir()
        d.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(d), prefix=".set", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, str(path()))
        return True
    except OSError:
        return False


def get(key: str, default: Any = None) -> Any:
    data = load()
    return data.get(key, _DEFAULTS.get(key, default))


def put(key: str, value: Any) -> bool:
    data = load()
    data[key] = value
    return save(data)
