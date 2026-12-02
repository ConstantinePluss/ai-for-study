#!/bin/sh
# ИИ Репетитор (ai-for-study): установка и обновление. macOS и Linux.
# Repository: https://github.com/ConstantinePluss/ai-for-study
#
# Вариант 1 (предпочтительный). Одной командой в Терминале, без скачивания архива:
#     curl -fsSL https://raw.githubusercontent.com/ConstantinePluss/ai-for-study/main/install/macos-linux/install.sh | sh
# Вариант 2. Из распакованного архива:
#     sh install/macos-linux/install.sh     (macOS: можно дважды щёлкнуть по install/macos-linux/install.command)
#
# Переменные (необязательно):
#   AITUTOR_DIR          папка установки (только латиница в пути)
#   AITUTOR_REPO         аккаунт/репозиторий GitHub (по умолчанию ConstantinePluss/ai-for-study)
#   AITUTOR_BRANCH       ветка (по умолчанию main)
#   AITUTOR_LANG         язык сообщений: ru, en, de, bg (по умолчанию язык системы)
#   AITUTOR_ALLOW_BUILD  1 = разрешить сборку библиотек из исходников (Linux ARM64)
#   AITUTOR_NO_LAUNCH    1 = не предлагать запуск после установки
# Права администратора не нужны. Данные (data, models) при обновлении сохраняются.

set -eu

REPO="${AITUTOR_REPO:-ConstantinePluss/ai-for-study}"
BRANCH="${AITUTOR_BRANCH:-main}"
MIN_FREE_GB=3

# ---------- язык сообщений ----------
lang="${AITUTOR_LANG:-}"
if [ -z "$lang" ] && [ "$(uname -s)" = "Darwin" ]; then
    lang="$(defaults read -g AppleLocale 2>/dev/null || true)"
fi
[ -n "$lang" ] || lang="${LC_ALL:-${LC_MESSAGES:-${LANG:-en}}}"
lang="$(printf '%s' "$lang" | cut -c1-2 | tr 'A-Z' 'a-z')"
case "$lang" in ru|bg|de) ;; *) lang=en ;; esac
export AITUTOR_LANG="$lang"

case "$lang" in
ru)
    M_ERR='Ошибка: %s'
    M_NEED='нужна утилита %s'
    M_UNSUPPORTED='система %s не поддерживается'
    M_INSTALLING='Установка ИИ Репетитора в %s'
    M_LOW_DISK='Мало места на диске: свободно %s ГБ, нужно не менее %s ГБ. Установка продолжится, но может не завершиться.'
    M_STOPPING='Закрываем запущенную программу...'
    M_S1='[1/3] Загрузка uv (менеджер Python)...'
    M_S2_DL='[2/3] Загрузка программы с GitHub (%s)...'
    M_S2_LOCAL='[2/3] Копирование файлов программы из распакованного архива...'
    M_S3='[3/3] Настройка (Python и библиотеки, нужен интернет)...'
    M_UV_FAIL='не удалось скачать uv'
    M_SUM_BAD='контрольная сумма uv не совпала, установка прервана'
    M_NO_UV='в архиве uv не найден uv'
    M_DL_FAIL='не удалось скачать %s (%s); репозиторий должен быть публичным'
    M_BAD_ARCH='архив программы имеет неожиданную структуру'
    M_SETUP_FAIL='настройка не завершена. Журнал: %s'
    M_DONE='Готово. Ярлык «ИИ Репетитор» создан (меню приложений и рабочий стол).'
    M_MODELS='Модели речи скачаются при первом запуске (нужен интернет, прогресс виден в окне программы).'
    M_ASK='Запустить ИИ Репетитора сейчас? [Y/n] '
    M_ENTER='Нажмите Enter, чтобы закрыть окно...'
    ;;
