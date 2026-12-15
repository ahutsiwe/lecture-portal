#!/usr/bin/env bash
# Скачивает PDF из каталога books-catalog.json, у которых есть прямой открытый файл
# (метки «open» и «free»). Запуск из корня репозитория:  bash books/download-open-books.sh
# Файлы сохраняются в папку books/files/ под именами book-NN.pdf (NN — номер записи в books-catalog.json).
# Папка books/files/ в .gitignore: скачанные книги в репозиторий не коммитятся.
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
OUT="$DIR/files"
LIST="$DIR/books-files.list"
mkdir -p "$OUT"
ok=0; fail=0
while IFS=$'	' read -r n url title; do
  [ -z "${url:-}" ] && continue
  f="$OUT/book-$n.pdf"
  if [ -s "$f" ] && [ "$(wc -c < "$f" | tr -d " ")" -gt 50000 ] && head -c 4 "$f" | grep -q "%PDF"; then
    echo "= book-$n.pdf уже скачан: $title"; ok=$((ok+1)); continue
  fi
  echo "→ book-$n.pdf: $title"
  if curl -fsSL --retry 2 --max-time 300 -A "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/126 Safari/537.36" -o "$f" "$url" && head -c 4 "$f" | grep -q "%PDF"; then
    ok=$((ok+1))
  else
    echo "  ! не удалось скачать автоматически — откройте ссылку вручную: $url"; rm -f "$f"; fail=$((fail+1))
  fi
done < "$LIST"
echo "Готово: скачано $ok, не удалось $fail. Папка: $OUT"
