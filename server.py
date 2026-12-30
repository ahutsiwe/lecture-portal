#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Библиотека лекций — прототип портала для техникума.

Только стандартная библиотека Python (3.9+): ничего устанавливать не нужно.
Запуск:  python3 server.py   (на Windows: py server.py)
Подробности — в README.md.
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import hmac
import http.cookies
import io
import json
import math
import os
import re
import secrets
import shutil
import socket
import sqlite3
import sys
import tarfile
import threading
import time
import traceback
import urllib.parse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# --------------------------------------------------------------------------
# Настройки (через переменные окружения)
# --------------------------------------------------------------------------
BASE = Path(__file__).resolve().parent
STATIC = (BASE / "static").resolve()
DATA_DIR = Path(os.environ.get("DATA_DIR") or (BASE / "data")).resolve()
UPLOAD_DIR = DATA_DIR / "uploads"
DB_PATH = DATA_DIR / "portal.db"

HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8080"))
MAX_UPLOAD = int(float(os.environ.get("MAX_UPLOAD_MB", "200")) * 1024 * 1024)
SECURE_COOKIES = os.environ.get("SECURE_COOKIES", "0") == "1"  # 1 — если сайт открыт по HTTPS
TRUST_PROXY = os.environ.get("TRUST_PROXY", "0") == "1"  # 1 — если перед сервером стоит свой прокси
PORTAL_TITLE = os.environ.get("PORTAL_TITLE", "Библиотека лекций")
ORG_NAME = os.environ.get("ORG_NAME", "Раменский дорожно-строительный техникум")
SYNC_INTERVAL = max(2, int(os.environ.get("SYNC_INTERVAL", "30")))  # как часто (сек) страница и приложение сверяют список
APP_DIR = DATA_DIR / "app"  # сюда кладут lecture-portal.apk и version.json (см. docs/DEPLOY.md)
APK_NAME = "lecture-portal.apk"

STUDENT_SESSION_TTL = 30 * 86400
STAFF_SESSION_TTL = 7 * 86400
MAX_FILES_PER_LECTURE = 10
CHUNK = 64 * 1024

# Разрешённые типы файлов: расширение -> (MIME, можно ли открывать в браузере)
ALLOWED = {
    ".pdf": ("application/pdf", True),
    ".mp4": ("video/mp4", True),
    ".webm": ("video/webm", True),
    ".png": ("image/png", True),
    ".jpg": ("image/jpeg", True),
    ".jpeg": ("image/jpeg", True),
    ".txt": ("text/plain; charset=utf-8", True),
    ".pptx": ("application/vnd.openxmlformats-officedocument.presentationml.presentation", False),
    ".docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", False),
    ".xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", False),
    ".zip": ("application/zip", False),
}
KIND_BY_EXT = {
    ".mp4": "video", ".webm": "video", ".pdf": "pdf", ".png": "image", ".jpg": "image",
    ".jpeg": "image", ".txt": "doc", ".pptx": "doc", ".docx": "doc", ".xlsx": "doc", ".zip": "other",
}

# Книги библиотеки: учебники чаще всего лежат в PDF, сканы — в DjVu, электронные издания — в EPUB
BOOK_ALLOWED = {
    ".pdf": ("application/pdf", True),
    ".epub": ("application/epub+zip", False),
    ".djvu": ("image/vnd.djvu", False),
}
MAX_BOOKS_LIST = 1000
TRASH_RETENTION_DAYS = 30  # удалённая лекция или книга хранится в корзине 30 дней, потом удаляется окончательно

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "media-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'; "
    "frame-src https://rutube.ru https://www.youtube-nocookie.com https://vk.com https://vkvideo.ru"
)

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".webmanifest": "application/manifest+json",
    ".ico": "image/x-icon",
}


