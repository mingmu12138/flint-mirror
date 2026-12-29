# -*- utf-8 -*-
"""远镜模块拆分后的自检。

拆 server.py / stream.py 这类「只搬位置」的活，最容易出的错是：
某个 self.xxx 原本靠同一个类里的属性，搬走后拼不起来，运行到那行才炸。
这里静态把两边的名字对一遍，再确认两处源码一致、打包能带上新文件。

用法：python 自检_模块拆分.py
"""
import ast
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent
YJ = ROOT / "mods" / "_builtin" / "com.flint.yuanjing" / "yj"
DEV = ROOT / "mods" / "com.flint.yuanjing" / "yj"
ok = fail = 0


def check(label, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  [OK] {label}")
    else:
        fail += 1
        print(f"  [!!] {label}  {detail}")


def tree(path):
    return ast.parse(path.read_text(encoding="utf-8"))


def self_attrs(node):
    """某个类里所有 self.xxx 的读取/写入名。"""
    out = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name) and sub.value.id == "self":
            out.add(sub.attr)
    return out


def has_attr(node):
    """self.xxx = ... / self.xxx: 类型 = ... 这种定义出来的名字。"""
    out = set()
    for sub in ast.walk(node):
        if isinstance(sub, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = sub.targets if isinstance(sub, ast.Assign) else [sub.target]
            for t in targets:
                if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self":
                    out.add(t.attr)
    return out


print("== 文件在不在 ==")
check("stream.py 存在", (YJ / "stream.py").exists())
check("server.py 存在", (YJ / "server.py").exists())

print("\n== 类拼装 ==")
srv = tree(YJ / "server.py")
stm = tree(YJ / "stream.py")
srv_cls = next((n for n in srv.body if isinstance(n, ast.ClassDef) and n.name == "RemoteServer"), None)
stm_cls = next((n for n in stm.body if isinstance(n, ast.ClassDef) and n.name == "StreamMixin"), None)
check("server.py 有 RemoteServer", srv_cls is not None)
check("stream.py 有 StreamMixin", stm_cls is not None)
check("RemoteServer 继承了 StreamMixin",
      srv_cls is not None and any(getattr(b, "id", "") == "StreamMixin" for b in srv_cls.bases),
      "" if srv_cls is None else str(getattr(srv_cls, "bases", "")))

print("\n== self.xxx 对得上 ==")
# StreamMixin 里自用 + 需要宿主提供的，必须能在 RemoteServer 那一半找到
srv_attrs = has_attr(srv_cls) | {n.name for n in ast.walk(srv_cls) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
srv_all = self_attrs(srv_cls) | srv_attrs
stm_need = self_attrs(stm_cls)
missing = sorted(n for n in stm_need
                 if n not in srv_all and n not in has_attr(stm_cls)
                 and n not in {f.name for f in ast.walk(stm_cls) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))})
check("StreamMixin 要的属性/方法宿主都有", not missing, f"缺: {missing}")

# 反向：宿主引用了但两边都没定义（只提示真正可疑的私有名）
all_def = set()
for t in (srv_cls, stm_cls):
    all_def |= has_attr(t)
    all_def |= {f.name for f in ast.walk(t) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
ghost = sorted(n for n in (self_attrs(srv_cls) | stm_need) if n.startswith("_") and n not in all_def)
check("没有谁也没定义过的私有名", not ghost, f"可疑: {ghost}")

print("\n== 搬出去的东西确实不在原地 ==")
srv_methods = {f.name for f in ast.walk(srv_cls) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
stm_methods = {f.name for f in ast.walk(stm_cls) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
for name in ("_pipeline", "_on_au", "_broadcast", "_start_pipeline", "_stop_pipeline",
             "_ensure_headers", "_put", "_awake_loop", "_start_audio", "_stop_audio"):
    check(f"{name} 已在 stream.py", name in stm_methods and name not in srv_methods)
for name in ("_index", "_ws", "_ws_input", "_handle_msg", "run", "_set_quality", "_notify"):
    check(f"{name} 仍在 server.py", name in srv_methods and name not in stm_methods)

print("\n== 行数 ==")
srv_lines = len((YJ / "server.py").read_text(encoding="utf-8").splitlines())
stm_lines = len((YJ / "stream.py").read_text(encoding="utf-8").splitlines())
print(f"  server.py {srv_lines} 行 / stream.py {stm_lines} 行")
check("server.py 降到 800 行以内", srv_lines <= 800, str(srv_lines))

print("\n== 开发副本同步 ==")
for name in ("server.py", "stream.py"):
    a, b = YJ / name, DEV / name
    same = a.exists() and b.exists() and a.read_bytes() == b.read_bytes()
    check(f"mods\\com.flint.yuanjing\\yj\\{name} 与内置一致", same)

print("\n== 打包清单认得新文件 ==")
spec = (ROOT / "燧镜.spec").read_text(encoding="utf-8")
check("燧镜.spec 没写死 yj 文件清单（整目录带）",
      "yj/server.py" not in spec and "yj\\\\server.py" not in spec)

print(f"\n通过 {ok} 项，失败 {fail} 项")
sys.exit(1 if fail else 0)
