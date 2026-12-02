#!/bin/sh
# ИИ Репетитор: удаление (macOS, Linux). Запускать так:  sh install/macos-linux/uninstall.sh (из папки установки)
# Параметры: --keep-data (оставить data: чаты, настройки, ключ), --yes (без вопросов).
# Repository: https://github.com/ConstantinePluss/ai-for-study

root="$(cd "$(dirname "$0")/../.." && pwd -P)" || exit 1
export UV_PYTHON_INSTALL_DIR="$root/runtime/python" UV_CACHE_DIR="$root/runtime/cache/uv"
export UV_PYTHON_PREFERENCE=only-managed UV_PYTHON_DOWNLOADS=never PYTHONUTF8=1

if [ -x "$root/.venv/bin/python" ]; then
    "$root/.venv/bin/python" "$root/scripts/setup_env.py" --uninstall "$@"
elif [ -x "$root/tools/uv" ]; then
    "$root/tools/uv" run --no-project --python 3.12 "$root/scripts/setup_env.py" --uninstall "$@"
elif command -v python3 >/dev/null 2>&1; then
    python3 "$root/scripts/setup_env.py" --uninstall "$@"
else
    echo "Python not found / Python не найден" >&2
    status=1
fi
status="${status:-$?}"

if [ "${AITUTOR_PAUSE:-}" = "1" ]; then
    printf '\n[Enter] '
    read -r _ </dev/tty 2>/dev/null || true
fi
exit "$status"
