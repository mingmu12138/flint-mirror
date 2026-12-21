# -*- coding: utf-8 -*-
"""Equalizer APO 的一键就位：装、挂、验。

以前这两步都得手工做，也是「通用性差」的根源：
    1. 装 APO —— 自己去官网下、走一长串向导
    2. 挂设备 —— 装完默认不挂任何设备，得开 Configurator/DeviceSelector 勾

这里全自动：跑 bundled 里的安装包（NSIS，/S 静默）→ 往设备的 FxProperties
写 APO 的两个 CLSID → 重启音频服务。

注册表事实（本机 1.4.2 实测，别照抄网上旧说法）：
    HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\MMDevices\\Audio\\Render\\{端点GUID}\\FxProperties
        {d04e05a6-594b-4fb6-a80d-01af5eed7d1d},5 = {EACD2258-...}  EqualizerAPO Pre-Mix  (SFX/流效果)
        {d04e05a6-594b-4fb6-a80d-01af5eed7d1d},6 = {EC1CC9CE-...}  EqualizerAPO Post-Mix (MFX/模式效果)
        {d04e05a6-594b-4fb6-a80d-01af5eed7d1d},7 = {EC1CC9CE-...}  EqualizerAPO Post-Mix (EFX/端点效果)
    没挂过的设备这几项是微软默认（{C9453E73-...} / {13AB3EBD-...}）或者根本没有。

挂载位置的取舍（踩过）：
    已经挂好的设备一律不动。有人用 ,5+,6（本机 HyperX），有人用 ,5+,7（本机 Realtek），
    两种都能跑。新设备统一写 ,5+,7（EFX）。绝不把已挂设备改成另一种组合 ——
    两个 Post-Mix 同时存在会让 APO 处理两遍，EQ 效果翻倍，用户只会觉得「声音怪」。

结果怎么回传（踩过）：
    Start-Process 拿不到子进程 stdout；写临时文件也不行 —— 提权可能落到另一个
    管理员账户，写不进当前用户的 TEMP。所以成败只看退出码，失败原因从 stderr 拿，
    挂没挂上直接复读注册表。
"""
from __future__ import annotations

import ctypes
import re
import subprocess
import sys
import tempfile
import time
import uuid
import winreg
from ctypes import wintypes
from pathlib import Path
from typing import Dict, List, Optional, Tuple

try:
    from . import apo
except ImportError:  # 直接跑脚本时
    import apo  # type: ignore

# 随包带走的安装器（NSIS，/S 静默，默认装到 %ProgramFiles%\EqualizerAPO）
BUNDLED_INSTALLER = "EqualizerAPO-x64-1.4.2.exe"

# APO 自己的两个 APO 类，反查 HKLM\SOFTWARE\Classes\CLSID 得到
APO_PRE = "{EACD2258-FCAC-4FF4-B36D-419E924A6D79}"    # EqualizerAPO Pre-Mix Class
APO_POST = "{EC1CC9CE-FAED-4822-828A-82A81A6F018F}"   # EqualizerAPO Post-Mix Class

FX_PROPS = "{d04e05a6-594b-4fb6-a80d-01af5eed7d1d}"
SLOT_SFX = FX_PROPS + ",5"
SLOT_MFX = FX_PROPS + ",6"
SLOT_EFX = FX_PROPS + ",7"

NAME_KEY = "{a45c254e-df1c-4efd-8020-67d146a850e0},2"
RENDER_ROOT = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render"
STATE_ACTIVE = 0x1

_READ = winreg.KEY_READ | winreg.KEY_WOW64_64KEY
_WRITE = winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY

CREATE_NO_WINDOW = 0x08000000

