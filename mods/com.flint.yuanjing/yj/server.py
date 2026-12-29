# -*- coding: utf-8 -*-
"""远镜服务端：一个端口，既出网页、又跑 WebSocket 推流。

架构：
- 主线程跑 asyncio（aiohttp）：静态页 + WebSocket
- 后台线程跑「采集 → NVENC 编码」：每编出一帧访问单元，就通过
  loop.call_soon_threadsafe 投递给所有客户端
- 每个客户端一个长度 2 的队列，满了丢最旧的帧：宁可丢帧也不积压，
  这是低延迟的关键——积压会让画面越来越滞后
"""
from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import secrets
import ssl
import threading
import time
from pathlib import Path
from typing import Callable

from aiohttp import web, WSMsgType

from . import awake
from .capture import ScreenCapture
from .config import APP_HDR, APP_KEY, app_dir, lan_ip, res_dir
from .encoder import H264Encoder, set_encoder

WEB_DIR = res_dir() / "web"
CERT_DIR = app_dir() / "certs"   # 证书得可写，放 exe 旁边而不是打包目录
APP_COOKIE = "yj_app"

# 燧镜里的远镜只做局域网：监听只有 IPv4，每条请求再核对一次来源地址，
# 私网以外的一律拒掉。就算这台机器恰好拿到了公网 IPv4，外网也进不来。
_LAN_NETS = tuple(
    ipaddress.ip_network(n)
    for n in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
              "169.254.0.0/16",
              # Tailscale 分的是 100.64.0.0/10（CGNAT 段），不算标准的私有网段，
              # 但同样只在自己设备之间，不放行手机从外网就打不开远镜
              "100.64.0.0/10",
              # Tailscale 自己的 IPv6 段：隧道过来的源地址有时是 v6 形态
              "fd7a:115c:a1e0::/48")
)


def _is_lan_peer(ip: str | None) -> bool:
    """真正的门是连接码和 token，来源地址只负责挡明确的公网。

    手机经 Tailscale 回来时，源地址可能是 100.x、::ffff:100.x、::1 或
    取不到，逐个枚举不可靠，所以反过来做：本机、私网、CGNAT、IPv6
    一律放行，只拦公网 IPv4。
    """
    if not ip:
        return True
    try:
        addr = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return True
    if addr.version == 6:
        if addr.ipv4_mapped is None:
            return True
        addr = addr.ipv4_mapped
    if addr.is_loopback or addr.is_private or addr.is_link_local or addr.is_unspecified:
        return True
    return any(addr in net for net in _LAN_NETS if net.version == addr.version)


# ---------------------------------------------------------------------------
# 外网自动降档
#
# 手机经 Tailscale 回来时走的是 DERP 中继，RTT 三百多毫秒、单流也就几百
# KB/s。按局域网那套 1080p60 + 5M 往上推，手机端只能一直缓冲，越看越滞后。
# 这里按「连进来的是谁」分两档：内网原样，外网统一压到 720p30 / 2M。
# ---------------------------------------------------------------------------
WAN_H = 720               # 外网档输出高度
WAN_FPS = 30              # 外网档帧率
WAN_BITRATE = 2_000_000   # 外网档码率上限

_TS_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")   # Tailscale 自己的 IPv6 段


def _net_of(remote: str | None) -> str:
    """这条连接算「内网」还是「外网」。

    Tailscale 的 100.64.0.0/10 一律算外网：它可能走直连也可能走 DERP 中继，
    光看地址分不出来，宁可降一档也别让手机一直转圈。真要全速看，走家里
    局域网那条 192.168 地址即可。
    """
    if not remote:
        return "lan"
    try:
        addr = ipaddress.ip_address(str(remote).split("%")[0])
    except ValueError:
        return "wan"
    if addr.version == 6:
        if addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        elif addr.is_loopback or addr.is_link_local:
            return "lan"
        elif addr in _TS_V6:
            return "wan"
        else:
            return "lan" if addr.is_private else "wan"
    if addr.is_loopback:
        return "lan"
    if addr in ipaddress.ip_network("100.64.0.0/10"):
        return "wan"
    if addr.is_private or addr.is_link_local:
        return "lan"
    return "wan"


