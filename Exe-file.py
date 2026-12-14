import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import subprocess
import threading
import os
import sys
import re
import mmap
import shutil
import importlib.util


# ======================================================================
#  Определение типа exe
# ======================================================================

PYINSTALLER_MAGIC = b"MEI\x0c\x0b\x0a\x0b\x0e"
DOTNET_BUNDLE_SIG = bytes([0x8b, 0x12, 0x02, 0xb9, 0x6a, 0x61, 0x20, 0x38,
                           0x72, 0x7b, 0x93, 0x02, 0x14, 0xd7, 0xa0, 0x32])


def detect_exe(path):
    """Возвращает ('pyinstaller'|'dotnet'|'bun'|'unknown', описание)."""
    with open(path, "rb") as f:
        if os.path.getsize(path) == 0:
            return "unknown", "Пустой файл"
        with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
            if m.find(PYINSTALLER_MAGIC) != -1:
                return "pyinstaller", "Python (PyInstaller)"
            if m.find(b"_CorExeMain") != -1 and m.find(b"mscoree.dll") != -1:
                return "dotnet", ".NET Framework (C#/VB.NET)"
            if m.find(DOTNET_BUNDLE_SIG) != -1:
                return "dotnet", ".NET (single-file bundle)"
            if m.find(b"$bunfs") != -1 or m.find(b"/$bunfs/") != -1:
                return "bun", "Bun (JavaScript/TypeScript)"
    return "unknown", "Нативный код (C/C++/Go/Rust/Nim/...) или неизвестный упаковщик"


# ======================================================================
#  Поиск инструментов
# ======================================================================

def which_any(*names):
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def pyinstxtractor_cmd():
    p = which_any("pyinstxtractor-ng")
    if p:
        return [p]
    if importlib.util.find_spec("pyinstxtractor_ng"):
        return [sys.executable, "-m", "pyinstxtractor_ng"]
    return None


def tool_report():
    items = [
        ("pyinstxtractor-ng (распаковка PyInstaller)", bool(pyinstxtractor_cmd())),
        ("decompyle3 (Python 3.7–3.8)", bool(which_any("decompyle3"))),
        ("uncompyle6 (Python ≤ 3.8)", bool(which_any("uncompyle6"))),
        ("pycdc (Python 3.x, в т.ч. новые)", bool(which_any("pycdc"))),
        ("ilspycmd (декомпилятор .NET)", bool(which_any("ilspycmd"))),
    ]
    return items


# ======================================================================
#  GUI
# ======================================================================

class DecompilerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("EXE → исходный код (декомпилятор)")
        self.root.geometry("680x620")
        self.root.resizable(False, False)

        self.exe_path = tk.StringVar()
        self.type_text = tk.StringVar(value="Тип: не определён")
        self.create_widgets()

    def create_widgets(self):
        bold = ("Arial", 10, "bold")

        tk.Label(self.root, text="1. Выберите .exe файл:", font=bold).pack(anchor="w", padx=20, pady=(15, 5))
        f = tk.Frame(self.root)
        f.pack(fill="x", padx=20)
        tk.Entry(f, textvariable=self.exe_path, width=68, state="readonly").pack(side="left", padx=(0, 10))
        tk.Button(f, text="Обзор...", command=self.browse).pack(side="left")
        tk.Label(self.root, textvariable=self.type_text, fg="#555").pack(anchor="w", padx=20, pady=(3, 0))

        tk.Label(
            self.root,
            text="Работает для: Python (PyInstaller) и .NET (C#/VB.NET).\n"
                 "Для C/C++/Go/Rust исходники восстановить нельзя — только дизассемблер (Ghidra).",
            fg="#777", justify="left"
        ).pack(anchor="w", padx=20, pady=(10, 0))

        fb = tk.Frame(self.root)
        fb.pack(pady=(15, 5))
        self.btn_run = tk.Button(fb, text="Восстановить исходники", bg="#2196F3", fg="white",
                                 font=("Arial", 11, "bold"), command=self.start)
        self.btn_run.pack(side="left", padx=5, ipadx=10, ipady=5)
        tk.Button(fb, text="Проверить инструменты", command=self.check_tools).pack(side="left", padx=5, ipady=5)
        tk.Button(fb, text="Установить Python-инструменты", command=self.install_py_tools).pack(side="left", padx=5, ipady=5)

        self.status_label = tk.Label(self.root, text="Готов к работе", fg="gray")
        self.status_label.pack()

        fl = tk.Frame(self.root)
        fl.pack(fill="both", expand=True, padx=20, pady=(8, 15))
        self.log_text = tk.Text(fl, height=12, state="disabled", bg="#1e1e1e", fg="#d4d4d4",
                                font=("Consolas", 9), wrap="word")
        sb = ttk.Scrollbar(fl, command=self.log_text.yview)
        self.log_text.config(yscrollcommand=sb.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

    # ---------- утилиты GUI ----------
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

    def set_status(self, text, color):
        self.root.after(0, lambda: self.status_label.config(text=text, fg=color))

    def browse(self):
        file = filedialog.askopenfilename(filetypes=[("Программы", "*.exe"), ("Все файлы", "*.*")])
        if file:
            self.exe_path.set(file)
            try:
                _, desc = detect_exe(file)
                self.type_text.set(f"Тип: {desc}")
            except Exception as e:
                self.type_text.set(f"Тип: ошибка чтения ({e})")

    def check_tools(self):
        lines = [f"{'✅' if ok else '❌'}  {name}" for name, ok in tool_report()]
        lines.append("")
        lines.append("Установка:")
        lines.append("  pip install pyinstxtractor-ng decompyle3 uncompyle6")
        lines.append("  dotnet tool install -g ilspycmd")
        lines.append("  pycdc: собирается из исходников (github.com/zrax/pycdc)")
        messagebox.showinfo("Инструменты", "\n".join(lines))

    # ---------- запуск процессов ----------
    def run_cmd(self, cmd, cwd=None, capture=False):
        """Запускает команду, пишет вывод в лог. Возвращает (код, весь_вывод)."""
        self.log("$ " + subprocess.list2cmdline(cmd))
        flags = 0x08000000 if os.name == "nt" else 0
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace", cwd=cwd, creationflags=flags)
        out_lines = []
        for line in proc.stdout:
            line = line.rstrip()
            out_lines.append(line)
            self.log(line)
        return proc.wait(), "\n".join(out_lines)

    # ---------- установка зависимостей ----------
    def install_py_tools(self):
        self.btn_run.config(state="disabled")
        self.clear_log()
        self.set_status("Устанавливаю pip-пакеты...", "blue")

        def work():
            try:
                for pkg in ("pyinstxtractor-ng", "decompyle3", "uncompyle6"):
                    code, _ = self.run_cmd([sys.executable, "-m", "pip", "install", "--upgrade", pkg])
                    if code != 0:
                        self.log(f"[!] Не удалось установить {pkg} (для новых версий Python это нормально).")
                self.set_status("Установка завершена. Нажмите «Проверить инструменты».", "green")
            finally:
                self.root.after(0, lambda: self.btn_run.config(state="normal"))

        threading.Thread(target=work, daemon=True).start()

    # ---------- основной процесс ----------
    def start(self):
        path = self.exe_path.get()
        if not path:
            messagebox.showwarning("Ошибка", "Выберите .exe файл!")
            return
        self.btn_run.config(state="disabled")
        self.clear_log()
        self.set_status("Работаю...", "blue")
        threading.Thread(target=self.run_decompile, args=(path,), daemon=True).start()

    def run_decompile(self, path):
        try:
            kind, desc = detect_exe(path)
            self.log(f"Определено: {desc}")

            base = os.path.splitext(os.path.basename(path))[0]
            out_dir = os.path.join(os.path.dirname(path), base + "_decompiled")
            os.makedirs(out_dir, exist_ok=True)

            if kind == "pyinstaller":
                result = self.do_pyinstaller(path, out_dir)
            elif kind == "dotnet":
                result = self.do_dotnet(path, out_dir)
            elif kind == "bun":
                raise RuntimeError("Bun-exe: исходник лежит внутри в виде встроенной виртуальной ФС. "
                                   "Автоматическое извлечение пока не поддерживается.")
            else:
                raise RuntimeError("Для нативных программ (C/C++/Go/Rust и т.п.) исходный код "
                                   "восстановить нельзя. Используйте дизассемблер, например Ghidra.")

            self.set_status("Готово!", "green")
            self.root.after(0, lambda: messagebox.showinfo("Готово", f"Результат:\n{result}"))
            if os.name == "nt":
                try:
                    os.startfile(result)
                except OSError:
                    pass
        except Exception as e:
            msg = str(e)
            self.log(f"[X] {msg}")
            self.set_status("Ошибка.", "red")
            self.root.after(0, lambda: messagebox.showerror("Ошибка", msg[-600:]))
        finally:
            self.root.after(0, lambda: self.btn_run.config(state="normal"))

    # ---------- Python / PyInstaller ----------
    def do_pyinstaller(self, path, out_dir):
        ext_cmd = pyinstxtractor_cmd()
        if not ext_cmd:
            raise RuntimeError("Не найден pyinstxtractor-ng. Нажмите «Установить Python-инструменты».")

        # Распаковка в out_dir (экстрактор создаёт <имя>_extracted рядом с cwd)
        code, out = self.run_cmd(ext_cmd + [path], cwd=out_dir)
        if code != 0:
            raise RuntimeError("Не удалось распаковать exe (возможно, файл защищён или это не PyInstaller).")

        extracted = os.path.join(out_dir, os.path.basename(path) + "_extracted")
        if not os.path.isdir(extracted):
            raise RuntimeError("Папка с распакованными файлами не найдена.")

        # Точки входа
        entries = re.findall(r"Possible entry point:\s*(\S+)", out)
        entries = [e for e in entries if not e.lower().startswith(("pyiboot", "pyi_"))]
        if not entries:
            # запасной вариант: pyc в корне, кроме служебных
            for name in os.listdir(extracted):
                low = name.lower()
                if low.endswith(".pyc") and not low.startswith(("pyiboot", "pyi_", "struct")):
                    entries.append(name)
        if not entries:
            raise RuntimeError("Не удалось найти главный скрипт. Смотрите папку: " + extracted)

        py_ver = re.search(r"Python version:\s*([\d.]+)", out)
        if py_ver:
            self.log(f"Версия Python в exe: {py_ver.group(1)}")

        src_dir = os.path.join(out_dir, "source")
        os.makedirs(src_dir, exist_ok=True)

        any_ok = False
        for entry in entries:
            pyc = os.path.join(extracted, entry)
            if not os.path.exists(pyc):
                continue
            if self.decompile_pyc(pyc, src_dir):
                any_ok = True

        if not any_ok:
            self.log("[!] Ни один декомпилятор не справился. Байткод сохранён в:")
            self.log("    " + extracted)
            raise RuntimeError(
                "Декомпиляция не удалась. Для Python 3.9+ обычно нужен pycdc. "
                "Распакованный байткод лежит в:\n" + extracted)

        return src_dir

    def decompile_pyc(self, pyc, src_dir):
        stem = os.path.splitext(os.path.basename(pyc))[0]
        target = os.path.join(src_dir, stem + ".py")

        for tool in ("decompyle3", "uncompyle6"):
            exe = which_any(tool)
            if not exe:
                continue
            code, out = self.run_cmd([exe, "-o", src_dir, pyc])
            produced = [f for f in os.listdir(src_dir) if f.startswith(stem) and f.endswith(".py")]
            good = False
            for name in produced:
                full = os.path.join(src_dir, name)
                try:
                    with open(full, "r", encoding="utf-8", errors="replace") as f:
                        text = f.read()
                except OSError:
                    continue
                body = "\n".join(l for l in text.splitlines() if l.strip() and not l.startswith("#"))
                broken = any(m in text for m in ("Deparsing stopped", "Parse error", "Unsupported",
                                                 "Decompilation failed", "Instruction context"))
                if body and not broken and code == 0:
                    good = True
                else:
                    os.remove(full)  # пустой или частичный результат — удаляем
            if good:
                self.log(f"[+] {tool}: ок")
                return True
            self.log(f"[!] {tool} вернул пустой или неполный результат, пробую следующий.")

        pycdc = which_any("pycdc")
        if pycdc:
            self.log("$ " + subprocess.list2cmdline([pycdc, pyc]))
            flags = 0x08000000 if os.name == "nt" else 0
            r = subprocess.run([pycdc, pyc], capture_output=True, text=True, errors="replace",
                               creationflags=flags)
            if r.stdout.strip():
                with open(target, "w", encoding="utf-8") as f:
                    f.write(r.stdout)
                if r.stderr.strip():
                    self.log(r.stderr.strip()[:800])
                self.log(f"[+] pycdc: записано {target}")
                return True
            self.log("[!] pycdc вернул пустой результат.")
        return False

    # ---------- .NET ----------
    def do_dotnet(self, path, out_dir):
        ilspy = which_any("ilspycmd")
        if not ilspy:
            raise RuntimeError("Не найден ilspycmd. Установите: dotnet tool install -g ilspycmd\n"
                               "(после этого перезапустите терминал и программу).")
        proj_dir = os.path.join(out_dir, "source")
        os.makedirs(proj_dir, exist_ok=True)
        code, _ = self.run_cmd([ilspy, "-p", "-o", proj_dir, path])
        if code != 0:
            raise RuntimeError("ilspycmd завершился с ошибкой. Подробности — в логе.")
        return proj_dir


if __name__ == "__main__":
    root = tk.Tk()
    DecompilerApp(root)
    root.mainloop()