# ---- 提权跑一个 exe 并等它退出 ----
# 走 ShellExecuteEx 而不是 powershell Start-Process：后者要把路径和参数拼进
# 一行命令，得同时过 Windows 命令行和 PowerShell 两层转义，用户机器上路径
# 带空格、中文、单引号都可能把参数截断成 0xFFFD0000。ShellExecuteEx 直接
# 传 路径/参数 两个字段，没有转义问题。
SEE_MASK_NOCLOSEPROCESS = 0x00000040
# 别让 shell 自己弹「Windows 找不到文件」这种系统框：它会盖在燧镜上面，
# 用户看到的是一个跟自己的操作完全无关的报错。错误一律由我们自己回中文。
SEE_MASK_FLAG_NO_UI = 0x00000400
SW_SHOWNORMAL = 1
WAIT_OBJECT_0 = 0x00000000
ERROR_CANCELLED = 1223


class _SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("fMask", wintypes.ULONG),
        ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR),
        ("lpFile", wintypes.LPCWSTR),
        ("lpParameters", wintypes.LPCWSTR),
        ("lpDirectory", wintypes.LPCWSTR),
        ("nShow", ctypes.c_int),
        ("hInstApp", wintypes.HINSTANCE),
        ("lpIDList", ctypes.c_void_p),
        ("lpClass", wintypes.LPCWSTR),
        ("hkeyClass", wintypes.HKEY),
        ("dwHotKey", wintypes.DWORD),
        ("hIcon", wintypes.HANDLE),
        ("hProcess", wintypes.HANDLE),
    ]


_shell32 = ctypes.WinDLL("shell32", use_last_error=True)
_shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_SHELLEXECUTEINFOW)]
_shell32.ShellExecuteExW.restype = wintypes.BOOL
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_kernel32.WaitForSingleObject.restype = wintypes.DWORD
_kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
_kernel32.GetExitCodeProcess.restype = wintypes.BOOL


def _run_and_wait(path, params: str = "", timeout: float = 600.0) -> Tuple[bool, str]:
    """起一个 exe（必要时提权）并等它退出，拿真实退出码。

    已经是管理员就不加 runas，少一次多余的确认框。
    UAC 被关掉时 ShellExecuteEx 直接失败、错误码 1223，不再靠猜文本。
    """
    # 文件不在就当场返回。交给 shell 去试它会弹一个系统错误框，很吓人。
    if not Path(str(path)).is_file():
        return False, f"找不到：{path}"

    sei = _SHELLEXECUTEINFOW()
    sei.cbSize = ctypes.sizeof(_SHELLEXECUTEINFOW)
    sei.fMask = SEE_MASK_NOCLOSEPROCESS | SEE_MASK_FLAG_NO_UI
    sei.lpVerb = "runas" if not is_admin() else None
    sei.lpFile = str(path)
    sei.lpParameters = params or None
    sei.nShow = SW_SHOWNORMAL

    if not _shell32.ShellExecuteExW(ctypes.byref(sei)):
        code = ctypes.get_last_error()
        if code == ERROR_CANCELLED:
            return False, "已取消（UAC 被关掉了）"
        return False, f"起不来（错误码 {code}）"

    handle = sei.hProcess
    if not handle:
        # 没拿到句柄就没法等，只能当它自己跑完了
        return True, ""

    try:
        rc = _kernel32.WaitForSingleObject(handle, int(timeout * 1000))
        if rc != WAIT_OBJECT_0:
            return False, "跑太久了（超过 %d 秒）" % int(timeout)
        code = wintypes.DWORD()
        if not _kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False, "读不到退出码"
    finally:
        _kernel32.CloseHandle(handle)

    if code.value == ERROR_CANCELLED:
        return False, "已取消（UAC 被关掉了）"
    if code.value != 0:
        return False, f"返回 {code.value}"
    return True, ""


# ---------------------------------------------------------------------------
# 路径与权限
# ---------------------------------------------------------------------------
def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def installer_path() -> Path:
    return app_dir() / "bundled" / BUNDLED_INSTALLER


def installer_ready() -> bool:
    try:
        return installer_path().is_file()
    except OSError:
        return False


