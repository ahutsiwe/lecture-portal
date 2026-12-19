"""Автотесты API и безопасности. Запуск:  python3 -m unittest discover -s tests -v
Сервер поднимается во временной папке, ваши данные не затрагиваются."""
import http.client
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ADMIN_PW = "AdminPass-123"
API_KEY = "test-integration-key-123"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    def __init__(self, **env):
        self.port = free_port()
        self.data = Path(tempfile.mkdtemp(prefix="portal-test-"))
        e = dict(os.environ, PORT=str(self.port), DATA_DIR=str(self.data), ADMIN_PASSWORD=ADMIN_PW,
                 INTEGRATION_API_KEY=API_KEY, MAX_UPLOAD_MB="1", HOST="127.0.0.1")
        e.update(env)
        self.proc = subprocess.Popen([sys.executable, str(ROOT / "server.py")], env=e, cwd=str(ROOT),
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=1)
                c.request("GET", "/api/health")
                if c.getresponse().status == 200:
                    return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("сервер не запустился")

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        shutil.rmtree(self.data, ignore_errors=True)


class Resp:
    def __init__(self, status, data, headers):
        self.status, self.data, self.headers = status, data, headers

    def __getitem__(self, k):
        return self.data[k]


class Client:
    def __init__(self, port):
        self.port, self.cookie = port, None

    def req(self, method, path, body=None, raw=None, headers=None, csrf=True):
        h = dict(headers or {})
        if csrf:
            h["X-Requested-With"] = "portal"
        if self.cookie:
            h["Cookie"] = "sid=" + self.cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        elif raw is not None:
            data = raw
            h.setdefault("Content-Type", "application/octet-stream")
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
        return Resp(r.status, payload, r)

    get = lambda self, p, **k: self.req("GET", p, **k)
    post = lambda self, p, body=None, **k: self.req("POST", p, body if body is not None else None, **k)

    def upload(self, lid, name, content, **kw):
        from urllib.parse import quote
        return self.req("POST", "/api/lectures/%d/files" % lid, raw=content,
                        headers={"X-Filename": quote(name)}, **kw)


PDF = b"%PDF-1.4\n1 0 obj\n<< >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"
MP4 = b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 400  # ~100 КБ


class PortalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = Server()
        cls.port = cls.srv.port
        cls.admin = Client(cls.port)
        r = cls.admin.post("/api/login/admin", {"login": "admin", "password": ADMIN_PW})
        assert r.status == 200 and r["role"] == "admin" and r["must_change"] is False, r.data
        cls.ga = cls.admin.post("/api/admin/groups", {"name": "383 ИБ"})["group"]
        cls.gb = cls.admin.post("/api/admin/groups", {"name": "381 П"})["group"]
        cls.t1 = cls.make_teacher("Иванова А.П.")
        cls.t2 = cls.make_teacher("Петров С.Н.")
        r = cls.t1.post("/api/lectures", {
            "title": "Реляционная модель данных", "subject": "МДК.01.02 Базы данных",
            "description": "Таблицы и ключи", "group_ids": [cls.ga["id"]],
            "video_url": "https://rutube.ru/video/%s/" % ("a1" * 16)})
        assert r.status == 201, r.data
        cls.lid = r["lecture"]["id"]
        cls.pdf_id = cls.t1.upload(cls.lid, "Конспект.pdf", PDF)["file"]["id"]
        cls.mp4_id = cls.t1.upload(cls.lid, "video.mp4", MP4)["file"]["id"]
        cls.sa = Client(cls.port)
        assert cls.sa.post("/api/login/student", {"code": cls.ga["code"]}).status == 200
        cls.sb = Client(cls.port)
        assert cls.sb.post("/api/login/student", {"code": cls.gb["code"]}).status == 200

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()

    @classmethod
    def make_teacher(cls, name):
        r = cls.admin.post("/api/admin/users", {"full_name": name})
        assert r.status == 201, r.data
        c = Client(cls.port)
        assert c.post("/api/login/teacher", {"key": r["user"]["key"]})["role"] == "teacher"
        c.key, c.uid = r["user"]["key"], r["user"]["id"]
        return c

    # ---------- базовое
    def test_config_and_health(self):
        c = Client(self.port)
        self.assertEqual(c.get("/api/health")["ok"], True)
        cfg = c.get("/api/config")
        self.assertIn(".pdf", cfg["allowed_extensions"])
        self.assertNotIn(".exe", cfg["allowed_extensions"])

    def test_login_required(self):
        c = Client(self.port)
        self.assertEqual(c.get("/api/lectures").status, 401)
        self.assertEqual(c.get("/api/lectures/%d" % self.lid).status, 401)
        self.assertEqual(c.get("/files/%d" % self.pdf_id).status, 401)
        self.assertEqual(c.get("/api/groups").status, 401)

    def test_security_headers_and_cookie_flags(self):
        r = Client(self.port).get("/")
        self.assertEqual(r.status, 200)
        csp = r.headers.getheader("Content-Security-Policy") if hasattr(r.headers, "getheader") else r.headers.get("Content-Security-Policy")
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertEqual(r.headers.getheader("X-Content-Type-Options"), "nosniff")
        self.assertEqual(r.headers.getheader("X-Frame-Options"), "DENY")
        c = Client(self.port)
        conn = http.client.HTTPConnection("127.0.0.1", self.port)
        conn.request("POST", "/api/login/student", json.dumps({"code": self.ga["code"]}),
                     {"Content-Type": "application/json", "X-Requested-With": "portal"})
        cookie = conn.getresponse().getheader("Set-Cookie")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)

    def test_csrf_protection(self):
        c = Client(self.port)
        r = c.req("POST", "/api/login/student", {"code": self.ga["code"]}, csrf=False)
        self.assertEqual(r.status, 403)
        r = c.req("POST", "/api/login/student", {"code": self.ga["code"]}, headers={"Origin": "https://evil.example"})
        self.assertEqual(r.status, 403)
        r = c.req("POST", "/api/login/student", {"code": self.ga["code"]},
                  headers={"Origin": "http://127.0.0.1:%d" % self.port})
        self.assertEqual(r.status, 200)
        r = Client(self.port).req("POST", "/api/login/student", raw=b'{"code":"123456"}',
                                  headers={"Content-Type": "text/plain"})
        self.assertEqual(r.status, 415)  # «простой» form/text-запрос с другого сайта не пройдёт

    # ---------- роли и доступ
    def test_student_sees_only_own_group(self):
        la = self.sa.get("/api/lectures")["lectures"]
        self.assertEqual([l["id"] for l in la], [self.lid])
        self.assertNotIn("groups", la[0])  # студентам список групп не раскрываем
        self.assertEqual(self.sb.get("/api/lectures")["lectures"], [])
        self.assertEqual(self.sb.get("/api/lectures/%d" % self.lid).status, 404)
        self.assertEqual(self.sb.get("/files/%d" % self.pdf_id).status, 404)
        self.assertEqual(self.sa.get("/files/%d" % self.pdf_id).status, 200)

    def test_teacher_isolation(self):
        self.assertEqual(self.t2.get("/api/lectures")["lectures"], [])
        self.assertEqual(self.t2.get("/api/lectures/%d" % self.lid).status, 404)
        self.assertEqual(self.t2.req("PUT", "/api/lectures/%d" % self.lid, {"title": "взлом"}).status, 404)
        self.assertEqual(self.t2.req("DELETE", "/api/lectures/%d" % self.lid).status, 404)
        self.assertEqual(self.t2.upload(self.lid, "x.pdf", PDF).status, 404)
        self.assertEqual(self.t2.req("DELETE", "/api/files/%d" % self.pdf_id).status, 404)
        self.assertEqual(self.t2.get("/files/%d" % self.pdf_id).status, 404)
        self.assertEqual(len(self.admin.get("/api/lectures")["lectures"]), 1)  # админ видит всё

    def test_privilege_checks(self):
        for who in (self.sa, self.t1):
            self.assertEqual(who.get("/api/admin/users").status, 403)
            self.assertEqual(who.post("/api/admin/groups", {"name": "x"}).status, 403)
        self.assertEqual(self.sa.post("/api/lectures", {"title": "a", "subject": "b", "group_ids": [self.ga["id"]]}).status, 403)
        self.assertEqual(self.sa.get("/api/groups").status, 403)
        self.assertNotIn("code", self.t1.get("/api/groups")["groups"][0])  # коды групп видит только админ

    def test_teacher_key_format_and_login_variants(self):
        k = self.t1.key
        self.assertRegex(k, r"^[A-HJKMNP-Z2-9]{4}-[A-HJKMNP-Z2-9]{4}$")
        for variant in (k, k.lower(), k.replace("-", ""), k.replace("-", " ").lower(), " " + k + " "):
            r = Client(self.port).post("/api/login/teacher", {"key": variant})
            self.assertEqual((r.status, r["role"]), (200, "teacher"), variant)
        self.assertEqual(Client(self.port).post("/api/login/teacher", {"key": "ABCD-EFGH"}).status, 401)
        for bad in ("", "123", "К7М2-9QXA", k + "X", "K7M2-9QX!", None):
            self.assertEqual(Client(self.port).post("/api/login/teacher", {"key": bad}).status, 400, repr(bad))
        self.assertEqual(Client(self.port).post("/api/login/teacher", {"key": 12345678}).status, 401)  # формат верный, ключ — нет

    def test_teacher_has_no_password_and_old_endpoint_is_gone(self):
        self.assertEqual(self.t1.post("/api/password", {"old": "x" * 8, "new": "y" * 9}).status, 400)
        self.assertEqual(Client(self.port).post("/api/login/staff", {"login": "a", "password": "b"}).status, 404)
        # ключ преподавателя не работает как пароль администратора и наоборот
        self.assertEqual(Client(self.port).post("/api/login/admin", {"login": "admin", "password": self.t1.key}).status, 401)
        self.assertEqual(Client(self.port).post("/api/login/teacher", {"key": ADMIN_PW}).status, 400)

    def test_teacher_key_visible_only_to_admin(self):
        users = self.admin.get("/api/admin/users")["users"]
        mine = [u for u in users if u["id"] == self.t1.uid][0]
        self.assertEqual(mine["key"], self.t1.key)
        self.assertTrue(all(u["role"] == "teacher" for u in users))  # админ в списке преподавателей не показывается
        self.assertEqual(self.t1.get("/api/admin/users").status, 403)
        self.assertNotIn(self.t1.key, json.dumps(self.t1.get("/api/me").data))
        self.assertNotIn(self.t1.key, json.dumps(self.t2.get("/api/groups").data))
        self.assertEqual(self.sa.get("/api/admin/users").status, 403)

    def test_duplicate_teacher_name_rejected(self):
        self.assertEqual(self.admin.post("/api/admin/users", {"full_name": "иванова а.п."}).status, 409)
        self.assertEqual(self.admin.post("/api/admin/users", {"full_name": "x"}).status, 400)

    def test_regenerated_teacher_key(self):
        t = self.make_teacher("Сидоров Н.Н.")
        old = t.key
        r = self.admin.post("/api/admin/users/%d/key" % t.uid)
        new = r["user"]["key"]
        self.assertNotEqual(new, old)
        self.assertEqual(t.get("/api/lectures").status, 401)  # сессия по старому ключу закрыта
        self.assertEqual(Client(self.port).post("/api/login/teacher", {"key": old}).status, 401)
        self.assertEqual(Client(self.port).post("/api/login/teacher", {"key": new}).status, 200)
        self.assertEqual(self.t1.post("/api/admin/users/%d/key" % t.uid).status, 403)
        self.assertEqual(self.admin.post("/api/admin/users/999999/key").status, 404)

    def test_disabled_user_loses_access(self):
        t = self.make_teacher("Уволенный У.У.")
        self.assertEqual(t.get("/api/lectures").status, 200)
        self.assertEqual(self.admin.req("PUT", "/api/admin/users/%d" % t.uid, {"active": False}).status, 200)
        self.assertEqual(t.get("/api/lectures").status, 401)
        self.assertEqual(Client(self.port).post("/api/login/teacher", {"key": t.key}).status, 401)
        self.assertEqual(self.admin.req("PUT", "/api/admin/users/%d" % t.uid, {"active": True}).status, 200)
        self.assertEqual(Client(self.port).post("/api/login/teacher", {"key": t.key}).status, 200)
        admin_id = self.admin.get("/api/me")["user"]["id"]
        self.assertEqual(self.admin.req("PUT", "/api/admin/users/%d" % admin_id, {"active": False}).status, 400)  # себя отключить нельзя

    def test_regenerated_code_logs_students_out(self):
        g = self.admin.post("/api/admin/groups", {"name": "999 ТЕСТ"})["group"]
        s = Client(self.port)
        self.assertEqual(s.post("/api/login/student", {"code": g["code"]}).status, 200)
        self.assertEqual(s.get("/api/lectures").status, 200)
        new = self.admin.post("/api/admin/groups/%d/code" % g["id"])["group"]["code"]
        self.assertNotEqual(new, g["code"])
        self.assertEqual(s.get("/api/lectures").status, 401)
        self.assertEqual(s.post("/api/login/student", {"code": new}).status, 200)

    def test_audit_log_is_admin_only(self):
        self.assertEqual(Client(self.port).get("/api/admin/audit").status, 401)
        self.assertEqual(self.sa.get("/api/admin/audit").status, 403)
        self.assertEqual(self.t1.get("/api/admin/audit").status, 403)
        r = self.admin.get("/api/admin/audit")
        self.assertEqual(r.status, 200)
        self.assertIn("entries", r.data)
        self.assertEqual(self.admin.get("/api/admin/audit?limit=abc").status, 400)
        self.assertEqual(len(self.admin.get("/api/admin/audit?limit=1")["entries"]), 1)
        self.assertEqual(len(self.admin.get("/api/admin/audit?limit=99999")["entries"]) <= 500, True)

    def test_audit_log_records_actions_without_secrets(self):
        t = self.make_teacher("Журналов Ж.Ж.")
        old_key = t.key
        g = self.admin.post("/api/admin/groups", {"name": "777 ЖУР"})["group"]
        old_code = g["code"]
        r = self.admin.post("/api/admin/users/%d/key" % t.uid)
        new_key = r["user"]["key"]
        self.admin.post("/api/admin/groups/%d/code" % g["id"])
        self.admin.req("PUT", "/api/admin/users/%d" % t.uid, {"active": False})
        self.admin.req("PUT", "/api/admin/users/%d" % t.uid, {"active": True})
        lec = self.t1.post("/api/lectures", {"title": "Журнальная лекция", "subject": "s", "group_ids": [self.ga["id"]]})["lecture"]
        fid = self.t1.upload(lec["id"], "журнал.pdf", PDF)["file"]["id"]
        self.t1.req("DELETE", "/api/files/%d" % fid)
        self.admin.req("DELETE", "/api/lectures/%d" % lec["id"])
        self.admin.req("DELETE", "/api/admin/groups/%d" % g["id"])
        entries = self.admin.get("/api/admin/audit?limit=500")["entries"]
        actions = [e["action"] for e in entries]
        for want in ("teacher.created", "teacher.key_regenerated", "teacher.disabled", "teacher.enabled",
                     "group.created", "group.code_regenerated", "group.deleted",
                     "lecture.created", "lecture.file_added", "lecture.file_deleted", "lecture.deleted"):
            self.assertIn(want, actions, want)
        by_action = {}
        for e in entries:
            by_action.setdefault(e["action"], e)
        self.assertIn("Журналов", by_action["teacher.key_regenerated"]["details"])
        self.assertEqual(by_action["teacher.key_regenerated"]["actor"]["role"], "admin")
        self.assertEqual(by_action["lecture.created"]["actor"]["name"], "Иванова А.П.")
        self.assertEqual(by_action["lecture.created"]["actor"]["role"], "teacher")
        self.assertIn("Журнальная лекция", by_action["lecture.deleted"]["details"])
        blob = json.dumps(entries, ensure_ascii=False)
        for secret in (old_key.replace("-", ""), new_key, new_key.replace("-", ""), old_code, ADMIN_PW):
            self.assertNotIn(secret, blob)
        ids = [e["id"] for e in entries]
        self.assertEqual(ids, sorted(ids, reverse=True))  # новые записи сверху

    def test_logins_are_logged_without_secrets(self):
        t = self.make_teacher("Входов В.В.")
        key = t.key
        s = Client(self.port)
        self.assertEqual(s.post("/api/login/student", {"code": self.gb["code"]}).status, 200)
        entries = self.admin.get("/api/admin/audit?limit=500")["entries"]
        actions = [e["action"] for e in entries]
        for want in ("admin.login", "teacher.login", "student.login"):
            self.assertIn(want, actions, want)
        teacher = next(e for e in entries if e["action"] == "teacher.login" and "Входов" in e["details"])
        self.assertEqual(teacher["actor"]["role"], "teacher")
        self.assertIn("Входов", teacher["actor"]["name"])
        student = next(e for e in entries if e["action"] == "student.login" and "381 П" in e["details"])
        self.assertEqual(student["actor"]["role"], "student")
        blob = json.dumps(entries, ensure_ascii=False)
        for secret in (key, key.replace("-", ""), ADMIN_PW, self.gb["code"]):
            self.assertNotIn(secret, blob)

    def test_failed_admin_login_is_logged_without_password(self):
        bad = "WrongPass-987"
        r = Client(self.port).post("/api/login/admin", {"login": "admin", "password": bad})
        self.assertEqual(r.status, 401)
        entries = self.admin.get("/api/admin/audit?limit=500")["entries"]
        failed = next(e for e in entries if e["action"] == "admin.login_failed")
        self.assertEqual(failed["actor"]["role"], "admin")
        self.assertIn("admin", failed["details"])
        self.assertNotIn(bad, json.dumps(entries, ensure_ascii=False))

    def test_stats_is_admin_only_and_has_counts(self):
        self.assertEqual(Client(self.port).get("/api/admin/stats").status, 401)
        self.assertEqual(self.sa.get("/api/admin/stats").status, 403)
        self.assertEqual(self.t1.get("/api/admin/stats").status, 403)
        r = self.admin.get("/api/admin/stats")
        self.assertEqual(r.status, 200)
        s = r.data
        self.assertGreaterEqual(s["groups"], 2)
        self.assertGreaterEqual(s["teachers"]["total"], 2)
        self.assertGreaterEqual(s["teachers"]["active"], 2)
        self.assertGreaterEqual(s["lectures"]["total"], 1)
        self.assertGreaterEqual(s["files"]["total"], 2)
        self.assertGreaterEqual(s["files"]["bytes"], len(PDF) + len(MP4))
        for role in ("admin", "teacher", "student"):
            self.assertIn(role, s["logins"]["total"])
            self.assertIn(role, s["logins"]["week"])
            self.assertGreaterEqual(s["logins"]["total"][role], 1)
        self.assertEqual(set(s["logins"]["periods"]), {"7", "14", "30"})
        self.assertEqual(s["logins"]["week"], s["logins"]["periods"]["7"])
        for role in ("admin", "teacher", "student"):
            self.assertLessEqual(s["logins"]["periods"]["7"][role], s["logins"]["periods"]["14"][role])
            self.assertLessEqual(s["logins"]["periods"]["14"][role], s["logins"]["periods"]["30"][role])
            self.assertLessEqual(s["logins"]["periods"]["30"][role], s["logins"]["total"][role])
        self.assertEqual(set(s["added"]["periods"]), {"7", "14", "30"})
        legacy_added = {
            "lectures": s["lectures"]["new_7d"],
            "books": s["books"]["new_7d"],
            "groups": s["new_7d"]["groups"],
            "teachers": s["new_7d"]["teachers"],
        }
        for kind, legacy_value in legacy_added.items():
            self.assertEqual(s["added"]["periods"]["7"][kind], legacy_value, kind)
            self.assertLessEqual(s["added"]["periods"]["7"][kind], s["added"]["periods"]["14"][kind])
            self.assertLessEqual(s["added"]["periods"]["14"][kind], s["added"]["periods"]["30"][kind])
        self.assertIsInstance(s["top_lectures"], list)
        self.assertIsInstance(s["top_subjects"], list)
        self.assertIsInstance(s["recent_logins"], list)
        self.assertGreaterEqual(s["audit"], 1)

    def test_stats_login_periods_count_only_logins_inside_period(self):
        srv = Server()
        try:
            admin = Client(srv.port)
            self.assertEqual(admin.post("/api/login/admin", {"login": "admin", "password": ADMIN_PW}).status, 200)
            before = admin.get("/api/admin/stats")["logins"]
            now = int(time.time())
            entries = [
                ("student.login", now - 6 * 86400),
                ("student.login", now - 10 * 86400),
                ("teacher.login", now - 20 * 86400),
                ("admin.login", now - 40 * 86400),
                ("student.login_failed", now - 86400),
            ]
            conn = sqlite3.connect(str(srv.data / "portal.db"))
            try:
                conn.executemany(
                    "INSERT INTO audit_log (actor_name, actor_role, action, details, created_at) VALUES (?, ?, ?, ?, ?)",
                    [("Тест", action.split(".")[0], action, "Тестовая запись", created_at)
                     for action, created_at in entries])
                conn.commit()
            finally:
                conn.close()
            after = admin.get("/api/admin/stats")["logins"]
            expected = {
                "7": {"admin": 0, "teacher": 0, "student": 1},
                "14": {"admin": 0, "teacher": 0, "student": 2},
                "30": {"admin": 0, "teacher": 1, "student": 2},
            }
            for days, roles in expected.items():
                for role, delta in roles.items():
                    self.assertEqual(after["periods"][days][role] - before["periods"][days][role], delta,
                                     "%s дней, %s" % (days, role))
            self.assertEqual(after["week"], after["periods"]["7"])
            for role, delta in {"admin": 1, "teacher": 1, "student": 2}.items():
                self.assertEqual(after["total"][role] - before["total"][role], delta, role)
        finally:
            srv.stop()

    def test_stats_added_periods_count_only_created_inside_period(self):
        srv = Server()
        try:
            admin = Client(srv.port)
            self.assertEqual(admin.post("/api/login/admin", {"login": "admin", "password": ADMIN_PW}).status, 200)
            before = admin.get("/api/admin/stats")
            group = admin.post("/api/admin/groups", {"name": "ПЕРИОД ТЕСТ"})["group"]
            teacher_user = admin.post("/api/admin/users", {"full_name": "Периодова П.П."})["user"]
            teacher = Client(srv.port)
            self.assertEqual(teacher.post("/api/login/teacher", {"key": teacher_user["key"]}).status, 200)
            lecture = teacher.post("/api/lectures", {
                "title": "Лекция для периода", "subject": "Тест", "group_ids": [group["id"]],
            })["lecture"]
            book = teacher.post("/api/books", {
                "title": "Книга для периода", "category": "Тест", "link": "https://example.org/period",
            })["book"]
            now = int(time.time())
            conn = sqlite3.connect(str(srv.data / "portal.db"))
            try:
                conn.execute("UPDATE lectures SET created_at=? WHERE id=?", (now - 6 * 86400, lecture["id"]))
                conn.execute("UPDATE books SET created_at=? WHERE id=?", (now - 10 * 86400, book["id"]))
                conn.execute("UPDATE groups SET created_at=? WHERE id=?", (now - 20 * 86400, group["id"]))
                conn.execute("UPDATE users SET created_at=? WHERE id=?", (now - 40 * 86400, teacher_user["id"]))
                conn.commit()
            finally:
                conn.close()
            after = admin.get("/api/admin/stats")
            expected = {
                "7": {"lectures": 1, "books": 0, "groups": 0, "teachers": 0},
                "14": {"lectures": 1, "books": 1, "groups": 0, "teachers": 0},
                "30": {"lectures": 1, "books": 1, "groups": 1, "teachers": 0},
            }
            for days, kinds in expected.items():
                for kind, delta in kinds.items():
                    self.assertEqual(
                        after["added"]["periods"][days][kind] - before["added"]["periods"][days][kind],
                        delta, "%s дней, %s" % (days, kind))
            self.assertEqual(after["lectures"]["new_7d"] - before["lectures"]["new_7d"], 1)
            self.assertEqual(after["books"]["new_7d"] - before["books"]["new_7d"], 0)
            self.assertEqual(after["new_7d"]["groups"] - before["new_7d"]["groups"], 0)
            self.assertEqual(after["new_7d"]["teachers"] - before["new_7d"]["teachers"], 0)
        finally:
            srv.stop()

    def test_pinned_lecture_and_book_sort_first(self):
        from urllib.parse import quote
        g = self.admin.post("/api/admin/groups", {"name": "PIN ТЕСТ"})["group"]
        t = self.make_teacher("Закреплённый З.З.")
        s = Client(self.port)
        self.assertEqual(s.post("/api/login/student", {"code": g["code"]}).status, 200)
        lecture_ids, book_ids = [], []
        try:
            bad = t.post("/api/lectures", {"title": "Плохая", "subject": "s", "group_ids": [g["id"]], "pinned": "yes"})
            self.assertEqual(bad.status, 400)
            pinned = t.post("/api/lectures", {"title": "Старая важная", "subject": "s",
                                              "group_ids": [g["id"]], "pinned": True})["lecture"]
            regular = t.post("/api/lectures", {"title": "Новая обычная", "subject": "s",
                                               "group_ids": [g["id"]]})["lecture"]
            lecture_ids += [pinned["id"], regular["id"]]
            self.assertTrue(pinned["pinned"])
            self.assertFalse(regular["pinned"])
            titles = lambda: [l["title"] for l in s.get("/api/lectures")["lectures"]]
            self.assertEqual(titles(), ["Старая важная", "Новая обычная"])
            self.assertEqual(t.req("PUT", "/api/lectures/%d" % pinned["id"], {"pinned": False}).status, 200)
            self.assertEqual(titles(), ["Новая обычная", "Старая важная"])
            self.assertEqual(t.req("PUT", "/api/lectures/%d" % pinned["id"], {"pinned": True}).status, 200)
            self.assertEqual(titles(), ["Старая важная", "Новая обычная"])

            category = "PIN Категория"
            pinned_book = t.post("/api/books", {"title": "Старая важная книга", "category": category,
                                                "link": "https://example.org/pinned", "pinned": True})["book"]
            regular_book = t.post("/api/books", {"title": "Новая обычная книга", "category": category,
                                                 "link": "https://example.org/regular"})["book"]
            book_ids += [pinned_book["id"], regular_book["id"]]
            self.assertTrue(pinned_book["pinned"])
            self.assertFalse(regular_book["pinned"])
            book_titles = lambda: [b["title"] for b in s.get("/api/books?category=" + quote(category))["books"]]
            self.assertEqual(book_titles(), ["Старая важная книга", "Новая обычная книга"])
            self.assertEqual(t.req("PUT", "/api/books/%d" % pinned_book["id"], {"pinned": False}).status, 200)
            self.assertEqual(book_titles(), ["Новая обычная книга", "Старая важная книга"])
        finally:
            for bid in book_ids:
                t.req("DELETE", "/api/books/%d" % bid)
            for lid in lecture_ids:
                t.req("DELETE", "/api/lectures/%d" % lid)
            self.admin.req("DELETE", "/api/admin/groups/%d" % g["id"])
            self.admin.req("DELETE", "/api/admin/users/%d" % t.uid)

    def test_download_counters_only_count_explicit_downloads(self):
        before = self.admin.get("/api/admin/stats")["downloads"]
        bid = None
        try:
            self.assertEqual(self.sa.get("/files/%d" % self.pdf_id).status, 200)  # чтение в браузере
            self.assertEqual(self.sa.req("GET", "/files/%d?download=1" % self.pdf_id,
                                         headers={"Range": "bytes=1-3"}).status, 206)  # докачка не с начала
            self.assertEqual(self.sa.req("HEAD", "/files/%d?download=1" % self.pdf_id).status, 200)
            self.assertEqual(self.sa.get("/files/%d?download=1" % self.pdf_id).status, 200)

            book = self.t1.post("/api/books", {"title": "Книга для счётчика скачиваний",
                                               "category": "Счётчики"})["book"]
            bid = book["id"]
            from urllib.parse import quote
            self.assertEqual(self.t1.req("POST", "/api/books/%d/file" % bid, raw=PDF,
                                         headers={"X-Filename": quote("счётчик.pdf")}).status, 201)
            self.assertEqual(self.sa.get("/files/book/%d" % bid).status, 200)
            self.assertEqual(self.sa.req("GET", "/files/book/%d?download=1" % bid,
                                         headers={"Range": "bytes=1-3"}).status, 206)
            self.assertEqual(self.sa.req("HEAD", "/files/book/%d?download=1" % bid).status, 200)
            self.assertEqual(self.sa.get("/files/book/%d?download=1" % bid).status, 200)

            after = self.admin.get("/api/admin/stats")["downloads"]
            self.assertEqual(after["lecture_files"], before["lecture_files"] + 1)
            self.assertEqual(after["books"], before["books"] + 1)
            self.assertEqual(after["total"], before["total"] + 2)
        finally:
            if bid is not None:
                self.t1.req("DELETE", "/api/books/%d" % bid)

    def test_audit_filters_and_csv_export(self):
        from urllib.parse import quote
        self.assertEqual(Client(self.port).get("/api/admin/audit.csv").status, 401)
        self.assertEqual(self.sa.get("/api/admin/audit.csv").status, 403)
        self.assertEqual(self.t1.get("/api/admin/audit.csv").status, 403)

        r = self.admin.get("/api/admin/audit?action=lecture.created&actor=" + quote("иванова"))
        self.assertEqual(r.status, 200, r.data)
        self.assertTrue(r["entries"])
        self.assertTrue(all(e["action"] == "lecture.created" for e in r["entries"]))
        self.assertTrue(all("Иванова" in e["actor"]["name"] for e in r["entries"]))
        self.assertGreaterEqual(r["total"], len(r["entries"]))
        self.assertIn("lecture.created", r["actions"])
        empty = self.admin.get("/api/admin/audit?actor=" + quote("%"))
        self.assertEqual((empty["total"], empty["entries"]), (0, []))  # % ищется как символ, а не как шаблон

        csv_r = self.admin.get("/api/admin/audit.csv?action=lecture.created&actor=" + quote("Иванова"))
        self.assertEqual(csv_r.status, 200)
        self.assertTrue(csv_r.headers.getheader("Content-Type").startswith("text/csv"))
        self.assertIn("attachment", csv_r.headers.getheader("Content-Disposition"))
        self.assertIn(".csv", csv_r.headers.getheader("Content-Disposition"))
        self.assertTrue(csv_r.data.startswith(b"\xef\xbb\xbf"))  # BOM для Excel
        text = csv_r.data.decode("utf-8-sig")
        self.assertTrue(text.startswith("Дата и время;Пользователь;Роль;Действие;"))
        self.assertIn("Создана лекция", text)
        self.assertIn("Иванова А.П.", text)
        for secret in (ADMIN_PW, self.t1.key, self.t1.key.replace("-", ""), self.ga["code"]):
            self.assertNotIn(secret, text)

        # Имя, похожее на формулу Excel, не должно становиться формулой в CSV.
        g = self.admin.post("/api/admin/groups", {"name": "=Тест"})["group"]
        try:
            s = Client(self.port)
            self.assertEqual(s.post("/api/login/student", {"code": g["code"]}).status, 200)
            formula_csv = self.admin.get("/api/admin/audit.csv?action=student.login&actor=" + quote("=Тест"))
            formula_text = formula_csv.data.decode("utf-8-sig")
            self.assertIn(";'=Тест;студент;", formula_text)
            self.assertNotIn(g["code"], formula_text)
        finally:
            self.admin.req("DELETE", "/api/admin/groups/%d" % g["id"])

    def test_teacher_delete_only_without_materials(self):
        t = self.make_teacher("Удаляем У.У.")
        r = self.admin.req("DELETE", "/api/admin/users/%d" % t.uid)
        self.assertEqual(r.status, 200, r.data)
        users = self.admin.get("/api/admin/users")["users"]
        self.assertFalse(any(u["id"] == t.uid for u in users))
        entries = self.admin.get("/api/admin/audit?limit=200")["entries"]
        self.assertTrue(any(e["action"] == "teacher.deleted" and "Удаляем" in e["details"] for e in entries))
        # у преподавателя с лекциями удаление запрещено
        self.assertEqual(self.admin.req("DELETE", "/api/admin/users/%d" % self.t1.uid).status, 409)
        # чужие и гости не могут удалять
        self.assertEqual(self.t2.req("DELETE", "/api/admin/users/%d" % self.t1.uid).status, 403)
        self.assertEqual(Client(self.port).req("DELETE", "/api/admin/users/%d" % self.t1.uid).status, 401)

    def test_logout(self):
        s = Client(self.port)
        s.post("/api/login/student", {"code": self.ga["code"]})
        old = s.cookie
        self.assertEqual(s.post("/api/logout").status, 200)
        s.cookie = old  # подставляем старый токен: на сервере он уже недействителен
        self.assertEqual(s.get("/api/lectures").status, 401)

    # ---------- лекции и поиск
    def test_search_is_case_insensitive_for_cyrillic(self):
        for q in ("БАЗЫ", "базы", "иванова", "МДК.01"):
            self.assertEqual(len(self.sa.get("/api/lectures?q=" + __import__("urllib.parse").parse.quote(q))["lectures"]), 1, q)
        self.assertEqual(self.sa.get("/api/lectures?q=" + __import__("urllib.parse").parse.quote("нет такого"))["lectures"], [])
        subj = __import__("urllib.parse").parse.quote("мдк.01.02 БАЗЫ данных")
        self.assertEqual(len(self.sa.get("/api/lectures?subject=" + subj)["lectures"]), 1)

    def test_sql_injection_attempts(self):
        for q in ("' OR '1'='1", "%", "_", "'; DROP TABLE lectures; --"):
            r = self.sa.get("/api/lectures?q=" + __import__("urllib.parse").parse.quote(q))
            self.assertEqual(r.status, 200, q)
            self.assertEqual(r["lectures"], [], q)
        r = Client(self.port).post("/api/login/admin", {"login": "admin' --", "password": "x"})
        self.assertEqual(r.status, 401)
        r = Client(self.port).post("/api/login/teacher", {"key": "' OR 1=1 --"})
        self.assertEqual(r.status, 400)
        self.assertEqual(len(self.sa.get("/api/lectures")["lectures"]), 1)  # таблица на месте

    def test_video_url_parsing(self):
        rid = "0123456789abcdef" * 2
        ok = {
            "https://rutube.ru/video/%s/" % rid: "https://rutube.ru/play/embed/%s" % rid,
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ": "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ",
            "https://youtu.be/dQw4w9WgXcQ": "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ",
            "https://vk.com/video-12345_67890": "https://vkvideo.ru/video_ext.php?oid=-12345&id=67890",
        }
        for url, embed in ok.items():
            r = self.t1.post("/api/lectures", {"title": "t", "subject": "s", "group_ids": [self.ga["id"]], "video_url": url})
            self.assertEqual(r.status, 201, url)
            self.assertEqual(r["lecture"]["video"]["embed_url"], embed, url)
            self.t1.req("DELETE", "/api/lectures/%d" % r["lecture"]["id"])
        bad = ["https://evil.com/video/%s/" % rid, "https://rutube.ru.evil.com/video/%s/" % rid,
               "javascript:alert(1)", "http://rutube.ru/video/zzzz/", "https://youtube.com/watch?v=<script>",
               "https://rutube.ru/video/%s/?p=%%22onload%%3D1" % rid, "ftp://rutube.ru/video/%s/" % rid]
        for url in bad:
            r = self.t1.post("/api/lectures", {"title": "t", "subject": "s", "group_ids": [self.ga["id"]], "video_url": url})
            self.assertEqual(r.status, 400, url)

    def test_validation_errors(self):
        base = {"title": "t", "subject": "s", "group_ids": [self.ga["id"]]}
        self.assertEqual(self.t1.post("/api/lectures", dict(base, title="  ")).status, 400)
        self.assertEqual(self.t1.post("/api/lectures", dict(base, title="x" * 151)).status, 400)
        self.assertEqual(self.t1.post("/api/lectures", dict(base, group_ids=[])).status, 400)
        self.assertEqual(self.t1.post("/api/lectures", dict(base, group_ids=[99999])).status, 400)
        self.assertEqual(self.t1.post("/api/lectures", dict(base, group_ids=["1"])).status, 400)
        self.assertEqual(self.t1.post("/api/lectures", dict(base, title="a\x00b")).status, 400)

    def test_html_in_title_is_returned_verbatim_and_never_interpreted_by_server(self):
        evil = '<img src=x onerror="window.__xss=1">'
        r = self.t1.post("/api/lectures", {"title": evil, "subject": "<b>s</b>", "group_ids": [self.ga["id"]]})
        self.assertEqual(r["lecture"]["title"], evil)
        self.t1.req("DELETE", "/api/lectures/%d" % r["lecture"]["id"])

    # ---------- файлы
    def test_upload_rejections(self):
        up = self.t1.upload
        self.assertEqual(up(self.lid, "virus.exe", b"MZ\x90\x00" + b"0" * 100).status, 400)
        self.assertEqual(up(self.lid, "page.html", b"<script>alert(1)</script>").status, 400)
        self.assertEqual(up(self.lid, "fake.pdf", b"<html><script>alert(1)</script></html>").status, 400)  # расширение не совпадает с содержимым
        self.assertEqual(up(self.lid, "fake.mp4", b"not a video at all").status, 400)
        self.assertEqual(up(self.lid, "empty.pdf", b"").status, 400)
        self.assertEqual(up(self.lid, "noext", PDF).status, 400)
        big = up(self.lid, "big.pdf", b"%PDF" + b"0" * (1536 * 1024))
        self.assertEqual(big.status, 413)  # лимит в тестах — 1 МБ
        self.assertEqual(self.t1.get("/api/lectures/%d" % self.lid)["lecture"]["files"].__len__(), 2)
        leftovers = [p.name for p in (self.srv.data / "uploads").iterdir() if p.suffix == ".part"]
        self.assertEqual(leftovers, [])

    def test_upload_filename_traversal_is_neutralised(self):
        r = self.t1.upload(self.lid, "../../../etc/evil.pdf", PDF)
        self.assertEqual(r.status, 201)
        self.assertEqual(r["file"]["name"], "evil.pdf")
        names = [p.name for p in (self.srv.data / "uploads").iterdir()]
        self.assertFalse(any("evil" in n or ".." in n for n in names))
        self.t1.req("DELETE", "/api/files/%d" % r["file"]["id"])

    def test_range_requests_and_headers(self):
        r = self.sa.get("/files/%d" % self.mp4_id, headers={"Range": "bytes=10-19"})
        self.assertEqual(r.status, 206)
        self.assertEqual(r.data, MP4[10:20])
        self.assertEqual(r.headers.getheader("Content-Range"), "bytes 10-19/%d" % len(MP4))
        r = self.sa.get("/files/%d" % self.mp4_id, headers={"Range": "bytes=-5"})
        self.assertEqual((r.status, r.data), (206, MP4[-5:]))
        r = self.sa.get("/files/%d" % self.mp4_id, headers={"Range": "bytes=%d-" % (len(MP4) - 3)})
        self.assertEqual((r.status, r.data), (206, MP4[-3:]))
        self.assertEqual(self.sa.get("/files/%d" % self.mp4_id, headers={"Range": "bytes=999999999-"}).status, 416)
        r = self.sa.get("/files/%d" % self.mp4_id)
        self.assertEqual((r.status, r.data), (200, MP4))
        self.assertEqual(r.headers.getheader("Accept-Ranges"), "bytes")
        self.assertEqual(r.headers.getheader("X-Content-Type-Options"), "nosniff")
        self.assertEqual(r.headers.getheader("Content-Type"), "video/mp4")

    def test_pdf_inline_and_download_disposition(self):
        r = self.sa.get("/files/%d" % self.pdf_id)
        self.assertTrue(r.headers.getheader("Content-Disposition").startswith("inline"))
        self.assertEqual(r.data, PDF)
        r = self.sa.get("/files/%d?download=1" % self.pdf_id)
        cd = r.headers.getheader("Content-Disposition")
        self.assertTrue(cd.startswith("attachment"))
        self.assertIn("filename*=UTF-8''%D0%9A%D0%BE%D0%BD%D1%81%D0%BF%D0%B5%D0%BA%D1%82.pdf", cd)

    def test_deleting_lecture_keeps_files_until_trash_is_emptied(self):
        r = self.t1.post("/api/lectures", {"title": "tmp", "subject": "s", "group_ids": [self.ga["id"]]})
        lid = r["lecture"]["id"]
        self.t1.upload(lid, "a.pdf", PDF)
        before = len(list((self.srv.data / "uploads").iterdir()))
        deleted = self.t1.req("DELETE", "/api/lectures/%d" % lid)
        self.assertEqual(deleted.status, 200)
        self.assertTrue(deleted["trashed"])
        self.assertEqual(len(list((self.srv.data / "uploads").iterdir())), before,
                         "в корзине файл сохраняется для восстановления")
        self.assertEqual(self.t1.req("DELETE", "/api/trash/lectures/%d" % lid).status, 200)
        self.assertEqual(len(list((self.srv.data / "uploads").iterdir())), before - 1,
                         "окончательное удаление из корзины убирает файл с диска")

    # ---------- статика и интеграция
    def test_static_path_traversal(self):
        c = Client(self.port)
        for p in ("/../server.py", "/%2e%2e/server.py", "/..%2fserver.py", "/server.py", "/data/portal.db",
                  "/static/../server.py", "/%00", "/....//server.py", "/static/"):
            r = c.get(p)
            self.assertIn(r.status, (404, 200), p)
            if r.status == 200:  # «/static/» → не должен отдавать ничего кроме index.html (или 404)
                self.assertNotIn(b"import hashlib", r.data if isinstance(r.data, bytes) else b"")
            body = r.data if isinstance(r.data, bytes) else json.dumps(r.data).encode()
            self.assertNotIn(b"scrypt", body, p)
        self.assertEqual(c.get("/server.py").status, 404)
        self.assertEqual(c.get("/data/portal.db").status, 404)

    def test_integration_endpoint(self):
        c = Client(self.port)
        self.assertEqual(c.get("/api/integration/lectures?group=383%20%D0%98%D0%91").status, 401)
        self.assertEqual(c.get("/api/integration/lectures?group=x", headers={"X-API-Key": "wrong"}).status, 401)
        r = c.get("/api/integration/lectures?group=383%20%D0%B8%D0%B1", headers={"X-API-Key": API_KEY})
        self.assertEqual(r.status, 200, r.data)
        self.assertEqual([l["id"] for l in r["lectures"]], [self.lid])
        self.assertEqual(r["lectures"][0]["url"], "/#/lecture/%d" % self.lid)
        self.assertNotIn("code", json.dumps(r.data))
        self.assertEqual(c.get("/api/integration/lectures", headers={"X-API-Key": API_KEY}).status, 400)

    # ---------- синхронизация сайта и приложения
    def test_config_has_sync_interval(self):
        iv = Client(self.port).get("/api/config")["sync_interval"]
        self.assertIsInstance(iv, int)
        self.assertGreaterEqual(iv, 2)

    def test_lectures_state_requires_login(self):
        self.assertEqual(Client(self.port).get("/api/lectures/state").status, 401)

    def test_lectures_state_follows_changes_and_stays_isolated(self):
        sa0 = self.sa.get("/api/lectures/state")
        sb0 = self.sb.get("/api/lectures/state")
        t10 = self.t1.get("/api/lectures/state")
        t20 = self.t2.get("/api/lectures/state")
        self.assertEqual(sa0.status, 200, sa0.data)
        self.assertEqual(sa0["count"], 1)
        # список лекций отдаёт тот же отпечаток, что и /state
        self.assertEqual(self.sa.get("/api/lectures")["token"], sa0["token"])
        # новая лекция для группы A: видят студент A и её автор, остальные ничего не замечают
        r = self.t1.post("/api/lectures", {"title": "sync", "subject": "s", "group_ids": [self.ga["id"]]})
        lid = r["lecture"]["id"]
        try:
            sa1 = self.sa.get("/api/lectures/state")
            self.assertEqual(sa1["count"], 2)
            self.assertNotEqual(sa1["token"], sa0["token"])
            self.assertNotEqual(self.t1.get("/api/lectures/state")["token"], t10["token"])
            self.assertEqual(self.sb.get("/api/lectures/state")["token"], sb0["token"])
            self.assertEqual(self.t2.get("/api/lectures/state")["token"], t20["token"])
            # правка лекции меняет отпечаток сразу, без ожидания смены секунды: работает счётчик версий
            self.assertEqual(self.t1.req("PUT", "/api/lectures/%d" % lid, {
                "title": "sync 2", "subject": "s", "group_ids": [self.ga["id"]]}).status, 200)
            sa2 = self.sa.get("/api/lectures/state")
            self.assertNotEqual(sa2["token"], sa1["token"])
            # удаление файла тоже считается изменением лекции
            fid = self.t1.upload(lid, "a.pdf", PDF)["file"]["id"]
            sa3 = self.sa.get("/api/lectures/state")
            self.assertEqual(self.t1.req("DELETE", "/api/files/%d" % fid).status, 200)
            self.assertNotEqual(self.sa.get("/api/lectures/state")["token"], sa3["token"])
        finally:
            self.t1.req("DELETE", "/api/lectures/%d" % lid)
        self.assertEqual(self.sa.get("/api/lectures/state")["count"], 1)
        self.assertEqual(self.sa.get("/api/lectures/state")["token"], sa0["token"])

    def test_app_download_and_version_info(self):
        c = Client(self.port)
        app_dir = self.srv.data / "app"
        self.assertEqual(c.get("/api/app")["android"], {"available": False})
        self.assertEqual(c.get("/download/app.apk").status, 404)
        app_dir.mkdir()
        try:
            apk = b"PK\x03\x04" + bytes(range(256)) * 50
            (app_dir / "lecture-portal.apk").write_bytes(apk)
            # файл без version.json: доступен, версия неизвестна
            info = c.get("/api/app")["android"]
            self.assertTrue(info["available"])
            self.assertEqual((info["version_code"], info["version_name"], info["size"]), (0, "", len(apk)))
            # испорченный version.json не должен ронять сервер или подсовывать чужие типы
            (app_dir / "version.json").write_text('{"version_code": "9; DROP", "version_name": 5}', encoding="utf-8")
            info = c.get("/api/app")["android"]
            self.assertEqual((info["version_code"], info["version_name"]), (0, ""))
            (app_dir / "version.json").write_text('{"version_code": 7, "version_name": "1.0.7"}', encoding="utf-8")
            info = c.get("/api/app")["android"]
            self.assertEqual((info["version_code"], info["version_name"]), (7, "1.0.7"))
            r = c.get("/download/app.apk")
            self.assertEqual(r.status, 200)
            self.assertEqual(r.data, apk)
            self.assertEqual(r.headers.getheader("Content-Type"), "application/vnd.android.package-archive")
            self.assertIn("attachment", r.headers.getheader("Content-Disposition"))
            self.assertEqual(c.req("HEAD", "/download/app.apk").status, 200)
        finally:
            shutil.rmtree(app_dir, ignore_errors=True)
        self.assertEqual(c.get("/download/app.apk").status, 404)


