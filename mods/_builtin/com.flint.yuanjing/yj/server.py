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
from .encoder import H264Encoder

WEB_DIR = res_dir() / "web"
CERT_DIR = app_dir() / "certs"   # 证书得可写，放 exe 旁边而不是打包目录
APP_COOKIE = "yj_app"


def _deny_web() -> web.Response:
    return web.Response(
        status=403,
        text="这个地址只给「远镜」手机 App 用。\n\n"
             "用浏览器连不了是故意的：电脑上打开远镜，用 App 填地址和连接码。",
        content_type="text/plain",
    )


def _is_app(request: web.Request) -> bool:
    """认 App：要么带着 App 的请求头，要么带着它换来的 cookie。"""
    if request.headers.get(APP_HDR) == APP_KEY:
        return True
    return request.cookies.get(APP_COOKIE) == APP_KEY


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

        self.token = secrets.token_urlsafe(8)
        self.code = f"{secrets.randbelow(10000):04d}"

        self._sps: bytes | None = None
        self._pps: bytes | None = None
        self._clients: dict[web.WebSocketResponse, asyncio.Queue] = {}
        # 输入走单独一条 WebSocket：它排在视频流后面就会一起堵，
        # 带宽一满手指就「失灵」，所以必须分道
        self._in_clients: set[web.WebSocketResponse] = set()
        self._cur_hid = 0          # 已经发过的光标位图，换光标了才重发
        self.v6_listening = False
        self._web_until = 0.0      # 临时放开浏览器的截止时间（调试用）
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._pipe_lock = threading.Lock()
        self._idle_at = 0.0        # 最后一个观众走了的时刻，见 _pipeline 的空闲退出
        self._quit_evt: asyncio.Event | None = None
        self._guard_task: asyncio.Task | None = None
        self._enc: H264Encoder | None = None

        self.frames_out = 0
        self.frames_sent = 0
        self.on_input: Callable[[dict], None] | None = None
        self.on_state: Callable[[str], None] | None = None

    # ---------- 对外信息 ----------
    @property
    def url(self) -> str:
        return f"https://{lan_ip()}:{self.port}/c/{self.code}?t={self.token}"

    @property
    def v6_url(self) -> str | None:
        """手机不开 WiFi 时用的地址；本机没有公网 IPv6 就返回 None。"""
        from .config import lan_ipv6

        ip = lan_ipv6()
        if not ip:
            return None
        return f"https://[{ip}]:{self.port}/c/{self.code}?t={self.token}"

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
            self._thread = None
        self._stop.set()
        if thread and thread.is_alive():
            thread.join(timeout=3)
            if thread.is_alive() and self._enc:
                # 采集线程卡在管道写上时，join 会一直等；先杀 ffmpeg 解卡
                self._enc.kill_now()
                thread.join(timeout=2)
            self._notify("已暂停采集")

    # ---------- 采集编码线程 ----------
    def _pipeline(self):
        # 有人在看：这条线程活着期间按住「别睡」，屏保和关显示器都不会来。
        # 线程一退（空闲 3 秒 / 用户停掉）这里 finally 就放开，平时该睡照睡。
        awake.hold()
        cam = ScreenCapture(fps=self.fps).start(video_mode=True)
        by_idle = False
        try:
            w, h = cam.size
            if self.scale != 1.0:
                w, h = int(w * self.scale) // 2 * 2, int(h * self.scale) // 2 * 2
            self._size = (w, h)
            self._enc = H264Encoder(
                w, h, self.fps, bitrate=self.bitrate, on_access_unit=self._on_au
            ).start()
            self._notify(f"已开始推流 {w}x{h}@{self.fps}")

            black_at = 0.0     # 这一轮全黑是从什么时候开始的
            told_black = False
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
                    time.sleep(0.002)
                    continue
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
        except Exception as e:  # 采不到屏、显卡异常等，如实报出来
            self._notify(f"推流失败：{e}")
        finally:
            if self._enc:
                self._enc.stop()
            cam.stop()
            self._enc = None
            awake.release()          # 不看了，把「别睡」放开
            self._idle_at = 0.0
            with self._pipe_lock:
                if self._thread is threading.current_thread():
                    self._thread = None
            if by_idle and self._clients and not self._stop.is_set():
                # 停的这几毫秒里又有人连上来，接着开，别让新观众对着黑屏
                self._start_pipeline()

    def _on_au(self, au: bytes):
        self.frames_out += 1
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

    def _broadcast(self, au: bytes):
        for q in self._clients.values():
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(au)
            except asyncio.QueueFull:
                pass

    # ---------- HTTP / WS ----------
    async def _index(self, request: web.Request) -> web.Response:
        code = request.match_info.get("code")
        if code and code != self.code:
            return web.Response(status=404, text="连接码不对")
        # 默认只认 App：浏览器拿不到页面，也就没法抢着连
        if not self.web_open and not _is_app(request):
            return _deny_web()
        # 手机浏览器爱缓存页面，改完看不见新版，索性禁掉缓存
        resp = web.FileResponse(WEB_DIR / "index.html",
                                headers={"Cache-Control": "no-store"})
        if request.headers.get(APP_HDR) == APP_KEY and request.cookies.get(APP_COOKIE) != APP_KEY:
            # 给 App 换一张通行证：后面的 fetch 和 WebSocket 靠它过门
            resp.headers["Set-Cookie"] = (
                f"{APP_COOKIE}={APP_KEY}; Path=/; Secure; HttpOnly; "
                "SameSite=Lax; Max-Age=2592000"
            )
        return resp

    async def _api_token(self, request: web.Request) -> web.Response:
        if not self.web_open and not _is_app(request):
            return web.json_response({"ok": False}, status=403)
        if request.query.get("code") != self.code:
            return web.json_response({"ok": False}, status=403)
        return web.json_response({"ok": True, "token": self.token})

    async def _ws(self, request: web.Request) -> web.WebSocketResponse:
        if not self.web_open and not _is_app(request):
            return _deny_web()
        if request.query.get("t") != self.token:
            return web.Response(status=403, text="连接已失效，重新连一次")
        if request.query.get("ch") == "in":
            return await self._ws_input(request)
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=0, compress=False)
        await ws.prepare(request)

        q: asyncio.Queue = asyncio.Queue(maxsize=2)
        self._clients[ws] = q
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
                if getattr(self, "_size", None):
                    break
                await asyncio.sleep(0.03)
            w, h = getattr(self, "_size", (0, 0))
            await ws.send_str(json.dumps({"type": "hello", "w": w, "h": h, "fps": self.fps}))
        except Exception:
            pass

        async def read_input():
            async for msg in ws:
                if msg.type == WSMsgType.TEXT and self.on_input:
                    try:
                        self.on_input(json.loads(msg.data))
                    except Exception:
                        pass

        reader = asyncio.create_task(read_input())
        try:
            while True:
                au = await q.get()
                await ws.send_bytes(au)
                self.frames_sent += 1
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            reader.cancel()
            self._clients.pop(ws, None)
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
                if msg.type == WSMsgType.TEXT and self.on_input:
                    try:
                        self.on_input(json.loads(msg.data))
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
        last_first = True
        while True:
            await asyncio.sleep(1.0)
            if not self._clients:
                last = None          # 没人看就不盯了，下次连上重新判
                last_first = True
                continue
            try:
                cur = await loop.run_in_executor(None, awake.locked)
            except Exception:
                continue
            if cur == last:
                continue
            last = cur
            if last_first:          # 刚连上先别急着报，等真变了再说
                last_first = False
                continue
            data = json.dumps({"type": "sleep", "on": bool(cur)})
            await asyncio.gather(
                *[w.send_str(data) for w in list(self._clients) if not w.closed],
                return_exceptions=True,
            )
            self._notify("电脑锁屏了，手机端只能等" if cur else "电脑已解锁，画面恢复")

    def _notify(self, text: str):
        if self.on_state:
            try:
                self.on_state(text)
            except Exception:
                pass

    # ---------- 生命周期 ----------
    async def run(self):
        self._loop = asyncio.get_running_loop()
        app = web.Application()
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

        site = web.TCPSite(runner, "0.0.0.0", self.port, ssl_context=ctx)
        await site.start()

        # 同一个端口再挂一条 IPv6：不用改动 IPv4 那条，外面用手机 5G 直连 IPv6 才走得到
        site6 = None
        try:
            import socket as _socket

            sock6 = _socket.socket(_socket.AF_INET6, _socket.SOCK_STREAM)
            sock6.setsockopt(_socket.SOL_SOCKET, _socket.SO_REUSEADDR, 1)
            sock6.setsockopt(_socket.IPPROTO_IPV6, _socket.IPV6_V6ONLY, 1)
            sock6.bind(("::", self.port))
            sock6.listen(128)
            sock6.setblocking(False)
            site6 = web.SockSite(runner, sock6, ssl_context=ctx)
            await site6.start()
            self.v6_listening = True
        except Exception as e:
            self.v6_listening = False
            self._notify(f"IPv6 监听没起来（不影响局域网）：{e}")

        self._quit_evt = asyncio.Event()   # 桌面窗口关掉时用它优雅退出
        self._cur_task = asyncio.create_task(self._cursor_loop())
        self._guard_task = asyncio.create_task(self._guard_loop())
        self._notify(f"服务已启动 {self.url}")
        try:
            await self._quit_evt.wait()
        finally:
            self._stop.set()
            self._cur_task.cancel()
            self._guard_task.cancel()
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
