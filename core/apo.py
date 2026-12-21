# -*- coding: utf-8 -*-
"""Equalizer APO 配置读写：燧镜只生成文本，不碰音频流。

设计约束（都踩过）：
- `Include:` 必须插在 config.txt 最前面。`Device:` 的作用域延续到下一个
  `Device:`，追加到末尾会被用户自己的设备段吞掉。
- 写文件一律 tmp + os.replace。APO 盯的是目录，直接 open(w) 会让它读到
  半截空文件，听感是明显一声闷。
- 一个设备段只写一条 `GraphicEQ`，两条会级联叠加。
- 不生成任何 `Channel:` 行，左右必须对称（静风引擎的增益是左右共用一套）。
- 只允许一条 `Preamp:`，bypass 也要显式写 `+0.0`，不能省。
"""
from __future__ import annotations

import os
import re
import shutil
import struct
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

APO_DIR = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "EqualizerAPO"
CONFIG_NAME = "config.txt"
INCLUDE_NAME = "flint.txt"
BACKUP_NAME = "config.txt.before_flint"

# AutoEq 的十段固定频点，换任何别的数字都会和它的增益错位
EQ_FREQS: Tuple[int, ...] = (32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)
EQ_BANDS = len(EQ_FREQS)

# 燧镜托管的插件目录名，落在 %LOCALAPPDATA%\FlintMirror\ 下
VST_DIR_NAME = "VSTPlugins"


# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------
def apo_dir() -> Path:
    return APO_DIR


def config_path() -> Path:
    return APO_DIR / "config" / CONFIG_NAME


def profile_path() -> Path:
    return APO_DIR / "config" / INCLUDE_NAME


def vst_dir() -> Path:
    """燧镜托管的可写插件目录，调用时保证存在。

    不用 APO 自己在 Program Files 下的 VSTPlugins：那个目录对
    `BUILTIN\\Users` 只有 (I)(RX)，标准权限下连一个 dll 都写不进去。
    插件放这里、配置里写绝对路径，一次权限都不用要。
    """
    base = (os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
            or str(Path.home()))
    folder = Path(base) / "FlintMirror" / VST_DIR_NAME
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def is_installed() -> bool:
    """装没装只看 config.txt 在不在，比查注册表稳，也不怕权限。"""
    try:
        return config_path().is_file()
    except OSError:
        return False


# ---------------------------------------------------------------------------
# VST 插件校验
#
# 为什么自己解析 PE 而不是 ctypes.WinDLL 试加载：WinDLL 会真的把 dll 映射进
# 宿主进程并跑它的 DllMain。插件带初始化副作用、或者架构跟宿主不符时，宿主
# 当场就崩了 —— 一个模组传错文件不该有这个下场。只读文件头没有这些风险。
# ---------------------------------------------------------------------------
PE_MACHINE_X64 = 0x8664
PE_MACHINE_X86 = 0x014C
VST_EXPORTS = ("VSTPluginMain", "main")


def _rva_to_offset(rva: int, sections: List[Tuple[int, int, int, int]]) -> Optional[int]:
    """RVA 换算成文件偏移。sections 每项是 (VirtualAddress, VirtualSize, RawPtr, RawSize)。"""
    for va, vsize, raw_ptr, raw_size in sections:
        span = max(vsize, raw_size)
        if va <= rva < va + span:
            return raw_ptr + (rva - va)
    return None