# --------------------------------------------------------------------------
# База данных
# --------------------------------------------------------------------------
SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
-- Преподаватель входит по личному ключу (access_key), администратор — по логину и паролю.
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  full_name TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('teacher','admin')),
  login TEXT UNIQUE COLLATE RUNOCASE,
  pw_hash TEXT,
  access_key TEXT UNIQUE,
  must_change INTEGER NOT NULL DEFAULT 0,
  active INTEGER NOT NULL DEFAULT 1,
  created_at INTEGER NOT NULL,
  CHECK ((role = 'admin' AND login IS NOT NULL AND pw_hash IS NOT NULL)
      OR (role = 'teacher' AND access_key IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS groups (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE COLLATE RUNOCASE,
  code TEXT NOT NULL UNIQUE,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS lectures (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  subject TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  teacher_id INTEGER NOT NULL REFERENCES users(id),
  video_provider TEXT, video_ref TEXT, video_extra TEXT, video_url TEXT,
  views INTEGER NOT NULL DEFAULT 0,
  pinned INTEGER NOT NULL DEFAULT 0,  -- закреплённая лекция («важное») показывается сверху списка
  deleted_at INTEGER NOT NULL DEFAULT 0,  -- 0 — лекция опубликована; иначе время перемещения в корзину
  deleted_by INTEGER NOT NULL DEFAULT 0,  -- кто переместил в корзину (id пользователя; 0 — никто)
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  version INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS lecture_groups (
  lecture_id INTEGER NOT NULL REFERENCES lectures(id) ON DELETE CASCADE,
  group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
  PRIMARY KEY (lecture_id, group_id)
);
CREATE TABLE IF NOT EXISTS files (
  id INTEGER PRIMARY KEY,
  lecture_id INTEGER NOT NULL REFERENCES lectures(id) ON DELETE CASCADE,
  orig_name TEXT NOT NULL,
  stored_name TEXT NOT NULL UNIQUE,
  size INTEGER NOT NULL,
  downloads INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL
);
-- Библиотека: общий каталог книг и учебников. Читают все вошедшие, добавляют преподаватели и администратор.
CREATE TABLE IF NOT EXISTS books (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  authors TEXT NOT NULL DEFAULT '',
  category TEXT NOT NULL,
  year INTEGER,
  publisher TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT '',   -- откуда книга и на каком основании размещена (правообладатель, лицензия)
  link TEXT,                         -- ссылка на книгу во внешней библиотеке (по желанию)
  orig_name TEXT, stored_name TEXT UNIQUE, size INTEGER,   -- файл книги (по желанию)
  pinned INTEGER NOT NULL DEFAULT 0,  -- закреплённая книга («важное») показывается сверху каталога
  deleted_at INTEGER NOT NULL DEFAULT 0,  -- 0 — книга в каталоге; иначе время перемещения в корзину
  deleted_by INTEGER NOT NULL DEFAULT 0,  -- кто переместил в корзину (id пользователя; 0 — никто)
  downloads INTEGER NOT NULL DEFAULT 0,
  added_by INTEGER NOT NULL REFERENCES users(id),
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  version INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  role TEXT NOT NULL,
  user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
  group_id INTEGER REFERENCES groups(id) ON DELETE CASCADE,
  expires_at INTEGER NOT NULL
);
-- Журнал действий: кто и что сделал (выпуск ключа, удаление лекции или книги и т.д.).
-- Имя и роль действующего лица храним снимком на момент действия, а сами ключи и коды сюда не пишем.
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY,
  actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  actor_name TEXT NOT NULL DEFAULT '',
  actor_role TEXT NOT NULL DEFAULT '',
  action TEXT NOT NULL,
  entity_type TEXT,
  entity_id INTEGER,
  details TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_log(created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_lecture_groups_group ON lecture_groups(group_id);
CREATE INDEX IF NOT EXISTS idx_files_lecture ON files(lecture_id);
"""


def now() -> int:
    return int(time.time())


# Отпечаток списка (lectures_token / books_token) учитывает поле version:
# у каждой лекции и книги свой счётчик правок, поэтому чужие изменения не
# меняют отпечаток у тех, кому они не видны, а правка в ту же секунду всё равно заметна.


def _nocase(a: str, b: str) -> int:
    a, b = a.casefold(), b.casefold()
    return (a > b) - (a < b)


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.create_collation("RUNOCASE", _nocase)  # регистронезависимо, в том числе для кириллицы
    conn.create_function("pylower", 1, lambda s: s.casefold() if isinstance(s, str) else s)
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def db():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def purge_expired_trash(conn):
    """Окончательно удаляет лекции и книги, пролежавшие в корзине дольше срока хранения.

    Возвращает имена файлов, которые нужно убрать с диска после завершения транзакции:
    если транзакция откатится, записи останутся и файлы не пропадут раньше времени."""
    cutoff = now() - TRASH_RETENTION_DAYS * 86400
    names = []
    lectures = conn.execute(
        "SELECT id, title, subject FROM lectures WHERE deleted_at>0 AND deleted_at<=?", (cutoff,)).fetchall()
    for lec in lectures:
        names += [r["stored_name"] for r in conn.execute(
            "SELECT stored_name FROM files WHERE lecture_id=?", (lec["id"],))]
        conn.execute("DELETE FROM lectures WHERE id=?", (lec["id"],))
        log_audit(conn, None, "lecture.purged",
                  "Лекция «%s» (%s) окончательно удалена из корзины по истечении %d дней"
                  % (lec["title"], lec["subject"], TRASH_RETENTION_DAYS),
                  "lecture", lec["id"], actor_name="Система", actor_role="system")
    books = conn.execute(
        "SELECT id, title, category, stored_name FROM books WHERE deleted_at>0 AND deleted_at<=?", (cutoff,)).fetchall()
    for book in books:
        if book["stored_name"]:
            names.append(book["stored_name"])
        conn.execute("DELETE FROM books WHERE id=?", (book["id"],))
        log_audit(conn, None, "book.purged",
                  "Книга «%s» (%s) окончательно удалена из корзины по истечении %d дней"
                  % (book["title"], book["category"], TRASH_RETENTION_DAYS),
                  "book", book["id"], actor_name="Система", actor_role="system")
    return names


def purge_expired_trash_now() -> None:
    """Чистит просроченную корзину отдельной транзакцией (перед показом корзины и действиями с ней)."""
    with db() as conn:
        names = purge_expired_trash(conn)
    remove_stored(names)


def init_db() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    for part in UPLOAD_DIR.glob("*.part"):  # хвосты оборванных загрузок
        try:
            part.unlink()
        except OSError:
            pass
    with db() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        # Базы, созданные до новых полей: добавляем столбцы на месте, данные не трогаем.
        for table, columns in {
            "lectures": ("version", "pinned", "deleted_at", "deleted_by"),
            "books": ("version", "pinned", "downloads", "deleted_at", "deleted_by"),
            "files": ("downloads",),
        }.items():
            cols = [r[1] for r in conn.execute("PRAGMA table_info(%s)" % table)]
            for column in columns:
                if column not in cols:
                    conn.execute("ALTER TABLE %s ADD COLUMN %s INTEGER NOT NULL DEFAULT 0" % (table, column))
        expired_files = purge_expired_trash(conn)
    remove_stored(expired_files)


# --------------------------------------------------------------------------
# Пароли, коды, сессии
# --------------------------------------------------------------------------
def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$%s$%s" % (_b64(salt), _b64(h))


def verify_password(pw: str, stored: str) -> bool:
    try:
        _, s, h = stored.split("$")
        salt, want = base64.b64decode(s), base64.b64decode(h)
        got = hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
        return hmac.compare_digest(got, want)
    except Exception:
        return False


DUMMY_HASH = hash_password(secrets.token_hex(8))  # чтобы время ответа не выдавало, есть ли такой логин
PW_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def temp_password() -> str:
    return "".join(secrets.choice(PW_ALPHABET) for _ in range(10))


def sha(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def new_group_code(conn) -> str:
    while True:
        code = str(secrets.randbelow(900000) + 100000)  # 6 цифр, без ведущего нуля
        if not conn.execute("SELECT 1 FROM groups WHERE code=?", (code,)).fetchone():
            return code


KEY_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # без похожих символов: 0/O, 1/I/L


def new_teacher_key(conn) -> str:
    while True:
        key = "".join(secrets.choice(KEY_ALPHABET) for _ in range(8))
        if not conn.execute("SELECT 1 FROM users WHERE access_key=?", (key,)).fetchone():
            return key


def fmt_key(key):
    return key[:4] + "-" + key[4:] if key else None


def norm_key(raw):
    """«k7m2 9qxa», «K7M2-9QXA» и «K7M29QXA» — один и тот же ключ. Не подходит — None."""
    s = re.sub(r"[\s_-]", "", str(raw)).upper()
    return s if re.fullmatch(r"[A-Z0-9]{8}", s) else None


def create_session(conn, role, ttl, user_id=None, group_id=None) -> str:
    conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now(),))
    token = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO sessions VALUES (?,?,?,?,?)", (sha(token), role, user_id, group_id, now() + ttl))
    return token


class Limiter:
    """Ограничитель неудачных попыток: не больше max_fails за window секунд."""

    def __init__(self, max_fails: int, window: int):
        self.max, self.window = max_fails, window
        self.data: dict[str, list[float]] = {}
        self.lock = threading.Lock()

    def _live(self, key, t):
        lst = [x for x in self.data.get(key, []) if t - x < self.window]
        if lst:
            self.data[key] = lst
        else:
            self.data.pop(key, None)
        return lst

    def blocked_for(self, key: str) -> int:
        t = time.time()
        with self.lock:
            lst = self._live(key, t)
            if len(lst) >= self.max:
                # Блокировка снимется, когда из окна выйдет самая старая из последних max неудач.
                return max(1, math.ceil(self.window - (t - lst[len(lst) - self.max])))
        return 0

    def remaining(self, key: str) -> int:
        t = time.time()
        with self.lock:
            return max(0, self.max - len(self._live(key, t)))

    def fail(self, key: str) -> int:
        """Записывает неудачу и возвращает, сколько попыток осталось до блокировки."""
        t = time.time()
        with self.lock:
            if len(self.data) > 5000:  # защита от разрастания памяти
                for k in list(self.data):
                    self._live(k, t)
            lst = self._live(key, t)
            lst.append(t)
            self.data[key] = lst
            return max(0, self.max - len(lst))

    def reset(self, key: str) -> None:
        with self.lock:
            self.data.pop(key, None)


student_ip_limiter = Limiter(30, 600)  # общий для адреса: весь техникум может выходить через один IP
student_code_limiter = Limiter(8, 600)  # для одного кода с одного адреса: перебор одного кода
staff_ip_limiter = Limiter(10, 600)
staff_login_limiter = Limiter(10, 600)
api_key_limiter = Limiter(10, 600)


# --------------------------------------------------------------------------
# Валидация
# --------------------------------------------------------------------------
class ApiError(Exception):
    def __init__(self, status, message, code=None, headers=None):
        super().__init__(message)
        self.status, self.message, self.code = status, message, code
        self.headers = headers or []


def clean_str(v, label, lo, hi, multiline=False):
    if not isinstance(v, str):
        raise ApiError(400, "%s: нужна строка" % label)
    v = v.replace("\r\n", "\n").strip()
    if not multiline:
        v = re.sub(r"\s+", " ", v)
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", v):
        raise ApiError(400, "%s: недопустимые символы" % label)
    if len(v) < lo:
        raise ApiError(400, "%s: заполните поле" % label)
    if len(v) > hi:
        raise ApiError(400, "%s: не длиннее %d символов" % (label, hi))
    return v


def clean_filename(name: str) -> str:
    name = name.replace("\\", "/").split("/")[-1]
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    return name[:120]


def check_magic(ext: str, head: bytes) -> bool:
    if ext == ".pdf":
        return head.startswith(b"%PDF")
    if ext in (".pptx", ".docx", ".xlsx", ".zip", ".epub"):
        return head.startswith(b"PK\x03\x04")
    if ext == ".djvu":
        return head.startswith(b"AT&TFORM")
    if ext == ".mp4":
        return head[4:8] == b"ftyp"
    if ext == ".webm":
        return head.startswith(b"\x1a\x45\xdf\xa3")
    if ext == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in (".jpg", ".jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext == ".txt":
        return b"\x00" not in head
    return False


def parse_video_url(url: str):
    """Принимает ссылку RuTube / YouTube / VK Видео. Возвращает (provider, ref, extra, canonical_url).
    В <iframe> попадает только адрес, собранный сервером из идентификатора, а не введённая строка."""
    try:
        u = urllib.parse.urlsplit(url.strip())
    except ValueError:
        raise ValueError("Некорректная ссылка")
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("Нужна ссылка вида https://...")
    host = u.hostname.lower()
    if host.startswith("www."):
        host = host[4:]
    path, q = u.path, urllib.parse.parse_qs(u.query)

    if host == "rutube.ru":
        m = re.fullmatch(r"/(?:video|play/embed)/(?:private/)?([0-9a-f]{32})/?", path)
        if m:
            key = (q.get("p") or [""])[0]
            if key and not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", key):
                raise ValueError("Некорректный ключ RuTube")
            vid = m.group(1)
            canon = "https://rutube.ru/video/%s/" % vid
            if key:
                canon = "https://rutube.ru/video/private/%s/?p=%s" % (vid, key)
            return "rutube", vid, key, canon
    elif host in ("youtube.com", "m.youtube.com", "youtu.be"):
        vid = None
        if host == "youtu.be":
            vid = path.lstrip("/").split("/")[0]
        elif path == "/watch":
            vid = (q.get("v") or [""])[0]
        else:
            m = re.fullmatch(r"/(?:embed|shorts|live)/([A-Za-z0-9_-]{11})", path)
            vid = m.group(1) if m else None
        if vid and re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
            return "youtube", vid, "", "https://www.youtube.com/watch?v=%s" % vid
    elif host in ("vk.com", "m.vk.com", "vk.ru", "vkvideo.ru", "m.vkvideo.ru"):
        oid = vid = None
        m = re.fullmatch(r"/video(-?\d{1,12})_(\d{1,12})", path)
        if m:
            oid, vid = m.groups()
        else:
            cand = (q.get("z") or [""])[0]
            m = re.match(r"video(-?\d{1,12})_(\d{1,12})", cand)
            if m:
                oid, vid = m.groups()
            elif path in ("/video_ext.php", "/video"):
                o, i = (q.get("oid") or [""])[0], (q.get("id") or [""])[0]
                if re.fullmatch(r"-?\d{1,12}", o) and re.fullmatch(r"\d{1,12}", i):
                    oid, vid = o, i
        if oid and vid:
            key = (q.get("hash") or [""])[0]
            if key and not re.fullmatch(r"[0-9a-f]{8,32}", key):
                raise ValueError("Некорректный ключ VK Видео")
            return "vk", "%s_%s" % (oid, vid), key, "https://vk.com/video%s_%s" % (oid, vid)
    raise ValueError("Поддерживаются ссылки RuTube, VK Видео и YouTube на конкретное видео")


def embed_url(provider, ref, extra):
    if provider == "rutube":
        return "https://rutube.ru/play/embed/%s" % ref + ("/?p=%s" % extra if extra else "")
    if provider == "youtube":
        return "https://www.youtube-nocookie.com/embed/%s" % ref
    if provider == "vk":
        oid, vid = ref.split("_")
        return "https://vkvideo.ru/video_ext.php?oid=%s&id=%s" % (oid, vid) + ("&hash=%s" % extra if extra else "")
    return None


# --------------------------------------------------------------------------
# Маршрутизация
# --------------------------------------------------------------------------
ROUTES: list = []


def route(method, pattern, auth=None):
    """auth: None — открыто; 'session' — любой вход; 'any' — вход без требования смены пароля;
    'staff' — преподаватель/админ; 'admin' — только админ; 'apikey' — ключ интеграции."""

    def deco(fn):
        ROUTES.append((method, re.compile("^" + pattern + "$"), fn, auth))
        return fn

    return deco


def me_payload(ctx):
    if ctx["role"] == "student":
        return {"role": "student", "group": {"id": ctx["group"]["id"], "name": ctx["group"]["name"]}}
    u = ctx["user"]
    return {
        "role": u["role"],
        "user": {"id": u["id"], "login": u["login"], "full_name": u["full_name"]},
        "must_change": bool(u["must_change"]),
    }


def log_audit(conn, ctx, action, details, entity_type=None, entity_id=None, actor_name=None, actor_role=None):
    """Запись в журнал действий. Вызывать внутри той же транзакции, что и само действие,
    чтобы действие и запись о нём появлялись (или откатывались) вместе.
    Секреты (ключи преподавателей, коды групп, пароли) в details не передавать.
    ctx=None — действие команды на сервере (импорт, сброс пароля): тогда передают actor_name и actor_role."""
    if ctx and ctx["role"] == "student":
        return
    user = (ctx or {}).get("user") or {}
    conn.execute(
        "INSERT INTO audit_log (actor_id, actor_name, actor_role, action, entity_type, entity_id, details, created_at)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (user.get("id"), actor_name or user.get("full_name", ""),
         actor_role or (ctx["role"] if ctx else "system"), action, entity_type, entity_id, details, now()))


def audit_json(row):
    return {
        "id": row["id"],
        "actor": {"id": row["actor_id"], "name": row["actor_name"], "role": row["actor_role"]},
        "action": row["action"], "entity_type": row["entity_type"], "entity_id": row["entity_id"],
        "details": row["details"], "created_at": row["created_at"],
    }


def fmt_wait(sec: int) -> str:
    minutes, seconds = divmod(max(1, int(sec)), 60)
    if not minutes:
        return "%d сек." % seconds
    if not seconds:
        return "%d мин." % minutes
    return "%d мин. %d сек." % (minutes, seconds)


def rate_limited(wait: int) -> ApiError:
    return ApiError(429, "Слишком много попыток. Осталось попыток: 0. Повторите через %s" % fmt_wait(wait),
                    "rate_limited", [("Retry-After", str(wait))])


def attempts_message(base: str, left: int, wait: int = 0) -> str:
    if left > 0:
        return "%s. Осталось попыток: %d" % (base, left)
    return "%s. Осталось попыток: 0. Повторите через %s" % (base, fmt_wait(wait))


def read_pinned(data):
    """Закрепление («важное» сверху списка): поля нет — None, есть — только true/false."""
    if "pinned" not in data:
        return None
    if not isinstance(data["pinned"], bool):
        raise ApiError(400, "Закрепление: нужно значение true или false")
    return int(data["pinned"])


def lan_addresses() -> list:
    """Адреса, по которым компьютер виден в локальной сети. Нужны, чтобы подсказать телефону вход по Wi-Fi."""
    ips: list = []
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect(("8.8.8.8", 80))  # пакеты не отправляются: так система выбирает исходящий адрес
            ips.append(probe.getsockname()[0])
        finally:
            probe.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return ips


def can_view_lecture(conn, ctx, lec) -> bool:
    try:
        deleted_at = lec["deleted_at"]
    except (KeyError, IndexError):
        deleted_at = 0
    if deleted_at:
        return False  # лекция в корзине не открывается по обычной ссылке ни у кого
    if ctx["role"] == "admin":
        return True
    if ctx["role"] == "teacher":
        return lec["teacher_id"] == ctx["user"]["id"]
    return conn.execute(
        "SELECT 1 FROM lecture_groups WHERE lecture_id=? AND group_id=?", (lec["id"], ctx["group"]["id"])
    ).fetchone() is not None


def can_edit_lecture(ctx, lec) -> bool:
    try:
        deleted_at = lec["deleted_at"]
    except (KeyError, IndexError):
        deleted_at = 0
    if deleted_at:
        return False  # в корзине лекцию нельзя править или дополнять файлами, только восстановить или удалить
    return ctx["role"] == "admin" or (ctx["role"] == "teacher" and lec["teacher_id"] == ctx["user"]["id"])


def file_json(f):
    ext = Path(f["stored_name"]).suffix
    return {
        "id": f["id"], "name": f["orig_name"], "size": f["size"],
        "kind": KIND_BY_EXT.get(ext, "other"), "inline": ALLOWED.get(ext, ("", False))[1],
    }


def serialize_lectures(conn, ctx, rows):
    ids = [r["id"] for r in rows]
    files = {i: [] for i in ids}
    groups = {i: [] for i in ids}
    if ids:
        ph = ",".join("?" * len(ids))
        for f in conn.execute("SELECT * FROM files WHERE lecture_id IN (%s) ORDER BY id" % ph, ids):
            files[f["lecture_id"]].append(file_json(f))
        if ctx["role"] != "student":
            for g in conn.execute(
                "SELECT lg.lecture_id, g.id, g.name FROM lecture_groups lg JOIN groups g ON g.id=lg.group_id "
                "WHERE lg.lecture_id IN (%s) ORDER BY g.name" % ph, ids):
                groups[g["lecture_id"]].append({"id": g["id"], "name": g["name"]})
    out = []
    for r in rows:
        video = None
        if r["video_provider"]:
            video = {
                "provider": r["video_provider"],
                "embed_url": embed_url(r["video_provider"], r["video_ref"], r["video_extra"] or ""),
                "source_url": r["video_url"],
            }
        item = {
            "id": r["id"], "title": r["title"], "subject": r["subject"], "description": r["description"],
            "teacher": {"id": r["teacher_id"], "name": r["teacher_name"]},
            "created_at": r["created_at"], "updated_at": r["updated_at"], "views": r["views"],
            "pinned": bool(r["pinned"]),
            "video": video, "files": files[r["id"]],
        }
        if ctx["role"] != "student":
            item["groups"] = groups[r["id"]]
        out.append(item)
    return out


LECTURE_SELECT = ("SELECT l.*, u.full_name AS teacher_name FROM lectures l "
                  "JOIN users u ON u.id = l.teacher_id")


def visible_where(ctx):
    if ctx["role"] == "admin":
        return "l.deleted_at = 0", []
    if ctx["role"] == "teacher":
        return "l.deleted_at = 0 AND l.teacher_id = ?", [ctx["user"]["id"]]
    return ("l.deleted_at = 0 AND l.id IN (SELECT lecture_id FROM lecture_groups WHERE group_id = ?)",
            [ctx["group"]["id"]])


def read_group_ids(conn, data):
    ids = data.get("group_ids")
    if not isinstance(ids, list) or not ids or len(ids) > 300 or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
        raise ApiError(400, "Выберите хотя бы одну группу", "invalid_groups")
    ids = sorted(set(ids))
    ph = ",".join("?" * len(ids))
    found = conn.execute("SELECT COUNT(*) FROM groups WHERE id IN (%s)" % ph, ids).fetchone()[0]
    if found != len(ids):
        raise ApiError(400, "Одной из выбранных групп не существует", "invalid_groups")
    return ids


def read_video(data):
    raw = data.get("video_url")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return (None, None, None, None)
    if not isinstance(raw, str) or len(raw) > 500:
        raise ApiError(400, "Ссылка на видео некорректна", "invalid_video")
    try:
        return parse_video_url(raw)
    except ValueError as e:
        raise ApiError(400, str(e), "invalid_video")


# ----- служебные --------------------------------------------------------
@route("GET", r"/api/health")
def health(h):
    return {"ok": True}


@route("GET", r"/api/config")
def config(h):
    return {
        "title": PORTAL_TITLE, "org": ORG_NAME,
        "max_upload_mb": round(MAX_UPLOAD / 1048576, 1),
        "allowed_extensions": sorted(ALLOWED), "max_files": MAX_FILES_PER_LECTURE,
        "sync_interval": SYNC_INTERVAL,
        "book_extensions": sorted(BOOK_ALLOWED),
    }


_apk_warning_shown = False


def app_info() -> dict:
    """Что известно о приложении для Android: есть ли файл на сервере и какая у него версия."""
    global _apk_warning_shown
    apk = APP_DIR / APK_NAME
    if not apk.is_file():
        return {"android": {"available": False}}
    info = {"available": True, "url": "/download/app.apk", "size": apk.stat().st_size,
            "version_code": 0, "version_name": ""}
    try:
        meta = json.loads((APP_DIR / "version.json").read_text(encoding="utf-8"))
        code, name = meta.get("version_code"), meta.get("version_name")
        if isinstance(code, int) and not isinstance(code, bool) and 0 < code < 10 ** 9:
            info["version_code"] = code
        if isinstance(name, str):
            info["version_name"] = name[:32]
    except (OSError, ValueError, AttributeError):
        pass
    if info["version_code"] == 0 and not _apk_warning_shown:
        _apk_warning_shown = True
        sys.stderr.write("Внимание: %s лежит без файла version.json (или он испорчен). "
                         "Приложение раздаётся, но баннер обновления не появится ни у кого.\n" % apk)
    return {"android": info}


@route("GET", r"/api/app")
def app_status(h):
    return app_info()


@route("GET", r"/download/app\.apk")
def download_app(h):
    path = APP_DIR / APK_NAME
    if not path.is_file():
        raise ApiError(404, "Приложение ещё не загружено на сервер")
    size = path.stat().st_size
    h.send_response(200)
    h.send_header("Content-Type", "application/vnd.android.package-archive")
    h.send_header("Content-Length", str(size))
    h.send_header("Content-Disposition", 'attachment; filename="%s"' % APK_NAME)
    h.send_header("Cache-Control", "no-cache")
    h.finish_headers()
    if h.command != "HEAD":
        with open(path, "rb") as fh:
            while True:
                chunk = fh.read(CHUNK)
                if not chunk:
                    break
                h.wfile.write(chunk)
    return None


@route("GET", r"/api/me", auth="session")
def me(h):
    return me_payload(h.ctx)


@route("POST", r"/api/logout", auth="session")
def logout(h):
    with db() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash=?", (h.ctx["token_hash"],))
    h.clear_cookie()
    return {"ok": True}


# ----- вход -------------------------------------------------------------
@route("POST", r"/api/login/student")
def login_student(h):
    d = h.read_json()
    code = str(d.get("code", "")).replace(" ", "").strip()
    ip = h.client_ip()
    wait = student_ip_limiter.blocked_for(ip)
    if wait:
        raise rate_limited(wait)
    if not re.fullmatch(r"\d{6}", code):
        raise ApiError(400, "Код состоит из 6 цифр")
    # Второй уровень: один и тот же неверный код с одного адреса — не больше 8 раз.
    # Опечатки разных студентов с разными кодами общий лимит теперь не забивают так быстро.
    wait = student_code_limiter.blocked_for(ip + ":" + code)
    if wait:
        raise rate_limited(wait)
    with db() as conn:
        g = conn.execute("SELECT * FROM groups WHERE code=?", (code,)).fetchone()
        if not g:
            left = min(student_ip_limiter.fail(ip),
                       student_code_limiter.fail(ip + ":" + code))  # на успехе счётчик не сбрасываем — иначе его можно «обнулять» своим кодом
            wait = max(student_ip_limiter.blocked_for(ip),
                       student_code_limiter.blocked_for(ip + ":" + code)) if not left else 0
            raise ApiError(401, attempts_message("Неверный код группы", left, wait))
        token = create_session(conn, "student", STUDENT_SESSION_TTL, group_id=g["id"])
        ctx = {"role": "student", "group": dict(g)}
        log_audit(conn, None, "student.login", "Вход студента группы «%s»" % g["name"],
                  "group", g["id"], actor_name=g["name"], actor_role="student")
    h.set_cookie(token, STUDENT_SESSION_TTL)
    return me_payload(ctx)


@route("POST", r"/api/login/teacher")
def login_teacher(h):
    d = h.read_json()
    ip = h.client_ip()
    wait = staff_ip_limiter.blocked_for(ip)
    if wait:
        raise rate_limited(wait)
    key = norm_key(d.get("key", ""))
    if not key:
        raise ApiError(400, "Ключ состоит из 8 латинских букв и цифр, например K7M2-9QXA")
    failed = False
    with db() as conn:
        u = conn.execute("SELECT * FROM users WHERE access_key=? AND role='teacher'", (key,)).fetchone()
        if not (u and u["active"]):
            failed = True
        else:
            token = create_session(conn, "teacher", STAFF_SESSION_TTL, user_id=u["id"])
            ctx = {"role": "teacher", "user": dict(u)}
            log_audit(conn, ctx, "teacher.login", "Вход преподавателя %s" % u["full_name"], "user", u["id"])
    if failed:
        left = staff_ip_limiter.fail(ip)
        wait = staff_ip_limiter.blocked_for(ip) if not left else 0
        with db() as conn:
            log_audit(conn, None, "teacher.login_failed", "Неудачный вход по ключу, IP %s" % ip,
                      actor_name="Неизвестный ключ", actor_role="teacher")
        raise ApiError(401, attempts_message("Неверный ключ", left, wait))
    h.set_cookie(token, STAFF_SESSION_TTL)
    return me_payload(ctx)


@route("POST", r"/api/login/admin")
def login_admin(h):
    d = h.read_json()
    login = str(d.get("login", "")).strip().lower()[:64]
    pw = d.get("password")
    if not login or not isinstance(pw, str) or not pw or len(pw) > 200:
        raise ApiError(400, "Введите логин и пароль")
    ip = h.client_ip()
    wait = max(staff_ip_limiter.blocked_for(ip), staff_login_limiter.blocked_for(login))
    if wait:
        raise rate_limited(wait)
    failed = False
    with db() as conn:
        u = conn.execute("SELECT * FROM users WHERE login=? AND role='admin'", (login,)).fetchone()
        ok = verify_password(pw, u["pw_hash"] if u else DUMMY_HASH)
        if not (u and ok and u["active"]):
            failed = True
        else:
            staff_login_limiter.reset(login)
            token = create_session(conn, u["role"], STAFF_SESSION_TTL, user_id=u["id"])
            ctx = {"role": u["role"], "user": dict(u)}
            log_audit(conn, ctx, "admin.login", "Вход администратора %s" % u["login"], "user", u["id"])
    if failed:
        left = min(staff_ip_limiter.fail(ip), staff_login_limiter.fail(login))
        wait = max(staff_ip_limiter.blocked_for(ip),
                   staff_login_limiter.blocked_for(login)) if not left else 0
        with db() as conn:
            log_audit(conn, None, "admin.login_failed", "Неудачный вход в админку: %s, IP %s" % (login, ip),
                      actor_name=login, actor_role="admin")
        raise ApiError(401, attempts_message("Неверный логин или пароль", left, wait))
    h.set_cookie(token, STAFF_SESSION_TTL)
    return me_payload(ctx)


@route("POST", r"/api/password", auth="session")
def change_password(h):
    ctx = h.ctx
    if ctx["role"] != "admin":
        raise ApiError(400, "Вход по коду или ключу — пароля нет")
    d = h.read_json()
    old, new = d.get("old"), d.get("new")
    if not isinstance(old, str) or not isinstance(new, str):
        raise ApiError(400, "Заполните оба поля")
    u = ctx["user"]
    wait = staff_login_limiter.blocked_for(u["login"].lower())
    if wait:
        raise rate_limited(wait)
    if not verify_password(old, u["pw_hash"]):
        left = staff_login_limiter.fail(u["login"].lower())
        wait = staff_login_limiter.blocked_for(u["login"].lower()) if not left else 0
        raise ApiError(400, attempts_message("Текущий пароль указан неверно", left, wait))
    if len(new) < 8 or len(new) > 200:
        raise ApiError(400, "Новый пароль: минимум 8 символов")
    if new == old or new.lower() == u["login"].lower():
        raise ApiError(400, "Придумайте новый пароль, отличный от прежнего и от логина")
    with db() as conn:
        conn.execute("UPDATE users SET pw_hash=?, must_change=0 WHERE id=?", (hash_password(new), u["id"]))
        conn.execute("DELETE FROM sessions WHERE user_id=? AND token_hash<>?", (u["id"], ctx["token_hash"]))
        log_audit(conn, ctx, "admin.password_changed", "Администратор сменил свой пароль", "user", u["id"])
    return {"ok": True}


# ----- лекции -----------------------------------------------------------
def lectures_token(conn, ctx) -> dict:
    """«Отпечаток» набора лекций, доступных этому пользователю: меняется при добавлении, правке и удалении
    лекции или её файлов. Страница и приложение сравнивают его, чтобы понять, что список пора обновить."""
    where, params = visible_where(ctx)
    row = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(MAX(l.updated_at), 0) AS u, COALESCE(SUM(l.updated_at), 0) AS s, "
        "COALESCE(SUM(l.version), 0) AS v "
        "FROM lectures l WHERE %s" % where, params).fetchone()
    return {"count": row["n"], "updated": row["u"], "rev": row["v"],
            "token": "%d-%d-%d-%d" % (row["n"], row["u"], row["s"], row["v"])}


@route("GET", r"/api/lectures", auth="any")
def list_lectures(h):
    ctx = h.ctx
    where, params = visible_where(ctx)
    q, subject = h.q("q").strip(), h.q("subject").strip()
    if q:
        like = "%" + re.sub(r"([\\%_])", r"\\\1", q.casefold()) + "%"
        where += (" AND (pylower(l.title) LIKE ? ESCAPE '\\' OR pylower(l.subject) LIKE ? ESCAPE '\\'"
                  " OR pylower(u.full_name) LIKE ? ESCAPE '\\')")
        params += [like, like, like]
    if subject:
        where += " AND pylower(l.subject) = ?"
        params.append(subject.casefold())
    with db() as conn:
        # отпечаток считаем ДО выборки: если список изменится между двумя запросами, клиент лишний раз обновится,
        # но не пропустит изменение
        token = lectures_token(conn, ctx)["token"]
        rows = conn.execute(
            "%s WHERE %s ORDER BY l.pinned DESC, l.created_at DESC, l.id DESC LIMIT 500" % (LECTURE_SELECT, where), params
        ).fetchall()
        return {"lectures": serialize_lectures(conn, ctx, rows), "token": token}


@route("GET", r"/api/lectures/state", auth="any")
def lectures_state(h):
    """Лёгкий запрос: страница и приложение спрашивают его раз в SYNC_INTERVAL секунд
    и загружают список заново, только если отпечаток изменился."""
    with db() as conn:
        return lectures_token(conn, h.ctx)


@route("GET", r"/api/lectures/(\d+)", auth="any")
def get_lecture(h, lid):
    ctx = h.ctx
    with db() as conn:
        row = conn.execute(LECTURE_SELECT + " WHERE l.id=?", (int(lid),)).fetchone()
        if not row or not can_view_lecture(conn, ctx, row):
            raise ApiError(404, "Лекция не найдена")
        if ctx["role"] == "student":
            conn.execute("UPDATE lectures SET views = views + 1 WHERE id=?", (row["id"],))
        item = serialize_lectures(conn, ctx, [row])[0]
        item["can_edit"] = can_edit_lecture(ctx, row)
    return {"lecture": item}


@route("POST", r"/api/lectures", auth="staff")
def create_lecture(h):
    ctx, d = h.ctx, h.read_json()
    title = clean_str(d.get("title"), "Название", 1, 150)
    subject = clean_str(d.get("subject"), "Предмет", 1, 100)
    description = clean_str(d.get("description", ""), "Описание", 0, 5000, multiline=True)
    provider, ref, extra, canon = read_video(d)
    pinned = read_pinned(d) or 0
    with db() as conn:
        gids = read_group_ids(conn, d)
        t = now()
        cur = conn.execute(
            "INSERT INTO lectures (title, subject, description, teacher_id, video_provider, video_ref, video_extra,"
            " video_url, pinned, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (title, subject, description, ctx["user"]["id"], provider, ref, extra, canon, pinned, t, t))
        lid = cur.lastrowid
        conn.executemany("INSERT INTO lecture_groups VALUES (?,?)", [(lid, g) for g in gids])
        row = conn.execute(LECTURE_SELECT + " WHERE l.id=?", (lid,)).fetchone()
        item = serialize_lectures(conn, ctx, [row])[0]
        log_audit(conn, ctx, "lecture.created", "Создана лекция «%s» (%s)" % (title, subject), "lecture", lid)
    return 201, {"lecture": item}


@route("PUT", r"/api/lectures/(\d+)", auth="staff")
def update_lecture(h, lid):
    ctx, d = h.ctx, h.read_json()
    with db() as conn:
        row = conn.execute("SELECT * FROM lectures WHERE id=?", (int(lid),)).fetchone()
        if not row or not can_edit_lecture(ctx, row):
            raise ApiError(404, "Лекция не найдена")
        sets, vals = [], []
        if "title" in d:
            sets.append("title=?"); vals.append(clean_str(d["title"], "Название", 1, 150))
        if "subject" in d:
            sets.append("subject=?"); vals.append(clean_str(d["subject"], "Предмет", 1, 100))
        if "description" in d:
            sets.append("description=?"); vals.append(clean_str(d["description"], "Описание", 0, 5000, multiline=True))
        if "video_url" in d:
            p, r, e, c = read_video(d)
            sets += ["video_provider=?", "video_ref=?", "video_extra=?", "video_url=?"]
            vals += [p, r, e, c]
        pinned = read_pinned(d)
        if pinned is not None:
            sets.append("pinned=?"); vals.append(pinned)
        gids = read_group_ids(conn, d) if "group_ids" in d else None
        sets.append("updated_at=?"); vals.append(now())
        sets.append("version=version+1")
        conn.execute("UPDATE lectures SET %s WHERE id=?" % ", ".join(sets), vals + [row["id"]])
        if gids is not None:
            conn.execute("DELETE FROM lecture_groups WHERE lecture_id=?", (row["id"],))
            conn.executemany("INSERT INTO lecture_groups VALUES (?,?)", [(row["id"], g) for g in gids])
        full = conn.execute(LECTURE_SELECT + " WHERE l.id=?", (row["id"],)).fetchone()
        item = serialize_lectures(conn, ctx, [full])[0]
        log_audit(conn, ctx, "lecture.updated", "Изменена лекция «%s»" % full["title"], "lecture", row["id"])
    return {"lecture": item}


def remove_stored(names):
    for n in names:
        try:
            (UPLOAD_DIR / n).unlink()
        except OSError:
            pass


@route("DELETE", r"/api/lectures/(\d+)", auth="staff")
def delete_lecture(h, lid):
    """Перемещает лекцию в корзину: файлы и связи с группами сохраняются для восстановления."""
    deleted_at = now()
    with db() as conn:
        row = conn.execute("SELECT * FROM lectures WHERE id=?", (int(lid),)).fetchone()
        if not row or row["deleted_at"] or not can_edit_lecture(h.ctx, row):
            raise ApiError(404, "Лекция не найдена")
        conn.execute(
            "UPDATE lectures SET deleted_at=?, deleted_by=?, updated_at=?, version=version+1 WHERE id=?",
            (deleted_at, h.ctx["user"]["id"], deleted_at, row["id"]))
        log_audit(conn, h.ctx, "lecture.deleted",
                  "Удалена лекция «%s» (%s): перемещена в корзину на %d дней"
                  % (row["title"], row["subject"], TRASH_RETENTION_DAYS), "lecture", row["id"])
    return {"ok": True, "trashed": True, "restore_until": deleted_at + TRASH_RETENTION_DAYS * 86400}


# ----- файлы ------------------------------------------------------------
def read_upload_headers(h, allowed):
    """Проверяет заголовки загрузки до чтения тела: размер, имя, тип. Возвращает (имя, расширение, размер)."""
    length_hdr = h.headers.get("Content-Length")
    if length_hdr is None or not length_hdr.isdigit():
        raise ApiError(411, "Не указан размер файла")
    length = int(length_hdr)
    name = clean_filename(urllib.parse.unquote(h.headers.get("X-Filename", "")[:400]))
    ext = Path(name).suffix.lower()
    if not name or ext not in allowed:
        raise ApiError(400, "Этот тип файла не поддерживается. Разрешено: " + ", ".join(sorted(allowed)))
    if length <= 0:
        raise ApiError(400, "Файл пустой")
    if length > MAX_UPLOAD:
        raise ApiError(413, "Файл слишком большой (максимум %d МБ)" % (MAX_UPLOAD // 1048576))
    return name, ext, length


def stream_upload(h, ext, length) -> str:
    """Читает тело запроса в файл (сначала во временный), сверяет содержимое с расширением, возвращает случайное имя."""
    tmp = UPLOAD_DIR / (secrets.token_hex(16) + ".part")
    stored = secrets.token_hex(16) + ext
    remaining, first = length, True
    try:
        with open(tmp, "wb") as out:
            while remaining > 0:
                chunk = h.rfile.read(min(CHUNK, remaining))
                if not chunk:
                    raise ApiError(400, "Загрузка прервана")
                remaining -= len(chunk)
                if first:
                    first = False
                    if not check_magic(ext, chunk[:16]):
                        raise ApiError(400, "Содержимое файла не соответствует расширению %s" % ext)
                out.write(chunk)
        h.body_read = True
        os.replace(tmp, UPLOAD_DIR / stored)
    except BaseException:
        h.close_connection = True  # тело запроса прочитано не до конца — соединение закрываем
        h.linger = remaining       # непрочитанный хвост «выпьем» после ответа, чтобы клиент увидел причину отказа
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return stored


@route("POST", r"/api/lectures/(\d+)/files", auth="staff")
def upload_file(h, lid):
    ctx = h.ctx
    name, ext, length = read_upload_headers(h, ALLOWED)
    with db() as conn:
        row = conn.execute("SELECT * FROM lectures WHERE id=?", (int(lid),)).fetchone()
        if not row or not can_edit_lecture(ctx, row):
            raise ApiError(404, "Лекция не найдена")
        cnt = conn.execute("SELECT COUNT(*) FROM files WHERE lecture_id=?", (row["id"],)).fetchone()[0]
        if cnt >= MAX_FILES_PER_LECTURE:
            raise ApiError(400, "К одной лекции можно прикрепить не больше %d файлов" % MAX_FILES_PER_LECTURE)
    stored = stream_upload(h, ext, length)
    try:
        with db() as conn:
            cur = conn.execute(
                "INSERT INTO files (lecture_id, orig_name, stored_name, size, created_at) VALUES (?,?,?,?,?)",
                (row["id"], name, stored, length, now()))
            conn.execute("UPDATE lectures SET updated_at=?, version=version+1 WHERE id=?", (now(), row["id"]))
            f = conn.execute("SELECT * FROM files WHERE id=?", (cur.lastrowid,)).fetchone()
            res = file_json(f)
            log_audit(conn, ctx, "lecture.file_added", "К лекции «%s» прикреплён файл «%s»" % (row["title"], name), "lecture", row["id"])
    except Exception:
        remove_stored([stored])
        raise
    return 201, {"file": res}


@route("DELETE", r"/api/files/(\d+)", auth="staff")
def delete_file(h, fid):
    with db() as conn:
        f = conn.execute(
            "SELECT f.*, l.teacher_id, l.deleted_at, l.title AS lecture_title FROM files f JOIN lectures l ON l.id=f.lecture_id WHERE f.id=?", (int(fid),)
        ).fetchone()
        if not f or not can_edit_lecture(h.ctx, f):
            raise ApiError(404, "Файл не найден")
        conn.execute("DELETE FROM files WHERE id=?", (f["id"],))
        conn.execute("UPDATE lectures SET updated_at=?, version=version+1 WHERE id=?", (now(), f["lecture_id"]))
        log_audit(conn, h.ctx, "lecture.file_deleted", "Удалён файл «%s» у лекции «%s»" % (f["orig_name"], f["lecture_title"]), "lecture", f["lecture_id"])
    remove_stored([f["stored_name"]])
    return {"ok": True}


def parse_range(header: str, size: int):
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", header.strip())
    if not m or (m.group(1) == "" and m.group(2) == ""):
        return None
    s, e = m.groups()
    if s == "":
        n = int(e)
        if n == 0:
            raise ValueError
        start, end = max(size - n, 0), size - 1
    else:
        start = int(s)
        end = min(int(e), size - 1) if e else size - 1
    if start > end or start >= size:
        raise ValueError
    return start, end


def count_download(table, row_id):
    """Счётчик скачиваний для статистики администратора. Таблица задаётся только кодом сервера.
    Ошибка счётчика не должна мешать человеку получить файл."""
    try:
        with db() as conn:
            conn.execute("UPDATE %s SET downloads = downloads + 1 WHERE id=?" % table, (row_id,))
    except Exception:
        pass


def send_stored(h, stored_name, orig_name, allowed, on_download=None):
    """Отдаёт сохранённый файл: с поддержкой докачки (Range), безопасными заголовками и русским именем."""
    if not re.fullmatch(r"[0-9a-f]{32}\.[a-z0-9]{2,5}", stored_name or ""):
        raise ApiError(404, "Файл не найден")
    path = UPLOAD_DIR / stored_name
    if not path.is_file():
        raise ApiError(404, "Файл не найден")
    size = path.stat().st_size
    mime, inline = allowed.get(Path(stored_name).suffix, ("application/octet-stream", False))
    force_dl = h.q("download") == "1"
    disp = "inline" if (inline and not force_dl) else "attachment"
    quoted = urllib.parse.quote(orig_name, safe="")
    ascii_name = re.sub(r'[^A-Za-z0-9._-]', "_", orig_name) or "file"
    status, start, end = 200, 0, size - 1
    rng = h.headers.get("Range")
    if rng:
        try:
            r = parse_range(rng, size)
        except ValueError:
            h.send_response(416)
            h.send_header("Content-Range", "bytes */%d" % size)
            h.send_header("Content-Length", "0")
            h.finish_headers()
            return None
        if r:
            status, (start, end) = 206, r
    length = end - start + 1
    # Считаем только явное скачивание (?download=1) с начала файла: чтение в браузере,
    # перемотка видео и докачка частями счётчик не накручивают.
    if force_dl and on_download and h.command != "HEAD" and start == 0:
        on_download()
    h.send_response(status)
    h.send_header("Content-Type", mime)
    h.send_header("Content-Length", str(length))
    h.send_header("Accept-Ranges", "bytes")
    if status == 206:
        h.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
    h.send_header("Content-Disposition", "%s; filename=\"%s\"; filename*=UTF-8''%s" % (disp, ascii_name, quoted))
    h.send_header("Cache-Control", "private, max-age=300")
    h.finish_headers()
    if h.command != "HEAD":
        with open(path, "rb") as fh:
            fh.seek(start)
            left = length
            while left > 0:
                chunk = fh.read(min(CHUNK, left))
                if not chunk:
                    break
                h.wfile.write(chunk)
                left -= len(chunk)
    return None


@route("GET", r"/files/(\d+)", auth="any")
def serve_file(h, fid):
    ctx = h.ctx
    with db() as conn:
        f = conn.execute(
            "SELECT f.*, l.teacher_id, l.deleted_at FROM files f JOIN lectures l ON l.id=f.lecture_id WHERE f.id=?", (int(fid),)
        ).fetchone()
        if not f or not can_view_lecture(conn, ctx, {"id": f["lecture_id"], "teacher_id": f["teacher_id"],
                                                     "deleted_at": f["deleted_at"]}):
            raise ApiError(404, "Файл не найден")
    return send_stored(h, f["stored_name"], f["orig_name"], ALLOWED,
                       on_download=lambda: count_download("files", f["id"]))


# ----- библиотека (книги и учебники) -----------------------------------
BOOK_SELECT = "SELECT b.*, u.full_name AS added_name FROM books b JOIN users u ON u.id = b.added_by"


def book_where(ctx):
    """Студенты видят только готовые книги (есть файл или ссылка); преподаватели и админ — все, чтобы дозагрузить файл.
    Книги в корзине не видны никому в обычном каталоге."""
    if ctx["role"] == "student":
        return "b.deleted_at = 0 AND (b.stored_name IS NOT NULL OR b.link IS NOT NULL)", []
    return "b.deleted_at = 0", []


def can_edit_book(ctx, b) -> bool:
    try:
        deleted_at = b["deleted_at"]
    except (KeyError, IndexError):
        deleted_at = 0
    if deleted_at:
        return False  # в корзине книгу нельзя править или дополнять файлом, только восстановить или удалить
    return ctx["role"] == "admin" or (ctx["role"] == "teacher" and b["added_by"] == ctx["user"]["id"])


def book_json(b, ctx):
    file = None
    if b["stored_name"]:
        ext = Path(b["stored_name"]).suffix
        file = {"name": b["orig_name"], "size": b["size"], "ext": ext.lstrip("."),
                "inline": BOOK_ALLOWED.get(ext, ("", False))[1]}
    return {
        "id": b["id"], "title": b["title"], "authors": b["authors"], "category": b["category"],
        "year": b["year"], "publisher": b["publisher"], "description": b["description"], "source": b["source"],
        "link": b["link"], "file": file, "pinned": bool(b["pinned"]),
        "added_by": {"id": b["added_by"], "name": b["added_name"]},
        "created_at": b["created_at"], "updated_at": b["updated_at"], "can_edit": can_edit_book(ctx, b),
    }


def read_link(data):
    """Ссылка на книгу во внешней библиотеке. Принимаем только http(s): иначе в ссылку можно подсунуть javascript:."""
    raw = data.get("link")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if not isinstance(raw, str) or len(raw) > 500:
        raise ApiError(400, "Ссылка некорректна", "invalid_link")
    raw = raw.strip()
    if re.search(r"[\s\x00-\x1f\x7f]", raw):
        raise ApiError(400, "Ссылка не должна содержать пробелов", "invalid_link")
    try:
        parts = urllib.parse.urlsplit(raw)
        host = parts.hostname
        parts.port  # noqa: B018 — проверяет, что порт корректный
    except ValueError:
        raise ApiError(400, "Ссылка некорректна", "invalid_link")
    if parts.scheme not in ("http", "https") or not host or parts.username or parts.password:
        raise ApiError(400, "Ссылка должна начинаться с http:// или https://", "invalid_link")
    return raw


def read_year(data):
    raw = data.get("year")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if isinstance(raw, str) and raw.strip().isdigit():
        raw = int(raw.strip())
    if not isinstance(raw, int) or isinstance(raw, bool) or not 1800 <= raw <= 2100:
        raise ApiError(400, "Год издания: число от 1800 до 2100", "invalid_year")
    return raw


def books_token(conn, ctx) -> dict:
    """Отпечаток каталога — как у лекций: меняется при добавлении, правке, удалении книги или её файла."""
    where, params = book_where(ctx)
    row = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(MAX(b.updated_at), 0) AS u, COALESCE(SUM(b.updated_at), 0) AS s, "
        "COALESCE(SUM(b.version), 0) AS v "
        "FROM books b WHERE %s" % where, params).fetchone()
    return {"count": row["n"], "updated": row["u"], "rev": row["v"],
            "token": "%d-%d-%d-%d" % (row["n"], row["u"], row["s"], row["v"])}


@route("GET", r"/api/books", auth="any")
def list_books(h):
    ctx = h.ctx
    where, params = book_where(ctx)
    q, category = h.q("q").strip(), h.q("category").strip()
    with db() as conn:
        token = books_token(conn, ctx)["token"]  # до выборки — по той же причине, что и у лекций
        categories = [r[0] for r in conn.execute(
            "SELECT DISTINCT b.category FROM books b WHERE %s ORDER BY b.category COLLATE RUNOCASE" % where, params)]
        if q:
            like = "%" + re.sub(r"([\\%_])", r"\\\1", q.casefold()) + "%"
            where += (" AND (pylower(b.title) LIKE ? ESCAPE '\\' OR pylower(b.authors) LIKE ? ESCAPE '\\'"
                      " OR pylower(b.category) LIKE ? ESCAPE '\\' OR pylower(b.publisher) LIKE ? ESCAPE '\\')")
            params += [like, like, like, like]
        if category:
            where += " AND pylower(b.category) = ?"
            params.append(category.casefold())
        rows = conn.execute(
            "%s WHERE %s ORDER BY b.pinned DESC, b.created_at DESC, b.id DESC LIMIT %d" % (BOOK_SELECT, where, MAX_BOOKS_LIST), params
        ).fetchall()
        return {"books": [book_json(r, ctx) for r in rows], "categories": categories, "token": token}


@route("GET", r"/api/books/state", auth="any")
def books_state(h):
    with db() as conn:
        return books_token(conn, h.ctx)


def load_book(conn, ctx, bid):
    """Книга, видимая этому пользователю, иначе 404."""
    where, params = book_where(ctx)
    row = conn.execute("%s WHERE b.id=? AND %s" % (BOOK_SELECT, where), [int(bid)] + params).fetchone()
    if not row:
        raise ApiError(404, "Книга не найдена")
    return row


def load_editable_book(conn, ctx, bid):
    row = load_book(conn, ctx, bid)
    if not can_edit_book(ctx, row):
        raise ApiError(403, "Править можно только свои книги")
    return row


@route("GET", r"/api/books/(\d+)", auth="any")
def get_book(h, bid):
    with db() as conn:
        return {"book": book_json(load_book(conn, h.ctx, bid), h.ctx)}


@route("POST", r"/api/books", auth="staff")
def create_book(h):
    ctx, d = h.ctx, h.read_json()
    title = clean_str(d.get("title"), "Название", 1, 200)
    authors = clean_str(d.get("authors", ""), "Авторы", 0, 200)
    category = clean_str(d.get("category"), "Дисциплина", 1, 100)
    publisher = clean_str(d.get("publisher", ""), "Издательство", 0, 100)
    description = clean_str(d.get("description", ""), "Описание", 0, 3000, multiline=True)
    source = clean_str(d.get("source", ""), "Источник", 0, 300)
    year, link = read_year(d), read_link(d)
    pinned = read_pinned(d) or 0
    t = now()
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO books (title, authors, category, year, publisher, description, source, link, pinned, added_by,"
            " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (title, authors, category, year, publisher, description, source, link, pinned, ctx["user"]["id"], t, t))
        bid = cur.lastrowid
        log_audit(conn, ctx, "book.created", "Добавлена книга «%s» (%s)" % (title, category), "book", bid)
        return 201, {"book": book_json(load_book(conn, ctx, bid), ctx)}


@route("PUT", r"/api/books/(\d+)", auth="staff")
def update_book(h, bid):
    ctx, d = h.ctx, h.read_json()
    with db() as conn:
        row = load_editable_book(conn, ctx, bid)
        sets, vals = [], []
        for key, label, lo, hi, multi in (("title", "Название", 1, 200, False), ("authors", "Авторы", 0, 200, False),
                                          ("category", "Дисциплина", 1, 100, False), ("publisher", "Издательство", 0, 100, False),
                                          ("description", "Описание", 0, 3000, True), ("source", "Источник", 0, 300, False)):
            if key in d:
                sets.append(key + "=?"); vals.append(clean_str(d[key], label, lo, hi, multiline=multi))
        if "year" in d:
            sets.append("year=?"); vals.append(read_year(d))
        if "link" in d:
            sets.append("link=?"); vals.append(read_link(d))
        pinned = read_pinned(d)
        if pinned is not None:
            sets.append("pinned=?"); vals.append(pinned)
        sets.append("updated_at=?"); vals.append(now())
        sets.append("version=version+1")
        conn.execute("UPDATE books SET %s WHERE id=?" % ", ".join(sets), vals + [row["id"]])
        updated = load_book(conn, ctx, row["id"])
        log_audit(conn, ctx, "book.updated", "Изменена книга «%s»" % updated["title"], "book", row["id"])
        return {"book": book_json(updated, ctx)}


@route("DELETE", r"/api/books/(\d+)", auth="staff")
def delete_book(h, bid):
    """Перемещает книгу в корзину: файл сохраняется для восстановления."""
    deleted_at = now()
    with db() as conn:
        row = load_editable_book(conn, h.ctx, bid)
        conn.execute(
            "UPDATE books SET deleted_at=?, deleted_by=?, updated_at=?, version=version+1 WHERE id=?",
            (deleted_at, h.ctx["user"]["id"], deleted_at, row["id"]))
        log_audit(conn, h.ctx, "book.deleted",
                  "Удалена книга «%s» (%s): перемещена в корзину на %d дней"
                  % (row["title"], row["category"], TRASH_RETENTION_DAYS), "book", row["id"])
    return {"ok": True, "trashed": True, "restore_until": deleted_at + TRASH_RETENTION_DAYS * 86400}


@route("POST", r"/api/books/(\d+)/file", auth="staff")
def upload_book_file(h, bid):
    """Прикрепляет файл книги (PDF, EPUB, DjVu). Прежний файл, если он был, заменяется."""
    name, ext, length = read_upload_headers(h, BOOK_ALLOWED)
    with db() as conn:
        row = load_editable_book(conn, h.ctx, bid)
    stored = stream_upload(h, ext, length)
    try:
        with db() as conn:
            conn.execute("UPDATE books SET orig_name=?, stored_name=?, size=?, updated_at=?, version=version+1 WHERE id=?",
                         (name, stored, length, now(), row["id"]))
            res = book_json(load_book(conn, h.ctx, row["id"]), h.ctx)
            log_audit(conn, h.ctx, "book.file_replaced" if row["stored_name"] else "book.file_added",
                      ("Заменён файл книги «%s»: новый файл «%s»" if row["stored_name"]
                       else "К книге «%s» прикреплён файл «%s»") % (row["title"], name), "book", row["id"])
    except Exception:
        remove_stored([stored])
        raise
    if row["stored_name"]:
        remove_stored([row["stored_name"]])
    return 201, {"book": res}


@route("DELETE", r"/api/books/(\d+)/file", auth="staff")
def delete_book_file(h, bid):
    with db() as conn:
        row = load_editable_book(conn, h.ctx, bid)
        conn.execute("UPDATE books SET orig_name=NULL, stored_name=NULL, size=NULL, updated_at=?, version=version+1 WHERE id=?",
                     (now(), row["id"]))
        res = book_json(load_book(conn, h.ctx, row["id"]), h.ctx)
        if row["stored_name"]:
            log_audit(conn, h.ctx, "book.file_deleted", "Удалён файл «%s» у книги «%s»" % (row["orig_name"], row["title"]), "book", row["id"])
    if row["stored_name"]:
        remove_stored([row["stored_name"]])
    return {"book": res}


@route("GET", r"/files/book/(\d+)", auth="any")
def serve_book_file(h, bid):
    with db() as conn:
        row = load_book(conn, h.ctx, bid)
    if not row["stored_name"]:
        raise ApiError(404, "У этой книги нет файла")
    return send_stored(h, row["stored_name"], row["orig_name"], BOOK_ALLOWED,
                       on_download=lambda: count_download("books", row["id"]))


# ----- группы и пользователи (админ) -----------------------------------
def group_json(g, with_code):
    out = {"id": g["id"], "name": g["name"], "lectures": g["lectures"]}
    if with_code:
        out["code"] = g["code"]
    return out


GROUP_SELECT = ("SELECT g.*, (SELECT COUNT(*) FROM lecture_groups lg JOIN lectures l ON l.id=lg.lecture_id "
                "WHERE lg.group_id=g.id AND l.deleted_at=0) AS lectures FROM groups g")


@route("GET", r"/api/groups", auth="staff")
def list_groups(h):
    admin = h.ctx["role"] == "admin"
    with db() as conn:
        rows = conn.execute(GROUP_SELECT + " ORDER BY g.name").fetchall()
    return {"groups": [group_json(g, admin) for g in rows]}


@route("POST", r"/api/admin/groups", auth="admin")
def create_group(h):
    name = clean_str(h.read_json().get("name"), "Название группы", 1, 30)
    with db() as conn:
        if conn.execute("SELECT 1 FROM groups WHERE name=?", (name,)).fetchone():
            raise ApiError(409, "Группа с таким названием уже есть")
        cur = conn.execute("INSERT INTO groups (name, code, created_at) VALUES (?,?,?)",
                           (name, new_group_code(conn), now()))
        g = conn.execute(GROUP_SELECT + " WHERE g.id=?", (cur.lastrowid,)).fetchone()
        log_audit(conn, h.ctx, "group.created", "Создана группа «%s»" % name, "group", g["id"])
    return 201, {"group": group_json(g, True)}


@route("POST", r"/api/admin/groups/(\d+)/code", auth="admin")
def regen_code(h, gid):
    with db() as conn:
        if not conn.execute("SELECT 1 FROM groups WHERE id=?", (int(gid),)).fetchone():
            raise ApiError(404, "Группа не найдена")
        conn.execute("UPDATE groups SET code=? WHERE id=?", (new_group_code(conn), int(gid)))
        conn.execute("DELETE FROM sessions WHERE group_id=?", (int(gid),))  # студенты войдут заново с новым кодом
        g = conn.execute(GROUP_SELECT + " WHERE g.id=?", (int(gid),)).fetchone()
        log_audit(conn, h.ctx, "group.code_regenerated", "Группе «%s» выдан новый код" % g["name"], "group", int(gid))
    return {"group": group_json(g, True)}


@route("DELETE", r"/api/admin/groups/(\d+)", auth="admin")
def delete_group(h, gid):
    with db() as conn:
        g = conn.execute("SELECT * FROM groups WHERE id=?", (int(gid),)).fetchone()
        if not g:
            raise ApiError(404, "Группа не найдена")
        conn.execute("DELETE FROM groups WHERE id=?", (int(gid),))
        log_audit(conn, h.ctx, "group.deleted", "Удалена группа «%s»" % g["name"], "group", int(gid))
    return {"ok": True}


def user_json(u):
    return {"id": u["id"], "full_name": u["full_name"], "role": u["role"], "key": fmt_key(u["access_key"]),
            "active": bool(u["active"]), "lectures": u["lectures"], "books": u["books"], "trash": u["trash"]}


USER_SELECT = ("SELECT u.*, (SELECT COUNT(*) FROM lectures l WHERE l.teacher_id=u.id AND l.deleted_at=0) AS lectures, "
               "(SELECT COUNT(*) FROM books b WHERE b.added_by=u.id AND b.deleted_at=0) AS books, "
               "((SELECT COUNT(*) FROM lectures l WHERE l.teacher_id=u.id AND l.deleted_at>0) + "
               "(SELECT COUNT(*) FROM books b WHERE b.added_by=u.id AND b.deleted_at>0)) AS trash FROM users u")


@route("GET", r"/api/admin/users", auth="admin")
def list_users(h):
    with db() as conn:
        rows = conn.execute(USER_SELECT + " WHERE u.role='teacher' ORDER BY u.full_name").fetchall()
    return {"users": [user_json(u) for u in rows]}


@route("POST", r"/api/admin/users", auth="admin")
def create_user(h):
    full_name = clean_str(h.read_json().get("full_name"), "ФИО", 2, 100)
    with db() as conn:
        if conn.execute("SELECT 1 FROM users WHERE role='teacher' AND pylower(full_name)=?", (full_name.casefold(),)).fetchone():
            raise ApiError(409, "Преподаватель с таким ФИО уже есть")
        cur = conn.execute(
            "INSERT INTO users (full_name, role, access_key, must_change, active, created_at) VALUES (?,?,?,0,1,?)",
            (full_name, "teacher", new_teacher_key(conn), now()))
        u = conn.execute(USER_SELECT + " WHERE u.id=?", (cur.lastrowid,)).fetchone()
        log_audit(conn, h.ctx, "teacher.created", "Добавлен преподаватель %s, выдан личный ключ" % full_name, "user", u["id"])
    return 201, {"user": user_json(u)}


@route("POST", r"/api/admin/users/(\d+)/key", auth="admin")
def regen_teacher_key(h, uid):
    with db() as conn:
        t = conn.execute("SELECT * FROM users WHERE id=? AND role='teacher'", (int(uid),)).fetchone()
        if not t:
            raise ApiError(404, "Преподаватель не найден")
        conn.execute("UPDATE users SET access_key=? WHERE id=?", (new_teacher_key(conn), int(uid)))
        conn.execute("DELETE FROM sessions WHERE user_id=?", (int(uid),))  # со старым ключом больше не войти
        u = conn.execute(USER_SELECT + " WHERE u.id=?", (int(uid),)).fetchone()
        log_audit(conn, h.ctx, "teacher.key_regenerated", "Преподавателю %s выдан новый личный ключ" % t["full_name"], "user", int(uid))
    return {"user": user_json(u)}


@route("PUT", r"/api/admin/users/(\d+)", auth="admin")
def update_user(h, uid):
    d = h.read_json()
    if not isinstance(d.get("active"), bool):
        raise ApiError(400, "Нужно поле active (true/false)")
    if int(uid) == h.ctx["user"]["id"] and not d["active"]:
        raise ApiError(400, "Нельзя отключить самого себя")
    with db() as conn:
        t = conn.execute("SELECT * FROM users WHERE id=? AND role='teacher'", (int(uid),)).fetchone()
        if not t:
            raise ApiError(404, "Преподаватель не найден")
        conn.execute("UPDATE users SET active=? WHERE id=?", (1 if d["active"] else 0, int(uid)))
        if not d["active"]:
            conn.execute("DELETE FROM sessions WHERE user_id=?", (int(uid),))
        u = conn.execute(USER_SELECT + " WHERE u.id=?", (int(uid),)).fetchone()
        log_audit(conn, h.ctx, "teacher.enabled" if d["active"] else "teacher.disabled",
                  ("Включён" if d["active"] else "Отключён") + " преподаватель %s" % t["full_name"], "user", int(uid))
    return {"user": user_json(u)}


@route("DELETE", r"/api/admin/users/(\d+)", auth="admin")
def delete_user(h, uid):
    with db() as conn:
        t = conn.execute("SELECT * FROM users WHERE id=? AND role='teacher'", (int(uid),)).fetchone()
        if not t:
            raise ApiError(404, "Преподаватель не найден")
        lectures = conn.execute(
            "SELECT COUNT(*) FROM lectures WHERE teacher_id=? AND deleted_at=0", (int(uid),)).fetchone()[0]
        books = conn.execute(
            "SELECT COUNT(*) FROM books WHERE added_by=? AND deleted_at=0", (int(uid),)).fetchone()[0]
        trash = conn.execute(
            "SELECT (SELECT COUNT(*) FROM lectures WHERE teacher_id=? AND deleted_at>0) + "
            "(SELECT COUNT(*) FROM books WHERE added_by=? AND deleted_at>0)",
            (int(uid), int(uid))).fetchone()[0]
        if lectures or books or trash:
            raise ApiError(409, "У преподавателя есть материалы: лекций %d, книг %d, в корзине %d. "
                               "Удалить нельзя, пока они не удалены окончательно или не переданы. "
                               "Можно отключить — вход закроется, материалы останутся."
                           % (lectures, books, trash), "has_content")
        conn.execute("DELETE FROM sessions WHERE user_id=?", (int(uid),))
        conn.execute("DELETE FROM users WHERE id=?", (int(uid),))
        log_audit(conn, h.ctx, "teacher.deleted", "Удалён преподаватель %s" % t["full_name"], "user", int(uid))
    return {"ok": True}


@route("POST", r"/api/admin/integration-key", auth="admin")
def rotate_integration_key_endpoint(h):
    """Перевыпуск ключа из админки: если админ вошёл в браузере, ему не нужен доступ к консоли сервера."""
    key = secrets.token_urlsafe(24)
    with db() as conn:
        cur = conn.execute("UPDATE settings SET value=? WHERE key='api_key_hash'", (sha(key),))
        if not cur.rowcount:
            conn.execute("INSERT INTO settings VALUES ('api_key_hash', ?)", (sha(key),))
    write_credentials_file(["Ключ интеграции перевыпущен из админки %s:" % time.strftime("%d.%m.%Y %H:%M"),
                            "  %s" % key])
    return {"api_key": key}


# ----- журнал действий (только администратор) ---------------------------
AUDIT_ACTION_LABELS = {
    "student.login": "Вход студента",
    "teacher.login": "Вход преподавателя",
    "teacher.login_failed": "Неудачный вход по ключу",
    "admin.login": "Вход администратора",
    "admin.login_failed": "Неудачный вход в админку",
    "admin.password_changed": "Смена пароля администратора",
    "admin.password_reset": "Сброс пароля администратора",
    "group.created": "Создана группа",
    "group.code_regenerated": "Новый код группы",
    "group.deleted": "Удалена группа",
    "teacher.created": "Добавлен преподаватель",
    "teacher.key_regenerated": "Новый ключ преподавателя",
    "teacher.enabled": "Преподаватель включён",
    "teacher.disabled": "Преподаватель отключён",
    "teacher.deleted": "Удалён преподаватель",
    "lecture.created": "Создана лекция",
    "lecture.updated": "Изменена лекция",
    "lecture.deleted": "Лекция удалена в корзину",
    "lecture.restored": "Лекция восстановлена из корзины",
    "lecture.purged": "Лекция окончательно удалена",
    "lecture.file_added": "Добавлен файл лекции",
    "lecture.file_deleted": "Удалён файл лекции",
    "book.created": "Добавлена книга",
    "book.updated": "Изменена книга",
    "book.deleted": "Книга удалена в корзину",
    "book.restored": "Книга восстановлена из корзины",
    "book.purged": "Книга окончательно удалена",
    "book.file_added": "Добавлен файл книги",
    "book.file_replaced": "Заменён файл книги",
    "book.file_deleted": "Удалён файл книги",
    "import.completed": "Импорт данных",
    "books.imported": "Импорт книг",
}


def audit_filter(h, default_limit, max_limit):
    try:
        limit = int(h.q("limit") or default_limit)
    except ValueError:
        raise ApiError(400, "limit должен быть числом")
    limit = max(1, min(limit, max_limit))
    action = h.q("action").strip()[:100]
    actor = h.q("actor").strip()[:100]
    where, params = [], []
    if action:
        where.append("action=?")
        params.append(action)
    if actor:
        like = "%" + re.sub(r"([\\%_])", r"\\\1", actor.casefold()) + "%"
        where.append("pylower(actor_name) LIKE ? ESCAPE '\\'")
        params.append(like)
    return limit, (" WHERE " + " AND ".join(where) if where else ""), params


@route("GET", r"/api/admin/audit", auth="admin")
def list_audit(h):
    limit, where, params = audit_filter(h, 200, 500)
    with db() as conn:
        rows = conn.execute("SELECT * FROM audit_log%s ORDER BY id DESC LIMIT ?" % where,
                            params + [limit]).fetchall()
        total = conn.execute("SELECT COUNT(*) FROM audit_log%s" % where, params).fetchone()[0]
        actions = [r[0] for r in conn.execute(
            "SELECT DISTINCT action FROM audit_log ORDER BY action")]
    return {"entries": [audit_json(r) for r in rows], "total": total, "actions": actions}


def audit_csv_cell(value):
    text = "" if value is None else str(value)
    # Excel и LibreOffice могут выполнить ячейку как формулу, если она начинается с этих знаков.
    if text.lstrip()[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


@route("GET", r"/api/admin/audit\.csv", auth="admin")
def export_audit_csv(h):
    limit, where, params = audit_filter(h, 10000, 10000)
    with db() as conn:
        rows = conn.execute("SELECT * FROM audit_log%s ORDER BY id DESC LIMIT ?" % where,
                            params + [limit]).fetchall()
    out = io.StringIO(newline="")
    writer = csv.writer(out, delimiter=";", lineterminator="\r\n")
    writer.writerow(["Дата и время", "Пользователь", "Роль", "Действие", "Код действия",
                     "Тип объекта", "ID объекта", "Подробности"])
    roles = {"admin": "администратор", "teacher": "преподаватель",
             "student": "студент", "system": "система"}
    for r in rows:
        writer.writerow([audit_csv_cell(v) for v in (
            time.strftime("%d.%m.%Y %H:%M:%S", time.localtime(r["created_at"])),
            r["actor_name"], roles.get(r["actor_role"], r["actor_role"]),
            AUDIT_ACTION_LABELS.get(r["action"], r["action"]), r["action"],
            r["entity_type"], r["entity_id"], r["details"])])
    # BOM нужен, чтобы Excel сразу понял русскую кодировку UTF-8.
    body = ("﻿" + out.getvalue()).encode("utf-8")
    filename = time.strftime("audit-%Y%m%d-%H%M.csv")
    h.send_response(200)
    h.send_header("Content-Type", "text/csv; charset=utf-8")
    h.send_header("Content-Length", str(len(body)))
    h.send_header("Content-Disposition", 'attachment; filename="%s"' % filename)
    h.send_header("Cache-Control", "no-store")
    h.finish_headers()
    if h.command != "HEAD":
        h.wfile.write(body)
    return None


# ----- статистика (только администратор) ---------------------------------
@route("GET", r"/api/admin/stats", auth="admin")
def admin_stats(h):
    current = now()
    week = current - 7 * 86400
    with db() as conn:
        groups = conn.execute("SELECT COUNT(*) FROM groups").fetchone()[0]
        teachers, teachers_active = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(active),0) FROM users WHERE role='teacher'").fetchone()
        lectures, views = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(views),0) FROM lectures WHERE deleted_at=0").fetchone()
        books = conn.execute("SELECT COUNT(*) FROM books WHERE deleted_at=0").fetchone()[0]
        files, files_size = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(f.size),0) FROM files f "
            "JOIN lectures l ON l.id=f.lecture_id WHERE l.deleted_at=0").fetchone()
        book_files, book_files_size = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(COALESCE(size,0)),0) FROM books "
            "WHERE deleted_at=0 AND stored_name IS NOT NULL").fetchone()
        file_downloads = conn.execute(
            "SELECT COALESCE(SUM(f.downloads),0) FROM files f "
            "JOIN lectures l ON l.id=f.lecture_id WHERE l.deleted_at=0").fetchone()[0]
        book_downloads = conn.execute(
            "SELECT COALESCE(SUM(downloads),0) FROM books WHERE deleted_at=0").fetchone()[0]
        audit_total = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]

        # Добавленное тоже отдаём сразу за все периоды, чтобы переключатель не делал повторных запросов.
        # Старые поля new_7d ниже сохранены для прежних клиентов и равны периоду в 7 дней.
        added_queries = {
            "lectures": "SELECT COUNT(*) FROM lectures WHERE deleted_at=0 AND created_at>=?",
            "books": "SELECT COUNT(*) FROM books WHERE deleted_at=0 AND created_at>=?",
            "groups": "SELECT COUNT(*) FROM groups WHERE created_at>=?",
            "teachers": "SELECT COUNT(*) FROM users WHERE role='teacher' AND created_at>=?",
        }
        added_periods = {
            str(days): {
                name: conn.execute(sql, (current - days * 86400,)).fetchone()[0]
                for name, sql in added_queries.items()
            }
            for days in (7, 14, 30)
        }
        groups_week = added_periods["7"]["groups"]
        teachers_week = added_periods["7"]["teachers"]
        lectures_week = added_periods["7"]["lectures"]
        books_week = added_periods["7"]["books"]

        def logins(action, since=None):
            sql = "SELECT COUNT(*) FROM audit_log WHERE action=?"
            args = [action]
            if since is not None:
                sql += " AND created_at>=?"
                args.append(since)
            return conn.execute(sql, args).fetchone()[0]

        roles = ("admin", "teacher", "student")
        by_role = {r: logins(r + ".login") for r in roles}
        # Все периоды отдаём сразу: переключатель в админке не делает повторных запросов.
        # Поле week ниже сохранено для старых клиентов, оно равно периоду в 7 дней.
        by_role_periods = {
            str(days): {r: logins(r + ".login", current - days * 86400) for r in roles}
            for days in (7, 14, 30)
        }
        by_role_week = by_role_periods["7"]

        top_lectures = [dict(r) for r in conn.execute(
            "SELECT id, title, subject, views FROM lectures WHERE deleted_at=0 "
            "ORDER BY views DESC, id DESC LIMIT 5")]
        top_subjects = [dict(r) for r in conn.execute(
            "SELECT subject, COUNT(*) AS lectures, COALESCE(SUM(views),0) AS views "
            "FROM lectures WHERE deleted_at=0 GROUP BY subject ORDER BY lectures DESC, subject LIMIT 5")]
        recent_logins = [dict(r) for r in conn.execute(
            "SELECT actor_name, actor_role, created_at FROM audit_log "
            "WHERE action IN ('admin.login','teacher.login','student.login') "
            "ORDER BY id DESC LIMIT 10")]

    return {
        "groups": groups,
        "teachers": {"total": teachers, "active": teachers_active},
        "lectures": {"total": lectures, "views": views, "new_7d": lectures_week},
        "books": {"total": books, "new_7d": books_week, "downloads": book_downloads},
        "files": {"total": files + book_files, "bytes": files_size + book_files_size,
                  "downloads": file_downloads + book_downloads},
        "downloads": {"total": file_downloads + book_downloads,
                      "lecture_files": file_downloads, "books": book_downloads},
        "audit": audit_total,
        "new_7d": {"groups": groups_week, "teachers": teachers_week},
        "added": {"periods": added_periods},
        "logins": {"total": by_role, "week": by_role_week, "periods": by_role_periods},
        "top_lectures": top_lectures,
        "top_subjects": top_subjects,
        "recent_logins": recent_logins,
    }


# ----- личная статистика и корзина --------------------------------------
@route("GET", r"/api/my/stats", auth="staff")
def my_stats(h):
    """Статистика только своих материалов: чужие лекции и книги сюда не попадают."""
    uid = h.ctx["user"]["id"]
    with db() as conn:
        lectures = [dict(r) for r in conn.execute(
            "SELECT l.id, l.title, l.subject, l.views, l.pinned, l.created_at, "
            "(SELECT COUNT(*) FROM files f WHERE f.lecture_id=l.id) AS files_count, "
            "(SELECT COALESCE(SUM(downloads),0) FROM files f WHERE f.lecture_id=l.id) AS downloads, "
            "(SELECT COUNT(*) FROM lecture_groups lg WHERE lg.lecture_id=l.id) AS groups_count "
            "FROM lectures l WHERE l.teacher_id=? AND l.deleted_at=0 "
            "ORDER BY l.views DESC, downloads DESC, l.id DESC", (uid,))]
        books = [dict(r) for r in conn.execute(
            "SELECT id, title, category, downloads, pinned, created_at, "
            "CASE WHEN stored_name IS NOT NULL THEN 1 ELSE 0 END AS has_file, "
            "CASE WHEN link IS NOT NULL THEN 1 ELSE 0 END AS has_link "
            "FROM books WHERE added_by=? AND deleted_at=0 "
            "ORDER BY downloads DESC, id DESC", (uid,))]
        trash = conn.execute(
            "SELECT (SELECT COUNT(*) FROM lectures WHERE teacher_id=? AND deleted_at>0) + "
            "(SELECT COUNT(*) FROM books WHERE added_by=? AND deleted_at>0)", (uid, uid)).fetchone()[0]
    for item in lectures + books:
        item["pinned"] = bool(item["pinned"])
    for item in books:
        item["has_file"] = bool(item["has_file"])
        item["has_link"] = bool(item["has_link"])
    return {
        "lectures": {
            "total": len(lectures),
            "views": sum(x["views"] for x in lectures),
            "downloads": sum(x["downloads"] for x in lectures),
            "items": lectures,
        },
        "books": {
            "total": len(books),
            "downloads": sum(x["downloads"] for x in books),
            "items": books,
        },
        "trash": {"total": trash, "retention_days": TRASH_RETENTION_DAYS},
    }


def trash_restore_until(deleted_at):
    return deleted_at + TRASH_RETENTION_DAYS * 86400


def trash_days_left(deleted_at):
    return max(0, math.ceil((trash_restore_until(deleted_at) - now()) / 86400))


def load_trashed_lecture(conn, ctx, lid):
    """Лекция в корзине, доступная владельцу или администратору; чужая — 404."""
    row = conn.execute(
        "SELECT l.*, u.full_name AS owner_name, d.full_name AS deleted_by_name FROM lectures l "
        "JOIN users u ON u.id=l.teacher_id LEFT JOIN users d ON d.id=l.deleted_by WHERE l.id=?",
        (int(lid),)).fetchone()
    if not row or not row["deleted_at"] or not (
            ctx["role"] == "admin" or row["teacher_id"] == ctx["user"]["id"]):
        raise ApiError(404, "Лекция в корзине не найдена")
    return row


def load_trashed_book(conn, ctx, bid):
    """Книга в корзине, доступная владельцу или администратору; чужая — 404."""
    row = conn.execute(
        "SELECT b.*, u.full_name AS owner_name, d.full_name AS deleted_by_name FROM books b "
        "JOIN users u ON u.id=b.added_by LEFT JOIN users d ON d.id=b.deleted_by WHERE b.id=?",
        (int(bid),)).fetchone()
    if not row or not row["deleted_at"] or not (
            ctx["role"] == "admin" or row["added_by"] == ctx["user"]["id"]):
        raise ApiError(404, "Книга в корзине не найдена")
    return row


@route("GET", r"/api/trash", auth="staff")
def list_trash(h):
    """Корзина: преподаватель видит только свои материалы, администратор — все."""
    purge_expired_trash_now()
    ctx = h.ctx
    lecture_where, lecture_params = "l.deleted_at>0", []
    book_where_trash, book_params = "b.deleted_at>0", []
    if ctx["role"] != "admin":
        lecture_where += " AND l.teacher_id=?"
        lecture_params.append(ctx["user"]["id"])
        book_where_trash += " AND b.added_by=?"
        book_params.append(ctx["user"]["id"])
    with db() as conn:
        lectures = conn.execute(
            "SELECT l.id, l.title, l.subject, l.deleted_at, u.full_name AS owner_name, "
            "d.full_name AS deleted_by_name, "
            "(SELECT COUNT(*) FROM files f WHERE f.lecture_id=l.id) AS files_count, "
            "(SELECT COALESCE(SUM(size),0) FROM files f WHERE f.lecture_id=l.id) AS files_size "
            "FROM lectures l JOIN users u ON u.id=l.teacher_id "
            "LEFT JOIN users d ON d.id=l.deleted_by WHERE " + lecture_where +
            " ORDER BY l.deleted_at DESC, l.id DESC", lecture_params).fetchall()
        books = conn.execute(
            "SELECT b.id, b.title, b.category, b.deleted_at, b.orig_name, b.size, "
            "u.full_name AS owner_name, d.full_name AS deleted_by_name "
            "FROM books b JOIN users u ON u.id=b.added_by "
            "LEFT JOIN users d ON d.id=b.deleted_by WHERE " + book_where_trash +
            " ORDER BY b.deleted_at DESC, b.id DESC", book_params).fetchall()
    items = []
    for r in lectures:
        items.append({
            "type": "lecture", "id": r["id"], "title": r["title"], "subtitle": r["subject"],
            "owner_name": r["owner_name"], "deleted_by_name": r["deleted_by_name"],
            "deleted_at": r["deleted_at"], "restore_until": trash_restore_until(r["deleted_at"]),
            "days_left": trash_days_left(r["deleted_at"]),
            "files_count": r["files_count"], "files_size": r["files_size"],
        })
    for r in books:
        items.append({
            "type": "book", "id": r["id"], "title": r["title"], "subtitle": r["category"],
            "owner_name": r["owner_name"], "deleted_by_name": r["deleted_by_name"],
            "deleted_at": r["deleted_at"], "restore_until": trash_restore_until(r["deleted_at"]),
            "days_left": trash_days_left(r["deleted_at"]),
            "file_name": r["orig_name"], "file_size": r["size"],
        })
    items.sort(key=lambda x: (x["deleted_at"], x["id"]), reverse=True)
    return {"items": items, "retention_days": TRASH_RETENTION_DAYS}


@route("POST", r"/api/trash/lectures/(\d+)/restore", auth="staff")
def restore_lecture(h, lid):
    purge_expired_trash_now()
    with db() as conn:
        row = load_trashed_lecture(conn, h.ctx, lid)
        conn.execute(
            "UPDATE lectures SET deleted_at=0, deleted_by=0, updated_at=?, version=version+1 WHERE id=?",
            (now(), row["id"]))
        log_audit(conn, h.ctx, "lecture.restored",
                  "Лекция «%s» (%s) восстановлена из корзины" % (row["title"], row["subject"]),
                  "lecture", row["id"])
    return {"ok": True, "id": row["id"]}


@route("POST", r"/api/trash/books/(\d+)/restore", auth="staff")
def restore_book(h, bid):
    purge_expired_trash_now()
    with db() as conn:
        row = load_trashed_book(conn, h.ctx, bid)
        conn.execute(
            "UPDATE books SET deleted_at=0, deleted_by=0, updated_at=?, version=version+1 WHERE id=?",
            (now(), row["id"]))
        log_audit(conn, h.ctx, "book.restored",
                  "Книга «%s» (%s) восстановлена из корзины" % (row["title"], row["category"]),
                  "book", row["id"])
    return {"ok": True, "id": row["id"]}


@route("DELETE", r"/api/trash/lectures/(\d+)", auth="staff")
def purge_lecture(h, lid):
    purge_expired_trash_now()
    with db() as conn:
        row = load_trashed_lecture(conn, h.ctx, lid)
        names = [r["stored_name"] for r in conn.execute(
            "SELECT stored_name FROM files WHERE lecture_id=?", (row["id"],))]
        conn.execute("DELETE FROM lectures WHERE id=?", (row["id"],))
        log_audit(conn, h.ctx, "lecture.purged",
                  "Лекция «%s» (%s) окончательно удалена из корзины" % (row["title"], row["subject"]),
                  "lecture", row["id"])
    remove_stored(names)
    return {"ok": True}


@route("DELETE", r"/api/trash/books/(\d+)", auth="staff")
def purge_book(h, bid):
    purge_expired_trash_now()
    with db() as conn:
        row = load_trashed_book(conn, h.ctx, bid)
        conn.execute("DELETE FROM books WHERE id=?", (row["id"],))
        log_audit(conn, h.ctx, "book.purged",
                  "Книга «%s» (%s) окончательно удалена из корзины" % (row["title"], row["category"]),
                  "book", row["id"])
    remove_stored([row["stored_name"]] if row["stored_name"] else [])
    return {"ok": True}


# ----- интеграция с расписанием ----------------------------------------
@route("GET", r"/api/integration/lectures", auth="apikey")
def integration_lectures(h):
    gname, gid, subject = h.q("group").strip(), h.q("group_id").strip(), h.q("subject").strip()
    if not gname and not gid:
        raise ApiError(400, "Укажите group (название группы) или group_id")
    where, params = "", []
    if gid:
        if not gid.isdigit():
            raise ApiError(400, "group_id должен быть числом")
        where, params = "lg.group_id = ?", [int(gid)]
    else:
        where, params = "g.name = ?", [gname]
    sql = ("SELECT l.id, l.title, l.subject, l.created_at, l.pinned, u.full_name AS teacher FROM lectures l "
           "JOIN users u ON u.id=l.teacher_id JOIN lecture_groups lg ON lg.lecture_id=l.id "
           "JOIN groups g ON g.id=lg.group_id WHERE l.deleted_at=0 AND (" + where + ")")
    if subject:
        sql += " AND pylower(l.subject) = ?"
        params.append(subject.casefold())
    sql += " ORDER BY l.pinned DESC, l.created_at DESC LIMIT 200"
    with db() as conn:
        rows = conn.execute(sql, params).fetchall()
    return {"lectures": [{"id": r["id"], "title": r["title"], "subject": r["subject"], "teacher": r["teacher"],
                          "pinned": bool(r["pinned"]), "created_at": r["created_at"],
                          "url": "/#/lecture/%d" % r["id"]} for r in rows]}


# --------------------------------------------------------------------------
# HTTP-обработчик
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "LectureLibrary/0.1"
    sys_version = ""
    timeout = 60

    def log_message(self, fmt, *args):
        pass

    def log_request(self, code="-", size="-"):
        sys.stderr.write("%s %-6s %s %s\n" % (time.strftime("%H:%M:%S"), self.command, self.path.split("?")[0], code))

    def do_GET(self): self.dispatch()
    def do_HEAD(self): self.dispatch()
    def do_POST(self): self.dispatch()
    def do_PUT(self): self.dispatch()
    def do_DELETE(self): self.dispatch()

    # ----- основной цикл
    def dispatch(self):
        self.out_headers = []
        self.body_read = False
        self.responded = False
        self.linger = 0
        self.ctx = None
        method = "GET" if self.command == "HEAD" else self.command
        try:
            parts = urllib.parse.urlsplit(self.path)
            path = urllib.parse.unquote(parts.path)
            self.query = urllib.parse.parse_qs(parts.query, keep_blank_values=True)
            if method in ("POST", "PUT", "DELETE"):
                self.check_csrf()
            matched = None
            for m, rx, fn, auth in ROUTES:
                if m == method:
                    mo = rx.match(path)
                    if mo:
                        matched = (fn, auth, mo.groups())
                        break
            if matched is None:
                if method == "GET" and not path.startswith("/api/"):
                    return self.serve_static(path)
                raise ApiError(404, "Не найдено")
            fn, auth, args = matched
            self.authorize(auth)
            result = fn(self, *args)
            if result is not None:
                status, obj = result if isinstance(result, tuple) else (200, result)
                self.finish_body()
                self.send_json(obj, status)
        except ApiError as e:
            self.send_api_error(e)
        except (ConnectionError, TimeoutError):  # клиент оборвал соединение или молчит слишком долго
            self.close_connection = True
        except Exception:
            traceback.print_exc()
            self.send_api_error(ApiError(500, "Внутренняя ошибка сервера"))
        finally:
            self.lingering_drain()

    def lingering_drain(self):
        """После ответа об ошибке дочитываем остаток большого тела (не больше 32 МБ, не дольше 3 с):
        иначе при закрытии соединения клиент получит сброс вместо понятного сообщения."""
        n = self.linger
        self.linger = 0
        if n <= 0 or self.body_read:
            return
        try:
            self.connection.settimeout(3)
            left = min(n, 32 * 1024 * 1024)
            while left > 0:
                chunk = self.rfile.read(min(CHUNK, left))
                if not chunk:
                    break
                left -= len(chunk)
        except Exception:
            pass

    def finish_body(self):
        """Дочитываем (небольшое) неиспользованное тело запроса, иначе закрываем соединение."""
        if self.body_read or self.close_connection:
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return
        if n > 1024 * 1024:
            self.close_connection = True
            self.linger = n
            return
        try:
            self.rfile.read(n)
        except Exception:
            self.close_connection = True
        self.body_read = True

    def send_api_error(self, e: ApiError):
        if self.responded:
            self.close_connection = True
            return
        self.finish_body()
        self.out_headers.extend(e.headers)
        payload = {"error": e.message}
        if e.code:
            payload["code"] = e.code
        self.send_json(payload, e.status)

    # ----- вход в систему
    def client_ip(self):
        if TRUST_PROXY:
            xff = self.headers.get("X-Forwarded-For")
            if xff:
                return xff.split(",")[-1].strip()  # последний адрес добавил наш доверенный прокси
        return self.client_address[0]

    def q(self, name):
        v = self.query.get(name)
        return v[0] if v else ""

    def check_csrf(self):
        if self.headers.get("X-Requested-With") != "portal":
            raise ApiError(403, "Запрос отклонён", "csrf")
        origin = self.headers.get("Origin")
        if origin and urllib.parse.urlsplit(origin).netloc != self.headers.get("Host", ""):
            raise ApiError(403, "Запрос отклонён", "csrf")

    def load_session(self):
        try:
            jar = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
        except http.cookies.CookieError:
            return None
        morsel = jar.get("sid")
        if not morsel or not 20 <= len(morsel.value) <= 100:
            return None
        th = sha(morsel.value)
        with db() as conn:
            s = conn.execute("SELECT * FROM sessions WHERE token_hash=?", (th,)).fetchone()
            if not s:
                return None
            if s["expires_at"] < now():
                conn.execute("DELETE FROM sessions WHERE token_hash=?", (th,))
                return None
            ctx = {"role": s["role"], "token_hash": th}
            if s["role"] == "student":
                g = conn.execute("SELECT * FROM groups WHERE id=?", (s["group_id"],)).fetchone()
                if not g:
                    return None
                ctx["group"] = dict(g)
            else:
                u = conn.execute("SELECT * FROM users WHERE id=?", (s["user_id"],)).fetchone()
                if not u or not u["active"]:
                    return None
                ctx["user"], ctx["role"] = dict(u), u["role"]
        return ctx

    def authorize(self, auth):
        if auth is None:
            return
        if auth == "apikey":
            return self.check_api_key()
        ctx = self.load_session()
        if not ctx:
            raise ApiError(401, "Требуется вход", "unauthorized")
        self.ctx = ctx
        if auth != "session" and ctx["role"] != "student" and ctx["user"]["must_change"]:
            raise ApiError(403, "Сначала смените временный пароль", "password_change_required")
        if auth == "staff" and ctx["role"] not in ("teacher", "admin"):
            raise ApiError(403, "Недостаточно прав")
        if auth == "admin" and ctx["role"] != "admin":
            raise ApiError(403, "Недостаточно прав")

    def check_api_key(self):
        ip = self.client_ip()
        wait = api_key_limiter.blocked_for(ip)
        if wait:
            raise rate_limited(wait)
        key = self.headers.get("X-API-Key", "")
        with db() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key='api_key_hash'").fetchone()
        if not key or not row or not hmac.compare_digest(sha(key), row["value"]):
            api_key_limiter.fail(ip)
            raise ApiError(401, "Неверный ключ интеграции")

    # ----- cookie
    def set_cookie(self, token, ttl):
        self.out_headers.append(("Set-Cookie", "sid=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=%d%s"
                                 % (token, ttl, "; Secure" if SECURE_COOKIES else "")))

    def clear_cookie(self):
        self.out_headers.append(("Set-Cookie", "sid=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0%s"
                                 % ("; Secure" if SECURE_COOKIES else "")))

    # ----- запрос и ответ
    def read_json(self, limit=64 * 1024):
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            raise ApiError(415, "Ожидается application/json")
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ApiError(400, "Некорректный Content-Length")
        if n > limit:
            raise ApiError(413, "Слишком большой запрос")
        raw = self.rfile.read(n) if n else b""
        self.body_read = True
        try:
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "Некорректный JSON")
        if not isinstance(data, dict):
            raise ApiError(400, "Ожидался JSON-объект")
        return data

    def finish_headers(self):
        for k, v in (
            ("X-Content-Type-Options", "nosniff"),
            ("X-Frame-Options", "DENY"),
            ("Referrer-Policy", "strict-origin-when-cross-origin"),
            ("Permissions-Policy", "camera=(), microphone=(), geolocation=()"),
        ):
            self.send_header(k, v)
        if SECURE_COOKIES:
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        for k, v in self.out_headers:
            self.send_header(k, v)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.responded = True

    def send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.finish_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def serve_static(self, path):
        rel = path.lstrip("/") or "index.html"
        try:
            target = (STATIC / rel).resolve()
        except (OSError, ValueError):
            raise ApiError(404, "Не найдено")
        if STATIC not in target.parents or not target.is_file():
            raise ApiError(404, "Не найдено")
        data = target.read_bytes()
        ext = target.suffix.lower()
        self.send_response(200)
        self.send_header("Content-Type", CONTENT_TYPES.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Cache-Control", "no-cache" if ext in (".html", ".js", ".css", ".webmanifest") else "public, max-age=86400")
        self.finish_headers()
        if self.command != "HEAD":
            self.wfile.write(data)


# --------------------------------------------------------------------------
# Первый запуск и демо-данные
# --------------------------------------------------------------------------
class PortalServer(ThreadingHTTPServer):
    """Сервер, который не считает ошибкой оборванное соединение.

    Телефон уснул, браузер закрыл вкладку — клиент пропадает, и socketserver по умолчанию печатает
    полную трассировку в лог. Для работающего портала это шум, за которым не видно настоящих ошибок.
    """

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionError, TimeoutError)):
            return
        super().handle_error(request, client_address)


def tiny_pdf(text: str) -> bytes:
    stream = ("BT /F1 22 Tf 72 740 Td (%s) Tj ET" % text).encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offs = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offs:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


def bootstrap(demo: bool) -> None:
    lines = []
    with db() as conn:
        if not conn.execute("SELECT 1 FROM users WHERE role='admin'").fetchone():
            login = os.environ.get("ADMIN_LOGIN", "admin").strip().lower() or "admin"
            env_pw = os.environ.get("ADMIN_PASSWORD")
            if env_pw and len(env_pw) < 8:
                sys.exit("ADMIN_PASSWORD должен быть не короче 8 символов")
            pw = env_pw or temp_password()
            conn.execute(
                "INSERT INTO users (login, full_name, role, pw_hash, must_change, active, created_at) VALUES (?,?,?,?,?,1,?)",
                (login, "Администратор", "admin", hash_password(pw), 0 if env_pw else 1, now()))
            lines += ["Создан администратор:", "  логин:  %s" % login,
                      "  пароль: %s" % (pw if not env_pw else "(из ADMIN_PASSWORD)")]
            if not env_pw:
                lines.append("  (пароль временный: при первом входе система попросит его сменить)")
        if not conn.execute("SELECT 1 FROM settings WHERE key='api_key_hash'").fetchone():
            key = os.environ.get("INTEGRATION_API_KEY") or secrets.token_urlsafe(24)
            conn.execute("INSERT INTO settings VALUES ('api_key_hash', ?)", (sha(key),))
            lines += ["Ключ интеграции с расписанием (заголовок X-API-Key):",
                      "  %s" % (key if not os.environ.get("INTEGRATION_API_KEY") else "(из INTEGRATION_API_KEY)")]
        if demo and not conn.execute("SELECT 1 FROM groups").fetchone():
            t = now()
            codes = {}
            for name in ("383 ИБ", "381 П"):
                code = new_group_code(conn)
                conn.execute("INSERT INTO groups (name, code, created_at) VALUES (?,?,?)", (name, code, t))
                codes[name] = code
            gid = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM groups")}
            tkey = new_teacher_key(conn)
            tid = conn.execute(
                "INSERT INTO users (full_name, role, access_key, must_change, active, created_at) VALUES (?,?,?,0,1,?)",
                ("Иванова А.П.", "teacher", tkey, t)).lastrowid
            # Демо-лекции: две со ссылкой на видео (сторонние учебные ролики RuTube) и одна с конспектом.
            # Нужны, чтобы на показе работали и встроенный плеер, и выдача файлов.
            demo_lectures = [
                ("Реляционная модель данных", "МДК.01.02 Базы данных",
                 "Таблицы, ключи, связи. Нормальные формы: от первой до третьей, на примерах.\n"
                 "К следующему занятию — повторить первичные и внешние ключи.", True,
                 "https://rutube.ru/video/203f500e5b84f24c77fbdc18227cf6f5/"),
                ("Сложность алгоритмов и сортировки", "Основы алгоритмизации",
                 "O-нотация, сравнение пузырьковой сортировки и быстрой сортировки. Разбор задач из практикума.", False,
                 None),
                ("Введение в SQL: SELECT и JOIN", "МДК.01.02 Базы данных",
                 "Выборка данных, условия, объединение таблиц. Файл с примерами запросов — в приложении.", False,
                 "https://rutube.ru/video/6e823e80b1a7bd4dea301b9dbfd340a7/"),
            ]
            for i, (title, subject, desc, with_pdf, video_url) in enumerate(demo_lectures):
                provider, ref, extra, canon = parse_video_url(video_url) if video_url else (None, None, None, None)
                cur = conn.execute(
                    "INSERT INTO lectures (title, subject, description, teacher_id, video_provider, video_ref,"
                    " video_extra, video_url, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (title, subject, desc, tid, provider, ref, extra, canon, t - i * 86400, t - i * 86400))
                for g in gid.values():  # демо-лекции видят обе группы: так показ не зависит от кода входа
                    conn.execute("INSERT INTO lecture_groups VALUES (?,?)", (cur.lastrowid, g))
                if with_pdf:
                    data = tiny_pdf("Demo lecture notes")
                    stored = secrets.token_hex(16) + ".pdf"
                    (UPLOAD_DIR / stored).write_bytes(data)
                    conn.execute("INSERT INTO files (lecture_id, orig_name, stored_name, size, created_at) VALUES (?,?,?,?,?)",
                                 (cur.lastrowid, "Конспект.pdf", stored, len(data), t))
            demo_books = [
                ("Демонстрационный учебник. Базы данных", "МДК.01.02 Базы данных", "Базы данных: основы"),
                ("Демонстрационный учебник. Алгоритмы", "Основы алгоритмизации", "Алгоритмы: первые шаги"),
            ]
            for i, (title, category, desc) in enumerate(demo_books):
                data = tiny_pdf("Demo book")
                stored = secrets.token_hex(16) + ".pdf"
                (UPLOAD_DIR / stored).write_bytes(data)
                conn.execute(
                    "INSERT INTO books (title, authors, category, year, publisher, description, source, orig_name,"
                    " stored_name, size, added_by, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (title, "Демо-автор", category, 2024, "Демо-издательство", desc,
                     "Демо-данные для проверки — это не настоящая книга", title + ".pdf", stored, len(data), tid,
                     t - i * 3600, t - i * 3600))
            lines += ["Демо-данные (только для проверки!):",
                      "  код группы 383 ИБ: %s" % codes["383 ИБ"], "  код группы 381 П:  %s" % codes["381 П"],
                      "  преподаватель Иванова А.П.: ключ %s" % fmt_key(tkey)]
    if lines:
        # Пароль администратора и ключ интеграции хранятся только как хэши: показать их ещё раз неоткуда.
        # Поэтому первые доступы сразу пишем в файл, а не только в консоль.
        write_credentials_file(["Первые доступы %s:" % time.strftime("%d.%m.%Y %H:%M")] + lines)
        print("=" * 64, flush=True)
        print("\n".join(lines), flush=True)
        print("Сохранено в %s — не теряйте этот файл." % CREDENTIALS_FILE, flush=True)
        print("Забыли пароль администратора: запустите server.py --reset-admin", flush=True)
        print("Потеряли ключ интеграции: запустите server.py --rotate-integration-key", flush=True)
        print("=" * 64, flush=True)



def backup(dest: Path, keep: int) -> None:
    """Резервная копия «на ходу»: согласованный снимок базы + загруженные файлы + приложение — одним архивом .tar.gz.

    Раскладка внутри архива совпадает с папкой данных (portal.db, uploads/, app/), поэтому восстановление —
    это просто распаковка архива в пустую папку данных (см. docs/DEPLOY.md).
    """
    if not DB_PATH.is_file():
        sys.exit("Не найдена база данных: %s" % DB_PATH)
    dest.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    final = dest / ("portal-%s.tar.gz" % stamp)
    part = dest / ("portal-%s.tar.gz.part" % stamp)
    snap = dest / ("portal-%s.db.part" % stamp)
    files = 0
    try:
        src = sqlite3.connect(str(DB_PATH), timeout=30)
        try:
            out = sqlite3.connect(str(snap))
            try:
                src.backup(out)  # безопасно, пока сервер работает и пишет в базу
            finally:
                out.close()
        finally:
            src.close()
        with tarfile.open(str(part), "w:gz", compresslevel=1) as tar:  # видео уже сжаты, поэтому уровень низкий
            tar.add(str(snap), arcname="portal.db")
            for folder in ("uploads", "app"):
                root = DATA_DIR / folder
                if not root.is_dir():
                    continue
                for p in sorted(root.rglob("*")):
                    if not p.is_file() or p.name.endswith(".part"):
                        continue
                    try:
                        # Путь внутри архива повторяет раскладку data/uploads и data/app, включая подпапки.
                        tar.add(str(p), arcname="%s/%s" % (folder, p.relative_to(root).as_posix()))
                        files += 1
                    except FileNotFoundError:  # лекцию удалили прямо во время копирования
                        pass
        os.replace(str(part), str(final))
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    finally:
        snap.unlink(missing_ok=True)
    old = sorted(dest.glob("portal-*.tar.gz"))
    removed = 0
    for p in old[:-keep] if keep > 0 else []:
        p.unlink(missing_ok=True)
        removed += 1
    print("Копия готова: %s  (%.1f МБ, файлов лекций и приложения: %d)" % (final, final.stat().st_size / 1048576, files))
    if removed:
        print("Удалено старых копий: %d (хранятся последние %d)" % (removed, keep))
    print("Не забудьте скопировать архив на другой компьютер или диск: копия на том же сервере не спасёт при его потере.")


CREDENTIALS_FILE = DATA_DIR / 'credentials.txt'


def write_credentials_file(lines) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(CREDENTIALS_FILE, 'a', encoding='utf-8') as fh:
            fh.write('\n'.join(lines) + '\n')
        try:
            os.chmod(CREDENTIALS_FILE, 0o600)
        except OSError:
            pass
    except OSError:
        pass


def import_data(path):
    '''Массовый импорт из JSON: группы, преподаватели, лекции.

    Формат файла — см. import-example.json в корне проекта.
    Повторный запуск идемпотентен: существующие группы, преподаватели
    и лекции (то же название у того же преподавателя) пропускаются.
    Возвращает словарь со счётчиками или None при ошибке чтения файла.
    '''
    try:
        with open(path, encoding='utf-8') as fh:
            data = json.load(fh)
    except OSError as e:
        print('Не удалось прочитать файл импорта: %s' % e)
        return None
    except ValueError as e:
        print('Файл импорта — невалидный JSON: %s' % e)
        return None
    if not isinstance(data, dict):
        print('Файл импорта: в корне должен быть JSON-объект')
        return None
    stats = {'groups_created': 0, 'groups_skipped': 0, 'teachers_created': 0,
             'teachers_skipped': 0, 'lectures_created': 0, 'lectures_skipped': 0}
    cred_lines = []
    errors = []
    with db() as conn:
        groups = {}
        for raw in data.get('groups') or []:
            name = raw.get('name') if isinstance(raw, dict) else raw
            try:
                name = clean_str(name, 'Название группы', 1, 30)
            except ApiError as e:
                errors.append('группа %r: %s' % (raw, e.message))
                continue
            row = conn.execute('SELECT id, code FROM groups WHERE pylower(name)=?', (name.casefold(),)).fetchone()
            if row:
                groups[name] = row['id']
                stats['groups_skipped'] += 1
                continue
            code = new_group_code(conn)
            gid = conn.execute('INSERT INTO groups (name, code, created_at) VALUES (?,?,?)',
                               (name, code, now())).lastrowid
            groups[name] = gid
            stats['groups_created'] += 1
            cred_lines.append('  код группы %s: %s' % (name, code))
        teachers = {}
        for raw in data.get('teachers') or []:
            name = raw.get('full_name') if isinstance(raw, dict) else raw
            try:
                name = clean_str(name, 'ФИО', 2, 100)
            except ApiError as e:
                errors.append('преподаватель %r: %s' % (raw, e.message))
                continue
            row = conn.execute("SELECT id FROM users WHERE role='teacher' AND pylower(full_name)=?", (name.casefold(),)).fetchone()
            if row:
                teachers[name] = row['id']
                stats['teachers_skipped'] += 1
                continue
            key = new_teacher_key(conn)
            tid = conn.execute(
                'INSERT INTO users (full_name, role, access_key, must_change, active, created_at) VALUES (?,?,?,0,1,?)',
                (name, 'teacher', key, now())).lastrowid
            teachers[name] = tid
            stats['teachers_created'] += 1
            cred_lines.append('  преподаватель %s: ключ %s' % (name, fmt_key(key)))
        for raw in data.get('lectures') or []:
            if not isinstance(raw, dict):
                errors.append('лекция %r: %s' % (raw,))
                stats['lectures_skipped'] += 1
                continue
            try:
                title = clean_str(raw.get('title'), 'Название', 1, 150)
                subject = clean_str(raw.get('subject'), 'Предмет', 1, 100)
                description = clean_str(raw.get('description', ''), 'Описание', 0, 5000, multiline=True)
                teacher_name = clean_str(raw.get('teacher'), 'Преподаватель', 2, 100)
                group_names = raw.get('groups') or []
                if not isinstance(group_names, list) or not group_names:
                    raise ApiError(400, 'Выберите хотя бы одну группу')
                gids = []
                for gname in group_names:
                    gname = clean_str(gname, 'Название группы', 1, 30)
                    if gname not in groups:
                        row = conn.execute('SELECT id FROM groups WHERE pylower(name)=?', (gname.casefold(),)).fetchone()
                        if not row:
                            raise ApiError(400, 'Группы %s нет в базе и в файле импорта' % gname)
                        groups[gname] = row['id']
                    gids.append(groups[gname])
                if teacher_name not in teachers:
                    row = conn.execute("SELECT id FROM users WHERE role='teacher' AND pylower(full_name)=?", (teacher_name.casefold(),)).fetchone()
                    if not row:
                        raise ApiError(400, 'Преподавателя %s нет в базе и в файле импорта' % teacher_name)
                    teachers[teacher_name] = row['id']
                video = (None, None, None, None)
                if raw.get('video_url'):
                    try:
                        video = parse_video_url(raw['video_url'])
                    except ValueError as e:
                        raise ApiError(400, str(e))
                dup = conn.execute('SELECT 1 FROM lectures WHERE deleted_at=0 AND teacher_id=? AND pylower(title)=?', (teachers[teacher_name], title.casefold())).fetchone()
                if dup:
                    stats['lectures_skipped'] += 1
                    continue
                t = now()
                cur = conn.execute(
                    'INSERT INTO lectures (title, subject, description, teacher_id, video_provider, video_ref,'
                    ' video_extra, video_url, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)',
                    (title, subject, description, teachers[teacher_name], video[0], video[1], video[2], video[3], t, t))
                conn.executemany('INSERT INTO lecture_groups VALUES (?,?)', [(cur.lastrowid, g) for g in sorted(set(gids))])
                stats['lectures_created'] += 1
            except ApiError as e:
                errors.append('лекция %r: %s' % (raw.get('title'), e.message))
                stats['lectures_skipped'] += 1
        if stats['groups_created'] or stats['teachers_created'] or stats['lectures_created']:
            log_audit(conn, None, 'import.completed',
                      'Импорт из файла «%s»: создано групп %d, преподавателей %d, лекций %d'
                      % (Path(path).name, stats['groups_created'], stats['teachers_created'], stats['lectures_created']),
                      actor_name='Команда на сервере', actor_role='system')
    if cred_lines:
        write_credentials_file(['Импорт из %s:' % path] + cred_lines)
    for line in cred_lines:
        print(line.strip())
    for e in errors:
        print('Пропущено: %s' % e)
    print('Импорт: групп создано %d (пропущено %d), преподавателей создано %d (пропущено %d), '
          'лекций создано %d (пропущено %d)' % (stats['groups_created'], stats['groups_skipped'], stats['teachers_created'], stats['teachers_skipped'], stats['lectures_created'], stats['lectures_skipped']))
    return stats


def import_books(path):
    '''Массовый импорт книг из JSON: формат — books/books-catalog.json (список книг или объект с полем "books").

    Книги добавляются от имени администратора. Файлы через JSON не передаются — только ссылки,
    поэтому книга без ссылки пропускается: иначе студенты её не увидят (book_where).
    Повторный запуск идемпотентен: книги с теми же названием и авторами пропускаются.
    Возвращает словарь со счётчиками или None при ошибке чтения файла.
    '''
    try:
        with open(path, encoding='utf-8') as fh:
            data = json.load(fh)
    except OSError as e:
        print('Не удалось прочитать файл импорта книг: %s' % e)
        return None
    except ValueError as e:
        print('Файл импорта книг — невалидный JSON: %s' % e)
        return None
    if isinstance(data, dict):
        data = data.get('books')
    if not isinstance(data, list):
        print('Файл импорта книг: нужен список книг (или объект с полем "books")')
        return None
    stats = {'created': 0, 'skipped': 0, 'errors': 0}
    errors = []
    with db() as conn:
        admin = conn.execute("SELECT id FROM users WHERE role='admin' ORDER BY id LIMIT 1").fetchone()
        if not admin:
            print('В базе нет администратора — сначала запустите сервер (он создаст администратора)')
            return None
        for raw in data:
            if not isinstance(raw, dict):
                errors.append('книга %r: нужен объект с полями' % (raw,))
                stats['errors'] += 1
                continue
            try:
                title = clean_str(raw.get('title'), 'Название', 1, 200)
                authors = clean_str(raw.get('authors', ''), 'Авторы', 0, 200)
                category = clean_str(raw.get('category'), 'Дисциплина', 1, 100)
                publisher = clean_str(raw.get('publisher', ''), 'Издательство', 0, 100)
                description = clean_str(raw.get('description', ''), 'Описание', 0, 3000, multiline=True)
                source = clean_str(raw.get('source', ''), 'Источник', 0, 300)
                year, link = read_year(raw), read_link(raw)
                if not link:
                    raise ApiError(400, 'Нужна ссылка на книгу (файлы загружаются через портал)')
                dup = conn.execute('SELECT 1 FROM books WHERE deleted_at=0 AND pylower(title)=? AND pylower(authors)=?',
                                   (title.casefold(), authors.casefold())).fetchone()
                if dup:
                    stats['skipped'] += 1
                    continue
                t = now()
                conn.execute(
                    'INSERT INTO books (title, authors, category, year, publisher, description, source, link,'
                    ' added_by, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                    (title, authors, category, year, publisher, description, source, link, admin['id'], t, t))
                stats['created'] += 1
            except ApiError as e:
                errors.append('книга %r: %s' % (raw.get('title'), e.message))
                stats['errors'] += 1
        if stats['created']:
            log_audit(conn, None, 'books.imported',
                      'Импорт книг из файла «%s»: добавлено %d, пропущено %d'
                      % (Path(path).name, stats['created'], stats['skipped']),
                      actor_name='Команда на сервере', actor_role='system')
    for e in errors:
        print('Пропущено: %s' % e)
    print('Импорт книг: добавлено %d, пропущено %d, с ошибками %d'
          % (stats['created'], stats['skipped'], stats['errors']))
    return stats


def attach_book_files(catalog_path):
    '''Прикрепляет к книгам файлы из папки files/ рядом с JSON-каталогом: book-NN.pdf / .epub / .djvu.

    NN — номер книги в каталоге (с 1). Книга ищется по названию и авторам; книга без записи в базе
    и файл без книги пропускаются с сообщением. Повторный запуск безопасен: книги с файлом не трогаются.
    Заодно обновляет описание, ссылку и источник из каталога. Возвращает счётчики или None при ошибке.
    '''
    try:
        with open(catalog_path, encoding='utf-8') as fh:
            data = json.load(fh)
    except OSError as e:
        print('Не удалось прочитать каталог книг: %s' % e)
        return None
    except ValueError as e:
        print('Каталог книг — невалидный JSON: %s' % e)
        return None
    if isinstance(data, dict):
        data = data.get('books')
    if not isinstance(data, list):
        print('Каталог книг: нужен список книг (или объект с полем "books")')
        return None
    files_dir = Path(catalog_path).resolve().parent / 'files'
    stats = {'attached': 0, 'skipped': 0, 'missing': 0, 'errors': 0}
    errors = []
    with db() as conn:
        for idx, raw in enumerate(data, start=1):
            if not isinstance(raw, dict):
                continue
            path = None
            for ext in ('.pdf', '.epub', '.djvu'):
                for name in ('book-%02d' % idx + ext, 'book-%d' % idx + ext):
                    if (files_dir / name).is_file():
                        path = files_dir / name
                        break
                if path:
                    break
            if not path:
                stats['missing'] += 1
                continue
            try:
                title = clean_str(raw.get('title'), 'Название', 1, 200)
                authors = clean_str(raw.get('authors', ''), 'Авторы', 0, 200)
                description = clean_str(raw.get('description', ''), 'Описание', 0, 3000, multiline=True)
                source = clean_str(raw.get('source', ''), 'Источник', 0, 300)
                link = read_link(raw)
                row = conn.execute('SELECT * FROM books WHERE deleted_at=0 AND pylower(title)=? AND pylower(authors)=?',
                                   (title.casefold(), authors.casefold())).fetchone()
                if not row:
                    raise ApiError(400, 'книги нет в базе — сначала выполните --import-books')
                if row['stored_name']:
                    stats['skipped'] += 1
                    continue
                ext = path.suffix.lower()
                size = path.stat().st_size
                with open(path, 'rb') as fh:
                    head = fh.read(16)
                if ext not in BOOK_ALLOWED or not check_magic(ext, head):
                    raise ApiError(400, 'файл не похож на %s' % ext.lstrip('.').upper())
                if size > MAX_UPLOAD:
                    raise ApiError(413, 'файл больше %d МБ' % (MAX_UPLOAD // 1048576))
                orig = clean_filename(title)[:120 - len(ext)].rstrip() + ext
                stored = secrets.token_hex(16) + ext
                UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(str(path), str(UPLOAD_DIR / stored))
                try:
                    conn.execute(
                        'UPDATE books SET orig_name=?, stored_name=?, size=?, description=?, link=?, source=?,'
                        ' updated_at=?, version=version+1 WHERE id=?',
                        (orig, stored, size, description, link, source, now(), row['id']))
                    log_audit(conn, None, 'book.file_added',
                              'К книге «%s» прикреплён файл «%s»' % (row['title'], orig), 'book', row['id'],
                              actor_name='Команда на сервере', actor_role='system')
                except Exception:
                    remove_stored([stored])
                    raise
                stats['attached'] += 1
            except (ApiError, OSError) as e:
                errors.append('book-%02d (%s): %s' % (idx, raw.get('title'), getattr(e, 'message', str(e))))
                stats['errors'] += 1
    for e in errors:
        print('Пропущено: %s' % e)
    print('Файлы книг: прикреплено %d, пропущено %d (файл уже есть), без файла %d, с ошибками %d'
          % (stats['attached'], stats['skipped'], stats['missing'], stats['errors']))
    return stats


def reset_admin() -> None:
    """Аварийный вход: новый временный пароль администратору. Запускается на сервере, поэтому доступ к нему — уже доказательство прав."""
    with db() as conn:
        u = conn.execute("SELECT * FROM users WHERE role='admin' ORDER BY id LIMIT 1").fetchone()
        if not u:
            sys.exit("В базе нет администратора. Запустите сервер без --reset-admin — он создаст его сам.")
        pw = temp_password()
        conn.execute("UPDATE users SET pw_hash=?, must_change=1, active=1 WHERE id=?", (hash_password(pw), u["id"]))
        conn.execute("DELETE FROM sessions WHERE user_id=?", (u["id"],))
        log_audit(conn, None, "admin.password_reset", "Командой на сервере сброшен пароль администратора %s" % u["login"],
                  "user", u["id"], actor_name="Команда на сервере", actor_role="system")
    lines = ["Сброс пароля администратора %s:" % time.strftime("%d.%m.%Y %H:%M"),
             "  логин:  %s" % u["login"], "  пароль: %s" % pw,
             "  (пароль временный: при первом входе система попросит его сменить)"]
    write_credentials_file(lines)
    print("Пароль администратора сброшен.", flush=True)
    print("\n".join(lines[1:]), flush=True)
    print("Сохранено в %s" % CREDENTIALS_FILE, flush=True)
    print("Все прежние входы этого администратора закрыты.", flush=True)


def rotate_integration_key() -> None:
    """Новый ключ служебного API. Нужен, если ключ потерян: в базе хранится только его хэш."""
    key = secrets.token_urlsafe(24)
    with db() as conn:
        cur = conn.execute("UPDATE settings SET value=? WHERE key='api_key_hash'", (sha(key),))
        if not cur.rowcount:
            conn.execute("INSERT INTO settings VALUES ('api_key_hash', ?)", (sha(key),))
    lines = ["Новый ключ интеграции %s (заголовок X-API-Key):" % time.strftime("%d.%m.%Y %H:%M"),
             "  %s" % key, "  Прежний ключ больше не работает."]
    write_credentials_file(lines)
    print("\n".join(lines), flush=True)
    print("Сохранено в %s" % CREDENTIALS_FILE, flush=True)


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
        sys.stderr.reconfigure(errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Библиотека лекций — прототип")
    ap.add_argument("--demo", action="store_true", help="создать демо-группы, преподавателя и лекции (если база пустая)")
    ap.add_argument("--reset-admin", "--reset-admin-password", dest="reset_admin", action="store_true",
                    help="задать администратору новый временный пароль, записать его в data/credentials.txt и выйти")
    ap.add_argument("--rotate-integration-key", action="store_true",
                    help="перевыпустить ключ служебного API, записать его в data/credentials.txt и выйти")
    ap.add_argument("--backup", nargs="?", const="", metavar="ПАПКА",
                    help="сохранить резервную копию (база + файлы) в ПАПКУ (по умолчанию <данные>/backups) и выйти")
    ap.add_argument("--keep", type=int, default=14, help="сколько последних копий хранить при --backup (по умолчанию 14)")
    ap.add_argument("--import", dest="import_file", metavar="FILE",
                    help="импортировать группы, преподавателей и лекции из JSON-файла (см. import-example.json) и выйти")
    ap.add_argument("--import-books", dest="import_books_file", metavar="FILE",
                    help="импортировать книги из JSON-файла (см. books/books-catalog.json) и выйти")
    ap.add_argument("--attach-book-files", dest="attach_books_file", metavar="FILE",
                    help="прикрепить к книгам файлы из папки files/ рядом с JSON-каталогом (см. books/README.md) и выйти")
    ap.add_argument("--host", default=HOST)
    ap.add_argument("--port", type=int, default=PORT)
    args = ap.parse_args()
    if args.backup is not None:
        backup(Path(args.backup).resolve() if args.backup else DATA_DIR / "backups", args.keep)
        return
    init_db()
    if args.reset_admin:
        reset_admin()
        return
    if args.rotate_integration_key:
        rotate_integration_key()
        return
    if args.import_file:
        sys.exit(0 if import_data(args.import_file) is not None else 1)
    if args.import_books_file:
        bootstrap(False)  # книгам нужен автор — администратор; на чистой базе он создаётся здесь же
        sys.exit(0 if import_books(args.import_books_file) is not None else 1)
    if args.attach_books_file:
        sys.exit(0 if attach_book_files(args.attach_books_file) is not None else 1)
    bootstrap(args.demo)
    srv = PortalServer((args.host, args.port), Handler)
    srv.daemon_threads = True
    shown = "localhost" if args.host in ("127.0.0.1", "0.0.0.0") else args.host
    print("Портал запущен: http://%s:%d   (остановить: Ctrl+C)" % (shown, args.port), flush=True)
    if args.host == "0.0.0.0":
        ips = lan_addresses()
        for ip in ips:
            print("Для телефона в той же Wi-Fi сети: http://%s:%d" % (ip, args.port), flush=True)
        if not ips:
            print("Доступен в локальной сети по адресу компьютера, порт %d" % args.port, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлено")


if __name__ == "__main__":
    main()