def is_installed() -> bool:
    return apo.is_installed()


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------------------
# 端点枚举
# ---------------------------------------------------------------------------
def _read_values(path: str) -> Dict[str, object]:
    out: Dict[str, object] = {}
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0, _READ)
    except OSError:
        return out
    try:
        i = 0
        while True:
            try:
                name, value, _type = winreg.EnumValue(key, i)
            except OSError:
                break
            i += 1
            out[name] = value
    finally:
        key.Close()
    return out


def _read_endpoint(guid: str) -> Optional[dict]:
    base = f"{RENDER_ROOT}\\{guid}"
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base, 0, _READ)
    except OSError:
        return None
    try:
        try:
            state = int(winreg.QueryValueEx(key, "DeviceState")[0])
        except OSError:
            state = 0
    finally:
        key.Close()

    props = _read_values(base + "\\Properties")
    fx = _read_values(base + "\\FxProperties")

    name = str(props.get(NAME_KEY) or "").strip()
    s_sfx = str(fx.get(SLOT_SFX) or "").upper()
    s_mfx = str(fx.get(SLOT_MFX) or "").upper()
    s_efx = str(fx.get(SLOT_EFX) or "").upper()
    has_pre = s_sfx == APO_PRE.upper()
    has_post = s_mfx == APO_POST.upper() or s_efx == APO_POST.upper()

    return {
        "guid": guid,
        "name": name,
        "state": state,
        "active": bool(state & STATE_ACTIVE),
        "fx": fx,
        # 两个都在才算真挂上：只有一个时 APO 会加载但声音被旁路，比没挂更迷惑
        "mounted": bool(has_pre and has_post),
        "partial": bool((has_pre or has_post) and not (has_pre and has_post)),
        "slot": "sfx+mfx" if s_mfx == APO_POST.upper() else ("sfx+efx" if has_post else ""),
    }


def guids() -> List[str]:
    out: List[str] = []
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, RENDER_ROOT, 0, _READ)
    except OSError:
        return out
    try:
        i = 0
        while True:
            try:
                out.append(winreg.EnumKey(root, i))
            except OSError:
                break
            i += 1
    finally:
        root.Close()
    return out


def endpoints(active_only: bool = True) -> List[dict]:
    """所有输出端点。active_only=True 只保留当前接通的。"""
    items = []
    for guid in guids():
        ep = _read_endpoint(guid)
        if ep is None:
            continue
        if active_only and not ep["active"]:
            continue
        items.append(ep)
    items.sort(key=lambda e: (not e["mounted"], e["name"] or "zzz"))
    return items


def guid_of(device_id: str) -> str:
    """把 MMDevice 的 `{0.0.0.00000000}.{guid}` 拆成注册表的 `{guid}`。"""
    s = str(device_id or "").strip()
    if "}." in s:
        s = s.rsplit("}.", 1)[-1]
    if not s:
        return ""
    m = re.search(r"\{[0-9A-Fa-f\-]{36}\}", s)
    return m.group(0) if m else ""


def default_guid() -> str:
    try:
        from . import audioout
    except ImportError:  # 直接跑脚本时
        import audioout  # type: ignore
    try:
        return guid_of(audioout.get_default_render())
    except Exception:  # noqa: BLE001
        return ""


def is_mounted(guid: str) -> bool:
    """这个端点是不是已经挂着 APO 了。"""
    ep = _read_endpoint(str(guid or "").strip())
    return bool(ep and ep["mounted"])


def status() -> dict:
    """给界面用的一句话状态。"""
    installed = apo.is_installed()
    eps = endpoints(active_only=True) if installed else []
    dg = default_guid()
    default_ep = next((e for e in eps if e["guid"].upper() == dg.upper()), None)
    return {
        "installed": installed,
        "installer": installer_ready(),
        "endpoints": eps,
        "default_guid": dg,
        "default_mounted": bool(default_ep and default_ep["mounted"]),
        "mounted": sum(1 for e in eps if e["mounted"]),
        "active": len(eps),
        "admin": is_admin(),
    }


