"""Проверка интерфейса в настоящем браузере (Chromium через Playwright) на размере экрана телефона.

Нужно один раз:  pip install playwright && playwright install chromium
Запуск:          python3 tests/ui_check.py
Сервер поднимается во временной папке; ваши данные не затрагиваются. Скрипт сам заводит группу,
преподавателя и лекции через API и затем проверяет, что видит человек на экране.
"""
import re
import sys
import time
from pathlib import Path
from urllib.parse import quote

# Консоль Windows по умолчанию не умеет печатать «→» и «✓» и падает посреди проверки.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_api import Client, PDF, DJVU, Server, ADMIN_PW  # noqa: E402

from playwright.sync_api import sync_playwright  # noqa: E402

SHOTS = Path(__file__).resolve().parent / "ui-shots"
SHOTS.mkdir(exist_ok=True)
IPHONE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
          "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")
ANDROID = ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/130.0 Mobile Safari/537.36")
problems = []
checks = 0


def check(cond, msg):
    global checks
    checks += 1
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        problems.append(msg)


def main():
    srv = Server(SYNC_INTERVAL="2")
    try:
        run(srv)
    finally:
        srv.stop()
    print("\nПроверок: %d, проблем: %d" % (checks, len(problems)))
    sys.exit(1 if problems else 0)


