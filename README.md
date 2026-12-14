# Exe-repacker

Два небольших GUI-приложения на Python (Tkinter) для работы с `.exe`:

- **`main.py`** — универсальный конвертер: берёт исходник или целый проект и собирает из него `.exe`.
- **`Exe-file.py`** — обратная утилита: пытается восстановить исходный код из `.exe`.

Зависимостей, кроме стандартной библиотеки Python, для самих программ не нужно.
Недостающие компиляторы можно поставить прямо из программы (через `winget` / `pip`).

---

## Возможности

### Конвертер (`main.py`)

- Выбор файла с исходником **или папки с проектом** — язык определяется автоматически
  (по расширению файла либо по `Cargo.toml`, `go.mod`, `*.csproj`, `CMakeLists.txt` и т.д.).
- Опции сборки: один файл (onefile), иконка, без консоли / с консолью, архитектура (x64 / x86 / arm64).
- Поле «Доп. аргументы» — передаются напрямую компилятору.
- Окно со списком доступных инструментов и **автоустановка** недостающих (winget / pip).
- Подробный лог сборки: язык, точная команда, вывод компилятора, предупреждения и ошибки.
- **Все языки описаны в `langs.json`** — чтобы добавить свой, код менять не нужно.

### Декомпилятор (`Exe-file.py`)

- Автоопределение типа exe: PyInstaller, .NET, Bun, нативный код.
- **Python (PyInstaller)** — распаковка через `pyinstxtractor-ng`, декомпиляция `.pyc` через
  `decompyle3` / `uncompyle6` / `pycdc`.
- **.NET (C#/VB.NET)** — восстановление проекта через `ilspycmd`.
- Результат сохраняется рядом с exe, в папку `<имя>_decompiled`.
- Для C/C++/Go/Rust исходники восстановить **нельзя** — только дизассемблер (например, Ghidra).
  Bun-exe пока не поддерживаются.

---

## Поддерживаемые языки (конвертер)

| Язык | Расширения | Инструменты |
|---|---|---|
| Python | `.py`, `.pyw` | PyInstaller |
| Batch / PowerShell / VBScript | `.bat`, `.cmd`, `.ps1`, `.vbs` | PyInstaller (обёртка) |
| JavaScript / TypeScript | `.js`, `.mjs`, `.cjs`, `.ts` | Bun, Deno, pkg |
| C | `.c` | gcc, clang, MSVC (`cl`) |
| C++ | `.cpp`, `.cc`, `.cxx` | g++, clang++, MSVC (`cl`) |
| Go | `.go` | go |
| Rust | `.rs` | rustc |
| C# | `.cs` | dotnet, csc |
| Java | `.java` | JDK (`javac`, `jar`, `jpackage`) |
| Dart | `.dart` | Dart SDK |
| Nim | `.nim` | nim |
| Zig | `.zig` | zig |
| Pascal | `.pas`, `.pp`, `.lpr` | Free Pascal (`fpc`) |
| AutoHotkey | `.ahk` | Ahk2Exe |

**Проекты целиком:** Rust (Cargo), Go (модуль), .NET (`.csproj`), CMake, Python (проект).

---

## Установка и запуск

Нужен Python 3.9+ с Tkinter (на Windows входит в стандартный установщик).

```bash
git clone https://github.com/CREATOR4k/Exe-repacker.git
cd Exe-repacker

python main.py        # конвертер исходников в EXE
python Exe-file.py    # восстановление исходников из EXE
```

При первом запуске `main.py` рядом с программой используется `langs.json`.

### Установка инструментов

Компиляторы можно поставить из окна программы, либо вручную (PowerShell):

```powershell
winget install Rustlang.Rustup                      # Rust + Cargo (затем: rustup default stable)
winget install EclipseAdoptium.Temurin.21.JDK       # Java (JDK: javac, jar, jpackage)
winget install Google.DartSDK                       # Dart
winget install zig.zig                              # Zig
winget install AutoHotkey.AutoHotkey                # AutoHotkey (внутри папка Compiler с Ahk2Exe)
winget install GoLang.Go                            # Go
winget install Oven-sh.Bun                          # Bun
winget install Microsoft.DotNet.SDK.8               # .NET SDK
pip install pyinstaller                             # Python → EXE
```

Для декомпилятора:

```bash
pip install pyinstxtractor-ng decompyle3 uncompyle6
dotnet tool install -g ilspycmd
# pycdc — собирается из исходников: https://github.com/zrax/pycdc
```

---

## Как пользоваться

### Конвертер

1. Запустите `python main.py`.
2. Выберите исходник (или папку проекта).
3. Отметьте нужные опции: onefile, иконка, без консоли, архитектура.
4. Нажмите кнопку сборки и следите за логом.

Как читать лог:

- `Язык: C++ — что определилось по расширению.`
- `[!] ...` — предупреждения (иконка не поддерживается, нет `windres` и т. д.).
- `$ g++ main.cpp -O2 -o ...` — точная команда, которую запустила программа.
- Далее — вывод компилятора построчно (stdout и stderr объединены).
- `[X] ...` — ошибка.

### Декомпилятор

1. Запустите `python Exe-file.py`.
2. Выберите `.exe` — тип определится автоматически.
3. Нажмите «Восстановить исходники».
4. Результат появится в папке `<имя>_decompiled` рядом с exe.

> Python 3.9+ обычно требует `pycdc`; `decompyle3` и `uncompyle6` работают со старыми версиями (≤ 3.8).

---

## Добавление своего языка (`langs.json`)

Языки и проекты описываются в JSON: расширения, цепочки инструментов (toolchains), шаги сборки
и флаги опций. Пример (упрощённо):

```json
{
  "name": "Go",
  "exts": [".go"],
  "toolchains": [{
    "id": "go",
    "tools": { "go": ["go"] },
    "steps": [{ "cmd": ["{go}", "build", "-o", "{exe}", "{flags}", "{extra}", "{src}"] }],
    "flags": { "noconsole": ["-ldflags", "-H=windowsgui"] },
    "result": "{exe}"
  }]
}
```

**Шаблоны в командах:**
`{src} {srcdir} {stem} {ext} {exe} {dist} {tmp} {build} {icon} {proj} {arch} {goarch} {goos} {appdir} {appexe}`
плюс алиасы из `tools`.

- `{flags}` — подставляются флаги выбранных опций (`onefile` / `icon` / `noconsole` / `console`);
- `{extra}` — «Доп. аргументы» из окна;
- если нужного флага нет в `flags` — опция пропускается с заметкой в логе;
- toolchains перебираются по порядку: берётся первый, у которого найдены все инструменты;
- доступные hooks: `wrapper`, `windres_icon`, `rc_icon`, `java`, `csproj`, `rust_link`, `py_entry`.

---

## Ограничения

- Декомпиляция возможна только для Python (PyInstaller) и .NET; нативные программы — только дизассемблер.
- Автоустановка инструментов рассчитана на Windows (`winget`); на других ОС ставьте компиляторы вручную.
- Если пакет не ставится через winget, проверьте ID командой `winget search`.
- Используйте декомпилятор только для своих программ или при наличии разрешения автора.

## Лицензия

[MIT](LICENSE) © 2026 CREATOR4k