def _pe_exports(path: Path) -> Optional[List[str]]:
    """读导出名表。读不出来返回 None（不是 PE 或结构损坏）。"""
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 0x40 or data[:2] != b"MZ":
        return None
    lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    if lfanew + 24 > len(data) or data[lfanew:lfanew + 4] != b"PE\0\0":
        return None

    coff = lfanew + 4
    num_sections = struct.unpack_from("<H", data, coff + 2)[0]
    opt_size = struct.unpack_from("<H", data, coff + 16)[0]
    opt = coff + 20
    if opt + 2 > len(data):
        return None
    magic = struct.unpack_from("<H", data, opt)[0]
    dd = opt + (112 if magic == 0x020B else 96)      # DataDirectory 起点
    if dd + 8 > len(data):
        return None
    export_rva = struct.unpack_from("<I", data, dd)[0]
    if not export_rva:
        return []

    sec = opt + opt_size
    sections: List[Tuple[int, int, int, int]] = []
    for i in range(num_sections):
        off = sec + i * 40
        if off + 40 > len(data):
            break
        vsize, va, raw_size, raw_ptr = struct.unpack_from("<IIII", data, off + 8)
        sections.append((va, vsize, raw_ptr, raw_size))

    exp_off = _rva_to_offset(export_rva, sections)
    if exp_off is None or exp_off + 40 > len(data):
        return None
    num_names = struct.unpack_from("<I", data, exp_off + 24)[0]
    names_rva = struct.unpack_from("<I", data, exp_off + 32)[0]
    names_off = _rva_to_offset(names_rva, sections)
    if names_off is None:
        return None

    out: List[str] = []
    for i in range(min(num_names, 1024)):
        pos = names_off + i * 4
        if pos + 4 > len(data):
            break
        name_off = _rva_to_offset(struct.unpack_from("<I", data, pos)[0], sections)
        if name_off is None:
            continue
        end = data.find(b"\0", name_off)
        if end < 0:
            continue
        out.append(data[name_off:end].decode("ascii", "replace"))
    return out


def vst_check(path: Path) -> Tuple[bool, str]:
    """写盘前校验插件。任何一条不过就返回 (False, 原因)，且不要写那一行。"""
    try:
        p = Path(str(path or "").strip().strip('"'))
    except (TypeError, ValueError):
        return False, "插件路径不合法"
    if not p.is_file():
        return False, f"插件文件不存在：{p}"
    if p.suffix.lower() != ".dll":
        return False, "不是 .dll 文件"
    try:
        if p.stat().st_size <= 0:
            return False, "插件文件是空的"
    except OSError as exc:
        return False, f"读不到插件：{exc}"

    try:
        with open(p, "rb") as f:
            head = f.read(0x40)
            if len(head) < 0x40 or head[:2] != b"MZ":
                return False, "不是 Windows DLL（缺 MZ 头）"
            lfanew = struct.unpack_from("<I", head, 0x3C)[0]
            f.seek(lfanew)
            pe = f.read(6)
    except OSError as exc:
        return False, f"读不到插件：{exc}"

    if len(pe) < 6 or pe[:4] != b"PE\0\0":
        return False, "PE 头损坏"
    machine = struct.unpack_from("<H", pe, 4)[0]
    if machine == PE_MACHINE_X86:
        return False, "这是 32 位插件，APO 是 64 位进程，加载不了"
    if machine != PE_MACHINE_X64:
        return False, f"架构不符（Machine=0x{machine:04X}），需要 x64"

    try:
        names = _pe_exports(p)
    except (OSError, struct.error):
        names = None
    if names is None:
        return False, "导出表读不出来，不是有效的 DLL"
    if not any(n in VST_EXPORTS for n in names):
        return False, "没有 VSTPluginMain / main 导出，不是 VST2 插件"
    return True, ""


def vst_install(src: str, tag: str = "") -> Tuple[bool, str]:
    """校验 src，通过后复制进 vst_dir()，返回 (ok, 落地后的绝对路径)。

    文件名加 {tag}_ 前缀，避免多个模组各自带一份同名插件时互相顶掉。
    """
    p = Path(str(src or "").strip().strip('"'))
    ok, why = vst_check(p)
    if not ok:
        return False, why

    safe = "".join(ch for ch in str(tag or "").strip()
                   if ch.isalnum() or ch in "._-")
    name = f"{safe}_{p.name}" if safe else p.name
    dst = vst_dir() / name
    try:
        if dst.is_file() and dst.stat().st_size == p.stat().st_size:
            return True, str(dst)
        shutil.copy2(p, dst)
    except OSError as exc:
        return False, f"复制插件失败：{exc}"
    return True, str(dst)


