import sys
from io import BytesIO
from pathlib import Path
from urllib.parse import quote
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_api import Server, Client, PDF, ADMIN_PW
from playwright.sync_api import sync_playwright

def check(srv):
    base = 'http://127.0.0.1:%s' % srv.port
    admin = Client(srv.port)
    admin.post('/api/login/admin', {'login':'admin','password':ADMIN_PW})
    groups = [admin.post('/api/admin/groups',{'name':str(i)+' ИБ'})['group'] for i in range(383,393)]
    key=admin.post('/api/admin/users',{'full_name':'Иванова А.П.'})['user']['key']
    t=Client(srv.port)
    t.post('/api/login/teacher',{'key': key})
    for i,(name,subject) in enumerate([
        ('Реляционная модель данных','Базы данных'),('Сортировка массивов','Основы алгоритмизации'),
        ('Введение в SQL','Базы данных'),('Передача данных по сети','Компьютерные сети'),
        ('Сетевые протоколы','Компьютерные сети'),('Циклы и условия','Основы алгоритмизации'),
        ('Логическая схема базы данных','Базы данных'),('Алгоритмы поиска','Основы алгоритмизации'),
        ('Адресация в сети','Компьютерные сети'),('Выборка данных из таблиц','Базы данных')
    ]):
        lec=t.post('/api/lectures',{'title':name,'subject':subject,'pinned':i==2,
            'description':'Повторите материал перед практической работой.', 'group_ids':[groups[0]['id']]})['lecture']
        if i%2==0:
            t.upload(lec['id'], 'Конспект.pdf', PDF)
    for title,author,category in [
        ('Основы информационной безопасности', 'Шаньгин В. Ф.', 'Безопасность'),
        ('Компьютерные сети', 'Таненбаум Э.', 'Сети'),
        ('Системы баз данных', 'Дейт К. Дж.', 'Базы данных')]:
        b=t.post('/api/books',{'title':title,'authors':author,'category':category,'year':2024,
            'link':'https://example.org/book','source':'Демо'})['book']
    t.req("POST", "/api/books/%d/file" % b["id"], raw=PDF, headers={"X-Filename":quote("Пример.pdf")})
    with sync_playwright() as pw:
        browser=pw.chromium.launch()
        p=browser.new_page(viewport={'width':1366,'height':860},service_workers='block')
        p.set_default_timeout(4000)
        errors=[]
        p.on('pageerror',lambda e: errors.append(str(e)))
        p.goto(base)
        def snap(name):
            if '--preview' in sys.argv:
                root=Path('preview')
                root.mkdir(exist_ok=True)
                p.screenshot(path=str(root/(name+'.png')))
        p.wait_for_selector('.digit')
        snap('login')
        p.locator('.digit').first.fill(groups[0]['code'])
        p.wait_for_selector('.section-card')
        assert p.locator('.section-card').count()==3
        assert not p.locator('.lecture').count()
        assert p.locator('.quick-label').first.inner_text() == 'Предметы'
        p.wait_for_function("""() => [...document.querySelectorAll('.section-card .plate, .panorama')]
            .every(svg => svg.getBBox().width > 0 && svg.getAttribute('aria-hidden') === 'true')""")
        assert p.locator('.section-card',has_text='Базы данных').locator('use').get_attribute('href') == '/subjects.svg#database'
        assert p.locator('.panorama use').get_attribute('href') == '/scenes.svg#bridge'
        snap('desktop')
        search=p.locator('input[type=search]')

        def check_search():
            initial=search.bounding_box()
            tabs=p.locator('.quick-seg button')
            widths=tabs.evaluate_all('tabs => tabs.map(b => b.getBoundingClientRect().width)')
            for query in ['и', 'введение в SQL конспект', 'нет совпадений ' * 6, '']:
                search.fill(query)
                assert search.bounding_box() == initial, (query, initial, search.bounding_box())
                assert tabs.evaluate_all('tabs => tabs.map(b => b.getBoundingClientRect().width)') == widths
                assert p.evaluate('document.documentElement.scrollWidth <= innerWidth')

        for w in [320,360,390,430,550,768,900,1040,1060,1200,1366]:
            p.set_viewport_size({'width':w,'height':850})
            check_search()
            if w==390: snap('mobile')
        p.set_viewport_size({'width':390,'height':844})
        heading=p.locator('.catalog-title')
        initial_height=heading.bounding_box()['height']
        search.fill('иванова   SQL конспект')
        assert p.locator('.lecture').count()==1
        assert p.locator('.hero-title').inner_text() == 'Лекции'
        assert heading.bounding_box()['height'] == initial_height
        assert p.locator('.result-count').inner_text() == '1 лекция'
        assert 'конспект' not in p.locator('.catalog-header').inner_text().lower()
        assert p.locator('.sort-wrap').is_visible() and p.locator('.clear-all').is_visible()
        assert p.locator('.lecture .tag').inner_text() == 'Базы данных'
        assert p.locator('.quick-seg button').first.inner_text().strip() == 'Все'
        p.locator('.filters-toggle').click()
        p.get_by_label('Тип материала',exact=True).select_option('pdf')
        assert p.locator('.lecture').count()==1
        search.fill('')
        assert p.locator('.lecture').count()==5
        assert heading.bounding_box()['height'] == initial_height
        snap('filter')
        p.locator('.clear-all').click()
        assert p.locator('.section-card').count()==3
        assert not p.locator('.lecture').count()
        p.get_by_label('Тип материала',exact=True).select_option('pinned')
        assert p.locator('.lecture').count()==1
        p.locator('.clear-all').click()
        assert p.locator('.section-card').count()==3
        p.locator('.filters-toggle').click()
        p.locator('.section-card',has_text='Базы данных').click()
        p.wait_for_selector('.lecture')
        assert p.locator('.lecture').count()==4
        assert p.locator('.hero-title').inner_text() == 'Базы данных'
        assert p.locator('.subject-heading .plate use').get_attribute('href') == '/subjects.svg#database'
        assert not p.locator('.lecture .tag').count()
        assert p.locator('.lecture > h3:first-child').count() == 4
        assert p.get_by_label('Сортировка лекций').locator('option').all_text_contents() == ['По дате', 'По названию']
        check_search()
        search.fill('сети')
        assert not p.locator('.lecture').count()
        search.fill('')
        assert p.locator('.lecture').count()==4
        p.locator('.lecture',has_text='Введение в SQL').click()
        p.wait_for_selector('.attachment')
        assert p.locator('.attachment a').all_inner_texts() == ['Открыть', 'Скачать']
        assert p.locator('.attachment a').last.get_attribute('href').endswith('?download=1')
        p.get_by_role('button',name='Назад',exact=True).click()
        p.wait_for_selector('.lecture')
        p.evaluate('window.scrollTo(0,600)')
        p.wait_for_timeout(100)
        link=p.locator('.lecture').nth(3)
        p.evaluate("window.addEventListener('click',()=>window.initialY=window.scrollY,{capture:true,once:true})")
        link.click()
        p.wait_for_selector('.lecture-detail')
        p.locator('button[aria-label=Назад]').click()
        p.wait_for_selector('.lecture')
        p.wait_for_timeout(150)
        assert p.evaluate('window.scrollY === window.initialY && initialY > 0'), p.evaluate('[scrollY,initialY,history.state]')
        p.locator('button[aria-label=Назад]').click()
        p.wait_for_selector('.section-card')
        assert p.locator('.section-card').count()==3
        assert search.input_value()==''
        p.locator('.tab[href="#/library"]').click()
        p.wait_for_selector('.section-card')
        assert p.locator('.section-card').count()==3
        assert not p.locator('.book-card').count()
        p.evaluate("localStorage.setItem('portal-theme','light')")
        p.reload()
        p.wait_for_selector('.section-card')
        assert p.locator('.quick-label').first.inner_text() == 'Разделы'
        assert p.locator('.panorama use').get_attribute('href') == '/scenes.svg#desk'
        assert p.locator('.section-card',has_text='Безопасность').locator('use').get_attribute('href') == '/subjects.svg#security'
        assert p.locator('.section-meta').all_inner_texts() == ['1 книга'] * 3
        snap('books')
        check_search()
        p.locator('.section-card',has_text='Базы данных').click()
        p.wait_for_selector('.book-card')
        assert not p.locator('.book-card .tag').count()
        check_search()
        p.get_by_role('link', name='Все разделы', exact=True).click()
        p.wait_for_selector('.section-card')
        assert search.input_value()=='' and p.evaluate('scrollY')==0
        search.fill('2024 дейт')
        assert p.locator('.book-card').count()==1
        assert p.locator('.book-card .tag').inner_text()=='Базы данных'
        assert p.locator('.result-count').inner_text() == '1 книга'
        search.fill('')
        assert p.locator('.section-card').count()==3
        assert not p.locator('.book-card').count()
        p.locator('.filters-toggle').click()
        p.get_by_label('Тип материала',exact=True).select_option('pdf')
        assert p.locator('.book-card').count()==1
        p.locator('.book-card').click()
        p.wait_for_selector('.book-head')
        p.go_back()
        p.wait_for_selector('.book-card')
        assert p.locator('.book-card').count()==1
        p.context.clear_cookies()
        p.goto('about:blank')
        p.goto(base+'/#/new')
        p.get_by_role('tab',name='Преподаватель').click()
        p.locator('.key-input').fill(key)
        p.get_by_role('button',name='Войти',exact=True).click()
        p.wait_for_selector('.form-card')
        submit=p.get_by_role('button',name='Опубликовать',exact=True)
        p.locator('form input[type=file]').set_input_files(
            {'name':'Лекция.xyz','mimeType':'application/octet-stream','buffer':b'example'})
        assert p.locator('.field:has(input[type=file]) button:focus[aria-invalid=true]').count() == 1
        assert p.locator('.field:has(input[type=file]) .error').is_visible()
        p.locator('form input[type=file]').set_input_files(
            {'name':'Задание.pdf','mimeType':'application/pdf','buffer':PDF})
        for field, value in [('#lecture-title','Пробное занятие'), ('#lecture-subject','Математика'),
                             ('.wrapchips',None)]:
            submit.click()
            assert p.locator(field+':focus[aria-invalid=true][aria-describedby=form-error]').count() == 1
            error=p.locator('.field:has('+field+') .error')
            assert error.is_visible() and error.bounding_box()['y'] < p.locator('.tabbar').bounding_box()['y']
            if value: p.locator(field).fill(value)
        query=p.get_by_label('Найти группу')
        for number in ['383','390']:
            query.fill(number)
            p.locator('.wrapchips label').click()
        assert '383 ИБ, 390 ИБ' in p.locator('.form-card [role=status]').inner_text()
        snap('groups')
        # При смене темы не перерисовываем форму, иначе исчезнут ввод и вложение.
        p.locator('.theme-key').click()
        assert p.locator('html').get_attribute('data-theme') == 'dark'
        assert '383 ИБ, 390 ИБ' in p.locator('.form-card [role=status]').inner_text()
        assert not p.locator('.form-card [aria-invalid=true]').count()
        assert p.get_by_label('Название',exact=True).input_value() == 'Пробное занятие'
        assert p.get_by_label('Предмет',exact=True).input_value() == 'Математика'
        p.locator('#lecture-video').fill('https://example.org/unavailable')
        submit.click()
        p.wait_for_selector('#lecture-video:focus[aria-invalid=true]')
        assert p.locator('.field:has(#lecture-video) .error').is_visible()
        assert '383 ИБ, 390 ИБ' in p.locator('.form-card [role=status]').inner_text()
        p.locator('#lecture-video').fill('')
        submit.click()
        p.wait_for_selector('.lecture-detail')
        assert 'Задание.pdf' in p.locator('.attachment').inner_text()

        # Контрольный размер из отчёта. В списке девять предметов, два с закреплениями.
        subject='Основы проектирования и сопровождения информационных систем'
        for extra in ['МДК.01.01 Разработка программных модулей', 'Веб-разработка',
                      'Информационная безопасность', 'Операционные системы', subject]:
            lecture=t.post('/api/lectures',{'title':'Модель предметной области','subject':extra,
                'pinned':extra.startswith('МДК.'), 'group_ids':[groups[0]['id']]})['lecture']
        archive=BytesIO()
        with ZipFile(archive,'w') as bundle:
            bundle.writestr('practice.txt','Практическая работа')
        assert t.upload(lecture['id'],'Задания.zip',archive.getvalue()).status==201
        p.context.clear_cookies()
        p.goto('about:blank')
        p.goto(base)
        p.locator('.digit').first.fill(groups[0]['code'])
        p.wait_for_selector('.section-card')
        assert p.locator('.section-card').count()==9
        above_nav="e => e.getBoundingClientRect().bottom <= document.querySelector('.tabbar').getBoundingClientRect().top"
        assert p.locator('.section-card').nth(5).evaluate(above_nav)
        assert p.locator('.section-card .section-code').inner_text()=='МДК.01.01'
        assert p.locator('.section-card',has_text='МДК.01.01').locator('use').get_attribute('href') == '/subjects.svg#code'
        search.fill('МДК.01.01')
        assert p.locator('.lecture').count()==1
        search.fill('')
        p.set_viewport_size({'width':320,'height':640})
        p.evaluate("localStorage.setItem('portal-text-size','xlarge')")
        p.reload()
        p.locator('.section-card',has_text=subject).click()
        p.wait_for_selector('.lecture')
        assert p.locator('.hero-title').inner_text()==subject
        assert p.locator('.lecture h3').first.evaluate(above_nav)
        assert p.evaluate('document.documentElement.scrollWidth <= innerWidth')
        p.locator('.lecture').first.click()
        p.wait_for_selector('.attachment')
        assert p.locator('.attachment a').all_inner_texts()==['Скачать']
        assert p.locator('.attachment a').get_attribute('href').endswith('?download=1')
        assert not errors,errors
        browser.close()
        print('OK')
if __name__=='__main__':
    srv=Server()
    try:
        check(srv)
    finally:
        srv.stop()