bg)
    M_ERR='Грешка: %s'
    M_NEED='необходима е програмата %s'
    M_UNSUPPORTED='системата %s не се поддържа'
    M_INSTALLING='Инсталиране на ИИ Репетитор в %s'
    M_LOW_DISK='Малко място на диска: свободни са %s GB, нужни са поне %s GB. Инсталацията ще продължи, но може да не завърши.'
    M_STOPPING='Затваряме работещата програма...'
    M_S1='[1/3] Изтегляне на uv (мениджър на Python)...'
    M_S2_DL='[2/3] Изтегляне на програмата от GitHub (%s)...'
    M_S2_LOCAL='[2/3] Копиране на файловете на програмата от разархивирания архив...'
    M_S3='[3/3] Настройка (Python и библиотеки, нужен е интернет)...'
    M_UV_FAIL='uv не може да бъде изтеглен'
    M_SUM_BAD='контролната сума на uv не съвпада, инсталацията е прекъсната'
    M_NO_UV='в архива на uv не е намерен uv'
    M_DL_FAIL='не може да се изтегли %s (%s); хранилището трябва да е публично'
    M_BAD_ARCH='архивът на програмата има неочаквана структура'
    M_SETUP_FAIL='настройката не завърши. Журнал: %s'
    M_DONE='Готово. Прекият път „ИИ Репетитор“ е създаден (меню с приложения и работен плот).'
    M_MODELS='Речевите модели се изтеглят при първото стартиране (нужен е интернет, напредъкът се вижда в прозореца на програмата).'
    M_ASK='Да стартирам ли ИИ Репетитор сега? [Y/n] '
    M_ENTER='Натиснете Enter, за да затворите прозореца...'
    ;;
de)
    M_ERR='Fehler: %s'
    M_NEED='das Programm %s wird benötigt'
    M_UNSUPPORTED='das System %s wird nicht unterstützt'
    M_INSTALLING='KI-Tutor wird nach %s installiert'
    M_LOW_DISK='Wenig Speicherplatz: %s GB frei, mindestens %s GB nötig. Die Installation läuft weiter, kann aber scheitern.'
    M_STOPPING='Das laufende Programm wird beendet...'
    M_S1='[1/3] uv (Python-Manager) wird heruntergeladen...'
    M_S2_DL='[2/3] Programm wird von GitHub heruntergeladen (%s)...'
    M_S2_LOCAL='[2/3] Programmdateien werden aus dem entpackten Archiv kopiert...'
    M_S3='[3/3] Einrichtung (Python und Bibliotheken, Internet nötig)...'
    M_UV_FAIL='uv konnte nicht heruntergeladen werden'
    M_SUM_BAD='die Prüfsumme von uv stimmt nicht, die Installation wurde abgebrochen'
    M_NO_UV='im uv-Archiv wurde kein uv gefunden'
    M_DL_FAIL='%s (%s) konnte nicht heruntergeladen werden; das Repository muss öffentlich sein'
    M_BAD_ARCH='das Programmarchiv hat eine unerwartete Struktur'
    M_SETUP_FAIL='die Einrichtung wurde nicht abgeschlossen. Protokoll: %s'
    M_DONE='Fertig. Die Verknüpfung „KI-Tutor“ wurde angelegt (Anwendungsmenü und Desktop).'
    M_MODELS='Die Sprachmodelle werden beim ersten Start heruntergeladen (Internet nötig, der Fortschritt wird im Programmfenster angezeigt).'
    M_ASK='KI-Tutor jetzt starten? [Y/n] '
    M_ENTER='Zum Schließen des Fensters die Eingabetaste drücken...'
    ;;
*)
    M_ERR='Error: %s'
    M_NEED='%s is required'
    M_UNSUPPORTED='the system %s is not supported'
    M_INSTALLING='Installing AI Tutor to %s'
    M_LOW_DISK='Low disk space: %s GB free, at least %s GB needed. Installation will continue but may fail.'
    M_STOPPING='Closing the running program...'
    M_S1='[1/3] Downloading uv (Python manager)...'
    M_S2_DL='[2/3] Downloading the program from GitHub (%s)...'
    M_S2_LOCAL='[2/3] Copying program files from the unpacked archive...'
    M_S3='[3/3] Setting up (Python and libraries, internet required)...'
    M_UV_FAIL='could not download uv'
    M_SUM_BAD='the uv checksum does not match, installation aborted'
    M_NO_UV='uv was not found in the uv archive'
    M_DL_FAIL='could not download %s (%s); the repository must be public'
    M_BAD_ARCH='the program archive has an unexpected structure'
    M_SETUP_FAIL='setup did not finish. Log: %s'
    M_DONE='Done. The "AI Tutor" shortcut was created (application menu and desktop).'
    M_MODELS='Speech models are downloaded on the first launch (internet required, progress is shown in the app window).'
    M_ASK='Launch AI Tutor now? [Y/n] '
    M_ENTER='Press Enter to close this window...'
    ;;
