# -*- coding: utf-8 -*-
"""远镜推流：采集 → 编码 → 分发，外加电脑声音那一轨。

从 server.py 整块搬出来的，方法体一字未改。路由、证书、诊断留在 server.py，
两边通过 StreamMixin 拼成同一个 RemoteServer。
"""
from __future__ import annotations

import asyncio
import json
import threading
import time

from . import awake
from .capture import ScreenCapture
from .encoder import H264Encoder, set_encoder


def _iter_nals(au: bytes):
    """拆分 Annex-B 码流，返回 (nal_type, 原始字节)。"""
    for part in au.split(b"\x00\x00\x01")[1:]:
        if part[:1] == b"\x00":
            part = part[1:]
        if part:
            yield part[0] & 0x1F, part


def _looks_black(frame) -> bool:
    """整屏几乎全黑。只抽 32×32 一个点采样，代价可以忽略。"""
    try:
        return int(frame[::32, ::32, :3].max()) <= 6
    except Exception:
        return False


class StreamMixin:
    # ---------- 采集线程的启停（没人连就停，省风扇噪音） ----------
    def _start_pipeline(self):
        with self._pipe_lock:
            self._idle_at = 0.0
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._pipeline, daemon=True)
            self._thread.start()
            self._notify("开始采集")

    def _stop_pipeline(self):
        with self._pipe_lock:
            thread = self._thread
        self._stop.set()
        if thread and thread.is_alive():
            thread.join(timeout=3)
            if thread.is_alive() and self._enc:
                # 采集线程卡在管道写上时，join 会一直等；先杀 ffmpeg 解卡
                self._enc.kill_now()
                thread.join(timeout=2)
            if thread.is_alive():
                # 还退不掉就说明卡在 dxcam 里面了。这时 self._thread 必须留着，
                # 否则上层 sleep 完就起第二条线程，两条一起抢同一个 dxcam 单例，
                # 画面必断。留着它，_start_pipeline 看到活线程会直接返回。
                self._notify("采集线程没退出，稍后自动重来")
                return
            self._notify("已暂停采集")
        with self._pipe_lock:
            if self._thread is thread:
                self._thread = None

    # ---------- 采集编码线程 ----------
    def _rebuild_capture(self, cam, fps: int | None = None):
        """采集链路断了就换一个新的。

        UAC 安全桌面、锁屏、显示器切换都会让 DXGI 的复制句柄失效，dxcam
        内部线程拿到 COMError 后直接退出，外面只会一直读到 None——线程看着
        还活着，画面却永远不会再来。这种时候只能丢掉重建，隔一会儿再试，
        桌面切回来之后才建得起来。
        """
        if cam is not None:
            try:
                cam.stop()
            except Exception:
                pass
        for i in range(4):
            time.sleep(0.6)
            try:
                return ScreenCapture(fps=self.fps if fps is None else fps).start(video_mode=True)
            except Exception as e:
                self._notify(f"重建采集失败（第 {i + 1} 次）：{e}")
        return cam

    def bitrate_for(self, tw: int, th: int, cap: int | None = None) -> int:
        """按输出像素数给码率，基准是 960x540 用 5M。

        码率必须跟着像素数走：540p 用 5M 刚好，1080p 还是 5M 就是四分之一的
        密度，转视角这种全画面变化根本喂不满，编码器只能抬 QP，糊。
        按像素线性算而不是按高度分档，接 2K 屏、切原画都不用再调表。
        局域网带宽不是瓶颈，下限 4M、上限 24M。

        cap 是外网档的硬上限：中继链路只有几百 KB/s，按像素算出来的 4M
        下限根本塞不进去，这时候只认 cap。
        """
        base_px = 960 * 540
        px = max(1, tw * th)
        rate = 5_000_000 * px / base_px
        rate = max(4_000_000, min(24_000_000, rate))
        if cap:
            return int(min(rate, cap))
        return int(round(rate / 1_000_000)) * 1_000_000

    def _new_encoder(self, w: int, h: int, tw: int, th: int,
                     fps: int | None = None, cap: int | None = None) -> H264Encoder:
        """按当前的采集/输出尺寸起一个编码器。fps 不传就用默认的。"""
        fps = self.fps if fps is None else fps
        return H264Encoder(
            w, h, fps, bitrate=self.bitrate_for(tw, th, cap), on_access_unit=self._on_au,
            scale_to=(tw, th) if (tw, th) != (w, h) else None,
        ).start()

    # ---------- 档位 ----------
    def _active(self) -> tuple[int, int, int | None]:
        """当前生效的（输出高度, fps, 码率上限）。

        外网档统一压到 720p30 / 2M；局域网原样放行。页面手动挑的清晰度
        在外网档下只当上限用 —— 挑 1080p 也压回 720p，不然那条链路撑不住。
        """
        h, fps, cap = self._target_h, self.fps, None
        if self._net_mode == "wan":
            h = min(h, WAN_H) if h else WAN_H
            fps = min(fps, WAN_FPS)
            cap = WAN_BITRATE
        return h, fps, cap

    def _refresh_net_mode(self):
        """按当前连着的客户端重算档位，变了就把正在跑的管线换成新档。

        只要还有一台是外网进来的，整个管线就按外网档跑：编码器是共用的，
        不可能一半 1080p60 一半 720p30。

        判断要不要重建，比的是「管线按哪档起的」而不是「档位变没变」：
        客户端断开到重连往往只隔一两秒，管线那条空闲退出还没到时间，
        光比档位会以为没事，结果新的局域网客户端接在一条 720p30 的旧管线上。
        """
        if not self.auto_wan:
            want = "lan"
        else:
            want = "wan" if any(v == "wan" for v in self._client_net.values()) else "lan"
        if want != self._net_mode:
            self._net_mode = want
            if want == "wan":
                self._notify(f"外网接入，画面自动降到 {WAN_H}p{WAN_FPS}")
            else:
                self._notify("回到局域网，画面恢复原画质")
        # 管线还没起来就别折腾：它启动时会自己读新档位。
        # 只有「正在推流、推的还是旧档」才需要停掉重来。
        running = bool(self._clients and self._thread and self._thread.is_alive())
        if running and self._pipe_net and self._pipe_net != self._net_mode:
            self._restart_pipeline_async()

    def _restart_pipeline_async(self):
        """重建管线：停采集 → 等 GPU 释放 → 还有人看就重开。"""
        def work():
            self._stop_pipeline()
            # 停完不能马上起：GPU 那边的编码会话是进程退出之后才慢慢释放的，
            # A 卡上 0.2 秒根本不够，新会话会「初始化成功但不出码流」。
            # 多等这一秒，比事后靠看门狗重建便宜。
            time.sleep(1.0)
            if self._clients:
                self._start_pipeline()

        threading.Thread(target=work, daemon=True, name="yj-profile").start()

    def _pipeline(self):
        # 有人在看：这条线程活着期间按住「别睡」，屏保和关显示器都不会来。
        # 线程一退（空闲 3 秒 / 用户停掉）这里 finally 就放开，平时该睡照睡。
        awake.hold()
        cam = None
        by_idle = False
        try:
            self._pipe_net = self._net_mode     # 记下这条管线是按哪一档起的
            want_h, want_fps, bit_cap = self._active()
            cam = ScreenCapture(fps=want_fps).start(video_mode=True)
            w, h = cam.size
            if self.scale != 1.0:
                w, h = int(w * self.scale) // 2 * 2, int(h * self.scale) // 2 * 2
            # 页面要的「720p / 540p」只影响输出高度，采集仍是原画，
            # 缩放交给 ffmpeg（-vf scale），Python 这边只改输出尺寸
            tw, th = w, h
            if want_h and want_h < h:
                th = want_h // 2 * 2
                tw = max(2, int(round(w * th / h)) // 2 * 2)
            self._size = (tw, th)
            self._enc = self._new_encoder(w, h, tw, th, fps=want_fps, cap=bit_cap)
            # 起编时刻要在编码器真起来之后才算：NVENC 释放上一次会话再建新的
            # 可能要好几百毫秒到几秒，把这段算进看门狗的 3 秒里，就会在编码器
            # 还在初始化时被判「没出码流」杀掉重建，用户看到的是刚连上黑一下。
            enc_t0 = time.time()
            self._notify(f"已开始推流 {tw}x{th}@{want_fps} · {self._enc.encoder}"
                         + f" · {round(self._enc.bitrate / 1_000_000, 1)}M"
                         + ("" if (tw, th) == (w, h) else f"（原画 {w}x{h}）")
                         + ("（外网档）" if self._net_mode == "wan" else ""))
            self._broadcast_text({"type": "size", "w": tw, "h": th})

            black_at = 0.0     # 这一轮全黑是从什么时候开始的
            told_black = False
            no_frame_at = 0.0  # 这一轮读不到帧是从什么时候开始的
            fed_at = 0.0       # 上一帧喂进编码器的时刻
            enc_rebuild_at = 0.0
            while not self._stop.is_set():
                if not self._clients:
                    # 最后一个观众走了也别马上停：App 关掉再点开、页面重载，
                    # 老连接断开和新连接建立总有几个毫秒重叠，立刻停就会把
                    # 新来的那位扔在一条死管线上（只收得到光标、收不到画面）。
                    if not self._idle_at:
                        self._idle_at = time.time()
                    elif time.time() - self._idle_at > 3.0:
                        by_idle = True
                        break
                else:
                    self._idle_at = 0.0
                frame = cam.get_latest_frame()
                if frame is None:
                    # 起采头一两百毫秒本来就没有帧，给它 3 秒；超过还一直是 None，
                    # 说明 dxcam 那条线程已经没了（日志里是 ReleaseFrame access loss
                    # 后紧接着 AcquireNextFrame 报 0x887A0021），得换一个接着采，
                    # 否则线程活着、帧永远不来，手机重连多少次都是黑的。
                    if not no_frame_at:
                        no_frame_at = time.time()
                    elif time.time() - no_frame_at > 3.0:
                        no_frame_at = 0.0
                        self._notify("采集断了，重建采集器")
                        cam = self._rebuild_capture(cam, want_fps)
                        if cam is not None:
                            try:
                                if cam.size != (w, h):
                                    # 换了分辨率就只能整条管线重来，硬喂进去是花屏
                                    self._notify("采集尺寸变了，重新起推流")
                                    break
                            except Exception:
                                break
                    time.sleep(0.002)
                    continue
                no_frame_at = 0.0
                if self.scale != 1.0:
                    import numpy as np
                    frame = np.ascontiguousarray(frame[::2, ::2])
                # 画面全黑超过 2 秒：说明屏保/息屏没被挡住（连上之前就已经黑了，
                # 或者叫醒那一下没顶掉屏保）。再踢一脚，2 px 位移看不出来。
                if self._clients and _looks_black(frame):
                    if not black_at:
                        black_at = time.time()
                    elif time.time() - black_at > 2.0:
                        black_at = time.time()
                        awake.hold()          # 计时器清零
                        awake.nudge()         # 屏保要真输入才会退场
                        if not told_black:
                            told_black = True
                            self._notify("画面全黑，正在把显示器叫醒")
                else:
                    black_at = 0.0
                    told_black = False
                if not self._enc.feed(frame):
                    self._notify("编码器退出")
                    break
                fed_at = time.time()
                self._last_feed = fed_at
                # 编码器看门狗：帧一直在喂、ffmpeg 进程也没退，却一个码流都不吐。
                # AMD 的 AMF 在上一个编码会话没被驱动彻底释放时会这样——新会话
                # 初始化成功、照吃帧、stderr 一片空白、stdout 一个字节都没有，
                # 手机端就是纯黑加一个还能动的光标。判据用「有没有新 AU」，
                # 跟采集那条看门狗分开：采集正常但编码哑掉，那条永远不触发。
                now = time.time()
                if self._last_au >= enc_t0:
                    self._enc_dead = 0
                elif (now - fed_at < 1.0
                      and now - max(self._last_au, enc_t0) > 5.0
                      and now - enc_rebuild_at > 2.0):
                    enc_rebuild_at = now
                    self._enc_dead += 1
                    self._notify(f"编码器 {self._enc.encoder} 五秒没出码流，重建")
                    try:
                        self._enc.kill_now()
                    except Exception:
                        pass
                    time.sleep(0.8)
                    if self._enc_dead >= 3 and self._enc.encoder != "libx264":
                        # 硬编反复哑掉就别再赌了，降级软编至少还能看见画面
                        set_encoder("libx264")
                        self._enc_dead = 0
                        self._notify("硬编码连续不出码流，改用 CPU 软编码")
                    self._enc = self._new_encoder(w, h, tw, th, fps=want_fps, cap=bit_cap)
                    enc_t0 = time.time()   # 同起编：从新编码器真起来才计时
                    self._notify(f"编码器已重建 · {self._enc.encoder}")
        except Exception as e:  # 采不到屏、显卡异常等，如实报出来
            self._notify(f"推流失败：{e}")
        finally:
            # 收尾每一步都不能让异常漏出去：漏出去后面的 awake.release() 和
            # _thread=None 就都不会执行，下一轮 start 会以为线程还活着。
            if self._enc:
                try:
                    self._enc.stop()
                except Exception:
                    pass
            if cam is not None:
                try:
                    cam.stop()
                except Exception:
                    pass
            self._enc = None
            awake.release()          # 不看了，把「别睡」放开
            self._idle_at = 0.0
            self._pipe_net = None
            with self._pipe_lock:
                if self._thread is threading.current_thread():
                    self._thread = None
            if by_idle and self._clients and not self._stop.is_set():
                # 停的这几毫秒里又有人连上来，接着开，别让新观众对着黑屏
                self._start_pipeline()

    def _awake_loop(self):
        """手机连着却不来画面，就一直把显示器往回叫。

        跟 _pipeline 里那段「全黑就叫一下」不是一件事：那段要等采集正常、
        拿到帧才轮得到；显示器睡着、屏保压着、采集根本起不来的情况下，
        一条帧都没有，那段代码一次也不会跑，手机端就永远停在黑屏上。
        这里只看「多久没编出画面」，跟采集成不成功无关。
        """
        holding = False
        stale_since = 0.0
        told = False
        is_locked = False
        lock_at = 0.0
        # 服务开着就不让整机睡眠：显示器该关还关，但手机随时连都得连得上
        awake.hold_system()
        while not self._awake_stop.is_set():
            self._awake_stop.wait(1.0)
            if not self._clients:
                if holding:
                    awake.release()
                    awake.hold_system()     # 松开显示器，整机继续不睡
                    holding = False
                stale_since = 0.0
                told = False
                continue
            # 有人看：按住「别睡」（含显示器），不然刚叫醒又自己睡回去
            if not holding:
                awake.hold()
                holding = True
            now = time.time()
            # 起采本身要一两秒（初始化采集器 + 首个关键帧），这段等一等，
            # 不然每次连上都白叫一次鼠标、状态栏也跟着刷一句
            base = max(self._last_au, self._client_since)
            if base and now - base < 2.5:
                stale_since = 0.0
                told = False
                continue
            if not stale_since:
                stale_since = now
            # 锁屏或 UAC 期间输入进不到那个桌面，叫也没用，只查不白费力气
            if now - lock_at > 3.0:
                try:
                    is_locked = awake.state() != "default"
                except Exception:
                    is_locked = False
                lock_at = now
            if is_locked:
                continue
            if now - stale_since >= 1.0:
                awake.nudge()          # 2 px 真实鼠标位移，屏保认这个
                if not told:
                    told = True
                    self._notify("手机已连上但画面没来，正在叫醒显示器")
                    self._broadcast_text({"type": "tip",
                                          "msg": "已在叫醒电脑的屏幕，等几秒"})

    def _on_au(self, au: bytes):
        self.frames_out += 1
        now = time.time()
        self._last_au = now
        if self._last_feed:
            d = (now - self._last_feed) * 1000.0
            # 偶尔会碰到编码器攒批吐 AU，那种间隔没有参考价值，别污染均值
            if 0.0 <= d < 500.0:
                self._enc_ms = d if self._enc_ms is None else self._enc_ms * 0.8 + d * 0.2
        au = self._ensure_headers(au)
        if self._loop:
            self._loop.call_soon_threadsafe(self._broadcast, au)

    def _ensure_headers(self, au: bytes) -> bytes:
        """关键帧前补 SPS/PPS，保证中途重连也能解。"""
        sps = pps = None
        has_idr = False
        for typ, data in _iter_nals(au):
            if typ == 7:
                sps = data
            elif typ == 8:
                pps = data
            elif typ == 5:
                has_idr = True
        if sps:
            self._sps = sps
        if pps:
            self._pps = pps
        if has_idr and self._sps and self._pps:
            # 每个关键帧都补一遍 SPS/PPS，中途重连也能立刻解
            return b"\x00\x00\x00\x01" + self._sps + b"\x00\x00\x00\x01" + self._pps + au
        return au

    @staticmethod
    def _put(q: asyncio.Queue, item):
        """只留最新的：满就丢最旧的。积压比丢一帧更难受。"""
        while q.full():
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                break
        try:
            q.put_nowait(item)
        except asyncio.QueueFull:
            pass

    def _broadcast(self, au: bytes):
        for q in self._clients.values():
            self._put(q, au)

    def _broadcast_text(self, obj: dict):
        """给视频通道插一条控制消息（比如换了分辨率）。"""
        text = json.dumps(obj)
        for q in self._clients.values():
            self._put(q, text)

    def _broadcast_audio(self, data: bytes):
        for q in self._a_clients.values():
            self._put(q, data)

    # ---------- 声音通道 ----------
    def _start_audio(self):
        """起采集线程；已经在跑就直接复用。放在执行器里调，别堵事件循环。"""
        with self._a_lock:
            audio = self._audio
            if audio is not None and audio.running:
                return audio
            from .audio import LoopbackAudio

            def on_pcm(data: bytes):
                if self._loop:
                    self._loop.call_soon_threadsafe(self._broadcast_audio, data)

            audio = LoopbackAudio(on_pcm)
            audio.start()          # 起不来会在这里抛，带人话原因
            self._audio = audio
            self._notify(f"电脑声音已接入（{audio.label}）")
            return audio

    def _stop_audio(self):
        with self._a_lock:
            audio, self._audio = self._audio, None
        if audio is not None:
            audio.stop()
            self._notify("电脑声音已停止")
