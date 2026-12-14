#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

echo "подтягиваем изменения"
git pull origin main

echo "Проверка системных библиотек GTK и GStreamer..."

if ! python3 -c '
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gst", "1.0")
from gi.repository import Gtk, Gst
' 2>/dev/null; then
    echo "Не найдены системные библиотеки GTK 4 / GStreamer или PyGObject."
    echo "Установи зависимости Debian командой:"
    echo "sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-gstreamer-1.0 gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad"
    exit 1
fi

if [[ ! -x ".venv/bin/python" ]]; then
    echo "Создание виртуального окружения..."
    python3 -m venv --system-site-packages .venv
else
    if ! grep -q '^include-system-site-packages = true$' .venv/pyvenv.cfg; then
        echo "Существующее .venv создано без доступа к системным пакетам."
        echo "Выполни:"
        echo "rm -rf .venv"
        echo "Затем снова запусти ./build.sh"
        exit 1
    fi
fi

PYTHON=".venv/bin/python"

echo "Обновление инструментов установки..."
"$PYTHON" -m pip install --upgrade pip setuptools wheel

echo "Установка Telethon..."
"$PYTHON" -m pip install "Telethon>=1.42.0"

echo "Установка инструментов тестирования..."
"$PYTHON" -m pip install "pytest>=7.0" "pytest-asyncio>=0.21"

echo "Установка LinuxGram..."
"$PYTHON" -m pip install --no-deps -e .

echo "Проверка импортов..."
"$PYTHON" -c '
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gst", "1.0")
import telethon
import linuxgram
print("GTK, GStreamer, Telethon и LinuxGram доступны.")
'

echo
echo "Сборка завершена успешно."
echo "Для запуска выполни: ./run.sh"
