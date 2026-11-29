# -*- utf-8 -*-
"""联网查 GitHub 上的最新发行版。

只查、不下载、不安装 —— 查到的版本比本机新，就弹个窗告诉你更新了什么，
「立即更新」只是把你带到 Release 页面，装不装、什么时候装都由你决定。

查询失败（没网、被墙、Release 页还没有）一律当真，静默返回 None，
绝不能在启动时弹错误框 —— 没网也得能正常用。
"""

from __future__ import annotations

import json
import urllib.request

API = "https://api.github.com/repos/mingmu12138/flint-mirror/releases/latest"
RELEASES_PAGE = "https://github.com/mingmu12138/flint-mirror/releases"
UA = "FlintMirror-Updater/1.0 (+https://github.com/mingmu12138/flint-mirror)"


def latest(timeout: float = 6.0) -> dict | None:
    """返回最新发行版信息；拿不到就返回 None（调用方不要弹错误）。"""
    req = urllib.request.Request(
        API,
        headers={"User-Agent": UA, "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not isinstance(data, dict):
        return None
    tag = str(data.get("tag_name") or "").strip()
    if not tag:
        return None
    return {
        "tag": tag,
        "version": tag.lstrip("vV"),
        "name": str(data.get("name") or tag),
        "body": str(data.get("body") or ""),
        "url": str(data.get("html_url") or RELEASES_PAGE),
        "published": str(data.get("published_at") or "")[:10],
        "prerelease": bool(data.get("prerelease")),
    }
