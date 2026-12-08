#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# Импорт всех групп из расписания в Lecture Portal.
# Читает groups-schedule.txt, убирает префикс Группа, создает недостающие группы.
# Повторный запуск безопасен: существующие группы пропускаются.
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import server
def main():
    src = Path(__file__).resolve().parent / 'groups-schedule.txt'
    names = []
    for raw in src.read_text(encoding='utf-8').splitlines():
        name = raw.strip()
        if name.startswith('Группа '):
            name = name[len('Группа '):].strip()
        if name and name not in names:
            names.append(name)
    server.init_db()
    server.bootstrap(False)
    added = []
    existed = []
    with server.db() as conn:
        for name in names:
            row = conn.execute('SELECT code FROM groups WHERE name=?', (name,)).fetchone()
            if row:
                existed.append((name, row['code']))
                continue
            code = server.new_group_code(conn)
            conn.execute('INSERT INTO groups (name, code, created_at) VALUES (?,?,?)', (name, code, server.now()))
            added.append((name, code))
    if added:
        server.write_credentials_file(['Импорт групп из расписания 09.11-10.11:'] + ['  %s: %s' % (n, c) for n, c in added])
    print('Всего в файле: %d' % len(names))
    print('Добавлено: %d' % len(added))
    for n, c in added:
        print('  %s: %s' % (n, c))
    print('Уже было: %d' % len(existed))
    for n, c in existed:
        print('  %s: %s' % (n, c))
if __name__ == '__main__':
    main()
