#!/bin/sh
# ИИ Репетитор (ai-for-study): установка двойным щелчком в Finder.
# Если macOS не даёт открыть файл: правый щелчок -> Открыть, либо в Терминале: sh install.command
cd "$(dirname "$0")" || exit 1
AITUTOR_PAUSE=1 sh ./install.sh
