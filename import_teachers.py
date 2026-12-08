#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# Импорт преподавателей из расписания в Lecture Portal.
# Читает teachers-schedule.txt, создаёт недостающих преподавателей.
# Повторный запуск безопасен: существующие преподаватели пропускаются.
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import server
def main():
    src = Path(__file__).resolve().parent / 'teachers-schedule.txt'
    names = []
    for raw in src.read_text(encoding='utf-8').splitlines():
        name = raw.strip()
        if name and name not in names:
            names.append(name)
    server.init_db()
    added = []
    existed = []
    failed = []
    with server.db() as conn:
        for raw_name in names:
            try:
                name = server.clean_str(raw_name, 'ФИО', 2, 100)
            except server.ApiError as e:
                failed.append((raw_name, e.message))
                continue
            row = conn.execute("SELECT id, access_key FROM users WHERE role='teacher' AND pylower(full_name)=?", (name.casefold(),)).fetchone()
            if row:
                existed.append((name, row['access_key']))
                continue
            key = server.new_teacher_key(conn)
            conn.execute('INSERT INTO users (full_name, role, access_key, must_change, active, created_at) VALUES (?,?,?,?,?,?)', (name, 'teacher', key, 0, 1, server.now()))
            added.append((name, key))
    if added:
        server.write_credentials_file(['Импорт преподавателей из расписания 09.11-10.11:'] + ['  %s: ключ %s' % (n, server.fmt_key(k)) for n, k in added])
    print('Всего в файле: %d' % len(names))
    print('Добавлено: %d' % len(added))
    for n, k in added:
        print('  %s: ключ %s' % (n, server.fmt_key(k)))
    print('Уже было: %d' % len(existed))
    for n, k in existed:
        print('  %s: ключ %s' % (n, server.fmt_key(k)))
    print('Не прошло валидацию: %d' % len(failed))
    for n, reason in failed:
        print('  %s: %s' % (n, reason))
if __name__ == '__main__':
    main()