@web.middleware
async def _lan_only(request: web.Request, handler):
    if not _is_lan_peer(request.remote):
        _trace(request, 403, f"peer={request.remote} 判成公网")
        return web.Response(status=403, text=f"只允许局域网访问 v2（来源 {request.remote}）",
                            content_type="text/plain")
    try:
        resp = await handler(request)
    except Exception as exc:  # noqa: BLE001
        _trace(request, 500, f"{type(exc).__name__}: {exc}")
        raise
    ua = (request.headers.get("User-Agent") or "")[:36]
    _trace(request, getattr(resp, "status", "?"), f"peer={request.remote} ua={ua}")
    return resp


def _trace(request: web.Request, status, extra: str = "") -> None:
    """手机上黑屏时，先看这里有没有记录。

    一行都没有 = 请求根本没到电脑（网络/Tailscale/地址错）；
    有记录但状态 403/404 = 卡在鉴权。
    """
    try:
        with open(app_dir() / "access.log", "a", encoding="utf-8") as f:
            f.write("%s %-4s %-28s %-60s -> %s %s\n" % (
                time.strftime("%m-%d %H:%M:%S"),
                request.method,
                request.host,
                request.path_qs[:60],
                status,
                extra,
            ))
    except Exception:  # noqa: BLE001
        pass


def _deny_web() -> web.Response:
    return web.Response(
        status=403,
        text="这个地址只给「远镜」手机 App 用。\n\n"
             "用浏览器连不了是故意的：电脑上打开远镜，用 App 填地址和连接码。",
        content_type="text/plain",
    )


def _is_app(request: web.Request) -> bool:
    """认 App：请求头、cookie，或首屏 URL 上的 k。

    WebView 遇到自签证书先报错、点继续后重发请求时，附加头会丢，
    所以 URL 里也要能带一张通行证。
    """
    if request.headers.get(APP_HDR) == APP_KEY:
        return True
    if request.cookies.get(APP_COOKIE) == APP_KEY:
        return True
    return request.query.get("k") == APP_KEY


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


def _kept_creds():
    """沿用上次的码和 token。

    手机 App 里存的是带码带 token 的完整地址，服务每次启动都换一套，
    就等于让存下来的地址当场失效 —— 点开远镜只有一片黑，也不会报错。
    """
    try:
        from .settings import get as _get

        t = str(_get("token", "") or "")
        c = str(_get("code", "") or "")
        if len(t) >= 10 and len(c) in (4, 6) and c.isdigit():
            return t, c
    except Exception:  # noqa: BLE001
        pass
    return None


def _fresh_creds():
    t = secrets.token_urlsafe(8)
    c = f"{secrets.randbelow(10000):04d}"
    try:
        from .settings import put as _put

        _put("token", t)
        _put("code", c)
    except Exception:  # noqa: BLE001
        pass
    return t, c


