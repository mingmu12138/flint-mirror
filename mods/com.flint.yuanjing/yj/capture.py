# -*- coding: utf-8 -*-
"""屏幕采集：dxcam / DXGI Desktop Duplication。

要点：
- 用 BGRA 原生格式，避开 dxcam 的 cv2 依赖与一次无谓的颜色转换；
- video_mode=True 时按目标帧率持续吐新帧（录制用）；
  video_mode=False 时只在画面变化时返回新帧（在线推流用，省带宽省电）。
"""
from __future__ import annotations

import time

import numpy as np

import dxcam


class ScreenCapture:
    def __init__(self, fps: int = 60, device_idx: int = 0, region: tuple[int, int, int, int] | None = None):
        self.fps = fps
        self.device_idx = device_idx
        self.region = region
        self._cam = None

    def start(self, video_mode: bool = True):
        """起采集。上一轮的实例没被彻底放掉时自己收尸重来。

        dxcam 的 DXCamera 是模块级单例：create() 发现旧实例还在，会把那个
        「还在跑」的对象直接还回来，紧接着 start() 就抛
        Capture is already running. Call stop() first.
        切画质时管线停一秒又起，正好撞上这个窗口——推流线程当场死掉、手机
        断连重连，用户看到的就是画面卡一下。这里就地 stop+release 再重试，
        比把异常甩给上层干净。
        """
        kwargs = dict(device_idx=self.device_idx, output_color="BGRA")
        if self.region is not None:
            kwargs["region"] = self.region
        last: Exception | None = None
        for attempt in range(3):
            cam = dxcam.create(**kwargs)
            try:
                cam.start(target_fps=self.fps, video_mode=video_mode)
            except Exception as e:  # noqa: BLE001
                last = e
                for op in (getattr(cam, "stop", None), getattr(cam, "release", None)):
                    try:
                        if op is not None:
                            op()
                    except Exception:  # noqa: BLE001
                        pass
                if attempt < 2:
                    time.sleep(0.3)
                continue
            self._cam = cam
            return self
        raise last if last is not None else RuntimeError("采集器启动失败")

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
