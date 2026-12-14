# -*- coding: utf-8 -*-
"""
Универсальный конвертер исходников и проектов в EXE.

Все языки и проекты описаны в файле langs.json (создаётся рядом с программой
при первом запуске). Чтобы добавить язык, правьте JSON — код менять не нужно.

Шаблоны команд: {src} {srcdir} {stem} {ext} {exe} {dist} {tmp} {build} {icon}
{proj} {arch} {goarch} {goos} {appdir} {appexe} + алиасы инструментов ({cc}, {go}...)
{flags}  — сюда подставляются флаги опций (onefile / icon / noconsole / console)
{extra}  — сюда подставляются «Доп. аргументы» из окна
"""
import copy
import glob
import importlib.util
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from dataclasses import dataclass, field
from tkinter import filedialog, messagebox, ttk
from xml.sax.saxutils import escape as xml_escape

IS_WIN = os.name == "nt"
EXE_SUFFIX = ".exe" if IS_WIN else ""
EXE_GLOB = "*.exe" if IS_WIN else "*"
GOOS_NATIVE = "windows" if IS_WIN else ("darwin" if sys.platform == "darwin" else "linux")
NO_WINDOW = 0x08000000 if IS_WIN else 0
APP_DIR = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
CONFIG_PATH = os.path.join(APP_DIR, "langs.json")
ARCHES = {"x64": ("x64", "amd64"), "x86": ("x86", "386"), "arm64": ("arm64", "arm64")}


class ToolMissing(Exception):
    def __init__(self, msg, installs=None):
        super().__init__(msg)
        self.installs = installs or []


class BuildError(Exception):
    pass


class Cancelled(Exception):
    pass


@dataclass
class Step:
    cmd: list
    env: dict = field(default_factory=dict)
    cwd: str = None


@dataclass
class Ctx:
    v: dict
    onefile: bool
    noconsole: bool
    icon: str
    extra: list
    lang_name: str
    notes: list = field(default_factory=list)
    skip: set = field(default_factory=set)


@dataclass
class Plan:
    steps: list
    result: str
    collect: list


# ======================================================================
#  Поиск инструментов и автоустановка
# ======================================================================
# Проверьте ID через `winget search`, если какой-то пакет не ставится.
INSTALLERS = {
    "pyinstaller": ("pip", "pyinstaller"),
    "gcc": ("winget", "BrechtSanders.WinLibs.POSIX.UCRT"),
    "g++": ("winget", "BrechtSanders.WinLibs.POSIX.UCRT"),
    "clang": ("winget", "LLVM.LLVM"),
    "clang++": ("winget", "LLVM.LLVM"),
    "go": ("winget", "GoLang.Go"),
    "rustc": ("winget", "Rustlang.Rustup"),
    "cargo": ("winget", "Rustlang.Rustup"),
    "bun": ("winget", "Oven-sh.Bun"),
    "deno": ("winget", "DenoLand.Deno"),
    "npx": ("winget", "OpenJS.NodeJS.LTS"),
    "javac": ("winget", "EclipseAdoptium.Temurin.21.JDK"),
    "jar": ("winget", "EclipseAdoptium.Temurin.21.JDK"),
    "jpackage": ("winget", "EclipseAdoptium.Temurin.21.JDK"),
    "dart": ("winget", "Google.DartSDK"),
    "zig": ("winget", "zig.zig"),
    "ahk2exe": ("winget", "AutoHotkey.AutoHotkey"),
    "dotnet": ("winget", "Microsoft.DotNet.SDK.8"),
    "cmake": ("winget", "Kitware.CMake"),
}


def _extra_dirs():
    home = os.path.expanduser("~")
    local = os.environ.get("LOCALAPPDATA", "")
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    java_home = os.environ.get("JAVA_HOME", "")
    pats = [
        os.path.join(home, ".cargo", "bin"), os.path.join(home, ".bun", "bin"),
        os.path.join(home, ".deno", "bin"), os.path.join(home, "go", "bin"),
        os.path.join(home, ".nimble", "bin"),
        os.path.join(java_home, "bin") if java_home else "",
        os.path.join(pf, "Go", "bin"), os.path.join(pf, "nodejs"), os.path.join(pf, "dotnet"),
        os.path.join(pf, "CMake", "bin"), os.path.join(pf, "LLVM", "bin"),
        os.path.join(pf, "Dart", "dart-sdk", "bin"),
        os.path.join(pf, "Eclipse Adoptium", "*", "bin"), os.path.join(pf, "Java", "*", "bin"),
        r"C:\msys64\ucrt64\bin", r"C:\msys64\mingw64\bin", r"C:\mingw64\bin", r"C:\FPC\*\bin\*",
        os.path.join(local, "Microsoft", "WinGet", "Packages", "*WinLibs*", "mingw64", "bin"),
        os.path.join(local, "Microsoft", "WinGet", "Packages", "*Zig*", "*"),
        os.path.join(local, "Programs", "Nim", "bin"),
    ]
    out = []
    for p in pats:
        if not p:
            continue
        found = glob.glob(p) if "*" in p else [p]
        out += [d for d in found if os.path.isdir(d)]
    return out


def find_tool(name):
    """Возвращает путь (str), список-команду (для PyInstaller как модуля) или None."""
    p = shutil.which(name)
    if p:
        return p
    if name == "pyinstaller":
        py = sys.executable
        if getattr(sys, "frozen", False):
            py = shutil.which("python") or shutil.which("py")
        if py and importlib.util.find_spec("PyInstaller"):
            return [py, "-m", "PyInstaller"]
        return None
    if name == "csc":
        for pat in (r"C:\Windows\Microsoft.NET\Framework64\v4*\csc.exe",
                    r"C:\Windows\Microsoft.NET\Framework\v4*\csc.exe"):
            found = sorted(glob.glob(pat))
            if found:
                return found[-1]
        return None
    if name == "ahk2exe":
        local = os.environ.get("LOCALAPPDATA", "")
        for pat in (r"C:\Program Files\AutoHotkey\Compiler\Ahk2Exe.exe",
                    r"C:\Program Files\AutoHotkey\v2\Compiler\Ahk2Exe.exe",
                    r"C:\Program Files (x86)\AutoHotkey\Compiler\Ahk2Exe.exe",
                    os.path.join(local, "Programs", "AutoHotkey", "Compiler", "Ahk2Exe.exe")):
            if os.path.exists(pat):
                return pat
        return None
    dirs = _extra_dirs()
    return shutil.which(name, path=os.pathsep.join(dirs)) if dirs else None