class RemoteServer:
    def __init__(
        self,
        port: int = 8088,
        fps: int = 60,
        bitrate: int = 6_000_000,
        scale: float = 1.0,
    ):
        self.port = port
        self.fps = fps
        self.bitrate = bitrate
        self.scale = scale

        got_creds = _kept_creds() or _fresh_creds()
        self.token, self.code = got_creds

        self._sps: bytes | None = None
        self._pps: bytes | None = None
        self._clients: dict[web.WebSocketResponse, asyncio.Queue] = {}
        # 输入走单独一条 WebSocket：它排在视频流后面就会一起堵，
        # 带宽一满手指就「失灵」，所以必须分道
        self._in_clients: set[web.WebSocketResponse] = set()
        # 声音再单独一条：包多、不能等关键帧，跟输入通道同构
        self._a_clients: dict[web.WebSocketResponse, asyncio.Queue] = {}
        self._audio = None
        self._a_lock = threading.Lock()
        self._target_h = 0         # 0 = 原画，其余按高度缩放
        self._size = (0, 0)        # 当前实际推出去的尺寸
        self._cur_hid = 0          # 已经发过的光标位图，换光标了才重发
        self._web_until = 0.0      # 临时放开浏览器的截止时间（调试用）
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._pipe_lock = threading.Lock()
        self._idle_at = 0.0        # 最后一个观众走了的时刻，见 _pipeline 的空闲退出
        self._quit_evt: asyncio.Event | None = None
        self._guard_task: asyncio.Task | None = None
        self._awake_stop = threading.Event()
        self._awake_thread: threading.Thread | None = None
        self._last_au = 0.0        # 最近一次编出画面的时刻，叫醒线程看这个
        self._client_since = 0.0   # 第一个观众连上来的时刻（首帧还没到时用）
        self._enc: H264Encoder | None = None
        self._enc_dead = 0         # 编码器连续几轮不出码流，攒够就降级到软编

        # 外网自动降档：档位由连进来的客户端地址决定，见 _refresh_net_mode
        self.auto_wan = True
        self._net_mode = "lan"                         # lan / wan
        self._pipe_net = None                          # 当前管线是按哪一档起的
        self._client_net: dict[object, str] = {}       # 视频连接 -> lan/wan

        self.frames_out = 0
        self.frames_sent = 0

        # 延迟分解：手机端每两秒报一次它那一侧的数字，这里只留最新一份。
        # 不参与推流决策，纯诊断 —— 拿它回答「慢在链路上还是慢在本地处理上」。
        self.lag: dict = {}
        self._lag_at = 0.0
        # 电脑这一段：从喂进编码器到吐出码流的耗时，滑动平均。
        # 采集本身在 cam 线程里，这里量的是「采集拿到帧 → 编出 AU」。
        self._last_feed = 0.0
        self._enc_ms: float | None = None

        # 外网连入的痕迹：只用来判断「有人从门外面进来了」，不做鉴权。
        # 走隧道时对端 IP 永远是隧道客户端（常常就是 127.0.0.1），
        # 所以认的是请求里的 Host，而不是来源地址。
        self.wan_hits = 0
        self.wan_last_ip = ""
        self._wan_last: dict[str, float] = {}
        self.on_input: Callable[[dict], None] | None = None
        self.on_state: Callable[[str], None] | None = None

        # 外网地址：上次填过的直接带出来，省得每次重打
        try:
            from .settings import get as _get

            self.public_host = str(_get("public_host", "") or "")
        except Exception:  # noqa: BLE001
            self.public_host = ""

    def rotate_creds(self) -> None:
        """「换个码」：换一套新的并存下来，下次启动沿用这套新的。

        换完已连上的客户端会被断开 —— 换码本来就是要踢人的。
        """
        self.token, self.code = _fresh_creds()

    # ---------- 对外信息 ----------
    @property
    def url(self) -> str:
        return f"https://{lan_ip()}:{self.port}/c/{self.code}?t={self.token}"

    @property
    def public_url(self) -> str:
        """外网那条链接。没填地址就返回空串 —— 不猜、不拿局域网地址顶替。

        code 和 token 一定用本机的：用户粘进来的可能是别处复制的整条链接，
        里面的码对不上，用了只会打不开。
        """
        host = str(getattr(self, "public_host", "") or "").strip()
        if not host:
            return ""
        from . import publicurl

        return publicurl.build(host, self.code, self.token)

    def set_public_host(self, text: str) -> str:
        """存一条外网地址，返回拼好的链接（认不出来就是空串）。"""
        from . import publicurl
        from .settings import put

        host = publicurl.display(text)
        self.public_host = host
        try:
            put("public_host", host)
        except Exception:  # noqa: BLE001
            pass
        return self.public_url

    def _note_wan(self, request: web.Request) -> None:
        """记一笔「有人从外网连进来」。

        判据是 Host：走隧道进来的请求，Host 是隧道域名；在家连的是局域网 IP。
        对端 IP 靠不住 —— 隧道客户端多半就在本机，remote 全是 127.0.0.1。
        同一台五分钟只记一次，免得断线重连把通知刷满。
        """
        want = str(getattr(self, "public_host", "") or "").split(":")[0].strip().lower()
        if not want:
            return
        try:
            got = str(request.host or "").split(":")[0].strip().lower()
        except Exception:  # noqa: BLE001
            return
        if got != want:
            return
        ip = str(getattr(request, "remote", "") or "")
        now = time.time()
        if now - self._wan_last.get(ip, 0.0) < 300:
            return
        self._wan_last[ip] = now
        self.wan_hits += 1
        self.wan_last_ip = ip

    # ---------- 网页通道开关 ----------
    @property
    def web_open(self) -> bool:
        """临时允许浏览器访问（默认关着，只认 App）。"""
        return time.time() < self._web_until

    def open_web(self, seconds: int = 300):
        self._web_until = time.time() + seconds
        self._notify(f"网页通道已临时开放 {seconds // 60} 分钟（只用于调试）")

    def close_web(self):
        self._web_until = 0.0

    @property
    def client_count(self) -> int:
        return len(self._clients)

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

    # ---------- 分辨率切换 ----------
    def _handle_msg(self, obj) -> bool:
        """拦一层再转给注入器：{k:"q"} 是改推流分辨率，不是键鼠事件。"""
        if not isinstance(obj, dict):
            return False
        if obj.get("k") == "q":
            try:
                self._set_quality(int(obj.get("h") or 0))
            except Exception:
                pass
            return True
        if obj.get("k") == "lag":
            # 手机端自己算的那一份：帧率、解码渲染耗时、帧间隔抖动、往返时延。
            # 只收下不转发，桌面端面板来问的时候直接读。
            self.lag = {k: v for k, v in obj.items() if k != "k"}
            self._lag_at = time.time()
            return True
        if self.on_input:
            try:
                self.on_input(obj)
            except Exception:
                pass
        return True

    def _set_quality(self, height: int):
        """换输出高度：重启编码管线。原画传 0。"""
        height = max(0, min(2160, int(height)))
        if height == self._target_h:
            return
        self._target_h = height
        self._restart_pipeline_async()

    # ---------- HTTP / WS ----------
    async def _index(self, request: web.Request) -> web.Response:
        code = request.match_info.get("code")
        # 地址里带着旧码：不当错误处理。App 存的是整条地址，码一换就 404，
        # 手机上只看到一片黑，什么提示都没有。页面自己会去 /api/token 换新票，
        # 所以这里对 App 直接放行；只有浏览器拿错码才拒绝。
        if code and code != self.code and not _is_app(request):
            return web.Response(status=404, text="连接码不对")
        # 默认只认 App：浏览器拿不到页面，也就没法抢着连
        if not self.web_open and not _is_app(request):
            return _deny_web()
        # 手机浏览器爱缓存页面，改完看不见新版，索性禁掉缓存
        # 顺手把通行证写进页面：自签证书下 WebView 未必肯存 Secure cookie，
        # 只靠 cookie 换票会时灵时不灵，URL 参数才是硬的。
        try:
            html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        except OSError:
            return web.Response(status=500, text="页面文件缺失")
        html = html.replace("__YJ_APP_KEY__", APP_KEY if _is_app(request) else "")
        resp = web.Response(text=html, content_type="text/html",
                            headers={"Cache-Control": "no-store"})
        if _is_app(request) and request.cookies.get(APP_COOKIE) != APP_KEY:
            # 给 App 换一张通行证：后面的 fetch 和 WebSocket 靠它过门
            resp.headers["Set-Cookie"] = (
                f"{APP_COOKIE}={APP_KEY}; Path=/; Secure; HttpOnly; "
                "SameSite=Lax; Max-Age=2592000"
            )
        return resp

    async def _api_token(self, request: web.Request) -> web.Response:
        if not self.web_open and not _is_app(request):
            return web.json_response({"ok": False}, status=403)
        # 是自己人（App 的 ?k= / X-YJ-App / 已配对的 cookie）就直接给票，
        # 不再要求地址里带对码 —— 地址里的码迟早会过期，票由这一句保证新鲜。
        if request.query.get("code") != self.code and not _is_app(request):
            return web.json_response({"ok": False}, status=403)
        return web.json_response({"ok": True, "token": self.token})

    async def _ws(self, request: web.Request) -> web.WebSocketResponse:
        if not self.web_open and not _is_app(request):
            return _deny_web()
        if request.query.get("t") != self.token:
            return web.Response(status=403, text="连接已失效，重新连一次")
        if request.query.get("ch") == "in":
            return await self._ws_input(request)
        if request.query.get("ch") == "a":
            return await self._ws_audio(request)
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=0, compress=False)
        await ws.prepare(request)
        self._note_wan(request)

        # 4 帧：网络抖一下（60 ms 以内）靠缓冲吃掉，不至于丢 P 帧；
        # 丢一帧 P 整条参考链就断，要糊到下一个 I 帧才恢复，比多等两帧难受得多。
        # 再往深加就开始吃手感了：队列满时丢最旧，最坏延迟 ≈ 帧数 × 16.7 ms。
        q: asyncio.Queue = asyncio.Queue(maxsize=4)
        self._clients[ws] = q
        # 这条连接是从哪儿来的，决定要不要降到外网档
        self._client_net[ws] = _net_of(request.remote)
        self._refresh_net_mode()
        if len(self._clients) == 1:
            self._client_since = time.time()
        # 不分「第一台」了：老连接还在收尾时新连接先到，只等 len==1 就开是
        # 开不起来的（老连接随后 pop 还会把管线停掉）。_start_pipeline 自己是幂等的。
        self._start_pipeline()
        # 连上的这一刻先叫一次：显示器已经黑掉、或者屏保已经在放了，
        # 光「按住不准睡」救不回已经睡着的，得踢一脚（hold + 2px 真实鼠标）
        awake.kick()
        self._notify(f"手机已连接（当前 {len(self._clients)} 台）")

        # 首包先告诉客户端画面尺寸与编码信息
        try:
            # 采集线程刚起来时尺寸还没探测完，等最多 0.6 秒再报，别给 0x0
            for _ in range(20):
                if self._size[0] and self._size[1]:
                    break
                await asyncio.sleep(0.03)
            w, h = self._size
            await ws.send_str(json.dumps({"type": "hello", "w": w, "h": h,
                                          "fps": self._active()[1],
                                          "wan": self._net_mode == "wan"}))
        except Exception:
            pass

        async def read_input():
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        obj = json.loads(msg.data)
                    except Exception:
                        continue
                    if isinstance(obj, dict) and obj.get("k") == "ping":
                        # 手机端测链路往返：把它自己的时间戳原样带回去，别另造一个，
                        # 否则算出来的不是往返时间。走同一个队列，和视频帧保持顺序。
                        self._put(q, json.dumps({"type": "pong", "t": obj.get("t")}))
                        continue
                    try:
                        self._handle_msg(obj)
                    except Exception:
                        pass

        reader = asyncio.create_task(read_input())
        try:
            while True:
                item = await q.get()
                if isinstance(item, str):          # 控制消息：尺寸变了之类
                    await ws.send_str(item)
                else:
                    await ws.send_bytes(item)
                    self.frames_sent += 1
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            reader.cancel()
            self._clients.pop(ws, None)
            self._client_net.pop(ws, None)
            self._refresh_net_mode()
            if self._clients:
                # 还有人看：可能刚才正好是最后一台换了台机器，管线别停，
                # 顺手确认一下它在跑（空档里被空闲逻辑停掉就靠这一下续上）
                self._start_pipeline()
            else:
                self._idle_at = time.time()
                if self.on_input:
                    # 最后一个人走了：把可能卡在按下状态的键鼠全部松开，
                    # 否则 Ctrl 或左键会一直粘住，电脑就没法用了
                    try:
                        self.on_input({"k": "release"})
                    except Exception:
                        pass
                # 没人看画面还继续编码纯属烧风扇，但别当场停（见 _pipeline 的
                # 3 秒空闲退出）：这里停会把正在握手的新连接一起停掉。
            self._notify(f"手机断开（当前 {len(self._clients)} 台）")
        return ws

    async def _ws_input(self, request: web.Request) -> web.WebSocketResponse:
        """纯输入通道：只收事件、只回光标位置，不掺一帧视频。"""
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=0, compress=False)
        await ws.prepare(request)
        self._in_clients.add(ws)
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        obj = json.loads(msg.data)
                    except Exception:
                        continue
                    if isinstance(obj, dict) and obj.get("k") == "ping":
                        # 这条通道只有它在写，直接回，不必再排一次队
                        try:
                            await ws.send_str(json.dumps({"type": "pong",
                                                          "t": obj.get("t")}))
                        except Exception:  # noqa: BLE001
                            pass
                        continue
                    try:
                        self._handle_msg(obj)
                    except Exception:
                        pass
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            self._in_clients.discard(ws)
            if not self._clients and self.on_input:
                try:
                    self.on_input({"k": "release"})
                except Exception:
                    pass
        return ws

    async def _ws_audio(self, request: web.Request) -> web.WebSocketResponse:
        """声音通道：只往下推 PCM，手机端不做解码，直接塞进 AudioContext。"""
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=0, compress=False)
        await ws.prepare(request)

        loop = asyncio.get_running_loop()
        try:
            audio = await loop.run_in_executor(None, self._start_audio)
        except Exception as e:                       # noqa: BLE001
            # 起不来就明说，别让手机端对着静音猜是不是自己按错了
            try:
                await ws.send_str(json.dumps({"type": "aerr", "msg": str(e)}))
                await ws.close()
            except Exception:
                pass
            return ws

        q: asyncio.Queue = asyncio.Queue(maxsize=8)
        self._a_clients[ws] = q
        try:
            await ws.send_str(json.dumps({"type": "ahead", "rate": audio.rate,
                                          "ch": audio.channels, "ms": audio.chunk_ms}))
            sender = asyncio.create_task(self._audio_pump(ws, q))
            try:
                async for _ in ws:                   # 只用来感知断开
                    pass
            finally:
                sender.cancel()
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            self._a_clients.pop(ws, None)
            if not self._a_clients:
                await loop.run_in_executor(None, self._stop_audio)
        return ws

    async def _audio_pump(self, ws: web.WebSocketResponse, q: asyncio.Queue):
        try:
            while True:
                data = await q.get()
                await ws.send_bytes(data)
        except (ConnectionResetError, asyncio.CancelledError, RuntimeError):
            pass

    async def _cursor_loop(self):
        """把光标位置（以及系统光标长什么样）发给手机。

        DXGI 抓不到硬件光标，手机端得自己画；这里直接把系统当前的光标位图
        一并送过去，看到的就是电脑上那个光标本身，换主题也跟着变。
        """
        from .inputwin import cursor_image, cursor_info

        loop = asyncio.get_running_loop()
        while True:
            await asyncio.sleep(0.016)
            targets = self._in_clients or self._clients
            if not targets:
                continue
            try:
                info = await loop.run_in_executor(None, cursor_info)
            except Exception:
                continue
            if not info:
                continue
            msg = {"type": "cur", "x": round(info["x"], 4),
                   "y": round(info["y"], 4), "v": info["vis"]}
            hid = info["hid"]
            if hid and hid != self._cur_hid:
                try:
                    img = await loop.run_in_executor(None, cursor_image, hid)
                except Exception:
                    img = None
                if img:
                    self._cur_hid = hid
                    msg["img"] = {"w": img[0], "h": img[1], "hx": img[2],
                                  "hy": img[3],
                                  "b64": base64.b64encode(img[4]).decode()}
            data = json.dumps(msg)
            await asyncio.gather(
                *[w.send_str(data) for w in list(targets) if not w.closed],
                return_exceptions=True,
            )

    async def _guard_loop(self):
        """盯着锁屏。

        防住了空闲休眠，防不住用户自己按 Win+L、或者合盖后输密码那一段。
        锁屏之后采集到的是 Winlogon 桌面（全黑），点也点不动——那就不装作
        没事，直接告诉手机「电脑锁了，去电脑前解锁」，比对着黑屏乱点强。
        """
        loop = asyncio.get_running_loop()
        last = None
        first = True
        while True:
            await asyncio.sleep(1.0)
            if not self._clients:
                last = None          # 没人看就不盯了，下次连上重新判
                first = True
                continue
            try:
                cur = await loop.run_in_executor(None, awake.state)
            except Exception:
                continue
            if first:
                # 连上的第一眼：锁着就必须马上说，不说的话手机端就是一片黑，
                # 用户只会以为「远镜坏了」。没锁则不必弹东西。
                first = False
                last = cur
                if cur == "default":
                    continue
            elif cur == last:
                continue
            last = cur
            data = json.dumps({"type": "sleep", "on": cur != "default", "reason": cur})
            await asyncio.gather(
                *[w.send_str(data) for w in list(self._clients) if not w.closed],
                return_exceptions=True,
            )
            if cur == "locked":
                self._notify("电脑锁屏了，手机端只能等")
            elif cur == "uac":
                self._notify("电脑正在确认管理员权限，画面会自己回来")
            else:
                self._notify("电脑已解锁，画面恢复")

    def _notify(self, text: str):
        if self.on_state:
            try:
                self.on_state(text)
            except Exception:
                pass

    # ---------- 生命周期 ----------
    async def run(self):
        self._loop = asyncio.get_running_loop()
        app = web.Application(middlewares=[_lan_only])
        app.router.add_get("/", self._index)
        app.router.add_get("/c/{code}", self._index)
        app.router.add_get("/api/token", self._api_token)
        app.router.add_get("/ws", self._ws)

        runner = web.AppRunner(app, access_log=None)
        await runner.setup()

        ctx = None
        try:
            from .tls import ensure_cert

            cert, key = ensure_cert(CERT_DIR)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(str(cert), str(key))
        except Exception as e:
            self._notify(f"证书生成失败，退回明文 HTTP：{e}")

        import socket as _sock

        def _mk_listener(_fam, _host):
            _s = _sock.socket(_fam, _sock.SOCK_STREAM)
            _s.setsockopt(_sock.SOL_SOCKET, _sock.SO_REUSEADDR, 1)
            if _fam == _sock.AF_INET6:
                try:
                    _s.setsockopt(_sock.IPPROTO_IPV6, _sock.IPV6_V6ONLY, 1)
                except OSError:
                    pass
            _s.bind((_host, self.port))
            _s.listen(128)
            _s.setblocking(False)
            return _s

        _sites = []
        for _fam, _host in ((_sock.AF_INET6, "::"), (_sock.AF_INET, "0.0.0.0")):
            try:
                _st = web.SockSite(runner, _mk_listener(_fam, _host), ssl_context=ctx)
                await _st.start()
                _sites.append(_st)
            except OSError:
                pass
        if not _sites:
            raise OSError("8088 端口绑定失败")

        self._quit_evt = asyncio.Event()   # 桌面窗口关掉时用它优雅退出
        self._cur_task = asyncio.create_task(self._cursor_loop())
        self._guard_task = asyncio.create_task(self._guard_loop())
        self._awake_thread = threading.Thread(target=self._awake_loop,
                                              name="yj-awake", daemon=True)
        self._awake_thread.start()
        self._notify(f"服务已启动 {self.url}")
        try:
            await self._quit_evt.wait()
        finally:
            self._stop.set()
            self._awake_stop.set()
            self._cur_task.cancel()
            self._guard_task.cancel()
            self._stop_audio()
            self._stop_pipeline()
            if self._awake_thread and self._awake_thread.is_alive():
                self._awake_thread.join(timeout=2)
            await runner.cleanup()

    def stop(self):
        self._stop.set()

    def shutdown(self):
        """从别的线程叫停事件循环。"""
        if self._loop and self._quit_evt:
            self._loop.call_soon_threadsafe(self._quit_evt.set)


def print_qr(url: str, out_png: Path | None = None):
    """控制台打一份 ASCII 二维码，同时可选存 PNG。"""
    try:
        import segno
    except ImportError:
        print(url)
        return
    qr = segno.make(url, error="m")
    if out_png:
        qr.save(str(out_png), scale=8, border=2)
    try:
        qr.terminal(compact=True)
    except Exception:
        pass