def run(srv):
    base = "http://127.0.0.1:%d" % srv.port
    admin = Client(srv.port)
    assert admin.post("/api/login/admin", {"login": "admin", "password": ADMIN_PW}).status == 200
    grp = admin.post("/api/admin/groups", {"name": "383 ИБ"})["group"]
    other = admin.post("/api/admin/groups", {"name": "381 П"})["group"]
    tr = admin.post("/api/admin/users", {"full_name": "Иванова А.П."})["user"]
    teacher = Client(srv.port)
    assert teacher.post("/api/login/teacher", {"key": tr["key"]}).status == 200
    for title, subj, pinned in (("Реляционная модель данных", "МДК.01.02 Базы данных", False),
                                ("Сложность алгоритмов", "Основы алгоритмизации", True),
                                ("Введение в SQL", "МДК.01.02 Базы данных", False)):
        r = teacher.post("/api/lectures", {"title": title, "subject": subj, "group_ids": [grp["id"]], "pinned": pinned})
        assert r.status == 201, r.data
    teacher.upload(r["lecture"]["id"], "Конспект.pdf", PDF)
    from urllib.parse import quote as _q
    def add_book(**d):
        base_d = {"authors": "Шаньгин В.Ф.", "year": 2023, "publisher": "Академия", "source": "Свободная лицензия"}
        base_d.update(d)
        return teacher.post("/api/books", base_d)["book"]
    b_pdf = add_book(title="Основы информационной безопасности", category="ОП.01 Основы ИБ", description="Учебник для СПО")
    teacher.req("POST", "/api/books/%d/file" % b_pdf["id"], raw=PDF, headers={"X-Filename": _q("Основы ИБ.pdf")})
    add_book(title="Операционные системы", category="МДК.02 Системы", link="https://example.org/os", pinned=True)
    b_draft = add_book(title="Черновик без файла", category="МДК.02 Системы")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        errors = []

        def watch(page):
            page.on("pageerror", lambda e: errors.append("pageerror: %s" % e))
            page.on("console", lambda m: errors.append("console %s: %s" % (m.type, m.text))
                    if m.type == "error" and "Failed to load resource" not in m.text and "ERR_" not in m.text else None)

        print("== студент: вход, список, поиск")
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, user_agent=IPHONE, is_mobile=True, has_touch=True)
        page = ctx.new_page()
        watch(page)
        page.goto(base)
        page.wait_for_selector(".digit")
        page.wait_for_function("document.querySelector('.welcome .panorama').getBBox().width > 0")
        check(page.locator(".brand-logo").evaluate("img => img.complete && img.naturalWidth > 0") and
              page.locator(".welcome .panorama use").get_attribute("href") == "/scenes.svg#bridge" and
              page.evaluate("document.documentElement.dataset.theme") == "light",
              "первый вход открывается в светлой теме с логотипом и рисунком моста")
        page.screenshot(path=str(SHOTS / "01-login.png"))
        page.locator(".digit").first.click()
        page.keyboard.type("111111")
        page.wait_for_selector(".error:not([hidden])")
        check("Неверный код" in page.locator(".error").inner_text() and "Осталось попыток: 7" in page.locator(".error").inner_text(),
              "неверный код → сообщение и число оставшихся попыток")
        page.locator(".digit").first.click()
        page.keyboard.type(grp["code"])
        page.wait_for_selector(".section-card")
        check(page.locator(".section-card").count() == 2 and page.locator(".lecture").count() == 0,
              "студент сначала видит предметы, а не общий список лекций")
        check(page.locator(".section-title").all_inner_texts() == ["Основы алгоритмизации", "Базы данных"] and
              page.locator(".section-code").all_inner_texts() == ["МДК.01.02"] and
              "2 лекции" in page.locator(".section-card").last.inner_text() and
              page.locator(".pinned-pill").count() == 1,
              "предмет с закреплённой лекцией стоит первым, на карточках видны счётчики")
        page.locator(".section-card", has_text="МДК.01.02").click()
        page.wait_for_selector(".subject-heading")
        check(page.locator(".hero-title").inner_text() == "Базы данных" and
              page.locator(".hero-stat").inner_text() == "МДК.01.02 · 2 лекции",
              "внутри предмета код отделён от названия и показан рядом с количеством лекций")
        page.get_by_role("link", name="Все предметы", exact=True).click()
        page.wait_for_selector(".section-card")
        check("null" not in page.locator(".content").inner_text(), "в списке нет лишнего текста «null»")
        check(page.locator(".new-pill").count() == 0, "первый вход: уже существующие лекции не помечены новыми")
        page.fill("input[type=search]", "Иванова")
        check(page.locator(".lecture").count() == 3 and
              page.locator(".lecture h3").first.inner_text() == "Сложность алгоритмов",
              "поиск с экрана предметов ищет по всем лекциям, закреплённая показана первой")
        page.select_option("select[aria-label='Сортировка лекций']", "title")
        check(page.locator(".lecture h3").all_inner_texts() == ["Сложность алгоритмов", "Введение в SQL", "Реляционная модель данных"],
              "сортировка по названию: закреплённая сверху, остальные по алфавиту")
        page.select_option("select[aria-label='Сортировка лекций']", "subject")
        check(page.locator(".lecture h3").all_inner_texts() == ["Сложность алгоритмов", "Введение в SQL", "Реляционная модель данных"],
              "сортировка по предмету: закреплённая сверху, остальные сгруппированы по предмету")
        page.reload()
        page.wait_for_selector(".section-card")
        check(page.locator("select[aria-label='Сортировка лекций']").input_value() == "subject" and
              page.locator(".new-pill").count() == 0,
              "выбранная сортировка сохраняется после перезагрузки, пометки новых повторно не появляются")
        page.fill("input[type=search]", "Иванова")
        check(page.locator(".lecture h3").all_inner_texts() == ["Сложность алгоритмов", "Введение в SQL", "Реляционная модель данных"],
              "после перезагрузки поиск снова показывает лекции в выбранной сортировке")
        page.evaluate("localStorage.setItem('lecture-last-visit', '1')")
        page.reload()
        page.wait_for_selector(".section-card")
        check(page.locator(".new-pill").count() == 2 and "новых: 3" in page.locator(".hero-stat").inner_text(),
              "новые лекции посчитаны в шапке и отмечены на карточках предметов")
        page.fill("input[type=search]", "Иванова")
        check(page.locator(".lecture .new-pill").count() == 3,
              "лекции после прошлого визита помечены новыми в результатах поиска")
        page.select_option("select[aria-label='Сортировка лекций']", "date")
        page.screenshot(path=str(SHOTS / "02-list.png"))

        print("== синхронизация: лекция добавлена с другого устройства")
        page.fill("input[type=search]", "sql")
        check(page.locator(".lecture").count() == 1, "поиск «sql» оставляет одну лекцию")
        r = teacher.post("/api/lectures", {"title": "Транзакции и индексы", "subject": "МДК.01.02 Базы данных",
                                            "group_ids": [grp["id"]]})
        new_id = r["lecture"]["id"]
        page.fill("input[type=search]", "Иванова")
        for _ in range(40):  # до 8 секунд (страница сверяет список раз в 2 с); wait_for_function не годится: CSP запрещает eval
            if page.locator(".lecture").count() == 4:
                break
            time.sleep(0.2)
        check(page.locator(".lecture").count() == 4, "новая лекция появилась в поиске без перезагрузки")
        check(page.locator(".lecture", has_text="Транзакции и индексы").locator(".new-pill").count() == 1 and page.locator(".new-pill").count() == 4,
              "появившаяся при синхронизации лекция помечена новой, прежние пометки в этом сеансе сохранились")
        check("Транзакции и индексы" in page.locator("#toast").inner_text() or page.locator(".lecture h3", has_text="Транзакции").count() == 1,
              "студент увидел новую лекцию (уведомление или карточка)")
        page.fill("input[type=search]", "транзакц")
        check(page.locator(".lecture").count() == 1, "после обновления поиск по-прежнему работает")
        # лекция для другой группы студента не касается
        teacher.post("/api/lectures", {"title": "Чужая", "subject": "x", "group_ids": [other["id"]]})
        time.sleep(3)
        page.fill("input[type=search]", "Иванова")
        check(page.locator(".lecture").count() == 4, "лекция чужой группы в список не попадает")
        teacher.req("DELETE", "/api/lectures/%d" % new_id)
        for _ in range(40):
            if page.locator(".lecture").count() == 3:
                break
            time.sleep(0.2)
        check(page.locator(".lecture").count() == 3, "удалённая лекция исчезла из списка сама")
        page.fill("input[type=search]", "")
        check(page.locator(".section-card").count() == 2 and page.locator(".lecture").count() == 0,
              "после очистки поиска снова видны только предметы")

        print("== без сети")
        for _ in range(50):  # сервис-воркер должен успеть установиться и взять страницу под управление
            if page.evaluate("!!(navigator.serviceWorker && navigator.serviceWorker.controller)"):
                break
            time.sleep(0.2)
        check(page.evaluate("!!(navigator.serviceWorker && navigator.serviceWorker.controller)"), "сервис-воркер установлен")
        ctx.set_offline(True)
        page.wait_for_selector("#netbar:not([hidden])")
        check("Нет подключения" in page.locator("#netbar").inner_text(), "показана полоса «Нет подключения»")
        page.reload()
        page.wait_for_selector(".login-card")
        check("Нет подключения к интернету" in page.locator(".login-card").inner_text(),
              "страница открывается без сети и объясняет, что случилось")
        page.screenshot(path=str(SHOTS / "03-offline.png"))
        ctx.set_offline(False)
        page.wait_for_selector(".section-card", timeout=15000)
        check(page.locator(".section-card").count() == 2, "связь вернулась → страница сама загрузила предметы")
        check(page.locator("#netbar").is_hidden(), "полоса «Нет подключения» скрылась")
        # Отдельный случай: сеть есть, но первый запрос не прошёл (сервер ещё поднимается). Экран не должен залипнуть.
        blocked = {"was": False}
        def fail_first(route):
            if not blocked["was"]:
                blocked["was"] = True
                route.abort()
            else:
                route.continue_()
        page.route("**/api/me", fail_first)
        page.reload()
        page.wait_for_selector(".login-card")
        check("Нет подключения к интернету" in page.locator(".login-card").inner_text(),
              "первый запрос не прошёл → показан экран без сети")
        page.wait_for_selector(".section-card", timeout=15000)
        check(page.locator(".section-card").count() == 2, "сеть уже есть → портал сам ушёл с экрана «Нет подключения» без перезагрузки")
        page.unroute("**/api/me")
        page.get_by_role("link", name="Профиль").click()
        page.wait_for_selector(".profile-overview")
        profile = page.locator("body").inner_text()
        check(profile.count("Студент") == 1 and profile.count("Вход по коду группы") == 1 and
              profile.count(grp["name"]) == 1 and grp["name"] in page.locator(".brand-sub").inner_text(),
              "в профиле студента группа, роль и способ входа указаны по одному разу")
        check(page.locator(".install").count() == 0, "в iPhone-браузере предложений Android нет")
        ctx.close()

        print("== горизонтальная прокрутка")
        ctx = browser.new_context(viewport={"width": 360, "height": 740}, user_agent=IPHONE, is_mobile=True, has_touch=True)
        page = ctx.new_page()
        watch(page)
        page.goto(base)
        page.wait_for_selector(".digit")
        page.locator(".digit").first.click()
        page.keyboard.type(grp["code"])
        page.wait_for_selector(".section-card")
        for url in ("/#/", "/#/profile"):
            page.goto(base + url)
            page.wait_for_timeout(400)
            check(page.evaluate("document.documentElement.scrollWidth") <= 360, "%s: нет горизонтальной прокрутки" % url)
        ctx.close()

        print("== Android: браузер и приложение")
        app_dir = srv.data / "app"
        app_dir.mkdir()
        (app_dir / "lecture-portal.apk").write_bytes(b"PK\x03\x04" + b"0" * 2048)
        (app_dir / "version.json").write_text('{"version_code": 3, "version_name": "1.2.0"}', encoding="utf-8")
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, user_agent=ANDROID, is_mobile=True, has_touch=True)
        page = ctx.new_page()
        watch(page)
        page.goto(base)
        page.wait_for_selector(".digit")
        check("Скачать APK" in page.locator(".install").inner_text(), "обычный Chrome на Android: предложено скачать APK")
        check(page.locator(".install a[href='/download/app.apk']").count() == 1, "ссылка ведёт на /download/app.apk")
        page.screenshot(path=str(SHOTS / "04-android-promo.png"))
        page.locator(".install button[aria-label='Закрыть']").click()
        page.reload()
        page.wait_for_selector(".digit")
        check(page.locator(".install").count() == 0, "закрытое предложение больше не показывается")
        ctx.close()

        for ver, expect in ((1, True), (3, False)):
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                                      user_agent=ANDROID + " LecturePortalApp/%d" % ver)
            page = ctx.new_page()
            watch(page)
            page.goto(base)
            page.wait_for_selector(".digit")
            page.locator(".digit").first.click()
            page.keyboard.type(grp["code"])
            page.wait_for_selector(".section-card")
            shown = page.locator(".install", has_text="новая версия").count() == 1
            check(shown == expect, "приложение версии %d: баннер обновления %s" % (ver, "показан" if expect else "скрыт"))
            if expect:
                page.screenshot(path=str(SHOTS / "05-app-update.png"))
                check(page.locator(".install a[href='/download/app.apk']").count() == 1, "в баннере ссылка на скачивание")
            page.get_by_role("link", name="Профиль").click()
            page.wait_for_selector(".profile-overview")
            check("версия %d" % ver in page.locator(".content").inner_text(), "в профиле видна версия приложения %d" % ver)
            ctx.close()

        print("== Android: новая версия появляется, пока приложение открыто")
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                                  user_agent=ANDROID + " LecturePortalApp/3")
        page = ctx.new_page()
        watch(page)
        page.goto(base)
        page.wait_for_selector(".digit")
        page.locator(".digit").first.click()
        page.keyboard.type(grp["code"])
        page.wait_for_selector(".section-card")
        check(page.locator(".install", has_text="новая версия").count() == 0, "версия 3 = серверной: баннера нет")
        (app_dir / "version.json").write_text('{"version_code": 4, "version_name": "1.2.1"}', encoding="utf-8")
        try:
            page.wait_for_selector(".install:has-text('новая версия')", timeout=45000)
            appeared = True
        except Exception:
            appeared = False
        check(appeared, "новая версия на сервере: баннер появился сам, без перезапуска приложения")
        check(page.locator(".section-card").count() >= 1, "экран предметов при этом на месте")
        ctx.close()


        print("== библиотека: студент")
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, user_agent=IPHONE, is_mobile=True, has_touch=True)
        page = ctx.new_page()
        watch(page)
        page.goto(base)
        page.wait_for_selector(".digit")
        page.locator(".digit").first.click()
        page.keyboard.type(grp["code"])
        page.wait_for_selector(".section-card")
        check(page.locator(".tabbar .tab").count() == 3, "у студента 3 вкладки (лекции, книги, профиль)")
        page.get_by_role("link", name="Книги").click()
        page.wait_for_selector(".section-card")
        check(page.locator(".section-card").count() == 2 and page.locator(".book-card").count() == 0,
              "студент сначала видит разделы библиотеки, а не общий список книг")
        check(page.locator(".section-title").all_inner_texts() == ["Системы", "Основы ИБ"] and
              page.locator(".section-code").all_inner_texts() == ["МДК.02", "ОП.01"] and
              page.locator(".pinned-pill").count() == 1,
              "на карточках разделов видны названия и пометка о важной книге")
        check("Черновик" not in page.locator(".content").inner_text(), "черновика без файла в списке нет")
        check(page.get_by_role("link", name="Добавить книгу").count() == 0, "студенту кнопки добавления нет")
        page.screenshot(path=str(SHOTS / "07-library.png"))
        # Временные книги с разными названиями, разделами и датами добавления: проверяем сортировку и разделы.
        temp_books = []
        for title, category in (("Языки программирования", "АА.01 Первый раздел"),
                                ("Алгоритмы и структуры данных", "ЯЯ.02 Последний раздел"),
                                ("Математический анализ", "ММ.01 Средний раздел")):
            temp_books.append(add_book(title=title, category=category, link="https://example.org/sort"))
            time.sleep(1.1)  # дата добавления хранится с точностью до секунды
        for _ in range(40):
            if page.locator(".section-card").count() == 5:
                break
            time.sleep(0.2)
        check(page.locator(".section-card").count() == 5 and page.locator(".book-card").count() == 0,
              "новые разделы появились на экране библиотеки без перезагрузки")
        check(page.locator(".section-title").all_inner_texts() == [
                  "Системы", "Первый раздел", "Средний раздел", "Основы ИБ", "Последний раздел"] and
              page.locator(".section-code").all_inner_texts() == ["МДК.02", "АА.01", "ММ.01", "ОП.01", "ЯЯ.02"],
              "раздел с закреплённой книгой стоит первым, остальные идут по алфавиту")
        page.fill("input[type=search]", "Шаньгин")
        check(page.locator(".book-card").count() == 5,
              "поиск с экрана разделов ищет по всем книгам")
        titles = lambda: page.locator(".book-card h3").all_inner_texts()
        check(titles() == ["Операционные системы", "Алгоритмы и структуры данных", "Математический анализ",
                           "Основы информационной безопасности", "Языки программирования"],
              "книги по умолчанию: закреплённая сверху, остальные по названию")
        page.select_option("select[aria-label='Сортировка книг']", "date")
        check(titles() == ["Операционные системы", "Математический анализ", "Алгоритмы и структуры данных",
                           "Языки программирования", "Основы информационной безопасности"],
              "сортировка книг по дате: закреплённая сверху, остальные сначала новые")
        page.select_option("select[aria-label='Сортировка книг']", "category")
        check(titles() == ["Операционные системы", "Языки программирования", "Математический анализ",
                           "Основы информационной безопасности", "Алгоритмы и структуры данных"],
              "сортировка книг по разделу: закреплённая сверху, остальные по разделам")
        page.reload()
        page.wait_for_selector(".section-card")
        check(page.locator("select[aria-label='Сортировка книг']").input_value() == "category",
              "выбранная сортировка книг сохраняется после перезагрузки")
        page.fill("input[type=search]", "Шаньгин")
        check(titles()[1] == "Языки программирования",
              "после перезагрузки поиск снова показывает книги в выбранной сортировке")
        page.fill("input[type=search]", "")
        check(page.locator(".section-card").count() == 5 and page.locator(".book-card").count() == 0,
              "после очистки поиска снова видны только разделы библиотеки")
        page.locator(".section-card", has_text="ЯЯ.02").click()
        page.wait_for_selector(".book-card")
        check(page.locator(".book-card").count() == 1 and
              page.locator(".hero-title").inner_text() == "Последний раздел" and
              page.locator(".hero-stat").inner_text() == "ЯЯ.02 · 1 книга",
              "нажатие на раздел открывает только книги этого раздела")
        page.locator("button[aria-label=Назад]").click()
        page.wait_for_selector(".section-card")
        check(page.locator(".section-card").count() == 5,
              "кнопка «Назад» возвращает к разделам библиотеки")
        page.fill("input[type=search]", "Шаньгин")
        page.select_option("select[aria-label='Сортировка книг']", "title")
        for b in temp_books:
            teacher.req("DELETE", "/api/books/%d" % b["id"])
        for _ in range(40):
            if page.locator(".book-card").count() == 2:
                break
            time.sleep(0.2)
        check(page.locator(".book-card").count() == 2, "временные книги для проверки сортировки удалены")
        page.fill("input[type=search]", "ОПЕРАЦИОН")
        check(page.locator(".book-card").count() == 1, "поиск по названию без учёта регистра")
        page.fill("input[type=search]", "шаньгин")
        check(page.locator(".book-card").count() == 2, "поиск по автору")
        page.fill("input[type=search]", "")
        page.locator(".section-card", has_text="МДК.02").click()
        page.wait_for_selector(".book-card")
        check(page.locator(".book-card").count() == 1 and
              page.locator(".book-card h3").first.inner_text() == "Операционные системы",
              "в разделе видны только его книги, черновик студенту скрыт")
        page.locator("button[aria-label=Назад]").click()
        page.wait_for_selector(".section-card")
        page.fill("input[type=search]", "шаньгин")
        check(page.locator(".book-card").count() == 2,
              "после возврата к разделам поиск по всем книгам снова работает")

        # синхронизация: преподаватель добавляет книгу с другого устройства
        nb = add_book(title="Сети и телекоммуникации", category="МДК.03 Сети", link="https://example.org/net")
        for _ in range(40):
            if page.locator(".book-card").count() == 3:
                break
            time.sleep(0.2)
        check(page.locator(".book-card").count() == 3, "новая книга появилась в каталоге без перезагрузки")
        check("Сети и телекоммуникации" in page.locator("#toast").inner_text(), "студент получил уведомление о новой книге")
        teacher.req("POST", "/api/books/%d/file" % b_draft["id"], raw=PDF, headers={"X-Filename": _q("Черновик.pdf")})
        for _ in range(40):
            if page.locator(".book-card").count() == 4:
                break
            time.sleep(0.2)
        check(page.locator(".book-card").count() == 4, "книга, у которой появился файл, стала видна студенту")
        teacher.req("DELETE", "/api/books/%d" % nb["id"])
        for _ in range(40):
            if page.locator(".book-card").count() == 3:
                break
            time.sleep(0.2)
        check(page.locator(".book-card").count() == 3, "удалённая книга исчезла из списка сама")

        page.locator(".book-card", has_text="Основы информационной").click()
        page.wait_for_selector(".book-head")
        check(page.get_by_role("link", name="Читать").get_attribute("href") == "/files/book/%d" % b_pdf["id"], "кнопка «Читать» ведёт на файл книги")
        check(page.get_by_role("link", name="Скачать").get_attribute("href").endswith("?download=1"), "есть кнопка «Скачать»")
        check("Свободная лицензия" in page.locator(".content").inner_text(), "показан источник и основание размещения")
        check(page.get_by_role("link", name="Изменить").count() == 0, "студент не видит «Изменить»")
        page.screenshot(path=str(SHOTS / "08-book.png"))
        resp = page.request.get(base + "/files/book/%d" % b_pdf["id"])
        check(resp.status == 200 and resp.body().startswith(b"%PDF"), "файл книги открывается у вошедшего студента")
        page.get_by_role("link", name="Назад").click() if page.get_by_role("link", name="Назад").count() else page.locator("button[aria-label=Назад]").click()
        page.wait_for_selector(".book-card")
        check(page.locator("input[type=search]").input_value() == "шаньгин",
              "после возврата из книги поиск по библиотеке сохранён")
        link_card = page.locator(".book-card", has_text="Операционные")
        link_card.click()
        page.wait_for_selector(".book-head")
        ext = page.get_by_role("link", name="Открыть на example.org")
        check(ext.count() == 1 and ext.get_attribute("rel") == "noopener noreferrer" and ext.get_attribute("href") == "https://example.org/os",
              "книга по ссылке: безопасная внешняя ссылка")
        ctx.close()
        anon = ctx = browser.new_context(viewport={"width": 390, "height": 844})
        resp = ctx.request.get(base + "/files/book/%d" % b_pdf["id"])
        check(resp.status == 401, "без входа файл книги не отдаётся")
        ctx.close()

        print("== избранное, недавние и настройки чтения")
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, user_agent=IPHONE, is_mobile=True, has_touch=True)
        page = ctx.new_page()
        watch(page)
        page.goto(base)
        page.wait_for_selector(".digit")
        page.locator(".digit").first.click()
        page.keyboard.type(grp["code"])
        page.wait_for_selector(".section-card")
        page.locator(".section-card", has_text="Основы алгоритмизации").click()
        page.wait_for_selector(".lecture")
        lecture_fav = page.locator(".material-card", has_text="Сложность алгоритмов").locator(".favorite-btn")
        lecture_fav.click()
        check(lecture_fav.get_attribute("aria-pressed") == "true" and page.locator(".lecture").count() == 1,
              "звёздочка добавляет лекцию в избранное и не открывает карточку")
        page.locator(".quick-seg button", has_text="Избранное").click()
        check(page.locator(".lecture h3").all_inner_texts() == ["Сложность алгоритмов"],
              "внутри предмета «Избранное» показывает только отмеченную лекцию этого предмета")
        page.locator(".quick-seg button", has_text="Все").click()
        page.locator("button[aria-label=Назад]").click()
        page.wait_for_selector(".section-card")
        page.locator(".section-card", has_text="МДК.01.02").click()
        page.wait_for_selector(".lecture")
        check(page.locator(".lecture").count() == 2,
              "в предмете видны только его лекции")
        page.locator(".lecture h3", has_text="Введение в SQL").click()
        page.wait_for_selector(".favorite-btn.with-text")
        page.go_back()
        page.wait_for_selector(".lecture")
        page.locator(".quick-seg button", has_text="Недавние").click()
        check(page.locator(".lecture h3").all_inner_texts() == ["Введение в SQL"],
              "открытая лекция появляется в «Недавних» своего предмета")
        page.locator(".quick-seg button", has_text="Все").click()
        page.get_by_role("link", name="Книги").click()
        page.wait_for_selector(".section-card")
        page.locator(".section-card", has_text="МДК.02").click()
        page.wait_for_selector(".book-card")
        page.locator(".material-card", has_text="Операционные системы").locator(".favorite-btn").click()
        page.locator(".quick-seg button", has_text="Избранное").click()
        check(page.locator(".book-card h3").all_inner_texts() == ["Операционные системы"],
              "внутри раздела «Избранное» показывает только отмеченную книгу этого раздела")
        page.locator(".quick-seg button", has_text="Все").click()
        page.locator("button[aria-label=Назад]").click()
        page.wait_for_selector(".section-card")
        page.locator(".section-card", has_text="ОП.01").click()
        page.wait_for_selector(".book-card")
        page.locator(".book-card h3", has_text="Основы информационной безопасности").click()
        page.wait_for_selector(".book-head")
        page.go_back()
        page.wait_for_selector(".book-card")
        page.locator(".quick-seg button", has_text="Недавние").click()
        check(page.locator(".book-card h3").all_inner_texts() == ["Основы информационной безопасности"],
              "открытая книга появляется в «Недавних» своего раздела")
        page.get_by_role("link", name="Профиль").click()
        page.wait_for_selector("a[href='#/saved']")
        check(page.locator("a[href='#/saved']").evaluate("""card => {
            const arrow = card.lastElementChild.getBoundingClientRect();
            const text = card.querySelector('.grow').getBoundingClientRect();
            return arrow.left >= text.right && arrow.top < text.bottom && arrow.bottom > text.top;
        }"""), "в профиле стрелка перехода к избранному находится справа от текста")
        saved_card_text = page.locator("a[href='#/saved']").inner_text()
        check("В избранном: 2" in saved_card_text and "недавних: 2" in saved_card_text,
              "в профиле посчитаны избранные и недавние материалы")
        page.locator("a[href='#/saved']").click()
        page.wait_for_selector(".saved-section")
        saved_text = page.locator(".content").inner_text()
        check(page.locator(".saved-section").count() == 2 and
              all(title in saved_text for title in ("Сложность алгоритмов", "Введение в SQL",
                                                     "Операционные системы", "Основы информационной безопасности")),
              "страница «Избранное и недавние» показывает лекции и книги")
        page.get_by_role("link", name="Профиль").click()
        page.wait_for_selector(".reading-settings")
        page.get_by_role("button", name="Включить тёмную тему").click()
        check(page.evaluate("document.documentElement.dataset.theme") == "dark" and
              page.locator(".reading-settings [data-theme-value=dark]").get_attribute("aria-pressed") == "true" and
              page.locator(".reading-settings [data-theme-value=light]").get_attribute("aria-pressed") == "false" and
              page.locator(".theme-key").get_attribute("aria-label") == "Включить светлую тему",
              "переключатель в шапке и кнопки в профиле показывают одну и ту же тему")
        page.locator(".reading-settings button", has_text="Светлая").click()
        page.locator(".reading-settings button", has_text="Очень крупный").click()
        check(page.evaluate("document.documentElement.dataset.theme") == "light" and
              page.evaluate("document.documentElement.dataset.textSize") == "xlarge" and
              page.locator(".reading-preview").evaluate("e => getComputedStyle(e).fontSize") == "20px" and
              page.evaluate("document.documentElement.scrollWidth") <= 390,
              "светлая тема и крупный текст применяются сразу без горизонтальной прокрутки")
        page.screenshot(path=str(SHOTS / "14-reading-settings.png"))
        page.reload()
        page.wait_for_selector(".reading-settings")
        check(page.evaluate("document.documentElement.dataset.theme") == "light" and
              page.evaluate("document.documentElement.dataset.textSize") == "xlarge" and
              page.locator(".reading-settings button", has_text="Светлая").get_attribute("aria-pressed") == "true" and
              page.locator(".reading-settings button", has_text="Очень крупный").get_attribute("aria-pressed") == "true",
              "настройки чтения сохраняются после перезагрузки")
        check(page.locator(".reading-settings .h2").evaluate("e => getComputedStyle(e).fontSize") == "22.5px" and
              page.locator(".reading-settings .settings-seg button", has_text="Очень крупный").evaluate(
                  "e => getComputedStyle(e).fontSize") == "16.25px",
              "крупный текст увеличивает заголовки и подписи настроек, а не только пример")
        page.get_by_role("link", name="Лекции").click()
        page.wait_for_selector(".hero-title")
        hero = page.evaluate("""() => {
            const hero = document.querySelector('.hero'); const title = document.querySelector('.hero-title');
            const sub = document.querySelector('.hero-sub');
            return {bg: getComputedStyle(document.documentElement).backgroundColor, image: getComputedStyle(hero).backgroundImage,
                    color: getComputedStyle(title).color,
                    sub: getComputedStyle(sub).color};
        }""")
        check(hero["color"] == "rgb(25, 46, 67)" and hero["bg"] == "rgb(250, 249, 244)" and
              hero["image"] == "none" and hero["sub"] == "rgb(84, 101, 116)",
              "светлая тема: заголовок и подзаголовок героя читаются на светлом фоне")
        page.locator(".section-card", has_text="Основы алгоритмизации").click()
        page.wait_for_selector(".lecture")
        heading_size = page.locator(".hero-title").evaluate("e => parseFloat(getComputedStyle(e).fontSize)")
        check(30 <= heading_size <= 31 and
              page.locator(".lecture h3").first.evaluate("e => getComputedStyle(e).fontSize") == "22.5px" and
              page.locator(".lecture .meta").first.evaluate("e => getComputedStyle(e).fontSize") == "17.5px" and
              page.evaluate("document.documentElement.scrollWidth") <= 390,
              "крупный текст увеличивает заголовок, название лекции и дату без горизонтальной прокрутки")
        page.locator(".favorite-btn").first.click()
        page.wait_for_selector("#toast.show")
        page.wait_for_timeout(300)  # ждём завершения плавного появления уведомления
        toast_colors = page.evaluate("""() => {
            const s = getComputedStyle(document.getElementById('toast'));
            return [s.backgroundColor, s.color];
        }""")
        check(toast_colors == ["rgb(255, 254, 251)", "rgb(25, 46, 67)"],
              "светлая тема: всплывающее уведомление не сливается с фоном")
        ctx.close()

        print("== настройки чтения: системная тема и узкий экран")
        ctx = browser.new_context(viewport={"width": 360, "height": 740}, user_agent=IPHONE, is_mobile=True,
                                  has_touch=True, color_scheme="light")
        ctx.add_init_script("localStorage.setItem('portal-theme','system');"
                            "localStorage.setItem('portal-text-size','xlarge');")
        page = ctx.new_page()
        watch(page)
        page.goto(base)
        page.wait_for_selector(".digit")
        check(page.evaluate("document.documentElement.dataset.theme") == "light",
              "тема «Как в системе» следует светлой теме устройства")
        login_seg = page.evaluate("""() => {
            const seg = document.querySelector('.login-card .seg');
            const buttons = [...seg.querySelectorAll('button')];
            return {fits: seg.scrollWidth <= seg.clientWidth &&
                    buttons.every(b => b.scrollWidth <= b.clientWidth + 1),
                    pageFits: document.documentElement.scrollWidth <= 360};
        }""")
        check(login_seg["fits"] and login_seg["pageFits"],
              "на экране 360 px при крупном тексте вкладки входа не выходят за карточку")
        page.emulate_media(color_scheme="dark")
        page.wait_for_timeout(100)
        check(page.evaluate("document.documentElement.dataset.theme") == "dark" and
              page.locator(".theme-key").get_attribute("aria-label") == "Включить светлую тему",
              "тема «Как в системе» переключается на тёмную вслед за устройством")
        ctx.close()

        print("== библиотека: преподаватель добавляет книгу через форму")
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, user_agent=IPHONE, is_mobile=True, has_touch=True)
        ctx.add_cookies([{"name": "sid", "value": teacher.cookie, "url": base}])
        page = ctx.new_page()
        watch(page)
        page.goto(base + "/#/library")
        page.wait_for_selector(".section-card")
        page.fill("input[type=search]", "Шаньгин")
        page.wait_for_selector(".book-card")
        check(page.locator(".book-card .badge.off", has_text="нет файла").count() == 0, "у готовых книг нет пометки «нет файла»")
        page.get_by_role("link", name="Добавить книгу").click()
        page.wait_for_selector("form input[type=text]")
        check(page.locator("form :required").count() == 2 and
              page.locator("form :required").evaluate_all("fields => fields.every(f => f.labels.length === 1)"),
              "у обязательных полей книги есть связанные подписи")
        page.screenshot(path=str(SHOTS / "09-book-form.png"))
        pin = page.locator(".pin-toggle input[type=checkbox]")
        check(page.locator(".pin-toggle").count() == 1 and not pin.is_checked(),
              "в форме книги есть выключенный переключатель закрепления")
        page.locator(".pin-toggle").click()
        check(pin.is_checked(), "нажатие на карточку закрепления включает его")
        page.get_by_role("button", name="Добавить в библиотеку").click()
        page.wait_for_selector(".error:not([hidden])")
        check("название" in page.locator(".error").inner_text().lower() and
              page.locator("#book-title:focus[aria-invalid=true]").count() == 1 and
              page.locator(".field:has(#book-title) .error").is_visible(),
              "пустая форма книги: фокус и подсказка у названия")
        inputs = page.locator("form input[type=text]")
        inputs.nth(0).fill("Компьютерные сети")
        page.locator("form input[type=file]").set_input_files({"name": "Сети.pdf", "mimeType": "application/pdf", "buffer": PDF})
        page.get_by_role("button", name="Добавить в библиотеку").click()
        check(page.locator("#book-category:focus[aria-describedby=form-error]").count() == 1 and
              page.locator(".field:has(#book-category) .error").is_visible() and
              pin.is_checked() and inputs.nth(0).input_value() == "Компьютерные сети",
              "ошибка раздела книги сохраняет введённые данные и закрепление")
        inputs.nth(2).fill("МДК.03 Сети")
        page.locator("#book-year").fill("1700")
        page.get_by_role("button", name="Добавить в библиотеку").click()
        check(page.locator("#book-year:focus[aria-invalid=true]").count() == 1 and
              "1800" in page.locator(".field:has(#book-year) .error").inner_text(),
              "ошибка года издания видна у поля с допустимым диапазоном")
        page.locator("#book-year").fill("2024")
        page.locator("#book-link").fill("без адреса")
        page.get_by_role("button", name="Добавить в библиотеку").click()
        page.wait_for_selector("#book-link:focus[aria-invalid=true]")
        check(page.locator(".field:has(#book-link) .error").is_visible() and pin.is_checked(),
              "ошибка ссылки от сервера возвращает фокус к ссылке и сохраняет закрепление")
        page.locator("#book-link").fill("")
        check("Сети.pdf" in page.locator(".file-row").inner_text(), "выбранный файл показан в форме")
        page.get_by_role("button", name="Добавить в библиотеку").click()
        page.wait_for_selector(".book-head")
        check(page.get_by_role("link", name="Читать").count() == 1, "книга добавлена, файл загружен: есть «Читать»")
        check(page.locator(".pinned-pill").count() == 1, "на странице закреплённой книги есть пометка «Важно»")
        check(page.get_by_role("link", name="Изменить").count() == 1, "автор видит «Изменить»")
        page.get_by_role("link", name="Изменить").click()
        page.wait_for_selector("form input[type=text]")
        check(page.locator("form input[type=text]").nth(0).input_value() == "Компьютерные сети", "форма правки заполнена")
        check(page.locator(".pin-toggle input[type=checkbox]").is_checked(),
              "в форме правки закрепление книги осталось включённым")
        ctx.close()


        print("== библиотека: массовая загрузка")
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, user_agent=IPHONE, is_mobile=True, has_touch=True)
        ctx.add_cookies([{"name": "sid", "value": teacher.cookie, "url": base}])
        page = ctx.new_page()
        watch(page)
        page.goto(base + "/#/library")
        page.wait_for_selector(".section-card")
        page.get_by_role("link", name="Загрузить несколько").click()
        page.wait_for_selector(".import-row, input[type=file]", state="attached")
        page.locator("input[type=file]").set_input_files([
            {"name": "Основы_ИБ_2023.pdf", "mimeType": "application/pdf", "buffer": PDF},
            {"name": "Сети.djvu", "mimeType": "image/vnd.djvu", "buffer": DJVU},
            {"name": "Подделка.pdf", "mimeType": "application/pdf", "buffer": "это совсем не PDF".encode("utf-8") * 5},
            {"name": "вирус.exe", "mimeType": "application/octet-stream", "buffer": b"MZ" + bytes(50)},
        ])
        page.wait_for_selector(".import-row")
        check(page.locator(".import-row").count() == 3, "в списке 3 файла, .exe отклонён сразу")
        check("вирус.exe" in page.locator(".error").inner_text(), "про отклонённый файл сказано")
        titles = [page.locator(".import-row input").nth(i).input_value() for i in range(3)]
        check(titles[:2] == ["Основы ИБ 2023", "Сети"], "названия взяты из имён файлов: %s" % titles)
        page.screenshot(path=str(SHOTS / "11-book-import.png"))
        page.get_by_role("button", name="Загрузить: 3").click()
        page.wait_for_selector(".error:not([hidden]):has-text('категори'), .error:not([hidden]):has-text('дисциплин')")
        check(page.locator(".import-row").count() == 3, "без дисциплины загрузка не начинается")
        page.locator("input[list=import-cats]").fill("МДК.04 Импорт")
        page.get_by_role("button", name="Загрузить: 3").click()
        page.wait_for_selector(".error:not([hidden]):has-text('не удалось')", timeout=15000)
        check("Загружено: 2, не удалось: 1" in page.locator(".error").inner_text(), "итог: 2 загружены, 1 нет")
        check(page.locator(".import-row", has_text="Подделка").inner_text().count("Ошибка") == 1, "у неудачной книги написана причина")
        check(page.locator(".import-row", has_text="Готово").count() == 2, "две книги помечены «Готово»")
        page.screenshot(path=str(SHOTS / "12-book-import-result.png"))
        page.locator(".import-row", has_text="Подделка").get_by_role("button", name="Убрать из списка").click()
        check(page.get_by_role("button", name="Загрузить").is_disabled(), "после удаления неудачной строки загружать нечего")
        got = teacher.get("/api/books?category=" + _q("МДК.04 Импорт"))["books"]
        by = {b["title"]: b for b in got}
        check(set(by) == {"Основы ИБ 2023", "Сети", "Подделка"}, "в каталоге: %s" % sorted(by))
        check(by["Сети"]["file"]["ext"] == "djvu" and by["Основы ИБ 2023"]["file"]["ext"] == "pdf", "файлы прикреплены с нужными форматами")
        check(by["Подделка"]["file"] is None, "у неудачной книги файла нет")
        stud = Client(srv.port)
        stud.post("/api/login/student", {"code": grp["code"]})
        seen = [b["title"] for b in stud.get("/api/books?category=" + _q("МДК.04 Импорт"))["books"]]
        check(sorted(seen) == sorted(["Сети", "Основы ИБ 2023"]), "студент видит только книги с файлами: %s" % seen)
        ctx.close()

        print("== библиотека: вкладки администратора и узкий экран")
        ctx = browser.new_context(viewport={"width": 360, "height": 740}, user_agent=IPHONE, is_mobile=True, has_touch=True)
        ctx.add_cookies([{"name": "sid", "value": admin.cookie, "url": base}])
        page = ctx.new_page()
        watch(page)
        page.goto(base + "/#/library")
        page.wait_for_selector(".section-card")
        tabs = page.locator(".tabbar .tab")
        check(tabs.count() == 5, "у администратора 5 вкладок")
        clipped = [tabs.nth(i).inner_text() for i in range(tabs.count())
                   if tabs.nth(i).evaluate("e => e.scrollWidth > e.clientWidth + 1")]
        check(not clipped, "подписи вкладок помещаются на экране 360 px: %s" % clipped)
        page.screenshot(path=str(SHOTS / "10-admin-tabs.png"))
        page.goto(base + "/#/admin")
        page.wait_for_selector(".admin-seg button")
        page.wait_for_selector(".admin-group")
        check(page.evaluate("document.documentElement.scrollWidth") <= 360, "админка: нет горизонтальной прокрутки")
        admin_tabs = page.locator(".admin-seg button")
        check(admin_tabs.count() == 4, "у админки 4 вкладки")
        admin_clipped = [admin_tabs.nth(i).inner_text() for i in range(admin_tabs.count())
                         if admin_tabs.nth(i).evaluate("e => e.scrollWidth > e.clientWidth + 1")]
        check(not admin_clipped, "подписи вкладок админки помещаются: %s" % admin_clipped)
        page.get_by_role("button", name="Журнал").click()
        page.wait_for_selector(".item")
        check(page.locator(".admin-hero .plate use").get_attribute("href") == "/subjects.svg#folder",
              "значок в заголовке админки меняется при переходе к журналу")
        audit_text = page.locator(".content").inner_text()
        check("Создана группа" in audit_text, "в журнале видна запись о создании группы")
        check("Добавлена книга" in audit_text, "в журнале видна запись о добавлении книги")
        check("Вход" in audit_text, "в журнале видны входы")
        check(tr["key"] not in audit_text and grp["code"] not in audit_text, "в журнале нет ключей и кодов")
        page.select_option("select[aria-label='Фильтр по действию']", "lecture.created")
        page.fill("input[aria-label='Фильтр по пользователю']", "Иванова")
        page.get_by_role("button", name="Применить фильтр").click()
        page.wait_for_timeout(600)
        filtered_entries = page.locator(".content .item").all_inner_texts()
        check(any("Создана лекция" in entry for entry in filtered_entries) and
              not any("Создана группа" in entry for entry in filtered_entries),
              "фильтры журнала по действию и пользователю оставляют только нужные записи")
        export_href = page.get_by_role("link", name="Экспорт CSV").get_attribute("href")
        check(export_href and "action=lecture.created" in export_href and "actor=" in export_href,
              "экспорт CSV сохраняет выбранные фильтры")
        check(page.evaluate("document.documentElement.scrollWidth") <= 360, "фильтры журнала: нет горизонтальной прокрутки")
        page.get_by_role("button", name="Сбросить").click()
        page.wait_for_timeout(600)
        check("Создана группа" in page.locator(".content").inner_text(), "сброс фильтров журнала возвращает все записи")
        page.screenshot(path=str(SHOTS / "11-admin-audit.png"))
        page.get_by_role("button", name="Статистика").click()
        page.wait_for_selector(".stat")
        stats_text = page.locator(".content").inner_text()
        check(page.locator(".admin-stats .stat").count() == 6 and
              stats_text.count("Входы за 7 дней") == 1 and "Входов за всё время" in stats_text,
              "шесть основных показателей, входы за период и за всё время собраны у графика")
        check("Группы" in stats_text and "Преподаватели" in stats_text, "в статистике есть карточки групп и преподавателей")
        check("Входы за 7 дней" in stats_text and
              page.locator(".login-period button[aria-pressed='true']").inner_text() == "7 дней",
              "в статистике по умолчанию выбраны входы за 7 дней")
        check("Добавлено за 7 дней" in stats_text and
              page.locator(".added-period button[aria-pressed='true']").inner_text() == "7 дней",
              "в статистике по умолчанию выбрано добавленное за 7 дней")
        check("Скачивания" in stats_text and "файлы лекций" in stats_text and "книги" in stats_text,
              "в статистике есть скачивания файлов лекций и книг")
        check(tr["key"] not in stats_text and grp["code"] not in stats_text, "в статистике нет ключей и кодов")
        page.locator(".added-period button", has_text="14 дней").click()
        stats_text = page.locator(".content").inner_text()
        check("Добавлено за 14 дней" in stats_text and
              page.locator(".added-period button[aria-pressed='true']").inner_text() == "14 дней" and
              page.locator(".login-period button[aria-pressed='true']").inner_text() == "7 дней",
              "переключатель показывает добавленное за 14 дней и не меняет период входов")
        page.locator(".added-period button", has_text="30 дней").click()
        stats_text = page.locator(".content").inner_text()
        check("Добавлено за 30 дней" in stats_text and
              page.locator(".added-period button[aria-pressed='true']").inner_text() == "30 дней" and
              page.evaluate("document.documentElement.scrollWidth") <= 360,
              "переключатель показывает добавленное за 30 дней без горизонтальной прокрутки")
        page.locator(".login-period button", has_text="14 дней").click()
        stats_text = page.locator(".content").inner_text()
        check("Входы за 14 дней" in stats_text and
              page.locator(".login-period button[aria-pressed='true']").inner_text() == "14 дней",
              "переключатель показывает входы за 14 дней")
        page.locator(".login-period button", has_text="30 дней").click()
        stats_text = page.locator(".content").inner_text()
        check("Входы за 30 дней" in stats_text and
              page.locator(".login-period button[aria-pressed='true']").inner_text() == "30 дней" and
              page.evaluate("document.documentElement.scrollWidth") <= 360,
              "переключатель показывает входы за 30 дней без горизонтальной прокрутки")
        page.get_by_role("button", name="Журнал").click()
        page.wait_for_selector("select[aria-label='Фильтр по действию']")
        page.get_by_role("button", name="Статистика").click()
        page.wait_for_selector(".login-period")
        page.wait_for_selector(".added-period")
        check(page.locator(".login-period button[aria-pressed='true']").inner_text() == "30 дней" and
              page.locator(".added-period button[aria-pressed='true']").inner_text() == "30 дней" and
              "Входы за 30 дней" in page.locator(".content").inner_text() and
              "Добавлено за 30 дней" in page.locator(".content").inner_text(),
              "выбранные периоды входов и добавленного сохраняются при переходе между вкладками админки")
        page.screenshot(path=str(SHOTS / "11-admin-stats.png"))
        extra = admin.post("/api/admin/users", {"full_name": "Тестов Т.Т."})["user"]
        page.on("dialog", lambda d: d.accept())
        page.get_by_role("button", name="Преподаватели").click()
        page.get_by_text("Тестов Т.Т.").wait_for()
        check(page.evaluate("document.documentElement.scrollWidth") <= 360, "преподаватели: нет горизонтальной прокрутки")
        page.locator(".item", has_text="Тестов Т.Т.").get_by_role("button", name="Отключить").click()
        page.wait_for_timeout(600)
        check(page.locator(".item", has_text="Тестов Т.Т.").count() == 0, "отключённый преподаватель скрыт из списка")
        page.locator("button", has_text="Показать отключённых").click()
        page.wait_for_timeout(400)
        check(page.locator(".item", has_text="Тестов Т.Т.").count() == 1, "отключённого преподавателя можно показать")
        page.locator(".item", has_text="Тестов Т.Т.").get_by_role("button", name="Удалить преподавателя").click()
        page.wait_for_timeout(600)
        check(page.locator(".item", has_text="Тестов Т.Т.").count() == 0, "преподаватель без материалов удалён")
        for url in ("/#/library", "/#/book/%d" % b_pdf["id"], "/#/book/new"):
            page.goto(base + url)
            page.wait_for_timeout(500)
            check(page.evaluate("document.documentElement.scrollWidth") <= 360, "%s: нет горизонтальной прокрутки" % url)

        xss = add_book(title="<img src=x onerror=window.__xss=1>", authors="<script>window.__xss=2</script>",
                       category="<b>жирный</b>", description="<svg onload=window.__xss=3>", link="https://example.org/<i>")
        for url in ("/#/library", "/#/book/%d" % xss["id"], "/#/book/edit/%d" % xss["id"]):
            page.goto(base + url)
            page.reload()
            page.wait_for_timeout(700)
            check(page.evaluate("window.__xss === undefined"), "%s: вредный код из полей книги не выполнился" % url)
            check(page.locator("img[src=x], .content script, .content svg[onload], .content b").count() == 0, "%s: разметка из полей не попала в страницу" % url)
        page.goto(base + "/#/library")
        page.wait_for_selector(".section-card")
        check("<b>жирный</b>" in page.locator(".content").inner_text(), "вредное название раздела показано как обычный текст")
        page.fill("input[type=search]", "<img")
        page.wait_for_selector(".book-card")
        check("<img src=x" in page.locator(".content").inner_text(), "вредное название книги показано как обычный текст")
        ctx.close()

        print("== преподаватель")
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, user_agent=IPHONE, is_mobile=True, has_touch=True)
        page = ctx.new_page()
        watch(page)
        page.goto(base)
        page.get_by_role("tab", name="Преподаватель").click()
        page.wait_for_selector(".key-input")
        page.locator(".key-input").click()
        page.keyboard.type(tr["key"])
        page.get_by_role("button", name="Войти").click()
        page.wait_for_selector(".section-card")
        check(page.locator(".tabbar .tab").count() == 4 and page.locator(".section-card").count() == 3,
              "у преподавателя 4 вкладки, а его лекции сначала показаны по предметам")
        page.screenshot(path=str(SHOTS / "06-teacher.png"))
        page.get_by_role("link", name="Добавить", exact=True).click()
        page.wait_for_selector(".pin-toggle")
        pin = page.locator(".pin-toggle input[type=checkbox]")
        check(page.locator("#lecture-title:required, #lecture-subject:required").count() == 2 and
              page.locator(".field.required .wrapchips[role=group]").count() == 1,
              "в форме лекции отмечены название, предмет и выбор групп")
        check(not pin.is_checked(), "в форме новой лекции закрепление выключено")
        page.locator(".pin-toggle").click()
        check(pin.is_checked(), "переключатель закрепления лекции включается нажатием на карточку")
        page.screenshot(path=str(SHOTS / "12-lecture-form.png"))
        page.locator(".pin-toggle").click()
        check(not pin.is_checked(), "переключатель закрепления лекции выключается повторным нажатием")

        other_teacher_user = admin.post("/api/admin/users", {"full_name": "Чужая статистика UI"})["user"]
        other_teacher = Client(srv.port)
        assert other_teacher.post("/api/login/teacher", {"key": other_teacher_user["key"]}).status == 200
        other_teacher.post("/api/lectures", {"title": "Чужая лекция для статистики UI", "subject": "Предмет",
                                             "group_ids": [grp["id"]]})
        other_teacher.post("/api/books", {"title": "Чужая книга для статистики UI", "category": "Раздел",
                                           "link": "https://example.org/other-stats"})
        trash_lecture = teacher.post("/api/lectures", {"title": "Лекция для корзины UI", "subject": "Предмет",
                                                       "group_ids": [grp["id"]]})["lecture"]
        trash_book = add_book(title="Книга для корзины UI", category="Раздел", link="https://example.org/trash-ui")
        teacher.req("DELETE", "/api/lectures/%d" % trash_lecture["id"])
        teacher.req("DELETE", "/api/books/%d" % trash_book["id"])
        page.once("dialog", lambda d: d.accept())  # форма лекции спросит про несохранённые изменения
        page.goto(base + "/#/profile")
        page.wait_for_selector(".profile-stats")
        check("Мои материалы" in page.locator(".content").inner_text() and
              page.locator("a[href='#/my-stats']").count() == 1 and
              page.locator("a[href='#/trash']").count() == 1,
              "в профиле преподавателя есть своя статистика и корзина")
        page.locator("a[href='#/my-stats']").click()
        page.wait_for_selector(".stats-grid")
        my_stats_text = page.locator(".content").inner_text()
        check("Сложность алгоритмов" in my_stats_text and
              "Чужая лекция для статистики UI" not in my_stats_text and
              "Чужая книга для статистики UI" not in my_stats_text and
              "Книга для корзины UI" not in my_stats_text,
              "личная статистика показывает только свои активные материалы")
        page.locator("a[href='#/trash']").click()
        page.wait_for_selector(".trash-item")
        lecture_item = page.locator(".trash-item", has_text="Лекция для корзины UI")
        check(lecture_item.count() == 1 and "осталось 30 дней" in lecture_item.inner_text(),
              "в корзине видна удалённая лекция и срок восстановления")
        lecture_item.get_by_role("button", name="Восстановить").click()
        lecture_item.wait_for(state="detached")
        check(teacher.get("/api/lectures/%d" % trash_lecture["id"]).status == 200,
              "лекция восстанавливается из корзины кнопкой в интерфейсе")
        book_item = page.locator(".trash-item", has_text="Книга для корзины UI")
        page.screenshot(path=str(SHOTS / "15-trash.png"))
        page.once("dialog", lambda d: d.accept())
        book_item.get_by_role("button", name="Удалить навсегда").click()
        book_item.wait_for(state="detached")
        check(teacher.get("/api/books/%d" % trash_book["id"]).status == 404 and
              page.evaluate("document.documentElement.scrollWidth") <= 390,
              "книга окончательно удаляется из корзины без горизонтальной прокрутки")
        teacher.req("DELETE", "/api/lectures/%d" % trash_lecture["id"])
        teacher.req("DELETE", "/api/trash/lectures/%d" % trash_lecture["id"])
        ctx.close()

        print("== предметы на компьютере")
        for i in range(8):
            r = teacher.post("/api/lectures", {"title": "Дополнительная лекция %d" % (i + 1),
                                               "subject": "МДК.9%d.0%d Очень длинное название предмета %d" % (i, i, i + 1),
                                               "group_ids": [grp["id"]]})
            assert r.status == 201, r.data
        r = teacher.post("/api/lectures", {"title": "Лекция со знаками в предмете",
                                           "subject": "МДК/01 #тест 100%",
                                           "group_ids": [grp["id"]]})
        assert r.status == 201, r.data
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        ctx.add_cookies([{"name": "sid", "value": teacher.cookie, "url": base}])
        page = ctx.new_page()
        watch(page)
        page.goto(base + "/#/")
        page.wait_for_selector(".section-card")
        check(page.locator(".section-card").count() == 12 and page.locator(".lecture").count() == 0 and
              page.evaluate("document.documentElement.scrollWidth") <= 1280,
              "на компьютере показаны предметы без общего списка лекций")
        check(page.locator(".section-grid").evaluate(
                  "el => getComputedStyle(el).gridTemplateColumns.split(' ').length") == 2,
              "на широком экране предметы стоят в две колонки")
        page.screenshot(path=str(SHOTS / "13-subjects.png"))
        page.locator(".section-card", has_text="Очень длинное название предмета 8").click()
        page.wait_for_selector(".lecture")
        check(page.locator(".lecture").count() == 1 and
              "Очень длинное название предмета 8" in page.locator(".hero-title").inner_text(),
              "длинный предмет открывается отдельным экраном только со своей лекцией")
        page.locator("button[aria-label=Назад]").click()
        page.wait_for_selector(".section-card")
        check(page.locator(".section-card").count() == 12,
              "кнопка «Назад» возвращает к предметам на компьютере")
        page.fill("input[type=search]", "Дополнительная лекция")
        check(page.locator(".lecture").count() == 8,
              "поиск на компьютере ищет лекции сразу по всем предметам")
        page.fill("input[type=search]", "")
        check(page.locator(".section-card").count() == 12 and page.locator(".lecture").count() == 0,
              "после очистки поиска снова видны только предметы")
        page.locator(".section-card", has_text="МДК/01 #тест 100%").click()
        page.wait_for_selector(".lecture")
        check(page.locator(".lecture").count() == 1 and "%2F" in page.url and "%23" in page.url and "%25" in page.url,
              "предмет со слэшем, решёткой и процентом безопасно записан в адресе")
        page.reload()
        page.wait_for_selector(".lecture")
        check(page.locator(".lecture").count() == 1 and
              page.locator(".hero-title").inner_text() == "МДК/01 #тест 100%",
              "прямая ссылка на предмет со знаками работает после перезагрузки")
        check(page.locator(".subject-heading .plate use").get_attribute("href") == "/subjects.svg#textbook",
              "для неизвестного предмета используется общий знак учебника")
        page.locator("button[aria-label=Назад]").click()
        page.wait_for_selector(".section-card")
        check(page.locator(".section-card").count() == 12,
              "из предмета со знаками можно вернуться к списку предметов")
        ctx.close()

        check(not errors, "в консоли браузера нет ошибок и нарушений CSP: %s" % errors)
        browser.close()


if __name__ == "__main__":
    main()
