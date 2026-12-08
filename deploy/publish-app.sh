#!/bin/sh
# Выкладывает приложение для Android на сайт.
#   ./deploy/publish-app.sh lecture-portal.apk version.json
# Оба файла берутся из результата облачной сборки (раздел Artifacts, см. android/README.md).
# После этого на странице входа с Android появляется кнопка «Скачать APK», а в уже установленных
# приложениях — сообщение «Доступна новая версия». Перезапускать сервер не нужно.
set -eu

apk=${1:-}
meta=${2:-}
if [ -z "$apk" ] || [ -z "$meta" ]; then
  echo "Использование: $0 lecture-portal.apk version.json" >&2
  exit 2
fi
[ -f "$apk" ] || { echo "Нет файла: $apk" >&2; exit 1; }
[ -f "$meta" ] || { echo "Нет файла: $meta" >&2; exit 1; }

# APK — это zip-архив (начинается с «PK»), а version.json должен содержать целое version_code больше нуля.
[ "$(head -c 2 "$apk")" = "PK" ] || { echo "$apk не похож на APK (это не zip-архив)" >&2; exit 1; }
python3 - "$meta" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8"))
    ok = isinstance(d.get("version_code"), int) and not isinstance(d["version_code"], bool) and 0 < d["version_code"] < 10**9
except Exception:
    ok = False
if not ok:
    sys.exit('%s: нужен JSON вида {"version_code": 5, "version_name": "1.0.5"}' % sys.argv[1])
PY

# Пути, заданные относительно текущей папки, делаем полными до того, как перейдём в папку проекта.
apk="$(cd "$(dirname "$apk")" && pwd)/$(basename "$apk")"
meta="$(cd "$(dirname "$meta")" && pwd)/$(basename "$meta")"

cd "$(dirname "$0")/.."
dest="${DATA_DIR:-./data}/app"
uid="${PORTAL_UID:-10001}"        # под этим номером сервер работает внутри контейнера
sudo_cmd=""
[ "$(id -u)" -eq 0 ] || sudo_cmd="sudo"

$sudo_cmd mkdir -p "$dest"
# Сначала во временное имя, потом переименование: посетитель никогда не получит наполовину скопированный файл.
$sudo_cmd cp "$apk" "$dest/.lecture-portal.apk.tmp"
$sudo_cmd cp "$meta" "$dest/.version.json.tmp"
$sudo_cmd chown "$uid:$uid" "$dest/.lecture-portal.apk.tmp" "$dest/.version.json.tmp" 2>/dev/null || true
$sudo_cmd chmod 644 "$dest/.lecture-portal.apk.tmp" "$dest/.version.json.tmp"
$sudo_cmd mv -f "$dest/.lecture-portal.apk.tmp" "$dest/lecture-portal.apk"
$sudo_cmd mv -f "$dest/.version.json.tmp" "$dest/version.json"
echo "Готово: $dest/lecture-portal.apk ($(wc -c < "$dest/lecture-portal.apk") байт), версия: $(tr -d '\n' < "$dest/version.json")"
