"""Установка ИИ Репетитора: Python (через uv), .venv, библиотеки, ярлыки. Удаление программы.

Репозиторий: https://github.com/ConstantinePluss/ai-for-study

Запускается через uv (его вызывают install/windows/install.ps1 и install/macos-linux/install.sh), когда системного Python ещё нет,
поэтому использует только стандартную библиотеку.

    uv run --no-project --python 3.12 scripts/setup_env.py                 установка / починка
    ... setup_env.py --allow-build                                         разрешить сборку из исходников
    ... setup_env.py --no-shortcuts                                        без ярлыков
    ... setup_env.py --uninstall [--keep-data] [--yes]                     удаление (данные можно оставить)

Для удаления проще запустить install/windows/uninstall.bat (Windows) или install/macos-linux/uninstall.sh / uninstall.command (macOS, Linux).
Язык сообщений: переменная AITUTOR_LANG (ru, en, de, bg), по умолчанию язык системы.

Код выхода: 0 готово, 1 ошибка (подробности в logs/setup.log), 2 не хватает системной библиотеки.
"""
import json
import locale
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOG_FILE = ROOT / "logs" / "setup.log"
SHORTCUTS_FILE = ROOT / "runtime" / "shortcuts.json"
DEFAULT_PYTHON = "3.12"
# Название ярлыка зависит от языка установки (после detect_lang ниже получается APP_NAME)
APP_NAMES = {"ru": "ИИ Репетитор", "en": "AI Tutor", "de": "KI-Tutor", "bg": "ИИ Репетитор"}
REPO_URL = "https://github.com/ConstantinePluss/ai-for-study"
CHECK_IMPORTS = "import fastapi, uvicorn, pydantic, httpx, PIL, numpy, yaml, sherpa_onnx, onnxruntime, pypdf"
VC_REDIST_URL = "https://aka.ms/vs/17/release/vc_redist.x64.exe"
IS_WIN = os.name == "nt"
IS_MAC = sys.platform == "darwin"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

logger = logging.getLogger("setup_env")

# ---------- сообщения (ru / en / de / bg) ----------