# ---------------------------------------------------------------------------
# 数值
# ---------------------------------------------------------------------------
def preamp_for(bands: Iterable[float]) -> float:
    """抬了多少压回多少，再留半 dB 余量。

    不留余量的话，用户一抬低音就削波，会当成 bug 报上来。
    """
    vals = [float(b) for b in bands]
    peak = max(vals) if vals else 0.0
    return round(-max(0.0, peak) - 0.5, 1)


def format_bands(bands: Iterable[float]) -> str:
    vals = list(bands)
    if len(vals) != EQ_BANDS:
        raise ValueError(f"频段数必须是 {EQ_BANDS}，收到 {len(vals)}")
    return "; ".join(f"{fc:g} {g:+.1f}" for fc, g in zip(EQ_FREQS, vals))


def _clean_device(name: str) -> str:
    """设备名要能安全落在配置里：去换行、去首尾空格。"""
    return " ".join(str(name or "").split())


def device_pattern(name: str) -> str:
    """把设备名写成 APO 的 `Device:` 匹配式。

    APO 的规则只有一个：按空格切词，每个词都要能在
    `Device_name Connection_name GUID` 里找到，**没有任何通配符**。
    所以这里绝不能加 `*` —— 加了以后 `*HyperX`、`Sound*` 这两个词永远找不到，
    整段配置会被静默忽略（实测：`Device: *HyperX Virtual Surround Sound*` 配
    `Preamp: -20 dB` 只掉 5 dB，写成 `Device: HyperX` 掉 25 dB）。

    系统里的端点全名是「头戴式耳机 (HyperX Virtual Surround Sound)」这种
    中文前缀 + 括号英文，而 APO 读配置的编码不一定吃中文。所以优先取括号
    里那截（通常就是驱动名，纯 ASCII）。
    """
    dev = _clean_device(name).strip("*").strip()
    if not dev:
        return ""
    m = re.search(r"[(（](.+)[)）]\s*$", dev)
    if m and m.group(1).strip():
        inner = m.group(1).strip()
        if inner.isascii():
            dev = inner
    return dev


def _strip_pattern(text: str) -> str:
    """把 `*名字*` 还原成 `名字`，回读时用。"""
    return _clean_device(text).strip("*").strip()


