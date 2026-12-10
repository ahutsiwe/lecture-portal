"""Проверки первого запуска: первые доступы сохраняются в файл, демо-данные полные,
ключ интеграции можно перевыпустить, а пароль администратора — сбросить.

Запуск:  python3 -m unittest tests.test_first_run -v
Сервер и все файлы — во временной папке; ваши данные не затрагиваются.
"""
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER = str(ROOT / "server.py")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def clean_env(data: Path, port: int, **extra):
    """Окружение без подсказок из системы: пароль и ключ должны сгенерироваться сами."""
    e = dict(os.environ)
    for k in ("ADMIN_LOGIN", "ADMIN_PASSWORD", "INTEGRATION_API_KEY", "PORTAL_TITLE", "ORG_NAME"):
        e.pop(k, None)
    e.update({"PORT": str(port), "DATA_DIR": str(data), "HOST": "127.0.0.1", "PYTHONIOENCODING": "utf-8"})
    e.update(extra)
    return e


def run_cli(data: Path, *args):
    """Одноразовая команда (--reset-admin, --rotate-integration-key). Возвращает вывод."""
    e = clean_env(data, free_port())
    done = subprocess.run([sys.executable, SERVER, *args], env=e, cwd=str(ROOT),
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    if done.returncode != 0:
        raise AssertionError("команда %s завершилась с кодом %d:\n%s\n%s"
                             % (args, done.returncode, done.stdout, done.stderr))
    return done.stdout


class Server:
    def __init__(self, data: Path, *args):
        self.port = free_port()
        self.proc = subprocess.Popen([sys.executable, SERVER, *args], env=clean_env(data, self.port),
                                     cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=1)
                c.request("GET", "/api/health")
                if c.getresponse().status == 200:
                    c.close()
                    return
                c.close()
            except OSError:
                pass
            time.sleep(0.1)
        self.stop()
        raise RuntimeError("сервер не запустился")

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(5)


class Client:
    def __init__(self, port):
        self.port, self.cookie = port, None

    def req(self, method, path, body=None, headers=None):
        h = dict(headers or {})
        h["X-Requested-With"] = "portal"
        if self.cookie:
            h["Cookie"] = "sid=" + self.cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        payload = r.read()
        c.close()
        sc = r.getheader("Set-Cookie")
        if sc and sc.startswith("sid="):
            self.cookie = sc.split(";")[0][4:] or None
        if (r.getheader("Content-Type") or "").startswith("application/json") and payload:
            payload = json.loads(payload)
        return r.status, payload


def parse_into(text, pattern, label):
    m = re.search(pattern, text)
    if not m:
        raise AssertionError("в credentials.txt нет %s. Содержимое:\n%s" % (label, text))
    return m.group(1)


def value_after(text, marker):
    """Строка, следующая за строкой-маркером (в файле секреты идут отдельной строкой)."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if marker in line:
            for nxt in lines[i + 1:]:
                if nxt.strip():
                    return nxt.strip()
    raise AssertionError("в credentials.txt нет секции «%s». Содержимое:\n%s" % (marker, text))


class FirstRunTests(unittest.TestCase):
    def setUp(self):
        self.data = Path(tempfile.mkdtemp(prefix="portal-first-"))
        self.servers = []

    def tearDown(self):
        for s in self.servers:
            s.stop()
        shutil.rmtree(self.data, ignore_errors=True)

    def start(self, *args):
        srv = Server(self.data, *args)
        self.servers.append(srv)
        return srv

    def credentials(self):
        path = self.data / "credentials.txt"
        self.assertTrue(path.is_file(), "credentials.txt не создан — первые доступы потеряны")
        return path.read_text(encoding="utf-8")

    def test_first_run_saves_secrets_and_full_demo(self):
        srv = self.start("--demo")
        creds = self.credentials()

        # Пароль администратора и ключ интеграции хранятся только как хэши — их спасёт только файл.
        admin_pw = parse_into(creds, r"пароль:\s+(\S+)", "пароль администратора")
        api_key = value_after(creds, "X-API-Key")
        code_a = parse_into(creds, r"код группы 383 ИБ:\s*(\d{6})", "код группы 383 ИБ")
        code_b = parse_into(creds, r"код группы 381 П:\s*(\d{6})", "код группы 381 П")
        teacher_key = parse_into(creds, r"Иванова А\.П\.:\s*ключ\s+([A-Z0-9]{4}-[A-Z0-9]{4})",
                                 "ключ демо-преподавателя")

        admin = Client(srv.port)
        status, body = admin.req("POST", "/api/login/admin", {"login": "admin", "password": admin_pw})
        self.assertEqual(status, 200, body)
        self.assertTrue(body["must_change"], "временный пароль должен требовать смены")

        # Демо-лекции: обе группы видят весь набор, у двух лекций есть встроенное видео.
        for code in (code_a, code_b):
            student = Client(srv.port)
            status, body = student.req("POST", "/api/login/student", {"code": code})
            self.assertEqual(status, 200, body)
            status, page = student.req("GET", "/api/lectures")
            self.assertEqual(status, 200, page)
            self.assertEqual(len(page["lectures"]), 3, "группа %s видит не все демо-лекции" % body["group"]["name"])
            videos = [l["video"] for l in page["lectures"] if l["video"]]
            self.assertEqual(len(videos), 2, "ожидались две лекции со ссылкой на видео")
            for v in videos:
                self.assertTrue(v["embed_url"].startswith("https://rutube.ru/play/embed/"), v)
                self.assertTrue(v["source_url"].startswith("https://rutube.ru/video/"), v)

        # Ключ из файла действительно работает.
        query = "?" + urllib.parse.urlencode({"group": "383 ИБ", "subject": "МДК.01.02 Базы данных"})
        anon = Client(srv.port)
        status, body = anon.req("GET", "/api/integration/lectures" + query, headers={"X-API-Key": api_key})
        self.assertEqual(status, 200, body)
        self.assertEqual(len(body["lectures"]), 2, body)

        # И ключ преподавателя тоже.
        teacher = Client(srv.port)
        status, body = teacher.req("POST", "/api/login/teacher", {"key": teacher_key})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["role"], "teacher")

    def test_rotate_integration_key_replaces_old_one(self):
        srv = self.start()
        old_key = value_after(self.credentials(), "X-API-Key")
        srv.stop()
        self.servers.remove(srv)

        run_cli(self.data, "--rotate-integration-key")
        new_key = value_after(self.credentials(), "Новый ключ интеграции")
        self.assertNotEqual(old_key, new_key)

        srv = self.start()
        query = "/api/integration/lectures?group=383%20%D0%98%D0%91"
        anon = Client(srv.port)
        self.assertEqual(anon.req("GET", query, headers={"X-API-Key": old_key})[0], 401,
                         "старый ключ должен перестать работать")
        self.assertEqual(anon.req("GET", query, headers={"X-API-Key": new_key})[0], 200,
                         "новый ключ из files/credentials.txt должен работать")

    def test_reset_admin_writes_password_to_file(self):
        srv = self.start()
        first_pw = parse_into(self.credentials(), r"пароль:\s+(\S+)", "пароль администратора")
        srv.stop()
        self.servers.remove(srv)

        run_cli(self.data, "--reset-admin")
        text = self.credentials()
        reset_at = text.index("Сброс пароля администратора")
        new_pw = parse_into(text[reset_at:], r"пароль:\s+(\S+)", "новый пароль администратора")
        self.assertNotEqual(first_pw, new_pw)

        srv = self.start()
        admin = Client(srv.port)
        status, body = admin.req("POST", "/api/login/admin", {"login": "admin", "password": new_pw})
        self.assertEqual(status, 200, body)
        self.assertTrue(body["must_change"])

    def test_admin_can_rotate_key_from_panel(self):
        srv = self.start()
        text = self.credentials()
        admin_pw = parse_into(text, r"пароль:\s+(\S+)", "пароль администратора")
        admin = Client(srv.port)
        status, body = admin.req("POST", "/api/login/admin", {"login": "admin", "password": admin_pw})
        self.assertEqual(status, 200, body)
        status, body = admin.req("POST", "/api/password", {"old": admin_pw, "new": "NewAdminPass-456"})
        self.assertEqual(status, 200, body)

        status, body = admin.req("POST", "/api/admin/integration-key")
        self.assertEqual(status, 200, body)
        new_key = body["api_key"]
        self.assertIn(new_key, self.credentials(), "ключ из админки должен попасть в credentials.txt")
        anon = Client(srv.port)
        self.assertEqual(anon.req("GET", "/api/integration/lectures?group=383%20%D0%98%D0%91",
                                  headers={"X-API-Key": new_key})[0], 200)

    def test_second_start_does_not_duplicate_demo(self):
        srv = self.start("--demo")
        srv.stop()
        self.servers.remove(srv)

        srv = self.start("--demo")
        # Повторный запуск с --demo ничего не добавляет и не создаёт новых доступов.
        self.assertEqual(self.credentials().count("Создан администратор"), 1)
        reporter = Client(srv.port)
        admin_pw = parse_into(self.credentials(), r"пароль:\s+(\S+)", "пароль администратора")
        status, body = reporter.req("POST", "/api/login/admin", {"login": "admin", "password": admin_pw})
        self.assertEqual(status, 200, body)
        status, body = reporter.req("POST", "/api/password", {"old": admin_pw, "new": "NewAdminPass-456"})
        self.assertEqual(status, 200, body)
        status, body = reporter.req("GET", "/api/groups")
        self.assertEqual([g["name"] for g in body["groups"]], ["381 П", "383 ИБ"])


    def test_lan_addresses_do_not_include_loopback(self):
        sys.path.insert(0, str(ROOT))
        import server  # модуль не запускает сервер: только читает настройки
        ips = server.lan_addresses()
        self.assertIsInstance(ips, list)
        for ip in ips:
            self.assertFalse(ip.startswith("127."), "в подсказке для телефона не должно быть localhost")

    def test_client_disconnect_is_not_logged_as_server_error(self):
        """Телефон уснул и оборвал соединение — это не ошибка сервера, трассировки в логе быть не должно."""
        import contextlib
        import io
        sys.path.insert(0, str(ROOT))
        import server
        srv = object.__new__(server.PortalServer)   # без привязки порта: проверяем только обработчик
        log = io.StringIO()
        with contextlib.redirect_stderr(log):
            try:
                raise ConnectionResetError(10054, "обрыв соединения")
            except ConnectionResetError:
                srv.handle_error(None, ("127.0.0.1", 12345))
        self.assertEqual(log.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
