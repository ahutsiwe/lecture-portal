"""Тесты массового импорта из JSON (--import и --import-books). Запуск:  python3 -m unittest discover -s tests -v
Импорт выполняется отдельным процессом server.py, база — во временной папке."""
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


def run_import_books(data_dir, import_path):
    env = dict(os.environ, DATA_DIR=str(data_dir), PYTHONUTF8="1")
    return subprocess.run(
        [sys.executable, str(ROOT / "server.py"), "--import-books", str(import_path)],
        env=env, cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=60)


def run_attach_books(data_dir, catalog_path):
    env = dict(os.environ, DATA_DIR=str(data_dir), PYTHONUTF8="1")
    return subprocess.run(
        [sys.executable, str(ROOT / "server.py"), "--attach-book-files", str(catalog_path)],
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


def book_rows(data_dir):
    conn = sqlite3.connect(str(data_dir / "portal.db"))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(
            "SELECT b.*, u.role AS author_role FROM books b JOIN users u ON u.id = b.added_by ORDER BY b.id")]
    finally:
        conn.close()


def audit_actions(data_dir, action):
    conn = sqlite3.connect(str(data_dir / "portal.db"))
    try:
        return conn.execute("SELECT COUNT(*) FROM audit_log WHERE action=?", (action,)).fetchone()[0]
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


class BooksImportTests(unittest.TestCase):
    def test_catalog_import_and_idempotent_rerun(self):
        catalog_path = ROOT / "books" / "books-catalog.json"
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        expected = len(catalog)
        self.assertGreater(expected, 0)
        with tempfile.TemporaryDirectory(prefix="portal-books-") as tmp:
            data = Path(tmp)
            first = run_import_books(data, catalog_path)
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            self.assertIn("добавлено %d, пропущено 0, с ошибками 0" % expected, first.stdout)
            rows = book_rows(data)
            self.assertEqual(len(rows), expected)
            # Все книги добавлены от имени администратора (на чистой базе он создан командой импорта),
            # со ссылкой http(s) и в статусе, который виден студентам (book_where).
            self.assertTrue(all(r["author_role"] == "admin" for r in rows))
            self.assertTrue(all(r["link"].startswith(("http://", "https://")) for r in rows))
            self.assertTrue(all(r["stored_name"] is None for r in rows))
            self.assertEqual({(r["title"], r["authors"]) for r in rows},
                             {(b["title"], b["authors"]) for b in catalog})
            self.assertEqual(len({r["category"] for r in rows}), len({b["category"] for b in catalog}))
            # Год может отсутствовать в каталоге, а строковый год приводится к числу.
            by_title = {r["title"]: r for r in rows}
            self.assertIsNone(by_title["Проектирование автомагистралей"]["year"])
            self.assertEqual(by_title["Инженерная геодезия. Учебное пособие. Том 2"]["category"], "Инженерная геодезия")
            self.assertEqual(audit_actions(data, "books.imported"), 1)

            second = run_import_books(data, catalog_path)
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            self.assertIn("добавлено 0, пропущено %d, с ошибками 0" % expected, second.stdout)
            self.assertEqual(len(book_rows(data)), expected)
            self.assertEqual(audit_actions(data, "books.imported"), 1)

    def test_bad_book_rows_are_skipped_without_aborting_import(self):
        payload = [
            {"title": "Хорошая книга", "authors": "Иванов И.И.", "category": "Инженерная геодезия",
             "year": 2024, "publisher": "Издательство", "description": "Описание", "source": "Открытый доступ",
             "link": "https://example.org/book.pdf", "access": "open", "can_upload": False},
            {"title": "Книга со строковым годом", "category": "Раздел", "year": "2023", "link": "http://example.org/2"},
            {"title": "Опасная ссылка", "category": "Раздел", "link": "javascript:alert(1)"},
            {"title": "Без ссылки", "category": "Раздел"},
            {"authors": "Без названия", "category": "Раздел", "link": "https://example.org/3"},
            {"title": "Старый год", "category": "Раздел", "year": 1500, "link": "https://example.org/4"},
            {"title": "Длинное название " + "я" * 200, "category": "Раздел", "link": "https://example.org/5"},
            "просто строка",
        ]
        with tempfile.TemporaryDirectory(prefix="portal-books-") as tmp:
            data = Path(tmp)
            src = data / "bad-books.json"
            src.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            proc = run_import_books(data, src)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("добавлено 2, пропущено 0, с ошибками 6", proc.stdout)
            self.assertEqual(proc.stdout.count("Пропущено:"), 6)
            rows = book_rows(data)
            self.assertEqual(sorted(r["title"] for r in rows), ["Книга со строковым годом", "Хорошая книга"])
            by_title = {r["title"]: r for r in rows}
            self.assertEqual(by_title["Книга со строковым годом"]["year"], 2023)
            self.assertEqual(by_title["Хорошая книга"]["link"], "https://example.org/book.pdf")
            self.assertEqual(by_title["Хорошая книга"]["added_by"], rows[0]["added_by"])

    def test_books_import_accepts_object_and_rejects_bad_file(self):
        with tempfile.TemporaryDirectory(prefix="portal-books-") as tmp:
            data = Path(tmp)
            good = data / "books-object.json"
            good.write_text(json.dumps({"books": [
                {"title": "Книга из объекта", "category": "Раздел", "link": "https://example.org/ok.pdf"},
            ]}, ensure_ascii=False), encoding="utf-8")
            proc = run_import_books(data, good)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual([r["title"] for r in book_rows(data)], ["Книга из объекта"])

            bad = data / "books-bad.json"
            bad.write_text(json.dumps({"books": "не список"}, ensure_ascii=False), encoding="utf-8")
            self.assertNotEqual(run_import_books(data, bad).returncode, 0)
            broken = data / "books-broken.json"
            broken.write_text("{не json", encoding="utf-8")
            self.assertNotEqual(run_import_books(data, broken).returncode, 0)
            self.assertNotEqual(run_import_books(data, data / "no-such.json").returncode, 0)
            self.assertEqual(len(book_rows(data)), 1)


