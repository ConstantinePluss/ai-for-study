#!/bin/sh
# ИИ Репетитор: удаление двойным щелчком в Finder (параметры: --keep-data, --yes).
cd "$(dirname "$0")" || exit 1
AITUTOR_PAUSE=1 sh ./uninstall.sh "$@"