# ---------------------------------------------------------------------------
# 提权执行
# ---------------------------------------------------------------------------
def _ps_quote(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"


def _run_elevated(script: str, timeout: float = 300.0) -> Tuple[bool, str]:
    """把 PowerShell 脚本提权跑一遍，返回 (退出码为 0, 错误文本)。只弹一次 UAC。"""
    tag = uuid.uuid4().hex[:10]
    logs = [
        Path(tempfile.gettempdir()) / f"flint_apo_{tag}.log",
        Path(r"C:\ProgramData") / f"flint_apo_{tag}.log",
    ]
    for p in logs:
        try:
            p.unlink()
        except OSError:
            pass
    script = script.replace("__LOGS__", ",".join("'%s'" % p for p in logs))

    ps1 = Path(tempfile.gettempdir()) / f"flint_apo_{tag}.ps1"
    try:
        ps1.write_text(script, encoding="utf-8-sig")
    except OSError as exc:
        return False, f"写临时脚本失败：{exc}"

    # -ArgumentList 必须传单字符串：数组形式下元素被原样拼进命令行，
    # 路径一带引号就解析错，实测拿到 0xFFFD0000（等于压根没起来）。
    argstr = '-NoProfile -ExecutionPolicy Bypass -File "%s"' % ps1
    # UAC 被关掉时 PowerShell 只抛一句英文，退出码也还是 1，分不清是"没权限"
    # 还是"脚本内部失败"。这里自己编码：1223 = 提权被取消，1222 = 起不来，
    # 顺便把原始异常塞进流水，免得又变成"没有输出"。
    launcher = (
        "$ErrorActionPreference = 'Stop'\n"
        "try {\n"
        "    $p = Start-Process -FilePath 'powershell.exe' -Verb RunAs -Wait -PassThru "
        "-ArgumentList %s\n"
        "    try { Out-File -LiteralPath '%s' -InputObject ('LAUNCH ok exit=' + $p.ExitCode) "
        "-Encoding utf8 -Append } catch { }\n"
        "    exit $p.ExitCode\n"
        "} catch {\n"
        "    try { Out-File -LiteralPath '%s' "
        "-InputObject ('LAUNCH-ERR ' + $_.Exception.GetType().Name + ': ' + $_.Exception.Message) "
        "-Encoding utf8 -Append } catch { }\n"
        "    exit 1223\n"
        "}\n"
    ) % (_ps_quote(argstr), logs[0], logs[0])
    proc = None
    try:
        if is_admin():
            # 燧镜自己就是管理员启动的（右键「以管理员身份运行」），
            # 这时候再弹一次 UAC 纯属多余，直接跑
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1)],
                capture_output=True,
                timeout=timeout,
                creationflags=CREATE_NO_WINDOW,
            )
        else:
            # launcher 单独落成文件：塞进 -Command 的一行式要过 Windows 命令行
            # 和 PowerShell 两层转义，双引号随时被吃掉，出错还只剩一个 exit 1
            launcher_ps1 = Path(tempfile.gettempdir()) / f"flint_apo_{tag}_launch.ps1"
            launcher_ps1.write_text(launcher, encoding="utf-8-sig")
            try:
                proc = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                     "-File", str(launcher_ps1)],
                    capture_output=True,
                    timeout=timeout,
                    creationflags=CREATE_NO_WINDOW,
                )
            finally:
                try:
                    launcher_ps1.unlink()
                except OSError:
                    pass
    except subprocess.TimeoutExpired:
        return False, "提权操作超时（可能卡在 UAC 弹窗上）"
    except OSError as exc:
        return False, f"起提权进程失败：{exc}"
    finally:
        try:
            ps1.unlink()
        except OSError:
            pass

    if proc is None:
        return False, "提权进程没有返回"

    err = (proc.stderr or b"").decode("utf-8", "replace").strip()
    out = (proc.stdout or b"").decode("utf-8", "replace").strip()

    # 提权进程自己记的流水，比 stderr 可信
    trail = ""
    for p in logs:
        try:
            if p.is_file():
                trail = p.read_text(encoding="utf-8", errors="replace").strip()
                p.unlink()
                break
        except OSError:
            pass

    text = trail or err or out
    if proc.returncode == 0:
        return True, text
    if proc.returncode == 1223:
        return False, ("提权窗口被关掉了 —— 标准账户改音频设备必须在弹窗里输入管理员密码，"
                       "或者先把燧镜用「以管理员身份运行」打开，就不用每次输")
    if proc.returncode == 1222:
        return False, f"起不来提权进程：{text or '没有输出'}"
    if "取消" in text or "cancel" in text.lower():
        text = "已取消（改音频设备需要管理员权限）"
    return False, text or f"提权进程返回 {proc.returncode}（0x{proc.returncode & 0xFFFFFFFF:08X}）"