MESSAGES: dict[str, dict[str, str]] = {
    "no_uv": {
        "ru": "Не найден uv (ожидался tools/uv, переменная UV или PATH).",
        "en": "uv was not found (expected tools/uv, the UV variable or PATH).",
        "de": "uv wurde nicht gefunden (erwartet: tools/uv, Variable UV oder PATH).",
        "bg": "Не е намерен uv (очаква се tools/uv, променливата UV или PATH).",
    },
    "step_python": {
        "ru": "  - Python {v} и виртуальное окружение...",
        "en": "  - Python {v} and the virtual environment...",
        "de": "  - Python {v} und virtuelle Umgebung...",
        "bg": "  - Python {v} и виртуална среда...",
    },
    "step_libs": {
        "ru": "  - Библиотеки (только готовые сборки, без компиляции)...",
        "en": "  - Libraries (prebuilt packages only, no compiling)...",
        "de": "  - Bibliotheken (nur fertige Pakete, ohne Kompilieren)...",
        "bg": "  - Библиотеки (само готови пакети, без компилиране)...",
    },
    "step_check": {
        "ru": "  - Проверка...",
        "en": "  - Checking...",
        "de": "  - Prüfung...",
        "bg": "  - Проверка...",
    },
    "python_fail": {
        "ru": "Не удалось подготовить Python. Проверьте интернет и повторите установку. Журнал: logs/setup.log",
        "en": "Could not set up Python. Check your internet connection and run the installer again. Log: logs/setup.log",
        "de": "Python konnte nicht eingerichtet werden. Prüfen Sie die Internetverbindung und starten Sie die Installation erneut. Protokoll: logs/setup.log",
        "bg": "Python не можа да бъде подготвен. Проверете интернет връзката и стартирайте инсталацията отново. Журнал: logs/setup.log",
    },
    "libs_fail": {
        "ru": "Не удалось установить библиотеки. Журнал: logs/setup.log",
        "en": "Could not install the libraries. Log: logs/setup.log",
        "de": "Die Bibliotheken konnten nicht installiert werden. Protokoll: logs/setup.log",
        "bg": "Библиотеките не можаха да бъдат инсталирани. Журнал: logs/setup.log",
    },
    "no_wheels": {
        "ru": "Для вашей системы не нашлись готовые скомпилированные библиотеки (например, Linux ARM64).\n"
              "Можно попробовать собрать их из исходников (нужен компилятор C++, 10-20 минут):\n"
              "запустите установку ещё раз с переменной AITUTOR_ALLOW_BUILD=1",
        "en": "No prebuilt libraries were found for your system (for example, Linux ARM64).\n"
              "You can try building them from source (a C++ compiler is required, 10-20 minutes):\n"
              "run the installer again with the variable AITUTOR_ALLOW_BUILD=1",
        "de": "Für Ihr System gibt es keine fertig kompilierten Bibliotheken (z. B. Linux ARM64).\n"
              "Sie können sie aus dem Quelltext bauen (C++-Compiler nötig, 10-20 Minuten):\n"
              "starten Sie die Installation erneut mit der Variable AITUTOR_ALLOW_BUILD=1",
        "bg": "За вашата система няма готови компилирани библиотеки (например Linux ARM64).\n"
              "Можете да ги компилирате от изходен код (нужен е C++ компилатор, 10-20 минути):\n"
              "стартирайте инсталацията отново с променливата AITUTOR_ALLOW_BUILD=1",
    },
    "imports_fail": {
        "ru": "Библиотеки установлены, но не загружаются: {detail}",
        "en": "The libraries are installed but cannot be loaded: {detail}",
        "de": "Die Bibliotheken sind installiert, lassen sich aber nicht laden: {detail}",
        "bg": "Библиотеките са инсталирани, но не се зареждат: {detail}",
    },
    "vc_hint": {
        "ru": "Чаще всего не хватает Microsoft Visual C++ Redistributable: {url}",
        "en": "Most often the Microsoft Visual C++ Redistributable is missing: {url}",
        "de": "Meist fehlt das Microsoft Visual C++ Redistributable: {url}",
        "bg": "Най-често липсва Microsoft Visual C++ Redistributable: {url}",
    },
    "shortcuts_fail": {
        "ru": "Ярлыки создать не удалось ({exc}). Запуск вручную: {cmd}",
        "en": "Could not create shortcuts ({exc}). Manual start: {cmd}",
        "de": "Verknüpfungen konnten nicht erstellt werden ({exc}). Manueller Start: {cmd}",
        "bg": "Преките пътища не можаха да бъдат създадени ({exc}). Ръчно стартиране: {cmd}",
    },
    "shortcuts_ok": {
        "ru": "Ярлыки созданы: {names}",
        "en": "Shortcuts created: {names}",
        "de": "Verknüpfungen erstellt: {names}",
        "bg": "Преки пътища създадени: {names}",
    },
    "vc_missing": {
        "ru": "Для работы распознавания речи нужна библиотека Microsoft Visual C++ Redistributable, её нет.\n"
              "Скачайте и установите (официальный сайт Microsoft): {url}\n"
              "После установки запустите установку ИИ Репетитора ещё раз.",
        "en": "Speech recognition needs the Microsoft Visual C++ Redistributable, which is not installed.\n"
              "Download and install it (official Microsoft site): {url}\n"
              "Then run the AI Tutor installer again.",
        "de": "Die Spracherkennung benötigt das Microsoft Visual C++ Redistributable, das nicht installiert ist.\n"
              "Herunterladen und installieren (offizielle Microsoft-Seite): {url}\n"
              "Starten Sie danach die Installation von KI-Tutor erneut.",
        "bg": "За разпознаването на реч е нужен Microsoft Visual C++ Redistributable, който липсва.\n"
              "Изтеглете и инсталирайте (официален сайт на Microsoft): {url}\n"
              "След това стартирайте инсталацията на ИИ Репетитор отново.",
    },
    "env_ready": {
        "ru": "Окружение готово.",
        "en": "The environment is ready.",
        "de": "Die Umgebung ist bereit.",
        "bg": "Средата е готова.",
    },
    "desktop_comment": {
        "ru": "Локальный ИИ-репетитор",
        "en": "Local AI tutor",
        "de": "Lokaler KI-Tutor",
        "bg": "Локален ИИ учител",
    },
    "not_root": {
        "ru": "Папка {root} не похожа на установку ИИ Репетитора, удаление отменено.",
        "en": "The folder {root} does not look like an AI Tutor installation, removal cancelled.",
        "de": "Der Ordner {root} sieht nicht nach einer KI-Tutor-Installation aus, Entfernung abgebrochen.",
        "bg": "Папката {root} не прилича на инсталация на ИИ Репетитор, премахването е отменено.",
    },
    "close_app": {
        "ru": "Закройте ИИ Репетитора, если она запущена (закройте вкладку браузера).",
        "en": "Close AI Tutor if it is running (close the browser tab).",
        "de": "Schließen Sie KI-Tutor, falls es läuft (Browser-Tab schließen).",
        "bg": "Затворете ИИ Репетитор, ако е стартиран (затворете раздела на браузъра).",
    },
    "ask_remove": {
        "ru": "Удалить ИИ Репетитора из {root}? [y/N] ",
        "en": "Remove AI Tutor from {root}? [y/N] ",
        "de": "KI-Tutor aus {root} entfernen? [y/N] ",
        "bg": "Да премахна ли ИИ Репетитор от {root}? [y/N] ",
    },
    "ask_keep": {
        "ru": "Сохранить историю чатов, настройки и API-ключ (папка data)? [y/N] ",
        "en": "Keep chat history, settings and the API key (the data folder)? [y/N] ",
        "de": "Chatverlauf, Einstellungen und API-Schlüssel behalten (Ordner data)? [y/N] ",
        "bg": "Да запазя ли историята на чатовете, настройките и API ключа (папка data)? [y/N] ",
    },
    "cancelled": {
        "ru": "Отменено, ничего не удалено.",
        "en": "Cancelled, nothing was removed.",
        "de": "Abgebrochen, nichts wurde entfernt.",
        "bg": "Отменено, нищо не е премахнато.",
    },
    "removed": {
        "ru": "ИИ Репетитор удалён.",
        "en": "AI Tutor has been removed.",
        "de": "KI-Tutor wurde entfernt.",
        "bg": "ИИ Репетитор е премахнат.",
    },
    "removed_keep": {
        "ru": "ИИ Репетитор удалён, данные (data) сохранены.",
        "en": "AI Tutor has been removed, your data (data folder) was kept.",
        "de": "KI-Tutor wurde entfernt, Ihre Daten (Ordner data) bleiben erhalten.",
        "bg": "ИИ Репетитор е премахнат, данните (папка data) са запазени.",
    },
}