# ---------------------------------------------------------------------------
# 生成配置文本
# ---------------------------------------------------------------------------
def build_profile_text(profiles: Dict[str, dict],
                       extras: Optional[Dict[str, List[dict]]] = None) -> str:
    """把 {设备名: {bands, enabled, preamp}} 拼成 flint.txt 的内容。

    设备名为空字符串表示不限定设备（全局生效）。多个设备各写一段，
    APO 按当前默认设备自动取对应那段，切换时不需要重写。

    extras 是模组总线送来的额外段落：{设备名: [{"label": 名字, "bands": [十段]}]}。
    同一设备段里多条 GraphicEQ 会级联相加，所以 Preamp 必须按
    「主 EQ + 所有模组」的合成曲线重算 —— 否则模组一抬低音就削波。
    没有模组参与时，行为和以前一模一样。
    """
    extras = extras or {}
    # device 为空串的声明是「所有设备都叠」，不能单独写一段 —— APO 的 Device:
    # 作用域延续到下一个 Device:，末尾那段会被上一段吞掉，还会各算各的 Preamp
    # 导致削波。所以它并进每个设备段一起算。
    global_items = list(extras.get("") or [])

    profs = dict(profiles)
    if not profs and global_items:
        # 一条曲线都没存过、只有模组在全局叠：写一段无 Device: 头的
        profs = {"": {"bands": [0.0] * EQ_BANDS, "enabled": False, "preamp": 0.0}}

    out: List[str] = []
    for device, prof in profs.items():
        dev = _clean_device(device)
        enabled = bool(prof.get("enabled", False))
        bands = [float(b) for b in (prof.get("bands") or [0.0] * EQ_BANDS)]
        merged = (list(extras.get(dev) or []) + global_items) if dev else list(global_items)

        if dev:
            out.append(f"Device: {device_pattern(dev)}")

        if not enabled and not merged:
            # 原版：只留一条 +0.0。省掉这条会让上次的负值留着，整体电平掉下去
            out.append("Preamp: +0.0 dB")
            out.append("")
            continue

        if merged:
            total = list(bands) if enabled else [0.0] * EQ_BANDS
            for ex in merged:
                rows = [float(b) for b in (ex.get("bands") or [])]
                if len(rows) != EQ_BANDS:
                    continue
                for i in range(EQ_BANDS):
                    total[i] += rows[i]
            preamp = round(-max(0.0, max(total)) - 0.5, 1)
        else:
            preamp = prof.get("preamp")
            if preamp is None:
                preamp = preamp_for(bands)

        out.append(f"Preamp: {float(preamp):+.1f} dB")
        if enabled:
            out.append(f"GraphicEQ: {format_bands(bands)}")
        for ex in merged:
            rows = [float(b) for b in (ex.get("bands") or [])]
            if len(rows) != EQ_BANDS:
                continue
            label = " ".join(str(ex.get("label") or "mod").split())
            out.append(f"# mod: {label}")
            out.append(f"GraphicEQ: {format_bands(rows)}")

        # 插件行一律排在所有 GraphicEQ 之后：前面的曲线先定音色，插件再在它
        # 上面处理；顺序反过来的话插件输出也会被 EQ 改一遍。写一个指向不存在
        # 文件的 VSTPlugin 行会让 APO 旁路整段配置，所以找不到就只写注释。
        #
        # 命令名只有一种写法：`VSTPlugin: Library "<绝对路径>"`。
        # 写成 `Plugin: VST "…"` 或 `VSTPlugin: "…"` 都不在 APO 的命令表里，
        # 整行被静默丢弃 —— 不报错、日志也没有，表现为「配置看着对，就是没效果」。
        # 三种写法都用 Benchmark.exe -v 验过：只有 Library 那种会打印
        # "Adding VST plugin"。
        for ex in merged:
            vst = str(ex.get("vst") or "").strip()
            if not vst:
                continue
            vp = Path(vst)
            if vp.is_absolute() and vp.is_file():
                out.append(f'VSTPlugin: Library "{vp}"')
            else:
                out.append(f"# vst 没找到：{vst}")

        out.append("")            # 段落之间留空行，肉眼也好读
    return "\n".join(out).rstrip() + "\n" if out else ""


def write_profiles(profiles: Dict[str, dict],
                   extras: Optional[Dict[str, List[dict]]] = None) -> Tuple[bool, str]:
    """整份重写 flint.txt，原子替换。返回 (成功, 说明)。"""
    text = build_profile_text(profiles, extras)
    target = profile_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(text, encoding="utf-8", newline="\n")
        os.replace(tmp, target)
        return True, "已写入"
    except PermissionError:
        return False, "没有写入权限，需要管理员"
    except OSError as exc:
        return False, f"写入失败：{exc}"