def resolve_tools(tc):
    """-> (словарь алиас->путь, список недостающих [кандидаты...])"""
    found, missing = {}, []
    for alias, cands in tc.get("tools", {}).items():
        for c in cands:
            p = find_tool(c)
            if p:
                found[alias] = p
                break
        else:
            missing.append(cands)
    return found, missing


def select_toolchain(entry, ext):
    cands = [t for t in entry["toolchains"] if not t.get("only_ext") or ext in t["only_ext"]]
    results = []
    for tc in cands:
        tools, missing = resolve_tools(tc)
        if not missing:
            return tc, tools
        results.append(missing)
    installs, seen = [], set()
    for missing in results:
        for cs in missing:
            for name in cs:
                inst = INSTALLERS.get(name)
                if inst and inst not in seen and (IS_WIN or inst[0] == "pip"):
                    seen.add(inst)
                    installs.append(inst)
                    break
    variants = " | ".join(" + ".join("/".join(m) for m in missing) for missing in results) or "нет подходящего"
    msg = f"Не найден инструмент для {entry['name']}. Подойдёт любой вариант: {variants}."
    if entry.get("hint"):
        msg += " " + entry["hint"]
    raise ToolMissing(msg, installs)


# ======================================================================
#  Шаблонизатор
# ======================================================================
VAR_RE = re.compile(r"\{(\w+)\}")


def subst(s, v):
    def r(m):
        k = m.group(1)
        if k not in v:
            raise BuildError(f"Неизвестная переменная в шаблоне: {{{k}}}")
        val = v[k]
        return " ".join(val) if isinstance(val, list) else str(val)
    return VAR_RE.sub(r, s)


def expand_args(items, v):
    out = []
    for it in items:
        m = VAR_RE.fullmatch(it)
        if m and isinstance(v.get(m.group(1)), list):
            out += v[m.group(1)]
        else:
            out.append(subst(it, v))
    return out


def split_args(s):
    try:
        parts = shlex.split(s, posix=not IS_WIN)
    except ValueError:
        parts = s.split()
    return [p[1:-1] if len(p) >= 2 and p[0] == p[-1] and p[0] in "\"'" else p for p in parts]


# ======================================================================
#  Хуки (то, что нельзя описать одним шаблоном)
# ======================================================================
WRAPPER = '''import os, sys, subprocess, tempfile

DATA = @@DATA@@
EXT = @@EXT@@

def main():
    fd, path = tempfile.mkstemp(suffix=EXT)
    with os.fdopen(fd, "wb") as f:
        f.write(DATA)
    code = 1
    try:
        if EXT in (".bat", ".cmd"):
            cmd = ["cmd", "/c", path]
        elif EXT == ".ps1":
            cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", path]
        else:
            cmd = ["cscript", "//nologo", path]
        code = subprocess.call(cmd + sys.argv[1:])
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    sys.exit(code)

main()
'''


def hook_wrapper(ctx):
    with open(ctx.v["src"], "rb") as f:
        data = f.read()
    code = WRAPPER.replace("@@DATA@@", repr(data)).replace("@@EXT@@", repr(ctx.v["ext"]))
    path = os.path.join(ctx.v["tmp"], ctx.v["stem"] + "_wrapper.py")
    with open(path, "w", encoding="utf-8") as f:
        f.write(code)
    ctx.v["src"] = path
    ctx.onefile = True
    ctx.notes.append("Скрипт встроен в Python-обёртку и запускается через cmd/PowerShell/cscript при старте exe.")


def hook_windres(ctx):
    if not ctx.icon:
        return None
    w = find_tool("windres")
    if not w:
        ctx.notes.append("windres не найден — иконка пропущена.")
        ctx.icon = ""
        return None
    rc = os.path.join(ctx.v["tmp"], "icon.rc")
    obj = os.path.join(ctx.v["tmp"], "icon.o")
    with open(rc, "w", encoding="utf-8") as f:
        f.write('1 ICON "' + ctx.icon.replace("\\", "/") + '"\n')
    ctx.v["icon_obj"] = obj
    return [Step([w, rc, "-O", "coff", "-o", obj])]


def hook_rc(ctx):
    if not ctx.icon:
        return None
    rcexe = find_tool("rc")
    if not rcexe:
        ctx.notes.append("rc.exe не найден (запустите из Developer Command Prompt) — иконка пропущена.")
        ctx.icon = ""
        return None
    rc = os.path.join(ctx.v["tmp"], "icon.rc")
    res = os.path.join(ctx.v["tmp"], "icon.res")
    with open(rc, "w", encoding="utf-8") as f:
        f.write('1 ICON "' + ctx.icon.replace("\\", "/") + '"\n')
    ctx.v["icon_obj"] = res
    return [Step([rcexe, "/nologo", "/fo", res, rc])]


