#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

if [[ ! -x ".venv/bin/linuxgram" ]]; then
    echo "LinuxGram не установлен."
    echo "Сначала выполни: ./build.sh"
    exit 1
fi

CREDENTIALS="$HOME/.config/linuxgram/credentials.json"

if [[ ! -f "$CREDENTIALS" ]]; then
    echo "Не найден файл Telegram API credentials:"
    echo "$CREDENTIALS"
    exit 1
fi

if ! python3 -c '
import json
import pathlib
import sys

path = pathlib.Path(sys.argv[1])

try:
    data = json.loads(path.read_text(encoding="utf-8"))
    api_id = data["api_id"]
    api_hash = data["api_hash"]

    if isinstance(api_id, bool) or not isinstance(api_id, int) or api_id <= 0:
        raise ValueError("Некорректный api_id")

    if not isinstance(api_hash, str) or not api_hash.strip():
        raise ValueError("Некорректный api_hash")

except Exception as error:
    print(f"Ошибка в файле credentials.json: {error}", file=sys.stderr)
    sys.exit(1)
' "$CREDENTIALS"; then
    exit 1
fi

exec "$ROOT/.venv/bin/linuxgram" "$@"