class RateLimitTests(unittest.TestCase):
    def test_student_code_bruteforce_is_throttled(self):
        srv = Server()
        try:
            admin = Client(srv.port)
            admin.post("/api/login/admin", {"login": "admin", "password": ADMIN_PW})
            code = admin.post("/api/admin/groups", {"name": "383 ИБ"})["group"]["code"]
            wrong = "100000" if code != "100000" else "100001"
            c = Client(srv.port)
            responses = [c.post("/api/login/student", {"code": wrong}) for _ in range(8)]
            self.assertEqual([r.status for r in responses], [401] * 8)
            self.assertIn("Осталось попыток: 7", responses[0]["error"])
            self.assertIn("Осталось попыток: 0", responses[-1]["error"])
            self.assertIn("Повторите через", responses[-1]["error"])
            r = c.post("/api/login/student", {"code": wrong})
            self.assertEqual(r.status, 429)
            self.assertIn("Осталось попыток: 0", r["error"])
            self.assertIn("Повторите через", r["error"])
            self.assertTrue(int(r.headers.getheader("Retry-After")) > 0)
            # заблокирован только этот неверный код с этого адреса: верный код пускает — общий лимит адреса (30) ещё не достигнут
            self.assertEqual(c.post("/api/login/student", {"code": code}).status, 200)
        finally:
            srv.stop()

    def test_student_different_codes_from_one_ip_are_not_blocked_early(self):
        srv = Server()
        try:
            admin = Client(srv.port)
            admin.post("/api/login/admin", {"login": "admin", "password": ADMIN_PW})
            code = admin.post("/api/admin/groups", {"name": "384 ИБ"})["group"]["code"]
            c = Client(srv.port)
            wrongs = [str(200000 + i) for i in range(8)]
            if code in wrongs:
                wrongs[0] = "200099"
            self.assertEqual([c.post("/api/login/student", {"code": w}).status for w in wrongs], [401] * 8)
            # 8 опечаток с разными кодами с одного IP больше не закрывают вход: общий лимит теперь 30, а по одному коду — 8
            self.assertEqual(c.post("/api/login/student", {"code": code}).status, 200)
        finally:
            srv.stop()

    def test_student_ip_limit_blocks_after_30_different_codes(self):
        srv = Server()
        try:
            admin = Client(srv.port)
            admin.post("/api/login/admin", {"login": "admin", "password": ADMIN_PW})
            code = admin.post("/api/admin/groups", {"name": "385 ИБ"})["group"]["code"]
            c = Client(srv.port)
            wrongs = [str(300000 + i) for i in range(30)]
            if code in wrongs:
                wrongs[0] = "300099"
            self.assertEqual([c.post("/api/login/student", {"code": w}).status for w in wrongs], [401] * 30)
            # общий лимит адреса исчерпан: дальше 429 даже на верный код
            self.assertEqual(c.post("/api/login/student", {"code": code}).status, 429)
        finally:
            srv.stop()

    def test_teacher_key_bruteforce_is_throttled(self):
        srv = Server()
        try:
            admin = Client(srv.port)
            admin.post("/api/login/admin", {"login": "admin", "password": ADMIN_PW})
            key = admin.post("/api/admin/users", {"full_name": "Иванова А.П."})["user"]["key"]
            wrong = "AAAA-AAAA" if key != "AAAA-AAAA" else "BBBB-BBBB"
            c = Client(srv.port)
            responses = [c.post("/api/login/teacher", {"key": wrong}) for _ in range(10)]
            self.assertEqual([r.status for r in responses], [401] * 10)
            self.assertIn("Осталось попыток: 9", responses[0]["error"])
            self.assertIn("Осталось попыток: 0", responses[-1]["error"])
            self.assertIn("Повторите через", responses[-1]["error"])
            r = c.post("/api/login/teacher", {"key": wrong})
            self.assertEqual(r.status, 429)
            self.assertIn("Осталось попыток: 0", r["error"])
            self.assertIn("Повторите через", r["error"])
            self.assertTrue(int(r.headers.getheader("Retry-After")) > 0)
            self.assertEqual(c.post("/api/login/teacher", {"key": key}).status, 429)  # пока блокировка — даже верный ключ не пускает
        finally:
            srv.stop()

    def test_admin_password_bruteforce_is_throttled(self):
        srv = Server()
        try:
            c = Client(srv.port)
            responses = [c.post("/api/login/admin", {"login": "admin", "password": "bad-%d" % i}) for i in range(10)]
            self.assertEqual([r.status for r in responses], [401] * 10)
            self.assertIn("Осталось попыток: 9", responses[0]["error"])
            self.assertIn("Осталось попыток: 0", responses[-1]["error"])
            self.assertIn("Повторите через", responses[-1]["error"])
            blocked = c.post("/api/login/admin", {"login": "admin", "password": ADMIN_PW})
            self.assertEqual(blocked.status, 429)
            self.assertIn("Осталось попыток: 0", blocked["error"])
            self.assertIn("Повторите через", blocked["error"])
        finally:
            srv.stop()