def ensure_include() -> Tuple[bool, str]:
    """保证 config.txt 里有且只有一条 Include: flint.txt，并且排在最前面。"""
    cfg = config_path()
    try:
        text = cfg.read_text(encoding="utf-8", errors="ignore")
    except FileNotFoundError:
        return False, "没有 config.txt，APO 可能没装"
    except OSError as exc:
        return False, f"读不到配置：{exc}"

    want = f"Include: {INCLUDE_NAME}"
    lines = text.splitlines()
    first = next((ln.strip() for ln in lines if ln.strip()), "")
    has_line = any(ln.strip().lower() == want.lower() for ln in lines)
    if has_line and first.lower() == want.lower():
        return True, "已经在最前面"

    # 先备份一次原始配置，用户想还原时有个底
    backup = cfg.with_name(BACKUP_NAME)
    try:
        if not backup.exists():
            backup.write_text(text, encoding="utf-8")
    except OSError:
        pass

    body = [ln for ln in lines if ln.strip().lower() != want.lower()]
    new_text = want + "\n" + "\n".join(body).lstrip("\n")
    if not new_text.endswith("\n"):
        new_text += "\n"

    try:
        tmp = cfg.with_name(cfg.name + ".tmp")
        tmp.write_text(new_text, encoding="utf-8", newline="\n")
        os.replace(tmp, cfg)
        return True, "已插入到最前面" if not has_line else "已移到最前面"
    except PermissionError:
        return False, "没有写入权限，需要管理员"
    except OSError as exc:
        return False, f"写入失败：{exc}"


STOCK_LINES = {
    "include: example.txt",
    "preamp: -6 db",
    "include: flint.txt",          # 燧镜自己那一行，不算用户内容
}
STOCK_PREFIXES = ("graphiceq: 25 0; 40 0",)

# 出厂模板自带的、可以丢的行。只在文件里确实还有 example.txt 时才会丢，
# 用户自己手写的 Preamp 不动 —— 没人会自己写 Include: example.txt。
DROPPABLE_LINES = {
    "include: example.txt",
    "preamp: -6 db",
}
DROPPABLE_PREFIXES = ("graphiceq: 25 0; 40 0",)


def _is_stock_line(line: str) -> bool:
    low = " ".join(line.strip().lower().split())
    if not low or low.startswith("#"):
        return True                # 空行、注释不算「用户动过」
    if low in STOCK_LINES:
        return True
    return any(low.startswith(p) for p in STOCK_PREFIXES)


def _is_stock_config(text: str) -> bool:
    """整份都还是出厂模板，才算模板。

    老写法是「文本里出现某个模板标记就判模板」，于是「模板 + 别人的配置」
    也被判成模板，别人的段跟着被清掉。现在要求每一行都属于模板集合。
    别人写的 `Include: windcut.txt` 这类行会让它直接判为非模板。
    """
    seen = False
    for raw in text.splitlines():
        low = raw.strip()
        if not low or low.startswith("#"):
            continue
        seen = True
        if not _is_stock_line(low):
            return False
    return seen


def foreign_includes(text: str) -> List[str]:
    """config.txt 里别人加的 Include 行（不含燧镜自己那条）。"""
    mine = f"include: {INCLUDE_NAME}".lower()
    out: List[str] = []
    for raw in text.splitlines():
        low = raw.strip().lower()
        if low.startswith("include:") and low != mine:
            out.append(raw.strip())
    return out