def hook_java(ctx):
    v = ctx.v
    with open(v["src"], encoding="utf-8", errors="replace") as f:
        text = f.read()
    m = re.search(r"^\s*package\s+([\w.]+)\s*;", text, re.M)
    v["main_class"] = (m.group(1) + "." if m else "") + v["stem"]
    v["classes"] = os.path.join(v["tmp"], "classes")
    v["inp"] = os.path.join(v["tmp"], "input")
    v["jarfile"] = os.path.join(v["inp"], "app.jar")
    os.makedirs(v["classes"], exist_ok=True)
    os.makedirs(v["inp"], exist_ok=True)
    if os.path.isdir(v["appdir"]):
        shutil.rmtree(v["appdir"], ignore_errors=True)   # jpackage не перезаписывает папку
    if not IS_WIN:
        ctx.skip.add("console")
    ctx.notes.append(f"Главный класс: {v['main_class']} (имя файла должно совпадать с public class).")
    ctx.notes.append("Java: результат — папка приложения (exe + встроенная JRE), а не один файл.")


def hook_csproj(ctx):
    v = ctx.v
    path = os.path.join(v["tmp"], v["stem"] + ".csproj")
    with open(path, "w", encoding="utf-8") as f:
        f.write(
            '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
            "<OutputType>Exe</OutputType><TargetFramework>net8.0</TargetFramework>"
            "<ImplicitUsings>enable</ImplicitUsings><Nullable>disable</Nullable>"
            "<EnableDefaultCompileItems>false</EnableDefaultCompileItems>"
            f"<AssemblyName>{xml_escape(v['stem'])}</AssemblyName></PropertyGroup>"
            f'<ItemGroup><Compile Include="{xml_escape(v["src"])}" /></ItemGroup></Project>')
    v["csproj"] = path
    ctx.notes.append("C#: временный csproj (net8.0, self-contained). Нужен .NET SDK 8+ и доступ к NuGet для runtime pack.")


def hook_rust(ctx):
    tool = ctx.v.get("rustc") or ctx.v.get("cargo")
    msvc = False
    try:
        out = subprocess.run([tool, "-vV"], capture_output=True, text=True, timeout=20).stdout
        msvc = "msvc" in out
    except Exception:
        pass
    ctx.v["rust_link"] = ("link-args=/SUBSYSTEM:WINDOWS /ENTRY:mainCRTStartup" if msvc
                          else "link-args=-mwindows")


def hook_py_entry(ctx):
    v = ctx.v
    proj = v["proj"]
    names = ["main.py", "app.py", "__main__.py", "run.py", os.path.basename(proj) + ".py",
             os.path.join("src", "main.py"), os.path.join("src", "app.py")]
    entry = next((os.path.join(proj, n) for n in names if os.path.isfile(os.path.join(proj, n))), None)
    if not entry:
        pys = glob.glob(os.path.join(proj, "*.py"))
        if len(pys) == 1:
            entry = pys[0]
    if not entry:
        raise BuildError("Не найдена точка входа (main.py / app.py / __main__.py).")
    v["src"] = entry
    ctx.notes.append(f"Точка входа: {os.path.relpath(entry, proj)}")
    if os.path.isfile(os.path.join(proj, "requirements.txt")):
        ctx.notes.append("Зависимости из requirements.txt должны быть установлены в том Python, где стоит PyInstaller.")


HOOKS = {"wrapper": hook_wrapper, "windres_icon": hook_windres, "rc_icon": hook_rc,
         "java": hook_java, "csproj": hook_csproj, "rust_link": hook_rust, "py_entry": hook_py_entry}


# ======================================================================
#  Построение плана
# ======================================================================
FLAG_ORDER = ("onefile", "icon", "noconsole", "console")


def build_plan(tc, ctx):
    for f in tc.get("force", []):
        setattr(ctx, f, True)
    pre = []
    for h in tc.get("hooks", []):
        if h not in HOOKS:
            raise BuildError(f"Неизвестный hook в конфиге: {h}")
        pre += HOOKS[h](ctx) or []

    supported = tc.get("flags", {})
    want = {"onefile": ctx.onefile, "icon": bool(ctx.icon),
            "noconsole": ctx.noconsole, "console": not ctx.noconsole}
    labels = {"icon": "иконка", "noconsole": "скрытие консоли"}
    flags = []
    for k in FLAG_ORDER:
        if not want[k] or k in ctx.skip:
            continue
        if k in supported:
            flags += [subst(x, ctx.v) for x in supported[k]]
        elif k in labels:
            ctx.notes.append(f"{ctx.lang_name}: {labels[k]} не поддерживается — пропущено.")
    ctx.v["flags"] = flags
    ctx.v["extra"] = ctx.extra

    raw = copy.deepcopy(tc["steps"])
    if not any("{extra}" in s["cmd"] for s in raw):
        raw[-1]["cmd"].append("{extra}")
    steps = list(pre)
    for s in raw:
        steps.append(Step(
            cmd=expand_args(s["cmd"], ctx.v),
            env={k: subst(val, ctx.v) for k, val in s.get("env", {}).items()},
            cwd=subst(s["cwd"], ctx.v) if s.get("cwd") else None))

    if tc.get("result_dir") and not ctx.onefile:
        result = subst(tc["result_dir"], ctx.v)
    else:
        result = subst(tc.get("result", "{exe}"), ctx.v)
    collect = [subst(p, ctx.v) for p in tc.get("collect", [])]
    return Plan(steps, result, collect)


def pick_file(pattern):
    if any(ch in pattern for ch in "*?["):
        files = [f for f in glob.glob(pattern) if os.path.isfile(f)]
        return max(files, key=os.path.getmtime) if files else None
    return pattern if os.path.exists(pattern) else None


# ======================================================================
#  Конфиг по умолчанию
# ======================================================================
def _tc(id_, tools, steps, flags=None, **kw):
    d = {"id": id_, "tools": tools, "steps": steps, "flags": flags or {}, "result": "{exe}"}
    d.update(kw)
    return d


PYI_FLAGS = {"onefile": ["--onefile"], "noconsole": ["--noconsole"], "icon": ["--icon", "{icon}"]}
PYI_BASE = ["{pyi}", "--noconfirm", "--distpath", "{dist}", "--workpath", "{build}",
            "--specpath", "{tmp}", "--name", "{stem}"]