def detect_lang() -> str:
    """Язык сообщений: AITUTOR_LANG, затем язык системы; поддерживаются ru, en, de, bg."""
    code = os.environ.get("AITUTOR_LANG", "")
    if not code:
        try:
            code = locale.getlocale()[0] or ""
        except (ValueError, TypeError):
            code = ""
    if not code:
        code = os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG") or ""
    code = code[:2].lower()
    return code if code in ("ru", "de", "bg") else "en"


APP_NAME = APP_NAMES.get(detect_lang(), APP_NAMES["en"])


LANG = detect_lang()


def tr(key: str, **params: object) -> str:
    texts = MESSAGES[key]
    return texts.get(LANG, texts["en"]).format(**params)


def say(text: str = "") -> None:
    """Сообщение пользователю в консоль и в журнал."""
    try:
        print(text, flush=True)
    except UnicodeEncodeError:
        print(text.encode("ascii", "replace").decode("ascii"), flush=True)
    logger.info(text)


def setup_logging() -> None:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
                        handlers=[logging.FileHandler(LOG_FILE, encoding="utf-8")])


# ---------- окружение ----------

def venv_python() -> Path:
    return ROOT / ".venv" / ("Scripts/python.exe" if IS_WIN else "bin/python")


def python_version() -> str:
    """Версия Python из runtime.python_version в config.yaml (YAML-парсера здесь нет)."""
    try:
        text = (ROOT / "config" / "config.yaml").read_text(encoding="utf-8")
    except OSError:
        return DEFAULT_PYTHON
    match = re.search(r'^\s*python_version:\s*"?([\d.]+)"?', text, re.MULTILINE)
    return match.group(1) if match else DEFAULT_PYTHON