class BookFilesAttachTests(unittest.TestCase):
    def test_attach_files_and_idempotent_rerun(self):
        with tempfile.TemporaryDirectory(prefix="portal-bookfiles-") as tmp:
            data = Path(tmp)
            books_dir = data / "catalog"
            (books_dir / "files").mkdir(parents=True)
            payload = [
                {"title": "Книга с PDF", "authors": "Иванов И.И.", "category": "Раздел",
                 "link": "https://example.org/1.pdf", "description": "Описание", "source": "Открытый доступ"},
                {"title": "Книга с EPUB", "authors": "Петров П.П.", "category": "Раздел",
                 "link": "https://example.org/2.epub"},
                {"title": "Книга без файла", "category": "Раздел", "link": "https://example.org/3.pdf"},
            ]
            catalog = books_dir / "books-catalog.json"
            catalog.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(run_import_books(data, catalog).returncode, 0)
            pdf = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
            epub = b"PK\x03\x04" + b"0" * 40
            (books_dir / "files" / "book-01.pdf").write_bytes(pdf)
            (books_dir / "files" / "book-02.epub").write_bytes(epub)
            proc = run_attach_books(data, catalog)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("прикреплено 2, пропущено 0 (файл уже есть), без файла 1, с ошибками 0", proc.stdout)
            rows = {r["title"]: r for r in book_rows(data)}
            self.assertEqual(rows["Книга с PDF"]["orig_name"], "Книга с PDF.pdf")
            self.assertEqual(rows["Книга с PDF"]["size"], len(pdf))
            self.assertEqual(rows["Книга с EPUB"]["orig_name"], "Книга с EPUB.epub")
            self.assertIsNone(rows["Книга без файла"]["stored_name"])
            uploads = data / "uploads"
            self.assertEqual((uploads / rows["Книга с PDF"]["stored_name"]).read_bytes(), pdf)
            self.assertEqual((uploads / rows["Книга с EPUB"]["stored_name"]).read_bytes(), epub)
            self.assertEqual(audit_actions(data, "book.file_added"), 2)

            second = run_attach_books(data, catalog)
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            self.assertIn("прикреплено 0, пропущено 2 (файл уже есть), без файла 1, с ошибками 0", second.stdout)
            self.assertEqual(audit_actions(data, "book.file_added"), 2)

    def test_bad_file_is_skipped_with_message(self):
        with tempfile.TemporaryDirectory(prefix="portal-bookfiles-") as tmp:
            data = Path(tmp)
            books_dir = data / "catalog"
            (books_dir / "files").mkdir(parents=True)
            catalog = books_dir / "books-catalog.json"
            catalog.write_text(json.dumps([
                {"title": "Плохой файл", "category": "Раздел", "link": "https://example.org/bad.pdf"},
            ], ensure_ascii=False), encoding="utf-8")
            self.assertEqual(run_import_books(data, catalog).returncode, 0)
            (books_dir / "files" / "book-01.pdf").write_bytes(b"not a pdf")
            proc = run_attach_books(data, catalog)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("прикреплено 0, пропущено 0 (файл уже есть), без файла 0, с ошибками 1", proc.stdout)
            self.assertIn("Пропущено:", proc.stdout)
            self.assertIsNone(book_rows(data)[0]["stored_name"])
            self.assertNotEqual(run_attach_books(data, data / "no-such.json").returncode, 0)


if __name__ == "__main__":
    unittest.main()
