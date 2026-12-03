# -*- coding: utf-8 -*-
"""屏幕采集：dxcam / DXGI Desktop Duplication。

要点：
- 用 BGRA 原生格式，避开 dxcam 的 cv2 依赖与一次无谓的颜色转换；
- video_mode=True 时按目标帧率持续吐新帧（录制用）；
  video_mode=False 时只在画面变化时返回新帧（在线推流用，省带宽省电）。
"""
from __future__ import annotations

import numpy as np

import dxcam


class ScreenCapture:
    def __init__(self, fps: int = 60, device_idx: int = 0, region: tuple[int, int, int, int] | None = None):
        self.fps = fps
        self.device_idx = device_idx
        self.region = region
        self._cam = None

    def start(self, video_mode: bool = True):
        kwargs = dict(device_idx=self.device_idx, output_color="BGRA")
        if self.region is not None:
            kwargs["region"] = self.region
        self._cam = dxcam.create(**kwargs)
        self._cam.start(target_fps=self.fps, video_mode=video_mode)
        return self

    @property
    def size(self) -> tuple[int, int]:
        f = self._cam.get_latest_frame()
        if f is None:
            # 起采瞬间可能还没有帧，直接抓一帧拿尺寸
            f = self._cam.grab()
        h, w = f.shape[:2]
        return w, h

    def get_latest_frame(self, timeout: float = 0.2) -> np.ndarray | None:
        """取最新一帧 BGRA。没有新帧时返回 None（非 video_mode）。"""
        return self._cam.get_latest_frame()

    def stop(self):
        if self._cam is not None:
            try:
                self._cam.stop()
            finally:
                self._cam.release()
                self._cam = None

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()