def find_uv() -> str | None:
    """uv: тот, что запустил скрипт (переменная UV), затем tools/uv, затем из PATH."""
    local = ROOT / "tools" / ("uv.exe" if IS_WIN else "uv")
    for candidate in (os.environ.get("UV"), str(local), shutil.which("uv")):
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def vc_runtime_missing() -> bool:
    """Windows: нет ли Microsoft Visual C++ Redistributable (нужен onnxruntime / sherpa-onnx)."""
    if not IS_WIN:
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64") as key:
            if winreg.QueryValueEx(key, "Installed")[0] == 1:
                return False
    except OSError:
        pass
    system32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    return not (system32 / "vcruntime140.dll").is_file()


def run(cmd: list[str], env: dict[str, str], capture: bool = False) -> subprocess.CompletedProcess:
    """Запускает шаг. Без capture вывод uv (прогресс загрузки) идёт прямо в консоль."""
    logger.info("Step: %s", " ".join(Path(cmd[0]).name if i == 0 else part for i, part in enumerate(cmd)))
    proc = subprocess.run(cmd, env=env, cwd=ROOT, check=False, stdin=subprocess.DEVNULL,
                          capture_output=capture, text=True, encoding="utf-8", errors="replace",
                          creationflags=_NO_WINDOW if capture else 0)
    if capture:
        for line in ((proc.stdout or "") + (proc.stderr or "")).splitlines():
            if line.strip():
                logger.log(logging.INFO if proc.returncode == 0 else logging.ERROR, "  %s", line)
    logger.info("  exit code %s", proc.returncode)
    return proc


def make_env() -> dict[str, str]:
    env = os.environ.copy()
    # Всё внутри папки программы: удаление программы убирает и Python, и кэш.
    env.setdefault("UV_PYTHON_INSTALL_DIR", str(ROOT / "runtime" / "python"))
    env.setdefault("UV_CACHE_DIR", str(ROOT / "runtime" / "cache" / "uv"))
    env.setdefault("UV_PYTHON_PREFERENCE", "only-managed")
    env["PYTHONUTF8"] = "1"
    return env


def install_environment(allow_build: bool) -> int:
    uv = find_uv()
    if uv is None:
        say(tr("no_uv"))
        return 1
    env = make_env()
    python = str(venv_python())

    say(tr("step_python", v=python_version()))
    if run([uv, "venv", "--python", python_version(), "--allow-existing", str(ROOT / ".venv")], env).returncode:
        say(tr("python_fail"))
        return 1

    say(tr("step_libs"))
    pip = [uv, "pip", "install", "--python", python, "-r", str(ROOT / "requirements.txt")]
    if not allow_build:
        pip[3:3] = ["--only-binary", ":all:"]
    if run(pip, env).returncode:
        if allow_build:
            say(tr("libs_fail"))
        else:
            say(tr("no_wheels"))
        return 1

    say(tr("step_check"))
    check = run([python, "-c", CHECK_IMPORTS], env, capture=True)
    if check.returncode:
        detail = (check.stderr or "").strip().splitlines()[-1:] or [""]
        say(tr("imports_fail", detail=detail[0]))
        if IS_WIN:
            say(tr("vc_hint", url=VC_REDIST_URL))
        return 1
    return 0


# ---------- ярлыки ----------

def _icon(ext: str) -> Path:
    return ROOT / "static" / "brand" / f"logo.{ext}"


def _win_shortcuts() -> list[Path]:
    script = (
        "$ErrorActionPreference='Stop';"
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
        "$sh=New-Object -ComObject WScript.Shell;"
        "foreach($d in 'Desktop','Programs'){"
        "$p=Join-Path ([Environment]::GetFolderPath($d)) ($env:IIS_NAME+'.lnk');"
        "$s=$sh.CreateShortcut($p);$s.TargetPath=$env:IIS_TARGET;$s.Arguments=$env:IIS_ARGS;"
        "$s.WorkingDirectory=$env:IIS_ROOT;$s.IconLocation=$env:IIS_ICON;$s.Save();Write-Output $p}"
    )
    env = make_env()
    env.update({
        "IIS_NAME": APP_NAME,
        "IIS_TARGET": str(ROOT / ".venv" / "Scripts" / "pythonw.exe"),
        "IIS_ARGS": f'"{ROOT / "scripts" / "start.py"}"',
        "IIS_ROOT": str(ROOT),
        "IIS_ICON": str(_icon("ico")),
    })
    proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          creationflags=_NO_WINDOW, check=False)
    if proc.returncode:
        raise OSError(proc.stderr.strip() or "powershell failed")
    return [Path(line.strip()) for line in proc.stdout.splitlines() if line.strip()]