# ---------------------------------------------------------------------------
# 挂载 / 摘除
# ---------------------------------------------------------------------------
_PS_HEAD = r"""
$K    = '{d04e05a6-594b-4fb6-a80d-01af5eed7d1d}'
$pre  = '{EACD2258-FCAC-4FF4-B36D-419E924A6D79}'
$post = '{EC1CC9CE-FAED-4822-828A-82A81A6F018F}'
# 用 reg.exe 而不是 Set-ItemProperty：MMDevices 这几个键 ACL 只给了
# Administrators 一个 SetValue，PowerShell 的注册表 provider 在这类键上
# 会返回"不允许所请求的注册表访问权"，reg.exe 走的是正常 API，报错也直白
$base = 'HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render'
$fail = $false

# RunAs 走的是 ShellExecute，不支持重定向，子进程的 stderr 根本回不来。
# 所以失败原因只能自己往文件里记。注意这台机器的 C:\Windows\Temp 连管理员
# 都写不进（Access denied），所以日志一律落在当前用户的 TEMP。
$logs = __LOGS__
function Note($m) {
    $line = '{0} {1}' -f (Get-Date -Format 'HH:mm:ss'), $m
    foreach ($f in $logs) {
        try { Out-File -LiteralPath $f -InputObject $line -Encoding utf8 -Append -ErrorAction Stop; return }
        catch { }
    }
}
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
Note ('START admin={0} user={1} pid={2}' -f $isAdmin, $env:USERNAME, $PID)
"""

_PS_RESTART = r"""
try { Stop-Service -Name audiosrv -Force -ErrorAction Stop } catch { }
try { Stop-Service -Name AudioEndpointBuilder -Force -ErrorAction Stop } catch { }
Start-Sleep -Milliseconds 900
try { Start-Service -Name AudioEndpointBuilder -ErrorAction Stop }
catch { $fail = $true; Note "起 AudioEndpointBuilder 失败: $($_.Exception.Message)" }
Start-Sleep -Milliseconds 600
try { Start-Service -Name audiosrv -ErrorAction Stop }
catch { $fail = $true; Note "起 audiosrv 失败: $($_.Exception.Message)" }
"""


def _write_fx(guid: str, pairs: List[Tuple[str, str]]) -> Tuple[bool, str]:
    """往端点的 FxProperties 写值。

    必须用 winreg 精确只请求 KEY_SET_VALUE。reg.exe 和 PowerShell 的
    Set-ItemProperty 打开键时都要 KEY_WRITE，而 KEY_WRITE 里含
    KEY_CREATE_SUB_KEY —— MMDevices 下这几个键的 ACL 中没有任何组有
    CreateSubKey（只有 audiosrv / AudioEndpointBuilder / TrustedInstaller 有），
    所以它们一律报"拒绝访问"，管理员也一样。BUILTIN\\Users 自带 SetValue，
    因此只请求 KEY_SET_VALUE 时普通账户也能写：挂载设备根本不需要提权。
    """
    path = f"{RENDER_ROOT}\\{guid}\\FxProperties"
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0, _WRITE)
    except FileNotFoundError:
        # 端点从没启用过任何音效时 FxProperties 可能还没被系统建出来。
        # 父键 ACL 里没有 CreateSubKey，正常建不出来，试一次再说：成了最好，
        # 不成也不能拦着用户 —— 去系统「声音 → 属性 → 增强」随便勾一下就
        # 由 AudioEndpointBuilder 自己建好了。
        try:
            key = winreg.CreateKeyEx(
                winreg.HKEY_LOCAL_MACHINE, path, 0, _WRITE | winreg.KEY_CREATE_SUB_KEY)
        except OSError:
            return False, "这台设备还没有音效注册表项：先在系统「声音 → 属性 → 增强」里勾一下再试"
    except PermissionError:
        return False, "注册表不允许写（可能被组策略限制）"
    except OSError as exc:
        return False, f"打开注册表失败：{exc}"
    try:
        for name, value in pairs:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
    except PermissionError:
        return False, "写值被拒（权限不足）"
    except OSError as exc:
        return False, f"写值失败：{exc}"
    finally:
        key.Close()
    return True, ""