def _py(hooks=(), force=(), flags=None):
    d = _tc("pyinstaller", {"pyi": ["pyinstaller"]}, [{"cmd": PYI_BASE + ["{flags}", "{src}"]}],
            flags or PYI_FLAGS, result_dir="{appexe}", hooks=list(hooks))
    if force:
        d["force"] = list(force)
    return d


def _gnu(tool, cxx=False):
    return _tc(tool, {"cc": [tool]}, [{"cmd": ["{cc}", "{src}", "-O2", "-o", "{exe}", "{flags}"]}],
               {"onefile": ["-static"], "noconsole": ["-mwindows"], "icon": ["{icon_obj}"]},
               hooks=["windres_icon"])


def _msvc(cxx=False):
    cmd = ["{cc}", "/nologo", "/O2"] + (["/EHsc"] if cxx else []) + \
          ["/Fe:{exe}", "/Fo:{tmp_slash}", "{extra}", "{src}", "{flags}"]
    return _tc("cl", {"cc": ["cl"]}, [{"cmd": cmd}],
               {"onefile": ["/MT"], "icon": ["{icon_obj}"],
                "noconsole": ["/link", "/SUBSYSTEM:WINDOWS", "/ENTRY:mainCRTStartup"]},
               hooks=["rc_icon"])


GO_ENV = {"GOOS": "{goos}", "GOARCH": "{goarch}", "CGO_ENABLED": "0"}
DOTNET_FLAGS = {"onefile": ["-p:PublishSingleFile=true", "-p:IncludeNativeLibrariesForSelfExtract=true"],
                "noconsole": ["-p:OutputType=WinExe"], "icon": ["-p:ApplicationIcon={icon}"]}
RUST_FLAGS = {"onefile": ["-C", "target-feature=+crt-static"], "noconsole": ["-C", "{rust_link}"]}