esac

# ---------- вспомогательное ----------
# Окно, открытое двойным щелчком (install.command), не должно закрываться, пока пользователь не прочитал вывод.
pause_if_asked() {
    if [ "${AITUTOR_PAUSE:-}" = "1" ]; then
        printf '\n%s ' "$M_ENTER"
        read -r _ </dev/tty 2>/dev/null || true
    fi
}

die() {
    # shellcheck disable=SC2059
    printf "\n$M_ERR\n" "$1" >&2
    pause_if_asked
    exit 1
}

fetch() {  # fetch URL OUTFILE
    if command -v curl >/dev/null 2>&1; then curl -fsSL "$1" -o "$2"
    elif command -v wget >/dev/null 2>&1; then wget -q "$1" -O "$2"
    else return 1; fi
}

fetch_text() {  # fetch_text URL
    if command -v curl >/dev/null 2>&1; then curl -fsSL "$1"
    elif command -v wget >/dev/null 2>&1; then wget -q "$1" -O -
    else return 1; fi
}

sha256_of() {
    if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
    elif command -v shasum >/dev/null 2>&1; then shasum -a 256 "$1" | cut -d' ' -f1
    else die "sha256sum / shasum"; fi
}

# Копирует содержимое программы; пользовательские и служебные папки не трогает.
copy_program_files() {  # copy_program_files FROM TO
    for item in "$1"/* "$1"/.[!.]*; do
        [ -e "$item" ] || continue
        case "$(basename "$item")" in .git|.github|.venv|data|models|logs|runtime|tools) continue ;; esac
        cp -R "$item" "$2/"
    done
}

main() {
    command -v curl >/dev/null 2>&1 || command -v wget >/dev/null 2>&1 || die "$(printf "$M_NEED" curl)"
    command -v tar >/dev/null 2>&1 || die "$(printf "$M_NEED" tar)"

    os="$(uname -s)"; arch="$(uname -m)"
    case "$os/$arch" in
        Darwin/arm64)                 triple="aarch64-apple-darwin"; default_dir="$HOME/AITutor" ;;
        Darwin/x86_64)                triple="x86_64-apple-darwin"; default_dir="$HOME/AITutor" ;;
        Linux/x86_64)                 triple="x86_64-unknown-linux-gnu"; default_dir="${XDG_DATA_HOME:-$HOME/.local/share}/AITutor" ;;
        Linux/aarch64|Linux/arm64)    triple="aarch64-unknown-linux-gnu"; default_dir="${XDG_DATA_HOME:-$HOME/.local/share}/AITutor" ;;
        *) die "$(printf "$M_UNSUPPORTED" "$os/$arch")" ;;
    esac
    dir="${AITUTOR_DIR:-$default_dir}"
    # shellcheck disable=SC2059
    printf "$M_INSTALLING\n" "$dir"

    # Папка с распакованным архивом: на два уровня выше скрипта лежит scripts/setup_env.py
    # (при "curl | sh" $0 это не файл, и локальная папка не используется)
    local_src=""
    src_guess=""
    if [ -f "$0" ]; then src_guess="$(cd "$(dirname "$0")/../.." 2>/dev/null && pwd -P || true)"; fi
    if [ -n "$src_guess" ] && [ -f "$src_guess/scripts/setup_env.py" ]; then local_src="$src_guess"; fi

    mkdir -p "$dir"
    free_gb="$(df -Pk "$dir" 2>/dev/null | awk 'NR==2 {print int($4/1048576)}' || true)"
    if [ -n "${free_gb:-}" ] && [ "$free_gb" -lt "$MIN_FREE_GB" ]; then
        # shellcheck disable=SC2059
        printf "$M_LOW_DISK\n" "$free_gb" "$MIN_FREE_GB"
    fi

    # Обновление поверх запущенной программы: сначала закрываем её
    if command -v pkill >/dev/null 2>&1 && pkill -f "$dir/scripts/start.py" 2>/dev/null; then
        printf '%s\n' "$M_STOPPING"; sleep 2
    fi

    tmp="$(mktemp -d)"
    trap 'rm -rf "$tmp"' EXIT INT TERM

    # 1. uv (менеджер Python), с проверкой контрольной суммы
    printf '%s\n' "$M_S1"
    uv_url="https://github.com/astral-sh/uv/releases/latest/download/uv-$triple.tar.gz"
    fetch "$uv_url" "$tmp/uv.tar.gz" || die "$M_UV_FAIL"
    expected="$(fetch_text "$uv_url.sha256" | cut -d' ' -f1 || true)"
    [ -n "$expected" ] && [ "$expected" = "$(sha256_of "$tmp/uv.tar.gz")" ] || die "$M_SUM_BAD"
    mkdir -p "$tmp/uv" "$dir/tools"
    tar -xzf "$tmp/uv.tar.gz" -C "$tmp/uv"
    uv_bin="$(find "$tmp/uv" -type f -name uv | head -n 1)"
    [ -n "$uv_bin" ] || die "$M_NO_UV"
    cp "$uv_bin" "$dir/tools/uv"
    chmod +x "$dir/tools/uv"

    # 2. Файлы программы (код заменяется, data / models / logs / runtime / .venv остаются)
    if [ -n "$local_src" ]; then
        printf '%s\n' "$M_S2_LOCAL"
        source_dir="$local_src"
    else
        # shellcheck disable=SC2059
        printf "$M_S2_DL\n" "$REPO@$BRANCH"
        fetch "https://github.com/$REPO/archive/refs/heads/$BRANCH.tar.gz" "$tmp/app.tar.gz" \
            || die "$(printf "$M_DL_FAIL" "$REPO" "$BRANCH")"
        mkdir -p "$tmp/src"
        tar -xzf "$tmp/app.tar.gz" -C "$tmp/src" --strip-components=1
        [ -f "$tmp/src/scripts/setup_env.py" ] || die "$M_BAD_ARCH"
        source_dir="$tmp/src"
    fi
    if [ "$(cd "$source_dir" && pwd -P)" != "$(cd "$dir" && pwd -P)" ]; then
        for sub in app static prompts scripts install docs; do rm -rf "${dir:?}/$sub"; done
        copy_program_files "$source_dir" "$dir"
        # файлы старых версий, лежавшие в корне
        for old in install.bat install.ps1 install.sh install.command uninstall.bat uninstall.sh uninstall.command README.ru.md README.bg.md README.de.md; do
            rm -f "${dir:?}/$old"
        done
    fi
    chmod +x "$dir"/install/macos-linux/*.sh "$dir"/install/macos-linux/*.command 2>/dev/null || true

    # 3. Python, библиотеки, ярлыки
    printf '%s\n' "$M_S3"
    UV_PYTHON_INSTALL_DIR="$dir/runtime/python" UV_CACHE_DIR="$dir/runtime/cache/uv" UV_PYTHON_PREFERENCE="only-managed" \
        "$dir/tools/uv" run --no-project --python 3.12 "$dir/scripts/setup_env.py" </dev/null \
        || die "$(printf "$M_SETUP_FAIL" "$dir/logs/setup.log")"

    printf '\n%s\n' "$M_DONE"
    printf '%s\n' "$M_MODELS"
    if [ "${AITUTOR_NO_LAUNCH:-}" != "1" ] && [ -r /dev/tty ]; then
        printf '%s' "$M_ASK"
        read -r answer </dev/tty || answer=""
        case "$answer" in
            n|N) ;;
            *) (cd "$dir" && nohup "$dir/.venv/bin/python" "$dir/scripts/start.py" >/dev/null 2>&1 </dev/null &) ;;
        esac
    fi
    pause_if_asked
}

# вся логика внутри функции: при "curl | sh" оболочка читает скрипт из канала, и дочерние программы не должны трогать stdin
main "$@"