def mount(targets: List[str], restart: bool = True) -> Tuple[bool, str]:
    """把指定端点挂上 APO。

    只补齐缺的那一半，已经挂好的原样不动：给已挂设备换槽位会让两个
    Post-Mix 同时存在，APO 处理两遍、EQ 翻倍。partial（只有一半）也在这里修。
    """
    want = [g for g in (str(x).strip() for x in targets) if g]
    if not want:
        return False, "没有要挂的设备"

    done, skip = 0, 0
    miss: List[str] = []
    for g in want:
        ep = _read_endpoint(g) or {}
        fx = ep.get("fx") or {}
        has_pre = str(fx.get(SLOT_SFX) or "").upper() == APO_PRE.upper()
        has_post = (str(fx.get(SLOT_MFX) or "").upper() == APO_POST.upper()
                    or str(fx.get(SLOT_EFX) or "").upper() == APO_POST.upper())
        if has_pre and has_post:
            skip += 1
            continue

        pairs = []
        if not has_pre:
            pairs.append((SLOT_SFX, APO_PRE))
        if not has_post:
            pairs.append((SLOT_EFX, APO_POST))
        ok, msg = _write_fx(g, pairs)
        after = _read_endpoint(g) or {}
        if ok and after.get("mounted"):
            done += 1
        else:
            miss.append(f"{ep.get('name') or g}：{msg or '写完了但读回来还没挂上'}")

    if miss and not done:
        return False, "；".join(miss)
    parts = []
    if done:
        parts.append(f"挂上 {done} 个设备")
    if skip:
        parts.append(f"{skip} 个本来就已经挂着")
    if miss:
        parts.append("没成：" + "；".join(miss))
    note = ""
    if done and restart:
        rok, _ = restart_audio()
        note = ("，音频服务已重启" if rok
                else "，音频服务没能重启（要管理员权限）：切一次输出设备或重启电脑后生效")
    return True, "；".join(parts) + note


def unmount(targets: List[str], restart: bool = True) -> Tuple[bool, str]:
    """摘掉挂载。删掉这几项后系统会回落到默认 APO。同样不需要提权。"""
    want = [g for g in (str(x).strip() for x in targets) if g]
    if not want:
        return False, "没有要摘的设备"

    need = [g for g in want if (_read_endpoint(g) or {}).get("mounted")]
    if not need:
        return True, "本来就没挂"

    removed, miss = 0, []
    for g in need:
        path = f"{RENDER_ROOT}\\{g}\\FxProperties"
        try:
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0, _WRITE)
        except OSError as exc:
            miss.append(f"{g}：{exc}")
            continue
        try:
            for slot in (SLOT_SFX, SLOT_MFX, SLOT_EFX):
                try:
                    winreg.DeleteValue(key, slot)
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    miss.append(f"{g} 的 {slot}：{exc}")
        finally:
            key.Close()
        if not (_read_endpoint(g) or {}).get("mounted"):
            removed += 1
        else:
            miss.append(f"{g}：删完还挂着")

    if miss and not removed:
        return False, "；".join(miss)
    note = ""
    if removed and restart:
        rok, _ = restart_audio()
        note = ("，音频服务已重启" if rok
                else "，音频服务没能重启（要管理员权限），重启电脑后生效")
    head = f"已摘掉 {removed} 个设备的挂载" if removed else "没动到任何设备"
    tail = ("；" + "；".join(miss)) if miss else ""
    return True, head + tail + note