def take_over() -> Tuple[bool, str]:
    """把 config.txt 收归燧镜管：正文交给 flint.txt，别人的 Include 一行不动。

    模板里那条 `Preamp: -6 dB` 是全局的，会叠在 flint.txt 的 Preamp 上，
    所以首次接管要把它清掉，不能只插一行 Include。

    只有「整份都是出厂模板」时才允许整份替换；一旦里面出现别人的内容
    （别的模组的 Include、用户自己写的行），就只插自己那一行、原样保留其余。
    """
    cfg = config_path()
    try:
        text = cfg.read_text(encoding="utf-8", errors="ignore")
    except FileNotFoundError:
        return False, "没有 config.txt，APO 可能没装"
    except OSError as exc:
        return False, f"读不到配置：{exc}"

    want = f"Include: {INCLUDE_NAME}"
    lines = [ln for ln in text.splitlines() if ln.strip()]
    others = foreign_includes(text)

    if len(lines) == 1 and lines[0].strip().lower() == want.lower():
        return True, "已经是接管状态"
    if _is_stock_config(text):
        new_text = want + "\n"
        note = "已接管：模板里的 Preamp 与 example 已清掉"
    else:
        # 混合状态：模板还在，但里面也已经有别人的东西。
        # 模板自带的那几行照样清（Preamp -6 会叠在 flint.txt 上），
        # 别人的 Include 和用户自己写的行一律不动。
        has_stock_marker = any("example.txt" in ln.lower() for ln in lines)
        body: List[str] = []
        dropped = 0
        for ln in lines:
            low = " ".join(ln.strip().lower().split())
            if low == want.lower():
                continue
            if has_stock_marker and (low in DROPPABLE_LINES
                                     or low.startswith(DROPPABLE_PREFIXES)):
                dropped += 1
                continue
            body.append(ln)
        new_text = want + "\n" + "\n".join(body) + "\n"
        note = "已插入 Include，保留了原有配置"
        if dropped:
            note += "（清掉出厂模板 %d 行）" % dropped
        if others:
            note += "，别人的 %s 一并留着" % "、".join(others)

    backup = cfg.with_name(BACKUP_NAME)
    try:
        if not backup.exists():
            backup.write_text(text, encoding="utf-8")
    except OSError:
        pass

    try:
        tmp = cfg.with_name(cfg.name + ".tmp")
        tmp.write_text(new_text, encoding="utf-8", newline="\n")
        os.replace(tmp, cfg)
    except PermissionError:
        return False, "没有写入权限"
    except OSError as exc:
        return False, f"写入失败：{exc}"
    return True, note


# ---------------------------------------------------------------------------
# 回读
# ---------------------------------------------------------------------------
def read_profiles() -> Dict[str, dict]:
    """反向解析 flint.txt。写坏了也能读出一部分，不抛异常。"""
    try:
        text = profile_path().read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return {}

    result: Dict[str, dict] = {}
    device = ""
    cur: Optional[dict] = None
    for raw in text.splitlines():
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        low = s.lower()
        if low.startswith("device:"):
            device = _strip_pattern(s.split(":", 1)[1])
            cur = result.setdefault(device, {"bands": [0.0] * EQ_BANDS,
                                             "enabled": False, "preamp": 0.0,
                                             "vst": ""})
            continue
        if cur is None:
            cur = result.setdefault(device, {"bands": [0.0] * EQ_BANDS,
                                             "enabled": False, "preamp": 0.0,
                                             "vst": ""})
        if low.startswith("preamp:"):
            try:
                cur["preamp"] = float(s.split(":", 1)[1].strip().lower().replace("db", ""))
            except ValueError:
                pass
        elif low.startswith("graphiceq:"):
            bands = [0.0] * EQ_BANDS
            for pair in s.split(":", 1)[1].split(";"):
                bits = pair.split()
                if len(bits) != 2:
                    continue
                try:
                    fc, gain = float(bits[0]), float(bits[1])
                except ValueError:
                    continue
                nearest = min(range(EQ_BANDS), key=lambda i: abs(EQ_FREQS[i] - fc))
                bands[nearest] = gain
            cur["bands"] = bands
            cur["enabled"] = True
        elif low.startswith("vstplugin:") or low.startswith("plugin:"):
            # VSTPlugin: Library "C:\...\xxx.dll" —— 存绝对路径，回读也保持原样。
            # `plugin:` 那支是兼容旧写法：老配置里残留的 `Plugin: VST "…"` 虽然
            # APO 不认，但这里照读一次，升级过来的插件状态不会显示成「没挂」。
            m = re.search(r'"([^"]+)"', s)
            cur["vst"] = m.group(1) if m else ""
    return result


def mounted_devices() -> List[str]:
    """flint.txt 里出现过的设备名：用来判断当前播放设备有没有挂上。"""
    return list(read_profiles().keys())


def has_graphiceq(device: str = "") -> bool:
    """当前有没有真的在做处理。device 为空则看任意一段。"""
    profs = read_profiles()
    if not device:
        return any(p.get("enabled") for p in profs.values())
    return bool(profs.get(_clean_device(device), {}).get("enabled"))