def make_default_config():
    langs = [
        {"name": "Python", "exts": [".py"], "toolchains": [_py()]},
        {"name": "Python (GUI)", "exts": [".pyw"], "toolchains": [_py(force=["noconsole"])]},
        {"name": "Batch / PowerShell / VBScript", "exts": [".bat", ".cmd", ".ps1", ".vbs"],
         "toolchains": [_py(hooks=["wrapper"], flags={"icon": ["--icon", "{icon}"], "onefile": ["--onefile"]})]},
        {"name": "JavaScript / TypeScript", "exts": [".js", ".mjs", ".cjs", ".ts"],
         "hint": "Установите Bun (bun.sh) или Deno (deno.com).",
         "toolchains": [
             _tc("bun", {"bun": ["bun"]},
                 [{"cmd": ["{bun}", "build", "--compile", "{src}", "--outfile", "{exe}", "{flags}"]}],
                 {"onefile": [], "noconsole": ["--windows-hide-console"], "icon": ["--windows-icon", "{icon}"]}),
             _tc("deno", {"deno": ["deno"]},
                 [{"cmd": ["{deno}", "compile", "--allow-all", "--output", "{exe}", "{flags}", "{src}"]}],
                 {"onefile": [], "noconsole": ["--no-terminal"], "icon": ["--icon", "{icon}"]}),
             _tc("pkg", {"npx": ["npx"]},
                 [{"cmd": ["{npx}", "--yes", "@yao-pkg/pkg", "{src}", "--targets", "node20-win-x64",
                           "--output", "{exe}"]}], {"onefile": []}, only_ext=[".js", ".cjs"])]},
        {"name": "C", "exts": [".c"], "hint": "Установите MinGW-w64 (winlibs.com), LLVM или MSVC.",
         "toolchains": [_gnu("gcc"), _gnu("clang"), _msvc()]},
        {"name": "C++", "exts": [".cpp", ".cc", ".cxx"], "hint": "Установите MinGW-w64 (winlibs.com), LLVM или MSVC.",
         "toolchains": [_gnu("g++"), _gnu("clang++"), _msvc(cxx=True)]},
        {"name": "Go", "exts": [".go"], "toolchains": [
            _tc("go", {"go": ["go"]},
                [{"cmd": ["{go}", "build", "-ldflags", "-s -w {flags}", "-o", "{exe}", "{extra}", "{src}"],
                  "env": GO_ENV}],
                {"onefile": [], "noconsole": ["-H=windowsgui"]})]},
        {"name": "Rust", "exts": [".rs"], "toolchains": [
            _tc("rustc", {"rustc": ["rustc"]},
                [{"cmd": ["{rustc}", "-O", "-o", "{exe}", "{flags}", "{src}"]}], RUST_FLAGS, hooks=["rust_link"])]},
        {"name": "C#", "exts": [".cs"], "toolchains": [
            _tc("dotnet", {"dotnet": ["dotnet"]},
                [{"cmd": ["{dotnet}", "publish", "{csproj}", "-c", "Release", "-r", "win-{arch}",
                          "--self-contained", "true", "-o", "{dist}", "{flags}"]}],
                DOTNET_FLAGS, hooks=["csproj"]),
            _tc("csc", {"csc": ["csc"]},
                [{"cmd": ["{csc}", "/nologo", "/out:{exe}", "{flags}", "{src}"]}],
                {"onefile": [], "noconsole": ["/target:winexe"], "icon": ["/win32icon:{icon}"]})]},
        {"name": "Java", "exts": [".java"], "hint": "Нужен JDK 14+ (adoptium.net).", "toolchains": [
            _tc("jdk", {"javac": ["javac"], "jar": ["jar"], "jpackage": ["jpackage"]},
                [{"cmd": ["{javac}", "-encoding", "UTF-8", "-d", "{classes}", "{src}"]},
                 {"cmd": ["{jar}", "cfe", "{jarfile}", "{main_class}", "-C", "{classes}", "."]},
                 {"cmd": ["{jpackage}", "--type", "app-image", "--name", "{stem}", "--input", "{inp}",
                          "--main-jar", "app.jar", "--main-class", "{main_class}", "--dest", "{dist}", "{flags}"]}],
                {"onefile": [], "noconsole": [], "console": ["--win-console"], "icon": ["--icon", "{icon}"]},
                hooks=["java"], result="{appexe}")]},
        {"name": "Dart", "exts": [".dart"], "toolchains": [
            _tc("dart", {"dart": ["dart"]}, [{"cmd": ["{dart}", "compile", "exe", "{src}", "-o", "{exe}"]}],
                {"onefile": []})]},
        {"name": "Nim", "exts": [".nim"], "hint": "Установите Nim (nim-lang.org).", "toolchains": [
            _tc("nim", {"nim": ["nim"]},
                [{"cmd": ["{nim}", "c", "-d:release", "--opt:size", "--nimcache:{build}", "-o:{exe}",
                          "{flags}", "{src}"], "cwd": "{tmp}"}],
                {"onefile": ["--passL:-static"], "noconsole": ["--app:gui"]})]},
        {"name": "Zig", "exts": [".zig"], "toolchains": [
            _tc("zig", {"zig": ["zig"]},
                [{"cmd": ["{zig}", "build-exe", "{src}", "-O", "ReleaseSmall", "-femit-bin={exe}", "{flags}"],
                  "cwd": "{tmp}"}],
                {"onefile": [], "noconsole": ["--subsystem", "windows"]})]},
        {"name": "Pascal", "exts": [".pas", ".pp", ".lpr"], "hint": "Установите Free Pascal (freepascal.org).",
         "toolchains": [
             _tc("fpc", {"fpc": ["fpc"]},
                 [{"cmd": ["{fpc}", "-O2", "-o{exe}", "-FU{tmp}", "{flags}", "{src}"], "cwd": "{tmp}"}],
                 {"onefile": [], "noconsole": ["-WG"]})]},
        {"name": "AutoHotkey", "exts": [".ahk"], "toolchains": [
            _tc("ahk2exe", {"ahk": ["ahk2exe"]},
                [{"cmd": ["{ahk}", "/in", "{src}", "/out", "{exe}", "{flags}"]}],
                {"onefile": [], "icon": ["/icon", "{icon}"]})]},
    ]
    projects = [
        {"name": "Rust (Cargo)", "detect": ["Cargo.toml"], "toolchains": [
            _tc("cargo", {"cargo": ["cargo"]},
                [{"cmd": ["{cargo}", "rustc", "--release", "{extra}", "--", "{flags}"],
                  "cwd": "{proj}", "env": {"CARGO_TARGET_DIR": "{cargo_out}"}}],
                RUST_FLAGS, hooks=["rust_link"], collect=["{cargo_out}/release/{exeglob}"])]},
        {"name": "Go (модуль)", "detect": ["go.mod"], "toolchains": [
            _tc("go", {"go": ["go"]},
                [{"cmd": ["{go}", "build", "-ldflags", "-s -w {flags}", "-o", "{exe}", "{extra}", "."],
                  "cwd": "{proj}", "env": GO_ENV}],
                {"onefile": [], "noconsole": ["-H=windowsgui"]})]},
        {"name": ".NET (csproj)", "detect": ["*.csproj"], "toolchains": [
            _tc("dotnet", {"dotnet": ["dotnet"]},
                [{"cmd": ["{dotnet}", "publish", "-c", "Release", "-r", "win-{arch}", "--self-contained", "true",
                          "-o", "{dist}", "{flags}"], "cwd": "{proj}"}],
                DOTNET_FLAGS, result="{dist}/*.exe")]},
        {"name": "CMake", "detect": ["CMakeLists.txt"], "toolchains": [
            _tc("cmake", {"cmake": ["cmake"]},
                [{"cmd": ["{cmake}", "-S", "{proj}", "-B", "{build}", "-DCMAKE_BUILD_TYPE=Release",
                          "-DCMAKE_RUNTIME_OUTPUT_DIRECTORY={dist}",
                          "-DCMAKE_RUNTIME_OUTPUT_DIRECTORY_RELEASE={dist}", "{extra}"]},
                 {"cmd": ["{cmake}", "--build", "{build}", "--config", "Release"]}],
                {}, result="{dist}/{exeglob}")]},
        {"name": "Python (проект)",
         "detect": ["main.py", "app.py", "__main__.py", "src/main.py", "pyproject.toml", "requirements.txt"],
         "toolchains": [
             _tc("pyinstaller", {"pyi": ["pyinstaller"]},
                 [{"cmd": PYI_BASE + ["--paths", "{proj}", "{flags}", "{src}"], "cwd": "{proj}"}],
                 PYI_FLAGS, hooks=["py_entry"], result_dir="{appexe}")]},
    ]
    return {"_help": ["Шаблоны: {src} {srcdir} {stem} {ext} {exe} {dist} {tmp} {build} {icon} {proj} {arch} "
                      "{goarch} {goos} {appdir} {appexe} + алиасы из \"tools\".",
                      "{flags} — флаги из \"flags\" (onefile/icon/noconsole/console); {extra} — доп. аргументы из окна.",
                      "Если ключа флага нет в \"flags\" — опция не поддерживается, программа пропустит её с заметкой.",
                      "toolchains перебираются по порядку: берётся первый, у которого найдены все tools.",
                      "hooks: wrapper, windres_icon, rc_icon, java, csproj, rust_link, py_entry."],
            "langs": langs, "projects": projects}


def save_default_config():
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(make_default_config(), f, ensure_ascii=False, indent=2)


def load_config():
    if not os.path.exists(CONFIG_PATH):
        try:
            save_default_config()
        except OSError:
            pass
        return make_default_config(), None
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)
        cfg.setdefault("langs", [])
        cfg.setdefault("projects", [])
        for e in cfg["langs"] + cfg["projects"]:
            if "name" not in e or not e.get("toolchains"):
                raise ValueError(f"запись без name/toolchains: {e.get('name', e)}")
        return cfg, None
    except Exception as e:
        return make_default_config(), f"Ошибка в langs.json ({e}). Использованы встроенные настройки."