def _app_version() -> str:
    try:
        text = (ROOT / "app" / "core" / "config.py").read_text(encoding="utf-8")
        match = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', text, re.MULTILINE)
        return match.group(1) if match else "1.0"
    except OSError:
        return "1.0"


def _mac_shortcuts() -> list[Path]:
    app = Path.home() / "Applications" / f"{APP_NAME}.app"
    if app.exists():
        shutil.rmtree(app)
    (app / "Contents" / "MacOS").mkdir(parents=True)
    (app / "Contents" / "Resources").mkdir(parents=True)
    launcher = app / "Contents" / "MacOS" / "launch"
    launcher.write_text(f'#!/bin/bash\ncd "{ROOT}"\nexec "{venv_python()}" "{ROOT / "scripts" / "start.py"}"\n',
                        encoding="utf-8")
    launcher.chmod(0o755)
    icon = _icon("icns")
    if icon.is_file():
        shutil.copy2(icon, app / "Contents" / "Resources" / "logo.icns")
    (app / "Contents" / "Info.plist").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0"><dict>\n'
        f"<key>CFBundleName</key><string>{APP_NAME}</string>\n"
        f"<key>CFBundleDisplayName</key><string>{APP_NAME}</string>\n"
        "<key>CFBundleExecutable</key><string>launch</string>\n"
        "<key>CFBundleIdentifier</key><string>local.aitutor</string>\n"
        "<key>CFBundleIconFile</key><string>logo</string>\n"
        "<key>CFBundlePackageType</key><string>APPL</string>\n"
        f"<key>CFBundleShortVersionString</key><string>{_app_version()}</string>\n"
        "<key>NSHighResolutionCapable</key><true/>\n"
        "</dict></plist>\n", encoding="utf-8")
    app.touch()  # сбросить кэш иконки Finder
    created = [app]
    desktop = Path.home() / "Desktop"
    if desktop.is_dir():
        link = desktop / f"{APP_NAME}.app"
        if link.is_symlink():
            link.unlink()
        elif link.exists():
            shutil.rmtree(link)
        link.symlink_to(app)
        created.append(link)
    return created


def _linux_desktop_dir() -> Path | None:
    try:
        out = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True, timeout=5,
                             check=False).stdout.strip()
        if out and Path(out).is_dir() and Path(out) != Path.home():
            return Path(out)
    except (OSError, subprocess.SubprocessError):
        pass
    fallback = Path.home() / "Desktop"
    return fallback if fallback.is_dir() else None


def _linux_shortcuts() -> list[Path]:
    entry = (
        "[Desktop Entry]\nType=Application\n"
        f"Name={APP_NAME}\nComment={tr('desktop_comment')}\n"
        f'Exec="{venv_python()}" "{ROOT / "scripts" / "start.py"}"\n'
        f"Path={ROOT}\nIcon={_icon('png')}\nTerminal=false\nCategories=Education;\n"
        f"Keywords=AI;tutor;study;school;\nX-Repository={REPO_URL}\n"
    )
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    targets = [data_home / "applications" / "aitutor.desktop"]
    desktop = _linux_desktop_dir()
    if desktop:
        targets.append(desktop / "aitutor.desktop")
    for target in targets:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(entry, encoding="utf-8")
        target.chmod(0o755)
        # GNOME: ярлык на рабочем столе по умолчанию «недоверенный»; помечаем доверенным, чтобы запускался сразу
        try:
            subprocess.run(["gio", "set", str(target), "metadata::trusted", "true"], capture_output=True,
                           timeout=10, check=False)
        except (OSError, subprocess.SubprocessError):
            pass
    try:  # обновить кэш меню приложений (необязательно)
        subprocess.run(["update-desktop-database", str(targets[0].parent)], capture_output=True, timeout=20, check=False)
    except (OSError, subprocess.SubprocessError):
        pass
    return targets