class AdminPasswordTests(unittest.TestCase):
    def test_admin_changes_own_password(self):
        srv = Server()
        try:
            a = Client(srv.port)
            a.post("/api/login/admin", {"login": "ADMIN", "password": ADMIN_PW})  # логин без учёта регистра
            self.assertEqual(a.post("/api/password", {"old": "wrong-old-pw", "new": "LongEnough-9"}).status, 400)
            self.assertEqual(a.post("/api/password", {"old": ADMIN_PW, "new": "short"}).status, 400)
            self.assertEqual(a.post("/api/password", {"old": ADMIN_PW, "new": "LongEnough-9"}).status, 200)
            self.assertEqual(a.get("/api/admin/users").status, 200)
            self.assertEqual(Client(srv.port).post("/api/login/admin", {"login": "admin", "password": ADMIN_PW}).status, 401)
            self.assertEqual(Client(srv.port).post("/api/login/admin", {"login": "admin", "password": "LongEnough-9"}).status, 200)
        finally:
            srv.stop()

    def test_reset_admin_command(self):
        """Забыли пароль: `python server.py --reset-admin` на сервере выдаёт новый временный."""
        import re
        srv = Server()
        try:
            old = Client(srv.port)
            self.assertEqual(old.post("/api/login/admin", {"login": "admin", "password": ADMIN_PW}).status, 200)
            self.assertEqual(old.get("/api/admin/users").status, 200)

            env = dict(os.environ, DATA_DIR=str(srv.data), PYTHONIOENCODING="utf-8")
            out = subprocess.run([sys.executable, str(ROOT / "server.py"), "--reset-admin"], env=env, cwd=str(ROOT),
                                 capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertEqual(out.returncode, 0, out.stderr)
            m = re.search(r"пароль:\s+(\S+)", out.stdout)
            self.assertIsNotNone(m, out.stdout)
            new_pw = m.group(1)
            self.assertGreaterEqual(len(new_pw), 8)

            self.assertEqual(old.get("/api/admin/users").status, 401)  # прежний вход закрыт
            self.assertEqual(Client(srv.port).post("/api/login/admin", {"login": "admin", "password": ADMIN_PW}).status, 401)
            fresh = Client(srv.port)
            r = fresh.post("/api/login/admin", {"login": "admin", "password": new_pw})
            self.assertEqual(r.status, 200)
            self.assertTrue(r["must_change"])  # временный пароль нужно сменить
            self.assertNotEqual(fresh.get("/api/admin/users").status, 200)  # пока не сменил — в админку не пускает
            self.assertEqual(fresh.post("/api/password", {"old": new_pw, "new": "LongEnough-9"}).status, 200)
            self.assertEqual(fresh.get("/api/admin/users").status, 200)
        finally:
            srv.stop()

    def test_reset_admin_without_admin_fails(self):
        data = Path(tempfile.mkdtemp(prefix="portal-test-"))
        try:
            env = dict(os.environ, DATA_DIR=str(data), PYTHONIOENCODING="utf-8")
            out = subprocess.run([sys.executable, str(ROOT / "server.py"), "--reset-admin"], env=env, cwd=str(ROOT),
                                 capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertNotEqual(out.returncode, 0)
            self.assertIn("нет администратора", out.stderr)
        finally:
            shutil.rmtree(data, ignore_errors=True)


class BackupTests(unittest.TestCase):
    def test_backup_and_restore_roundtrip(self):
        """Копия снимается при работающем сервере; после распаковки в пустую папку второй сервер видит те же данные."""
        import tarfile
        srv = Server()
        srv2 = None
        out_dir = Path(tempfile.mkdtemp(prefix="portal-backup-"))
        try:
            adm = Client(srv.port)
            adm.post("/api/login/admin", {"login": "admin", "password": ADMIN_PW})
            g = adm.post("/api/admin/groups", {"name": "383 ИБ"})["group"]
            key = adm.post("/api/admin/users", {"full_name": "Иванова А.П."})["user"]["key"]
            t = Client(srv.port)
            t.post("/api/login/teacher", {"key": key})
            lid = t.post("/api/lectures", {"title": "Резерв", "subject": "МДК", "description": "d",
                                           "group_ids": [g["id"]]})["lecture"]["id"]
            fid = t.upload(lid, "Конспект.pdf", PDF)["file"]["id"]
            (srv.data / "app").mkdir(exist_ok=True)
            (srv.data / "app" / "lecture-portal.apk").write_bytes(b"PK\x03\x04apk")
            # Подпапки в data/ тоже должны попадать в копию (запас на будущее: обложки, версии файлов).
            (srv.data / "app" / "previews").mkdir(exist_ok=True)
            (srv.data / "app" / "previews" / "cover.svg").write_bytes(b"<svg/>")

            env = dict(os.environ, DATA_DIR=str(srv.data), PYTHONIOENCODING="utf-8")
            run = lambda *a: subprocess.run([sys.executable, str(ROOT / "server.py"), *a], env=env, cwd=str(ROOT),
                                            capture_output=True, text=True, encoding="utf-8", timeout=60)
            for i in range(3):
                r = run("--backup", str(out_dir), "--keep", "2")
                self.assertEqual(r.returncode, 0, r.stderr)
                time.sleep(1.1)  # имя архива содержит секунды
            archives = sorted(out_dir.glob("portal-*.tar.gz"))
            self.assertEqual(len(archives), 2, "хранятся только последние --keep копий")
            self.assertEqual(list(out_dir.glob("*.part")), [])
            with tarfile.open(archives[-1]) as tar:
                names = tar.getnames()
            self.assertIn("portal.db", names)
            self.assertIn("app/lecture-portal.apk", names)
            self.assertIn("app/previews/cover.svg", names)
            self.assertEqual(len([n for n in names if n.startswith("uploads/")]), 1)

            restored = Path(tempfile.mkdtemp(prefix="portal-restore-"))
            try:
                with tarfile.open(archives[-1]) as tar:
                    tar.extractall(str(restored), filter="data") if hasattr(tarfile, "data_filter") else tar.extractall(str(restored))
                srv2 = Server(DATA_DIR=str(restored))
                c = Client(srv2.port)
                self.assertEqual(c.post("/api/login/teacher", {"key": key}).status, 200)
                lec = c.get("/api/lectures/%d" % lid)
                self.assertEqual(lec.status, 200)
                self.assertEqual(lec["lecture"]["title"], "Резерв")
                self.assertEqual(c.get("/files/%d" % fid).status, 200)
                self.assertEqual(Client(srv2.port).get("/api/app")["android"]["available"], True)
                self.assertEqual(Client(srv2.port).post("/api/login/student", {"code": g["code"]}).status, 200)
            finally:
                shutil.rmtree(restored, ignore_errors=True)
        finally:
            if srv2:
                srv2.stop()
            srv.stop()
            shutil.rmtree(out_dir, ignore_errors=True)

    def test_backup_without_database_fails(self):
        data = Path(tempfile.mkdtemp(prefix="portal-test-"))
        try:
            env = dict(os.environ, DATA_DIR=str(data), PYTHONIOENCODING="utf-8")
            r = subprocess.run([sys.executable, str(ROOT / "server.py"), "--backup", str(data / "b")], env=env,
                               cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("Не найдена база", r.stderr)
        finally:
            shutil.rmtree(data, ignore_errors=True)


EPUB = b"PK\x03\x04" + b"epub-demo" * 50
DJVU = b"AT&TFORM" + b"\x00\x00\x00\x10DJVMDIRM" + bytes(range(64))


class LibraryTests(unittest.TestCase):
    """Библиотека: общий каталог книг и учебников."""

    @classmethod
    def setUpClass(cls):
        cls.srv = Server()
        cls.port = cls.srv.port
        cls.admin = Client(cls.port)
        assert cls.admin.post("/api/login/admin", {"login": "admin", "password": ADMIN_PW}).status == 200
        cls.group = cls.admin.post("/api/admin/groups", {"name": "383 ИБ"})["group"]
        cls.t1 = cls.make_teacher("Иванова А.П.")
        cls.t2 = cls.make_teacher("Петров С.Н.")
        cls.student = Client(cls.port)
        assert cls.student.post("/api/login/student", {"code": cls.group["code"]}).status == 200

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()

    @classmethod
    def make_teacher(cls, name):
        r = cls.admin.post("/api/admin/users", {"full_name": name})
        c = Client(cls.port)
        assert c.post("/api/login/teacher", {"key": r["user"]["key"]}).status == 200
        return c

    def book(self, who=None, **over):
        d = {"title": "Основы информационной безопасности", "authors": "Иванов И.И.", "category": "ОП.01 Основы ИБ",
             "year": 2023, "publisher": "Академия", "description": "Учебник для СПО", "source": "Договор с издательством"}
        d.update(over)
        r = (who or self.t1).post("/api/books", d)
        self.assertEqual(r.status, 201, r.data)
        return r["book"]

    def put_file(self, who, bid, name, content):
        from urllib.parse import quote
        return who.req("POST", "/api/books/%d/file" % bid, raw=content, headers={"X-Filename": quote(name)})

    def stored_files(self):
        return sorted(p.name for p in (self.srv.data / "uploads").glob("*") if p.suffix != ".part")

    # ---------- основной путь
    def test_upload_read_and_download(self):
        b = self.book(title="Сети и телекоммуникации")
        # пока у книги нет ни файла, ни ссылки, студент её не видит, а автор видит
        self.assertEqual(self.student.get("/api/books/%d" % b["id"]).status, 404)
        self.assertEqual(self.t1.get("/api/books/%d" % b["id"]).status, 200)
        r = self.put_file(self.t1, b["id"], "Сети.pdf", PDF)
        self.assertEqual(r.status, 201, r.data)
        f = r["book"]["file"]
        self.assertEqual((f["name"], f["ext"], f["inline"]), ("Сети.pdf", "pdf", True))
        got = self.student.get("/api/books/%d" % b["id"])
        self.assertEqual(got.status, 200)
        self.assertFalse(got["book"]["can_edit"])
        pdf = self.student.get("/files/book/%d" % b["id"])
        self.assertEqual((pdf.status, pdf.data), (200, PDF))
        self.assertEqual(pdf.headers.getheader("Content-Type"), "application/pdf")
        self.assertTrue(pdf.headers.getheader("Content-Disposition").startswith("inline"))
        dl = self.student.get("/files/book/%d?download=1" % b["id"])
        self.assertTrue(dl.headers.getheader("Content-Disposition").startswith("attachment"))
        self.assertIn("%D0%A1%D0%B5%D1%82%D0%B8.pdf", dl.headers.getheader("Content-Disposition"))  # русское имя
        part = self.student.req("GET", "/files/book/%d" % b["id"], headers={"Range": "bytes=0-3"})
        self.assertEqual((part.status, part.data), (206, b"%PDF"))
        self.assertEqual(self.t2.get("/files/book/%d" % b["id"]).status, 200)  # каталог общий для преподавателей
        self.assertEqual(Client(self.port).get("/files/book/%d" % b["id"]).status, 401)

    def test_book_formats(self):
        b = self.book(title="Форматы")
        self.assertEqual(self.put_file(self.t1, b["id"], "a.epub", EPUB).status, 201)
        epub = self.student.get("/files/book/%d" % b["id"])
        self.assertEqual(epub.headers.getheader("Content-Type"), "application/epub+zip")
        self.assertTrue(epub.headers.getheader("Content-Disposition").startswith("attachment"))
        r = self.put_file(self.t1, b["id"], "b.djvu", DJVU)
        self.assertEqual(r.status, 201)
        self.assertEqual(r["book"]["file"]["ext"], "djvu")
        self.assertEqual(self.put_file(self.t1, b["id"], "c.djvu", PDF).status, 400)      # содержимое не DjVu
        self.assertEqual(self.put_file(self.t1, b["id"], "d.pdf", EPUB).status, 400)      # содержимое не PDF
        self.assertEqual(self.put_file(self.t1, b["id"], "e.exe", b"MZ" + bytes(100)).status, 400)
        self.assertEqual(self.put_file(self.t1, b["id"], "f.mp4", MP4).status, 400)       # видео — не книга
        self.assertEqual(self.put_file(self.t1, b["id"], "g.pdf", b"x" * (1024 * 1024 + 10)).status, 413)
        self.assertEqual(self.student.get("/api/books/%d" % b["id"])["book"]["file"]["ext"], "djvu")  # прежний файл цел

    def test_replace_and_delete_remove_files_from_disk(self):
        before = self.stored_files()
        b = self.book(title="Замена файла")
        self.put_file(self.t1, b["id"], "v1.pdf", PDF)
        self.assertEqual(len(self.stored_files()), len(before) + 1)
        self.put_file(self.t1, b["id"], "v2.pdf", PDF + b"\n% v2")
        self.assertEqual(len(self.stored_files()), len(before) + 1, "старый файл заменён, а не накоплен")
        self.assertEqual(self.student.get("/api/books/%d" % b["id"])["book"]["file"]["name"], "v2.pdf")
        r = self.t1.req("DELETE", "/api/books/%d/file" % b["id"])
        self.assertEqual(r.status, 200)
        self.assertEqual(self.stored_files(), before)
        self.assertEqual(self.student.get("/api/books/%d" % b["id"]).status, 404)  # без файла и ссылки — снова скрыта
        self.put_file(self.t1, b["id"], "v3.pdf", PDF)
        deleted = self.t1.req("DELETE", "/api/books/%d" % b["id"])
        self.assertEqual(deleted.status, 200)
        self.assertTrue(deleted["trashed"])
        self.assertEqual(len(self.stored_files()), len(before) + 1,
                         "в корзине файл книги сохраняется для восстановления")
        self.assertEqual(self.t1.get("/api/books/%d" % b["id"]).status, 404)
        self.assertEqual(self.t1.req("DELETE", "/api/trash/books/%d" % b["id"]).status, 200)
        self.assertEqual(self.stored_files(), before,
                         "окончательное удаление из корзины убирает файл книги с диска")

    # ---------- права
    def test_permissions(self):
        b = self.book(title="Чужая книга")
        self.put_file(self.t1, b["id"], "x.pdf", PDF)
        bid = b["id"]
        self.assertTrue(self.t1.get("/api/books/%d" % bid)["book"]["can_edit"])
        self.assertFalse(self.t2.get("/api/books/%d" % bid)["book"]["can_edit"])
        self.assertTrue(self.admin.get("/api/books/%d" % bid)["book"]["can_edit"])
        # другой преподаватель и студент не могут ни править, ни удалять, ни подменять файл
        for who in (self.t2,):
            self.assertEqual(who.req("PUT", "/api/books/%d" % bid, {"title": "взлом"}).status, 403)
            self.assertEqual(who.req("DELETE", "/api/books/%d" % bid).status, 403)
            self.assertEqual(who.req("DELETE", "/api/books/%d/file" % bid).status, 403)
            self.assertEqual(self.put_file(who, bid, "evil.pdf", PDF).status, 403)
        self.assertEqual(self.student.post("/api/books", {"title": "t", "category": "c"}).status, 403)
        self.assertEqual(self.student.req("PUT", "/api/books/%d" % bid, {"title": "взлом"}).status, 403)
        self.assertEqual(self.student.req("DELETE", "/api/books/%d" % bid).status, 403)
        self.assertEqual(Client(self.port).post("/api/books", {"title": "t", "category": "c"}).status, 401)
        self.assertEqual(Client(self.port).get("/api/books").status, 401)
        self.assertEqual(self.t1.post("/api/books", {"title": "t", "category": "c"}, csrf=False).status, 403)
        self.assertEqual(self.student.get("/api/books/%d" % bid)["book"]["title"], "Чужая книга")  # ничего не испорчено
        # администратор может править чужое
        r = self.admin.req("PUT", "/api/books/%d" % bid, {"category": "Новая дисциплина"})
        self.assertEqual(r["book"]["category"], "Новая дисциплина")
        self.assertEqual(self.admin.req("DELETE", "/api/books/%d" % bid).status, 200)

    def test_disabled_teacher_cannot_add_books(self):
        r = self.admin.post("/api/admin/users", {"full_name": "Сидоров В.В."})
        c = Client(self.port)
        c.post("/api/login/teacher", {"key": r["user"]["key"]})
        self.assertEqual(c.post("/api/books", {"title": "t", "category": "c"}).status, 201)
        self.admin.req("PUT", "/api/admin/users/%d" % r["user"]["id"], {"active": False})
        self.assertEqual(c.post("/api/books", {"title": "t2", "category": "c"}).status, 401)

    # ---------- проверка данных
    def test_validation(self):
        post = lambda **d: self.t1.post("/api/books", d)
        self.assertEqual(post(category="c").status, 400)                       # нет названия
        self.assertEqual(post(title="t").status, 400)                          # нет дисциплины
        self.assertEqual(post(title="t" * 201, category="c").status, 400)
        self.assertEqual(post(title="t", category="c", year=1799).status, 400)
        self.assertEqual(post(title="t", category="c", year=True).status, 400)
        self.assertEqual(post(title="t", category="c", year="abc").status, 400)
        self.assertEqual(post(title="t", category="c", year="2020").status, 201)
        self.assertEqual(post(title="t", category="c", year=None).status, 201)
        for bad in ("javascript:alert(1)", "data:text/html,x", "ftp://example.org/a", "//example.org/a",
                    "https://user:pw@example.org/a", "https://exa mple.org", "https://", "https://example.org:99999/a",
                    "http://exa\nmple.org"):
            self.assertEqual(post(title="t", category="c", link=bad).status, 400, bad)
        ok = post(title="Ссылка", category="c", link="https://znanium.com/catalog/product/123?x=1")
        self.assertEqual(ok.status, 201)
        self.assertEqual(ok["book"]["link"], "https://znanium.com/catalog/product/123?x=1")
        self.assertEqual(post(title="a\x00b", category="c").status, 400)

    def test_link_only_book_is_visible_to_students(self):
        b = self.book(title="Только ссылка", link="https://example.org/book")
        got = self.student.get("/api/books/%d" % b["id"])
        self.assertEqual(got.status, 200)
        self.assertIsNone(got["book"]["file"])
        self.assertEqual(self.student.get("/files/book/%d" % b["id"]).status, 404)     # файла нет
        self.assertEqual(self.t1.req("PUT", "/api/books/%d" % b["id"], {"link": ""})["book"]["link"], None)
        self.assertEqual(self.student.get("/api/books/%d" % b["id"]).status, 404)

    def test_hidden_book_file_is_not_served_to_students(self):
        b = self.book(title="Черновик")
        self.put_file(self.t1, b["id"], "d.pdf", PDF)
        self.t1.req("DELETE", "/api/books/%d/file" % b["id"])
        self.assertEqual(self.student.get("/files/book/%d" % b["id"]).status, 404)
        self.assertEqual(self.student.get("/files/book/999999").status, 404)

    # ---------- поиск и синхронизация
    def test_search_and_categories(self):
        a = self.book(title="Операционные системы", authors="Таненбаум Э.", category="МДК.02 Системы", link="https://example.org/1")
        self.book(title="Базы данных", authors="Date C.", category="МДК.01 Базы", link="https://example.org/2")
        r = self.student.get("/api/books")
        self.assertIn("МДК.01 Базы", r["categories"])
        self.assertEqual(r["categories"], sorted(r["categories"], key=str.casefold))
        ids = lambda q: [b["id"] for b in self.student.get("/api/books?" + q)["books"]]
        from urllib.parse import quote
        self.assertIn(a["id"], ids("q=" + quote("ОПЕРАЦИОННЫЕ")))           # регистр кириллицы не важен
        self.assertIn(a["id"], ids("q=" + quote("таненбаум")))               # поиск по автору
        self.assertEqual(ids("q=" + quote("такого нет совсем")), [])
        only = self.student.get("/api/books?category=" + quote("мдк.02 системы"))["books"]
        self.assertTrue(only and all(b["category"] == "МДК.02 Системы" for b in only))
        self.assertEqual(ids("q=%25"), [])                                   # «%» ищется как символ, а не как шаблон
        # категории не зависят от поиска: по ним строятся кнопки-фильтры
        self.assertIn("МДК.01 Базы", self.student.get("/api/books?q=" + quote("Операционные"))["categories"])

    def test_sync_token_follows_changes(self):
        tok = lambda who: who.get("/api/books/state")["token"]
        s0, t0 = tok(self.student), tok(self.t1)
        b = self.book(title="Для отпечатка")
        self.assertEqual(tok(self.student), s0, "черновик студенту не виден — его отпечаток не меняется")
        self.assertNotEqual(tok(self.t1), t0)
        s1 = tok(self.student)
        self.put_file(self.t1, b["id"], "t.pdf", PDF)
        s2 = tok(self.student)
        self.assertNotEqual(s2, s1, "книга стала видимой")
        # без ожидания секунды: отпечаток меняет счётчик версий, а не только updated_at
        self.t1.req("PUT", "/api/books/%d" % b["id"], {"title": "Другое название"})
        s3 = tok(self.student)
        self.assertNotEqual(s3, s2)
        self.assertEqual(self.student.get("/api/books")["token"], s3)
        self.t1.req("DELETE", "/api/books/%d" % b["id"])
        self.assertNotEqual(tok(self.student), s3)
        self.assertEqual(Client(self.port).get("/api/books/state").status, 401)

    def test_config_lists_book_formats(self):
        c = Client(self.port).get("/api/config")
        self.assertEqual(c["book_extensions"], [".djvu", ".epub", ".pdf"])
        self.assertNotIn(".djvu", c["allowed_extensions"])  # у лекций набор форматов прежний

    def test_hostile_input(self):
        """Имена файлов, поля и поиск с вредными значениями не ломают ни ответы, ни диск."""
        from urllib.parse import quote
        b = self.book(title="<img src=x onerror=alert(1)>", authors='"><script>alert(2)</script>', category="c'; DROP TABLE books;--")
        self.assertEqual(self.t1.get("/api/books/%d" % b["id"])["book"]["title"], "<img src=x onerror=alert(1)>")  # хранится как текст
        for name in ("../../etc/passwd.pdf", "a\r\nX-Evil: 1.pdf", "..\\..\\win.pdf", "ф" * 300 + ".pdf", "a\x00b.pdf"):
            r = self.t1.req("POST", "/api/books/%d/file" % b["id"], raw=PDF, headers={"X-Filename": quote(name)})
            self.assertIn(r.status, (201, 400), name)
            if r.status == 201:
                got = self.t1.get("/files/book/%d" % b["id"])
                disp = got.headers.getheader("Content-Disposition")
                self.assertNotIn("\r", disp)
                self.assertNotIn("\n", disp)
                self.assertNotIn("..", r["book"]["file"]["name"].replace("...", ""))
                self.assertNotIn("/", r["book"]["file"]["name"])
                self.assertNotIn("\\", r["book"]["file"]["name"])
                self.assertEqual(got.headers.getheader("X-Evil"), None)
        # на диске остались только файлы со случайными именами
        for n in self.stored_files():
            self.assertRegex(n, r"^[0-9a-f]{32}\.[a-z0-9]{2,5}$")
        # поиск с кавычками и SQL — просто ничего не находит
        self.assertEqual(self.student.get("/api/books?q=" + quote("\x00")).status, 200)  # управляющие символы просто отбрасываются
        for q in ("' OR 1=1 --", '"; DROP TABLE books; --', "\\", "%_%"):
            r = self.student.get("/api/books?q=" + quote(q))
            self.assertEqual(r.status, 200, q)
            self.assertEqual(r["books"], [], q)
        self.assertEqual(self.student.get("/api/books?category=" + quote("' OR '1'='1"))["books"], [])
        self.assertEqual(self.student.get("/api/books")["token"].count("-"), 3)  # отпечаток: количество-максимум-сумма-счётчик версий
        for bad in ("/files/book/1/../../server.py", "/files/book/%2e%2e/server.py", "/files/book/1;x", "/files/book/-1", "/files/book/abc"):
            self.assertIn(self.student.get(bad).status, (400, 404), bad)

    def test_books_are_written_to_audit_log(self):
        b = self.book(title="Журнальная книга", category="Журнал")
        self.put_file(self.t1, b["id"], "книга.pdf", PDF)
        self.t1.req("PUT", "/api/books/%d" % b["id"], {"title": "Журнальная книга 2"})
        self.t1.req("DELETE", "/api/books/%d/file" % b["id"])
        self.admin.req("DELETE", "/api/books/%d" % b["id"])
        entries = self.admin.get("/api/admin/audit?limit=500")["entries"]
        mine = [e for e in entries if e["entity_type"] == "book" and e["entity_id"] == b["id"]]
        self.assertEqual([e["action"] for e in mine],
                         ["book.deleted", "book.file_deleted", "book.updated", "book.file_added", "book.created"])
        self.assertIn("Журнальная книга 2", mine[0]["details"])
        self.assertEqual(mine[-1]["actor"]["name"], "Иванова А.П.")
        self.assertEqual(self.t1.get("/api/admin/audit").status, 403)  # журнал видит только администратор

    def test_lecture_files_are_still_isolated(self):
        """Общий код выдачи файлов не ослабил права: чужой преподаватель по-прежнему не получает файл лекции."""
        lec = self.t1.post("/api/lectures", {"title": "Л", "subject": "П", "group_ids": [self.group["id"]]})["lecture"]
        fid = self.t1.upload(lec["id"], "л.pdf", PDF)["file"]["id"]
        self.assertEqual(self.t2.get("/files/%d" % fid).status, 404)
        self.assertEqual(self.student.get("/files/%d" % fid).status, 200)


class TrashAndMyStatsTests(unittest.TestCase):
    """Корзина на 30 дней и личная статистика преподавателя."""

    @classmethod
    def setUpClass(cls):
        cls.srv = Server()
        cls.port = cls.srv.port
        cls.admin = Client(cls.port)
        assert cls.admin.post("/api/login/admin", {"login": "admin", "password": ADMIN_PW}).status == 200
        cls.group = cls.admin.post("/api/admin/groups", {"name": "383 ИБ"})["group"]
        cls.student = Client(cls.port)
        assert cls.student.post("/api/login/student", {"code": cls.group["code"]}).status == 200
        cls.teacher_no = 0

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()

    def make_teacher(self):
        type(self).teacher_no += 1
        r = self.admin.post("/api/admin/users", {"full_name": "Преподаватель %d" % self.teacher_no})
        self.assertEqual(r.status, 201, r.data)
        c = Client(self.port)
        self.assertEqual(c.post("/api/login/teacher", {"key": r["user"]["key"]}).status, 200)
        c.uid, c.key = r["user"]["id"], r["user"]["key"]
        return c

    def make_lecture(self, who, title="Лекция", with_file=False):
        r = who.post("/api/lectures", {"title": title, "subject": "Предмет", "group_ids": [self.group["id"]]})
        self.assertEqual(r.status, 201, r.data)
        lec = r["lecture"]
        if with_file:
            up = who.upload(lec["id"], "конспект.pdf", PDF)
            self.assertEqual(up.status, 201, up.data)
            lec["file_id"] = up["file"]["id"]
        return lec

    def put_book_file(self, who, bid, name="книга.pdf"):
        from urllib.parse import quote
        return who.req("POST", "/api/books/%d/file" % bid, raw=PDF, headers={"X-Filename": quote(name)})

    def make_book(self, who, title="Книга", with_file=False):
        r = who.post("/api/books", {"title": title, "authors": "Автор А.А.", "category": "Раздел"})
        self.assertEqual(r.status, 201, r.data)
        book = r["book"]
        if with_file:
            self.assertEqual(self.put_book_file(who, book["id"]).status, 201)
        return book

    def stored_files(self):
        return sorted(p.name for p in (self.srv.data / "uploads").glob("*") if p.suffix != ".part")

    def audit_actions(self, entity_type, entity_id):
        entries = self.admin.get("/api/admin/audit?limit=500")["entries"]
        return [e for e in entries if e["entity_type"] == entity_type and e["entity_id"] == entity_id]

    def test_trash_hides_materials_then_restores_and_purges_them(self):
        t, other = self.make_teacher(), self.make_teacher()
        lec = self.make_lecture(t, "Лекция в корзину", with_file=True)
        book = self.make_book(t, "Книга в корзину", with_file=True)
        self.assertEqual(self.student.get("/api/lectures/%d" % lec["id"]).status, 200)
        self.assertEqual(self.student.get("/files/%d" % lec["file_id"]).status, 200)
        self.assertEqual(self.student.get("/api/books/%d" % book["id"]).status, 200)
        group_before = [g for g in t.get("/api/groups")["groups"] if g["id"] == self.group["id"]][0]["lectures"]
        stats_before = self.admin.get("/api/admin/stats")

        deleted_lec = t.req("DELETE", "/api/lectures/%d" % lec["id"])
        deleted_book = t.req("DELETE", "/api/books/%d" % book["id"])
        for r in (deleted_lec, deleted_book):
            self.assertEqual(r.status, 200, r.data)
            self.assertTrue(r["trashed"])
            self.assertGreater(r["restore_until"], time.time() + 29 * 86400)

        # Обычные списки, страницы, файлы, интеграция и статистика корзину не показывают.
        self.assertNotIn(lec["id"], [x["id"] for x in self.student.get("/api/lectures")["lectures"]])
        self.assertNotIn(book["id"], [x["id"] for x in t.get("/api/books")["books"]])
        for who in (self.student, t, self.admin):
            self.assertEqual(who.get("/api/lectures/%d" % lec["id"]).status, 404)
            self.assertEqual(who.get("/files/%d" % lec["file_id"]).status, 404)
            self.assertEqual(who.get("/api/books/%d" % book["id"]).status, 404)
            self.assertEqual(who.get("/files/book/%d" % book["id"]).status, 404)
        integration = Client(self.port).get("/api/integration/lectures?group_id=%d" % self.group["id"],
                                            headers={"X-API-Key": API_KEY})
        self.assertNotIn(lec["id"], [x["id"] for x in integration["lectures"]])
        group_after = [g for g in t.get("/api/groups")["groups"] if g["id"] == self.group["id"]][0]["lectures"]
        self.assertEqual(group_after, group_before - 1)
        stats_after = self.admin.get("/api/admin/stats")
        self.assertEqual(stats_after["lectures"]["total"], stats_before["lectures"]["total"] - 1)
        self.assertEqual(stats_after["books"]["total"], stats_before["books"]["total"] - 1)

        # В корзине материал нельзя править обычными маршрутами или дополнять файлами.
        self.assertEqual(t.req("PUT", "/api/lectures/%d" % lec["id"], {"title": "Новое"}).status, 404)
        self.assertEqual(t.upload(lec["id"], "ещё.pdf", PDF).status, 404)
        self.assertEqual(t.req("DELETE", "/api/files/%d" % lec["file_id"]).status, 404)
        self.assertEqual(t.req("PUT", "/api/books/%d" % book["id"], {"title": "Новое"}).status, 404)
        self.assertEqual(self.put_book_file(t, book["id"], "ещё.pdf").status, 404)
        self.assertEqual(t.req("DELETE", "/api/books/%d/file" % book["id"]).status, 404)

        trash = t.get("/api/trash")
        self.assertEqual(trash.status, 200, trash.data)
        self.assertEqual(trash["retention_days"], 30)
        self.assertEqual({(x["type"], x["id"]) for x in trash["items"]},
                         {("lecture", lec["id"]), ("book", book["id"])})
        self.assertTrue(all(x["days_left"] == 30 for x in trash["items"]))
        self.assertEqual(other.get("/api/trash")["items"], [], "чужая корзина преподавателю не видна")
        admin_ids = {(x["type"], x["id"]) for x in self.admin.get("/api/trash")["items"]}
        self.assertIn(("lecture", lec["id"]), admin_ids)
        self.assertIn(("book", book["id"]), admin_ids)
        self.assertEqual(self.student.get("/api/trash").status, 403)
        self.assertEqual(Client(self.port).get("/api/trash").status, 401)
        for method, path in (("POST", "/api/trash/lectures/%d/restore" % lec["id"]),
                             ("DELETE", "/api/trash/lectures/%d" % lec["id"]),
                             ("POST", "/api/trash/books/%d/restore" % book["id"]),
                             ("DELETE", "/api/trash/books/%d" % book["id"])):
            self.assertEqual(other.req(method, path).status, 404, path)
        user = [u for u in self.admin.get("/api/admin/users")["users"] if u["id"] == t.uid][0]
        self.assertEqual((user["lectures"], user["books"], user["trash"]), (0, 0, 2))

        # Восстановление возвращает лекцию вместе с группой и файлом.
        self.assertEqual(t.post("/api/trash/lectures/%d/restore" % lec["id"]).status, 200)
        self.assertEqual(self.student.get("/api/lectures/%d" % lec["id"]).status, 200)
        self.assertEqual(self.student.get("/files/%d" % lec["file_id"]).status, 200)
        self.assertEqual(t.req("DELETE", "/api/lectures/%d" % lec["id"]).status, 200)

        before = self.stored_files()
        self.assertEqual(t.req("DELETE", "/api/trash/lectures/%d" % lec["id"]).status, 200)
        self.assertEqual(len(self.stored_files()), len(before) - 1)
        self.assertEqual(t.req("DELETE", "/api/trash/books/%d" % book["id"]).status, 200)
        self.assertEqual(len(self.stored_files()), len(before) - 2)
        self.assertEqual(t.get("/api/trash")["items"], [])
        lec_actions = [e["action"] for e in self.audit_actions("lecture", lec["id"])]
        self.assertTrue({"lecture.deleted", "lecture.restored", "lecture.purged"}.issubset(lec_actions))
        book_actions = [e["action"] for e in self.audit_actions("book", book["id"])]
        self.assertTrue({"book.deleted", "book.purged"}.issubset(book_actions))

    def test_my_stats_contains_only_own_active_materials(self):
        t, other = self.make_teacher(), self.make_teacher()
        lec = self.make_lecture(t, "Своя лекция", with_file=True)
        book = self.make_book(t, "Своя книга", with_file=True)
        other_lec = self.make_lecture(other, "Чужая лекция", with_file=True)
        other_book = self.make_book(other, "Чужая книга", with_file=True)
        trashed = self.make_lecture(t, "Лекция в корзине")
        self.student.get("/api/lectures/%d" % lec["id"])
        self.student.get("/api/lectures/%d" % lec["id"])
        self.student.get("/files/%d?download=1" % lec["file_id"])
        self.student.get("/files/%d" % lec["file_id"])  # обычное открытие скачиванием не считается
        self.student.get("/files/book/%d?download=1" % book["id"])
        self.assertEqual(t.req("DELETE", "/api/lectures/%d" % trashed["id"]).status, 200)

        s = t.get("/api/my/stats")
        self.assertEqual(s.status, 200, s.data)
        self.assertEqual(s["lectures"]["total"], 1)
        self.assertEqual(s["lectures"]["views"], 2)
        self.assertEqual(s["lectures"]["downloads"], 1)
        self.assertEqual([x["id"] for x in s["lectures"]["items"]], [lec["id"]])
        self.assertEqual(s["lectures"]["items"][0]["files_count"], 1)
        self.assertEqual(s["lectures"]["items"][0]["groups_count"], 1)
        self.assertEqual(s["books"]["total"], 1)
        self.assertEqual(s["books"]["downloads"], 1)
        self.assertEqual([x["id"] for x in s["books"]["items"]], [book["id"]])
        self.assertTrue(s["books"]["items"][0]["has_file"])
        self.assertEqual(s["trash"], {"total": 1, "retention_days": 30})
        other_stats = other.get("/api/my/stats")
        self.assertEqual([x["id"] for x in other_stats["lectures"]["items"]], [other_lec["id"]])
        self.assertEqual([x["id"] for x in other_stats["books"]["items"]], [other_book["id"]])
        self.assertEqual(self.student.get("/api/my/stats").status, 403)
        self.assertEqual(Client(self.port).get("/api/my/stats").status, 401)

    def test_expired_trash_is_purged_with_files(self):
        t = self.make_teacher()
        lec = self.make_lecture(t, "Просроченная лекция", with_file=True)
        book = self.make_book(t, "Просроченная книга", with_file=True)
        t.req("DELETE", "/api/lectures/%d" % lec["id"])
        t.req("DELETE", "/api/books/%d" % book["id"])
        before = self.stored_files()
        old = int(time.time()) - 31 * 86400
        with sqlite3.connect(self.srv.data / "portal.db") as conn:
            conn.execute("UPDATE lectures SET deleted_at=? WHERE id=?", (old, lec["id"]))
            conn.execute("UPDATE books SET deleted_at=? WHERE id=?", (old, book["id"]))
        self.assertEqual(t.get("/api/trash")["items"], [], "просроченное чистится перед показом корзины")
        self.assertEqual(len(self.stored_files()), len(before) - 2)
        self.assertEqual(t.post("/api/trash/lectures/%d/restore" % lec["id"]).status, 404)
        for entity_type, entity_id in (("lecture", lec["id"]), ("book", book["id"])):
            purged = [e for e in self.audit_actions(entity_type, entity_id)
                      if e["action"] == entity_type + ".purged"]
            self.assertEqual(len(purged), 1)
            self.assertEqual(purged[0]["actor"]["name"], "Система")

    def test_teacher_with_trash_cannot_be_deleted(self):
        t = self.make_teacher()
        lec = self.make_lecture(t, "Единственная лекция")
        self.assertEqual(t.req("DELETE", "/api/lectures/%d" % lec["id"]).status, 200)
        r = self.admin.req("DELETE", "/api/admin/users/%d" % t.uid)
        self.assertEqual(r.status, 409, r.data)
        self.assertIn("в корзине 1", r["error"])
        self.assertEqual(self.admin.req("DELETE", "/api/trash/lectures/%d" % lec["id"]).status, 200,
                         "администратор может окончательно удалить материал из чужой корзины")
        self.assertEqual(self.admin.req("DELETE", "/api/admin/users/%d" % t.uid).status, 200)


if __name__ == "__main__":
    unittest.main()