def restart_audio() -> Tuple[bool, str]:
    """重启音频服务，让端点重新读一遍 FxProperties。

    只在已经是管理员时才做：为一个服务重启再让用户点一次 UAC 太不值，
    而且确认框在后台进程里很容易一闪就被关掉。没权限就交给"切一次
    输出设备 / 重启电脑"兜底，不影响挂载结果本身。
    """
    if not is_admin():
        return False, "要管理员权限才能重启音频服务"
    body = _PS_HEAD + _PS_RESTART + '\nNote "END fail=$fail"\nif ($fail) { exit 1 } else { exit 0 }\n'
    ok, err = _run_elevated(body)
    return ok, (err or "音频服务已重启")


# ---------------------------------------------------------------------------
# 安装
# ---------------------------------------------------------------------------
def install(timeout: float = 600.0) -> Tuple[bool, str]:
    """静默装 APO。已装则直接返回。

    这是整条链路里唯一需要提权的动作。装完之后写配置、挂设备都不需要
    管理员，用户一辈子只会看到这一次 UAC。
    """
    if apo.is_installed():
        return True, "已经装过了"

    if not sys.maxsize > 2 ** 32:
        return False, "32 位程序装不了 64 位版 Equalizer APO，请用 64 位版燧镜"

    exe = installer_path()
    if not exe.is_file():
        return False, f"随包的安装器不见了：{exe}"

    ok, err = _run_and_wait(exe, "/S", timeout)
    if not ok:
        return False, err or "安装失败"

    # NSIS 有时候退出码 0 但其实没落盘，以 config.txt 是否存在为准
    for _ in range(24):
        if apo.is_installed():
            return True, "已安装 Equalizer APO 1.4.2"
        time.sleep(0.5)
    return False, "安装器跑完了但没找到 config.txt，可能被安全软件拦了"


# ---------------------------------------------------------------------------
# 一键就位
# ---------------------------------------------------------------------------
def setup_all(restart: bool = True, targets: Optional[List[str]] = None) -> Tuple[bool, str]:
    """一键：装 APO（要提权）+ 把要用的设备挂上（不需要提权）。

    默认只挂当前默认输出设备。不一次挂全部是有意的：
    - 虚拟声卡（VB-Cable、串流扬声器、入梦扬声器）挂上 APO 会把推流那边的
      声音一起改掉，那些设备本来就不该过均衡器；
    - HDMI / 显示器音频平时不用，挂上去等于白写注册表；
    - 挂得越多，将来换设备时越容易出现"这台其实早就挂着"的困惑。

    真想用第二台（比如音箱切着用），Alt+Z 切过去时卡片会提示「挂上这台」，
    那一下单独挂，不需要任何权限。

    提权只花在装 APO 这一个动作上；挂载走 winreg 的 KEY_SET_VALUE，
    普通账户就能写。
    """
    notes: List[str] = []

    if not apo.is_installed():
        ok, msg = install()
        if not ok:
            return False, f"安装失败：{msg}"
        notes.append(msg)
        time.sleep(1.5)   # 等设备端点枚举刷新

    if targets is None:
        gid = default_guid()
        targets = [gid] if gid else []

    if not targets:
        return False, "；".join(notes + ["读不到当前默认输出设备"])

    ok, msg = mount(targets, restart=False)
    notes.append(msg)
    if not ok:
        return False, "；".join(notes)

    if restart:
        rok, _ = restart_audio()
        notes.append("音频服务已重启" if rok
                     else "音频服务没能重启（要管理员权限）：切换一次输出设备，或重启电脑后生效")
    return True, "；".join(notes)