def open_path(path):
    try:
        if IS_WIN:
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception as e:
        messagebox.showerror("Ошибка", str(e))


# ======================================================================
#  GUI
# ======================================================================
class ExeConverterApp:
    def __init__(self, root):
        self.root = root
        root.title("Универсальный конвертер в EXE")
        root.geometry("860x700")
        self.cancel = threading.Event()
        self.proc = None
        self.last_result = None

        self.path_var = tk.StringVar()
        self.icon_var = tk.StringVar()
        self.out_var = tk.StringVar()
        self.arch_var = tk.StringVar(value="x64")
        self.extra_var = tk.StringVar()
        self.onefile = tk.BooleanVar(value=True)
        self.noconsole = tk.BooleanVar(value=False)
        self.lang_text = tk.StringVar(value="Тип: не определён")

        self.load_cfg(initial=True)
        self.build_menu()
        self.build_widgets()
        self.path_var.trace_add("write", lambda *a: self.refresh_detect())

    # ---------- конфиг ----------
    def load_cfg(self, initial=False):
        self.cfg, err = load_config()
        self.by_ext = {e.lower(): lang for lang in self.cfg["langs"] for e in lang.get("exts", [])}
        if err:
            if initial:
                self.pending_err = err
            else:
                messagebox.showwarning("Конфиг", err)
        else:
            self.pending_err = None

    def reload_cfg(self):
        self.load_cfg()
        self.refresh_detect()
        self.log(f"Конфиг перезагружен: {CONFIG_PATH}")

    def reset_cfg(self):
        if messagebox.askyesno("Сброс", "Перезаписать langs.json настройками по умолчанию?"):
            save_default_config()
            self.reload_cfg()

    # ---------- интерфейс ----------
    def build_menu(self):
        m = tk.Menu(self.root)
        t = tk.Menu(m, tearoff=0)
        t.add_command(label="Проверить инструменты", command=self.check_tools)
        t.add_separator()
        t.add_command(label="Открыть langs.json", command=lambda: open_path(CONFIG_PATH))
        t.add_command(label="Перезагрузить конфиг", command=self.reload_cfg)
        t.add_command(label="Сбросить конфиг", command=self.reset_cfg)
        m.add_cascade(label="Инструменты", menu=t)
        lg = tk.Menu(m, tearoff=0)
        lg.add_command(label="Сохранить лог...", command=self.save_log)
        lg.add_command(label="Очистить", command=self.clear_log)
        m.add_cascade(label="Лог", menu=lg)
        self.root.config(menu=m)

    def build_widgets(self):
        f = ttk.Frame(self.root, padding=(16, 12))
        f.pack(fill="x")
        f.columnconfigure(1, weight=1)

        def row(r, label, var):
            ttk.Label(f, text=label).grid(row=r, column=0, sticky="w", pady=3, padx=(0, 8))
            e = ttk.Entry(f, textvariable=var)
            e.grid(row=r, column=1, sticky="ew", pady=3)
            b = ttk.Frame(f)
            b.grid(row=r, column=2, sticky="e", padx=(8, 0))
            return b

        b = row(0, "Исходник / проект:", self.path_var)
        ttk.Button(b, text="Файл...", command=self.browse_file).pack(side="left", padx=2)
        ttk.Button(b, text="Папка проекта...", command=self.browse_project).pack(side="left", padx=2)
        ttk.Label(f, textvariable=self.lang_text, foreground="#555").grid(row=1, column=1, sticky="w")

        b = row(2, "Иконка (.ico):", self.icon_var)
        ttk.Button(b, text="Обзор...", command=self.browse_icon).pack(side="left", padx=2)
        ttk.Button(b, text="×", width=3, command=lambda: self.icon_var.set("")).pack(side="left", padx=2)

        b = row(3, "Папка результата:", self.out_var)
        ttk.Button(b, text="Обзор...", command=self.browse_out).pack(side="left", padx=2)
        ttk.Label(f, text="(пусто = dist рядом с исходником)", foreground="#777").grid(row=4, column=1, sticky="w")

        ttk.Label(f, text="Архитектура:").grid(row=5, column=0, sticky="w", pady=3)
        ttk.Combobox(f, textvariable=self.arch_var, values=list(ARCHES), state="readonly",
                     width=10).grid(row=5, column=1, sticky="w", pady=3)
        row(6, "Доп. аргументы:", self.extra_var)

        opts = ttk.Frame(f)
        opts.grid(row=7, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Checkbutton(opts, text="Один файл / статическая сборка (где поддерживается)",
                        variable=self.onefile).pack(anchor="w")
        ttk.Checkbutton(opts, text="Скрыть окно консоли (для GUI-программ)",
                        variable=self.noconsole).pack(anchor="w")

        bf = ttk.Frame(self.root)
        bf.pack(pady=(8, 4))
        self.btn_convert = tk.Button(bf, text="Конвертировать в EXE", bg="#4CAF50", fg="white",
                                     font=("Arial", 11, "bold"), command=self.start_conversion)
        self.btn_convert.pack(side="left", padx=5, ipadx=10, ipady=4)
        self.btn_cancel = ttk.Button(bf, text="Отмена", command=self.cancel_build, state="disabled")
        self.btn_cancel.pack(side="left", padx=5, ipady=4)
        self.btn_open = ttk.Button(bf, text="Открыть папку результата", command=self.open_result, state="disabled")
        self.btn_open.pack(side="left", padx=5, ipady=4)

        self.status = tk.Label(self.root, text="Готов к работе", fg="gray")
        self.status.pack()

        fl = ttk.Frame(self.root)
        fl.pack(fill="both", expand=True, padx=16, pady=(6, 14))
        self.log_text = tk.Text(fl, height=10, state="disabled", bg="#1e1e1e", fg="#d4d4d4",
                                font=("Consolas", 9), wrap="word")
        sb = ttk.Scrollbar(fl, command=self.log_text.yview)
        self.log_text.config(yscrollcommand=sb.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        if self.pending_err:
            self.log("[!] " + self.pending_err)

    # ---------- лог ----------
    def log(self, text):
        def _do():
            self.log_text.config(state="normal")
            self.log_text.insert("end", text + "\n")
            self.log_text.see("end")
            self.log_text.config(state="disabled")
        self.root.after(0, _do)

    def clear_log(self):
        self.log_text.config(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.config(state="disabled")

    def save_log(self):
        p = filedialog.asksaveasfilename(defaultextension=".txt", filetypes=[("Текст", "*.txt")],
                                         initialfile="build_log.txt")
        if p:
            with open(p, "w", encoding="utf-8") as f:
                f.write(self.log_text.get("1.0", "end"))

    # ---------- выбор файлов ----------
    def browse_file(self):
        exts = " ".join(f"*{e}" for e in self.by_ext)
        p = filedialog.askopenfilename(filetypes=[("Поддерживаемые языки", exts), ("Все файлы", "*.*")])
        if p:
            self.path_var.set(os.path.normpath(p))

    def browse_project(self):
        p = filedialog.askdirectory()
        if p:
            self.path_var.set(os.path.normpath(p))

    def browse_icon(self):
        p = filedialog.askopenfilename(filetypes=[("Иконки", "*.ico")])
        if p:
            self.icon_var.set(os.path.normpath(p))

    def browse_out(self):
        p = filedialog.askdirectory()
        if p:
            self.out_var.set(os.path.normpath(p))

    def detect_entry(self, path):
        """-> (entry, ext, is_project) или (None, ext, is_project)"""
        path = path.strip().strip('"')
        if os.path.isdir(path):
            for pr in self.cfg["projects"]:
                if any(glob.glob(os.path.join(path, pat)) for pat in pr.get("detect", [])):
                    return pr, "", True
            return None, "", True
        ext = os.path.splitext(path)[1].lower()
        return self.by_ext.get(ext), ext, False

    def refresh_detect(self):
        path = self.path_var.get().strip().strip('"')
        if not path:
            self.lang_text.set("Тип: не определён")
            return
        entry, ext, is_proj = self.detect_entry(path)
        if not entry:
            self.lang_text.set("Тип проекта не определён" if is_proj else "Формат не поддерживается")
            return
        caps = set()
        for tc in entry["toolchains"]:
            caps |= set(tc.get("flags", {}))
        extra = []
        if "icon" not in caps:
            extra.append("иконка не поддерживается")
        if "noconsole" not in caps:
            extra.append("скрытие консоли не поддерживается")
        tail = f" ({', '.join(extra)})" if extra else ""
        self.lang_text.set(f"{'Проект' if is_proj else 'Язык'}: {entry['name']}{tail}")

    # ---------- проверка инструментов ----------
    def check_tools(self):
        win = tk.Toplevel(self.root)
        win.title("Доступные инструменты")
        win.geometry("560x480")
        txt = tk.Text(win, font=("Consolas", 10), wrap="none")
        txt.pack(fill="both", expand=True)
        seen = set()
        for kind, items in (("Языки", self.cfg["langs"]), ("Проекты", self.cfg["projects"])):
            txt.insert("end", f"== {kind} ==\n")
            for e in items:
                if e["name"] in seen:
                    continue
                seen.add(e["name"])
                parts, any_ok = [], False
                for tc in e["toolchains"]:
                    ok = not resolve_tools(tc)[1]
                    any_ok |= ok
                    parts.append(f"{tc['id']} {'✓' if ok else '✗'}")
                txt.insert("end", f"{'✅' if any_ok else '❌'}  {e['name']}: {' | '.join(parts)}\n")
        txt.config(state="disabled")

    # ---------- управление сборкой ----------
    def set_busy(self, busy):
        self.btn_convert.config(state="disabled" if busy else "normal")
        self.btn_cancel.config(state="normal" if busy else "disabled")

    def start_conversion(self):
        path = self.path_var.get().strip().strip('"')
        if not path or not os.path.exists(path):
            messagebox.showwarning("Ошибка", "Выберите существующий файл или папку проекта!")
            return
        entry, ext, is_proj = self.detect_entry(path)
        if not entry:
            messagebox.showwarning("Ошибка", "Не удалось определить язык/тип проекта.\n"
                                             "Добавьте его в langs.json.")
            return
        opts = dict(path=os.path.abspath(path), entry=entry, ext=ext, is_proj=is_proj,
                    icon=self.icon_var.get().strip(), outdir=self.out_var.get().strip(),
                    arch=self.arch_var.get(), extra=split_args(self.extra_var.get()),
                    onefile=self.onefile.get(), noconsole=self.noconsole.get())
        self.cancel.clear()
        self.set_busy(True)
        self.status.config(text="Идёт сборка... Пожалуйста, подождите.", fg="blue")
        self.btn_open.config(state="disabled")
        self.clear_log()
        threading.Thread(target=self.run_build, args=(opts,), daemon=True).start()

    def cancel_build(self):
        self.cancel.set()
        self.log("[!] Отмена...")
        self.kill_proc()

    def kill_proc(self):
        p = self.proc
        if not p:
            return
        try:
            if IS_WIN:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True,
                               creationflags=NO_WINDOW)
            else:
                os.killpg(os.getpgid(p.pid), signal.SIGKILL)
        except Exception:
            pass

    def run_steps(self, steps):
        for st in steps:
            if self.cancel.is_set():
                raise Cancelled()
            self.log("$ " + subprocess.list2cmdline(st.cmd))
            env = os.environ.copy()
            env.update(st.env)
            try:
                proc = subprocess.Popen(st.cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        stdin=subprocess.DEVNULL, text=True, errors="replace",
                                        cwd=st.cwd, env=env, creationflags=NO_WINDOW,
                                        start_new_session=not IS_WIN)
            except OSError as e:
                raise BuildError(f"Не удалось запустить команду: {e}")
            self.proc = proc
            for line in proc.stdout:
                self.log(line.rstrip())
            code = proc.wait()
            self.proc = None
            if self.cancel.is_set():
                raise Cancelled()
            if code != 0:
                raise BuildError(f"Команда завершилась с кодом {code}. Подробности — в логе.")

    def run_build(self, o):
        tmp = tempfile.mkdtemp(prefix="execonv_")
        try:
            path = o["path"]
            if o["is_proj"]:
                proj = path
                stem = os.path.basename(os.path.normpath(path))
                src = path
                dist = o["outdir"] or os.path.join(proj, "dist")
            else:
                proj = ""
                stem = os.path.splitext(os.path.basename(path))[0]
                src = path
                dist = o["outdir"] or os.path.join(os.path.dirname(path), "dist")
            dist = os.path.abspath(dist)
            os.makedirs(dist, exist_ok=True)

            arch, goarch = ARCHES.get(o["arch"], ARCHES["x64"])
            v = dict(src=src, srcdir=os.path.dirname(path), stem=stem, ext=o["ext"], dist=dist, tmp=tmp,
                     build=os.path.join(tmp, "build"), tmp_slash=tmp + os.sep, proj=proj,
                     exe=os.path.join(dist, stem + EXE_SUFFIX), icon=o["icon"],
                     appdir=os.path.join(dist, stem), appexe=os.path.join(dist, stem, stem + EXE_SUFFIX),
                     arch=arch, goarch=goarch, goos=GOOS_NATIVE, exeglob=EXE_GLOB,
                     cargo_out=os.path.join(tmp, "cargo"))
            entry = o["entry"]
            tc, tools = select_toolchain(entry, o["ext"])
            v.update(tools)
            ctx = Ctx(v=v, onefile=o["onefile"], noconsole=o["noconsole"], icon=o["icon"],
                      extra=o["extra"], lang_name=entry["name"])
            if not IS_WIN:
                ctx.notes.append("Вы не на Windows: результат может быть не Windows-приложением.")

            self.log(f"{'Проект' if o['is_proj'] else 'Язык'}: {entry['name']}  ·  тулчейн: {tc['id']}")
            plan = build_plan(tc, ctx)
            for n in ctx.notes:
                self.log(f"[!] {n}")
            self.run_steps(plan.steps)

            result = None
            if plan.collect:
                copied = []
                for pat in plan.collect:
                    for f in glob.glob(pat):
                        if os.path.isfile(f) and (IS_WIN or os.access(f, os.X_OK)):
                            shutil.copy2(f, dist)
                            copied.append(os.path.join(dist, os.path.basename(f)))
                result = copied[0] if copied else None
            else:
                result = pick_file(plan.result)
            if not result:
                raise BuildError(f"Сборка завершилась, но результат не найден:\n{plan.result}")
            self.root.after(0, lambda r=result: self.on_success(r))
        except ToolMissing as e:
            self.log(f"[X] {e}")
            self.root.after(0, lambda e=e: self.on_tool_missing(e))
        except Cancelled:
            self.log("[!] Сборка отменена.")
            self.root.after(0, lambda: self.status.config(text="Отменено.", fg="gray"))
        except Exception as e:
            self.log(f"[X] {e}")
            self.root.after(0, lambda m=str(e): self.on_error(m))
        finally:
            self.proc = None
            shutil.rmtree(tmp, ignore_errors=True)
            self.root.after(0, lambda: self.set_busy(False))

    # ---------- завершение ----------
    def on_success(self, result):
        self.last_result = result
        self.btn_open.config(state="normal")
        self.status.config(text="Готово!", fg="green")
        if messagebox.askyesno("Успех", f"Конвертация завершена!\n\n{result}\n\nОткрыть папку с результатом?"):
            self.open_result()

    def on_error(self, msg):
        self.status.config(text="Ошибка при сборке.", fg="red")
        messagebox.showerror("Ошибка", f"Произошла ошибка:\n{msg[-500:]}")

    def open_result(self):
        if self.last_result:
            open_path(os.path.dirname(self.last_result))

    def on_tool_missing(self, e):
        self.status.config(text="Не найден нужный инструмент.", fg="red")
        if e.installs:
            kind, pid = e.installs[0]
            how = "pip" if kind == "pip" else "winget"
            if messagebox.askyesno("Не найден инструмент",
                                   f"{e}\n\nУстановить автоматически через {how} ({pid})?"):
                self.cancel.clear()
                self.set_busy(True)
                self.status.config(text="Установка...", fg="blue")
                threading.Thread(target=self.run_install, args=(kind, pid), daemon=True).start()
                return
        else:
            messagebox.showerror("Не найден инструмент", str(e))

    def run_install(self, kind, pid):
        if kind == "pip":
            cmd = [sys.executable, "-m", "pip", "install", pid]
        else:
            cmd = ["winget", "install", "--id", pid, "-e",
                   "--accept-package-agreements", "--accept-source-agreements"]
        try:
            self.run_steps([Step(cmd)])
            importlib.invalidate_caches()
            msg = "Установлено." if kind == "pip" else \
                "Установлено. Перезапустите программу, чтобы обновился PATH, затем повторите сборку."
            self.root.after(0, lambda: (self.status.config(text="Установлено.", fg="green"),
                                        messagebox.showinfo("Установка", msg)))
        except Cancelled:
            self.log("[!] Установка отменена.")
        except Exception as e:
            self.log(f"[X] {e}")
            self.root.after(0, lambda m=str(e): self.on_error(m))
        finally:
            self.root.after(0, lambda: self.set_busy(False))


if __name__ == "__main__":
    root = tk.Tk()
    ExeConverterApp(root)
    root.mainloop()