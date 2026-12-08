"""Тесты массового импорта из JSON. Запуск:  python3 -m unittest discover -s tests -v
Импорт выполняется отдельным процессом server.py --import, база — во временной папке."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run_import(data_dir, import_path):
    env = dict(os.environ, DATA_DIR=str(data_dir), PYTHONUTF8="1")
    return subprocess.run(
        [sys.executable, str(ROOT / "server.py"), "--import", str(import_path)],
        env=env, cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=60)


def counts(data_dir):
    conn = sqlite3.connect(str(data_dir / "portal.db"))
    try:
        out = {}
        for table in ("groups", "users", "lectures", "lecture_groups"):
            out[table] = conn.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]
        out["providers"] = sorted(r[0] for r in conn.execute("SELECT DISTINCT video_provider FROM lectures"))
        return out
    finally:
        conn.close()


class ImportTests(unittest.TestCase):
    def test_example_import_and_idempotent_rerun(self):
        with tempfile.TemporaryDirectory(prefix="portal-import-") as tmp:
            data = Path(tmp)
            first = run_import(data, ROOT / "import-example.json")
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            self.assertEqual(counts(data), {"groups": 2, "users": 2, "lectures": 3, "lecture_groups": 4,
                                            "providers": ["rutube", "vk", "youtube"]})
            creds = (data / "credentials.txt").read_text(encoding="utf-8")
            self.assertIn("код группы 383 ИБ:", creds)
            self.assertIn("код группы 381 П:", creds)
            self.assertIn("преподаватель Иванова А.П.: ключ", creds)
            self.assertIn("преподаватель Петров С.Н.: ключ", creds)
            second = run_import(data, ROOT / "import-example.json")
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            self.assertEqual(counts(data), {"groups": 2, "users": 2, "lectures": 3, "lecture_groups": 4,
                                            "providers": ["rutube", "vk", "youtube"]})
            self.assertEqual((data / "credentials.txt").read_text(encoding="utf-8"), creds)

    def test_bad_rows_are_skipped_without_aborting_import(self):
        payload = {
            "groups": ["383 ИБ"],
            "teachers": ["Иванова А.П."],
            "lectures": [
                {"title": "Хорошая лекция", "subject": "Предмет", "teacher": "Иванова А.П.",
                 "video_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "groups": ["383 ИБ"]},
                {"title": "Плохое видео", "subject": "Предмет", "teacher": "Иванова А.П.",
                 "video_url": "https://evil.com/video/1", "groups": ["383 ИБ"]},
                {"title": "Нет такой группы", "subject": "Предмет", "teacher": "Иванова А.П.",
                 "groups": ["999 ZZ"]},
                {"title": "Нет такого преподавателя", "subject": "Предмет", "teacher": "Неизвестный Н.Н.",
                 "groups": ["383 ИБ"]},
            ],
        }
        with tempfile.TemporaryDirectory(prefix="portal-import-") as tmp:
            data = Path(tmp)
            src = data / "bad.json"
            src.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            proc = run_import(data, src)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(counts(data)["lectures"], 1)
            self.assertIn("Пропущено", proc.stdout)

    def test_missing_file_exits_nonzero(self):
        with tempfile.TemporaryDirectory(prefix="portal-import-") as tmp:
            proc = run_import(Path(tmp), Path(tmp) / "no-such.json")
            self.assertNotEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