def create_shortcuts() -> None:
    try:
        created = _win_shortcuts() if IS_WIN else _mac_shortcuts() if IS_MAC else _linux_shortcuts()
    except OSError as exc:
        say(tr("shortcuts_fail", exc=exc, cmd=f"{venv_python()} {ROOT / 'scripts' / 'start.py'}"))
        logger.exception("Shortcuts failed")
        return
    SHORTCUTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SHORTCUTS_FILE.write_text(json.dumps([str(p) for p in created], ensure_ascii=False), encoding="utf-8")
    say(tr("shortcuts_ok", names=", ".join(p.name for p in created)))


def _known_shortcuts() -> list[str]:
    """Где ярлыки лежат по умолчанию (на случай, если runtime/shortcuts.json не сохранился)."""
    home = Path.home()
    names = sorted(set(APP_NAMES.values()))
    if IS_MAC:
        return [str(home / folder / f"{name}.app") for name in names for folder in ("Applications", "Desktop")]
    if IS_WIN:
        appdata = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
        start = appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        return [str(folder / f"{name}.lnk") for name in names for folder in (home / "Desktop", start)]
    data_home = Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share")
    desktop = _linux_desktop_dir()
    return [str(data_home / "applications" / "aitutor.desktop")] + ([str(desktop / "aitutor.desktop")] if desktop else [])


def remove_shortcuts() -> None:
    try:
        items = json.loads(SHORTCUTS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        items = _known_shortcuts()
    for item in items:
        path = Path(item)
        try:
            if path.is_symlink() or path.is_file():
                path.unlink()
            elif path.is_dir():
                shutil.rmtree(path)
        except OSError:
            logger.exception("Cannot remove %s", path)


# ---------- удаление ----------

def _safe_root() -> bool:
    """Защита: удаляем только папку, похожую на установку ИИ Репетитора."""
    home = Path.home().resolve()
    return ((ROOT / "scripts" / "start.py").is_file() and (ROOT / "app" / "main.py").is_file()
            and ROOT.resolve() not in (home, Path(ROOT.anchor)) and len(ROOT.parts) > 2)


def _ask(question: str) -> bool:
    try:
        return input(question).strip().lower() in ("y", "yes", "д", "да", "j", "ja")
    except EOFError:
        return False


def uninstall(keep_data: bool, assume_yes: bool = False) -> int:
    if not _safe_root():
        say(tr("not_root", root=ROOT))
        return 1
    say(tr("close_app"))
    if not assume_yes:
        if not _ask(tr("ask_remove", root=ROOT)):
            say(tr("cancelled"))
            return 0
        if not keep_data:
            keep_data = _ask(tr("ask_keep"))
    remove_shortcuts()
    if not keep_data:  # запасной журнал приложения во временной папке
        shutil.rmtree(Path(tempfile.gettempdir()) / "AITutor", ignore_errors=True)
    targets = [p for p in ROOT.iterdir() if not (keep_data and p.name == "data")]
    if IS_WIN:
        # Python и .venv лежат в этой папке и заняты текущим процессом: удаляем после его завершения.
        lines = ["@echo off", "ping -n 3 127.0.0.1 >nul"]
        for path in targets:
            lines.append(f'rmdir /s /q "{path}"' if path.is_dir() else f'del /f /q "{path}"')
        if not keep_data:
            lines.append(f'rmdir "{ROOT}"')
        lines.append('(goto) 2>nul & del "%~f0"')
        with tempfile.NamedTemporaryFile("w", suffix=".cmd", delete=False, encoding="mbcs") as handle:
            handle.write("\r\n".join(lines) + "\r\n")
        subprocess.Popen(["cmd", "/c", handle.name], creationflags=_NO_WINDOW | 0x00000008,  # DETACHED_PROCESS
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        for path in targets:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
        if not keep_data:
            try:
                ROOT.rmdir()
            except OSError:
                pass
    say(tr("removed_keep" if keep_data else "removed"))
    return 0


# ---------- main ----------

def main(argv: list[str]) -> int:
    if "--uninstall" in argv:  # журнал внутри удаляемой папки не ведём
        return uninstall("--keep-data" in argv, "--yes" in argv)
    setup_logging()
    if vc_runtime_missing():
        say(tr("vc_missing", url=VC_REDIST_URL))
        return 2
    allow_build = "--allow-build" in argv or os.environ.get("AITUTOR_ALLOW_BUILD") == "1"
    code = install_environment(allow_build)
    if code:
        return code
    if "--no-shortcuts" not in argv:
        create_shortcuts()
    say(tr("env_ready"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
