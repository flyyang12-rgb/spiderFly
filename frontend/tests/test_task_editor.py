"""Real HTTP/browser regression. Run only from an isolated source copy with built dist."""
import os
for key in list(os.environ):
    if key.startswith(('SPIDERFLY_', 'FEISHU_', 'DEEPSEEK_')) or key in ('PYTHONPATH', 'PYTHONHOME'):
        os.environ.pop(key, None)

from pathlib import Path
import io
import json
import zipfile
import secrets
import socket
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
assert not (ROOT / '.env').exists(), 'Use an isolated source copy without production .env'
STAGE = Path(tempfile.mkdtemp(prefix='spiderfly-editor-ui-'))
os.environ['SPIDERFLY_DATA_DIR'] = str(STAGE / 'data')
os.environ['SPIDERFLY_WORK_DIR'] = str(STAGE / 'work')
sys.path.insert(0, str(ROOT / 'backend'))
from app import config, database, security, maintenance
from app.main import app
from app.services import host_dispatch
import uvicorn
from playwright.sync_api import sync_playwright, expect

assert config.PROJECT_ROOT == ROOT
assert all(p.is_relative_to(STAGE) for p in (config.DATA_DIR, config.RPA_APPS_DIR, config.RPA_ENVS_DIR, config.WORK_DIR))


class TaskEditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        database.init_db()
        host_dispatch.init_tables()
        maintenance.init_tables()
        cls.password = secrets.token_urlsafe(24)
        now = database.utc_now()
        database.execute("INSERT INTO users(username,display_name,password_hash,role,active,must_change_password,created_at,updated_at) VALUES('editor-qa','QA',?,'super_admin',1,0,?,?)",
                         (security._hash_password(cls.password), now, now))
        cls.sock = socket.socket()
        cls.sock.bind(('127.0.0.1', 0))
        cls.url = 'http://127.0.0.1:' + str(cls.sock.getsockname()[1])
        cls.server = uvicorn.Server(uvicorn.Config(app, lifespan='off', log_level='error'))
        cls.thread = threading.Thread(target=lambda: cls.server.run(sockets=[cls.sock]), daemon=True)
        cls.thread.start()
        for _ in range(100):
            if cls.server.started:
                break
            time.sleep(.05)
        assert cls.server.started
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(channel='msedge', headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.should_exit = True
        cls.thread.join(timeout=10)
        cls.sock.close()
        print('EDITOR_TEST_ARTIFACTS=' + str(STAGE))

    def setUp(self):
        self.context = self.browser.new_context(viewport={'width': 1440, 'height': 1000})
        self.addCleanup(self.context.close)
        self.page = self.context.new_page()
        self.page.set_default_timeout(10000)
        self.errors = []
        self.page.on('pageerror', lambda error: self.errors.append(str(error)))
        self.assertTrue(self.page.request.post(self.url + '/api/auth/login', data={'username': 'editor-qa', 'password': self.password}).ok)
        # The case-sensitive conflict test needs a letter even if the random suffix is all digits.
        self.name = '编辑窗口隔离检查-qa-' + secrets.token_hex(4)
        response = self.page.request.post(self.url + '/api/apps', multipart={
            'name': self.name, 'description': '原说明', 'enabled': 'false',
            'trigger_type': 'daily', 'trigger_config': '{"time":"09:30"}',
            'notify_on_success': 'false', 'notify_on_failure': 'false',
            'script': {'name': 'probe.py', 'mimeType': 'text/x-python', 'buffer': b'print("synthetic-v1")\n'},
        })
        self.assertEqual(response.status, 201, response.text())
        self.task_id = response.json()['task_id'] if 'task_id' in response.json() else response.json()['task']['id']
        self.page.route('**/api/local-automations*',lambda r:r.fulfill(json=dict(tasks=[],sources=[],viewer={})))
        self.page.route('**/api/my-automations',lambda r:r.fulfill(json=dict(watches=[],connected=False)))
        self.page.goto(self.url)
        self.page.get_by_role('button', name='任务中心', exact=True).click()
        self.page.locator('tr').filter(has_text=self.name).get_by_role('button', name='编辑', exact=True).click()
        self.dialog = self.page.get_by_role('dialog', name='编辑任务', exact=True)
        expect(self.dialog).to_be_visible()
        expect(self.dialog.locator('.program-file code')).to_have_text('probe.py')
        expect(self.dialog.locator('.program-panel .version')).to_have_text('v1')

    def assert_standard_note_field(self, dialog):
        note = dialog.get_by_role('textbox', name='任务说明')
        field = dialog.get_by_role('textbox', name='项目目录')
        for prop in ('font-size','font-family','height','border-radius'):
            expect(note).to_have_css(prop, field.evaluate('(el, key) => getComputedStyle(el)[key]', prop))
        expect(note).to_have_css('resize','none')

    def test_compact_edit_and_interval_save(self):
        page, dialog = self.page, self.dialog
        def computer(route):
            route.fulfill(json={'status': 'ok', 'mode': 'shared-central-python', 'queue_worker': 'running'})
        page.route(self.url + '/health', computer)
        dialog.get_by_role('button', name='取消', exact=True).click()
        from app.services import task_descriptions
        with database.connection() as conn:
            conn.execute("UPDATE tasks SET description='',name=? WHERE id=?", ('每十分钟_示例文件同步', self.task_id))
            version = conn.execute('SELECT active_version_id FROM maintenance_policies WHERE task_id=?',
                                   (self.task_id,)).fetchone()[0]
            task_descriptions.put(conn, version, {'custom':'', 'notice':'入库目标待核实，仅列已确认的表'})
        page.get_by_role('button', name='刷新', exact=True).click()
        page.locator('tr').filter(has_text='每十分钟_示例文件同步').get_by_role('button', name='编辑', exact=True).click()
        expect(dialog.get_by_role('combobox', name='运行电脑')).to_contain_text('空闲')
        expect(dialog.locator('.schedule-target-field small')).to_have_count(0)
        expect(dialog.locator('#editing-tables ~ small')).to_have_text('表名待核实')
        expect(dialog.locator('#editing-description ~ small')).to_have_count(0)
        self.assert_standard_note_field(dialog)
        dialog.get_by_role('combobox', name='定时方式').click()
        page.get_by_role('option', name='间隔运行', exact=True).click()
        interval = dialog.get_by_role('spinbutton', name='运行间隔')
        interval.fill('10')
        switch = dialog.get_by_role('switch', name='启用任务')
        switch.click()
        expect(switch).to_have_attribute('aria-checked','true')
        expect(switch).to_have_text('')
        expect(dialog.get_by_role('tooltip')).to_have_count(0)
        dialog.screenshot(path=STAGE / 'edit-interval.png', animations='disabled')
        dialog.get_by_role('button', name='运行时限').click()
        expect(dialog.get_by_role('tooltip')).to_contain_text('排队不计时')
        page.keyboard.press('Escape')
        expect(dialog.get_by_role('tooltip')).to_have_count(0)
        dialog.get_by_role('combobox', name='间隔单位').click()
        page.get_by_role('option', name='小时', exact=True).click()
        interval.focus()
        page.keyboard.press('Shift+Tab')
        expect(dialog.get_by_role('tooltip')).to_contain_text('间隔 10 小时')
        page.keyboard.press('Escape')
        dialog.get_by_role('button', name='保存', exact=True).click()
        expect(dialog).to_have_count(0)
        result = next(item for item in page.request.get(self.url+'/api/tasks').json() if item['id'] == self.task_id)
        self.assertEqual(result['trigger_type'], 'interval')
        self.assertEqual(result['trigger_config'], {'unit':'hours','value':10})
        self.assertTrue(result['enabled'])
        self.assertEqual(self.errors, [])

    def test_table_evidence_in_zip_and_safe_reidentification(self):
        from unittest.mock import patch
        from app.services import watch_projects
        folder = STAGE / 'Project_18_订单汇总sop'
        folder.mkdir()
        (folder / 'AGENTS.md').write_text('- 涉及表为 demo.public.orders、demo.public.source。只取昨日订单。', encoding='utf8')
        self.enterContext(patch.object(watch_projects, 'projects', return_value=[str(folder)]))
        page = self.page
        self.dialog.get_by_role('button', name='取消', exact=True).click()
        page.get_by_role('button', name='新建任务', exact=True).click()
        form = page.get_by_role('dialog', name='新建任务')
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as archive:
            archive.writestr('main.py', "import psycopg2\nc=psycopg2.connect(**settings)\n"
                             "c.execute('INSERT INTO public.orders SELECT * FROM public.source')\n")
            archive.writestr('requirements.txt', "psycopg2-binary\n")
        form.locator('.script-upload input').set_input_files(
            {'name':'每日_订单汇总.zip', 'mimeType':'application/zip', 'buffer':data.getvalue()})
        expect(form.locator('.scan-note')).to_contain_text('写入 orders')
        expect(form.locator('.scan-note')).to_have_attribute('title', 'public.orders')
        form.get_by_role('textbox', name='项目目录').fill('Project_18_订单汇总')
        form.get_by_role('switch', name='启用任务').click()
        form.get_by_role('button', name='保存', exact=True).click()
        expect(form).to_have_count(0)
        title = '每日_订单汇总'
        page.locator('tr').filter(has_text=title).get_by_role('button', name='编辑', exact=True).click()
        dialog = self.dialog
        project = dialog.get_by_role('textbox', name='项目目录')
        tables = dialog.get_by_role('textbox', name='关联数据表')
        expect(tables).to_have_value('orders')
        expect(tables).to_have_attribute('title', 'demo.public.orders')
        expect(project).to_have_value('Project_18_订单汇总')
        tables.focus()
        expect(tables).to_have_value('demo.public.orders')
        tables.blur()
        expect(tables).to_have_value('orders')
        tables.fill('orders')
        purpose = dialog.get_by_role('textbox', name='任务说明')
        purpose.fill('汇总昨日订单')
        retry = dialog.get_by_role('button', name='重新识别')
        preview = page.get_by_role('dialog', name='识别结果')
        retry.click()
        expect(preview.locator('.found-tables strong')).to_have_text('orders')
        expect(preview.locator('.found-tables strong')).to_have_attribute('title', 'demo.public.orders')
        option = preview.get_by_role('checkbox')
        expect(option).not_to_be_checked()
        preview.screenshot(path=STAGE / 'table-verified.png', animations='disabled')
        preview.get_by_role('button', name='采用说明').click()
        expect(tables).to_have_value('orders')
        expect(tables).to_have_attribute('title', 'orders')
        retry.click()
        option.check()
        preview.get_by_role('button', name='全部采用').click()
        expect(tables).to_have_value('orders')
        expect(tables).to_have_attribute('title', 'demo.public.orders')
        purpose.fill('汇总昨日订单')
        tables.fill('orders')
        retry.click()
        preview.get_by_role('button', name='仅采用表名').click()
        expect(purpose).to_have_value('汇总昨日订单')
        expect(tables).to_have_value('orders')
        expect(tables).to_have_attribute('title', 'demo.public.orders')
        project.fill('未登记目录')
        retry.click()
        expect(preview.locator('.unconfirmed')).to_contain_text('写入 orders')
        expect(preview.locator('.unconfirmed')).to_have_attribute('title', 'public.orders')
        expect(preview.get_by_text('保留现有表名', exact=False)).to_be_visible()
        preview.screenshot(path=STAGE / 'table-incomplete.png', animations='disabled')
        preview.get_by_role('button', name='采用说明').click()
        expect(tables).to_have_value('orders')
        expect(tables).to_have_attribute('title', 'demo.public.orders')
        expect(project).to_have_value('未登记目录')
        purpose.fill('不改变表名')
        dialog.get_by_role('button', name='保存', exact=True).click()
        expect(dialog).to_have_count(0)
        task = next(t for t in page.request.get(self.url + '/api/tasks').json() if t['name'] == title)
        self.assertIn('入库表　demo.public.orders', task['description'])
        self.assertEqual(self.errors, [])

    def test_create_structured_description(self):
        page = self.page
        self.dialog.get_by_role('button', name='取消', exact=True).click()
        page.get_by_role('button', name='新建任务', exact=True).click()
        form = page.get_by_role('dialog', name='新建任务')
        project = form.get_by_role('textbox', name='项目目录')
        tables = form.get_by_role('textbox', name='关联数据表')
        purpose = form.get_by_role('textbox', name='任务说明')
        save = form.get_by_role('button', name='保存', exact=True)
        expect(project).to_be_visible()
        expect(tables).to_be_visible()
        expect(purpose).to_be_visible()
        self.assert_standard_note_field(form)
        purpose.fill('生成报表\n汇总订单')
        expect(purpose).to_have_value('生成报表\n汇总订单')
        self.assertGreater(purpose.bounding_box()['height'], project.bounding_box()['height'])
        purpose.fill('')
        self.assert_standard_note_field(form)
        expected_labels = ['关联数据表', '任务说明', '项目目录']
        expect(form.locator('.description-heading label')).to_have_text(expected_labels)
        expect(form.get_by_role('switch', name='启用任务')).to_be_visible()
        form.screenshot(path=STAGE / 'create-blank.png', animations='disabled')
        project.fill('A'*495)
        tables.fill('daily_orders')
        expect(form.get_by_role('alert')).to_contain_text('合计超过 500 字')
        expect(save).to_be_disabled()
        folder = r'D:\业务示例\Project_15_订单汇总'
        project.fill(folder)
        tables.fill('daily_orders，order_items')
        purpose.fill('汇总昨日订单，更新销售明细')
        form.locator('.script-upload input').set_input_files({
            'name': '每日_渠道部_订单汇总.py', 'mimeType':'text/x-python',
            'buffer': b'print("daily report")\n'})
        form.get_by_role('button', name='定时', exact=True).click()
        form.locator('input[type=time]').fill('07:30')
        expect(form.locator('.plan-times summary')).to_contain_text('07:30')
        expect(save).to_be_enabled()
        form.locator('h3').first.click()
        form.screenshot(path=STAGE / 'create-filled.png', animations='disabled')
        for width in (1440, 390, 320):
            page.set_viewport_size({'width': width, 'height': 900})
            self.assertTrue(form.locator('.modal-body').evaluate('el => el.scrollWidth <= el.clientWidth + 1'))
            expect(save).to_be_in_viewport()
            if width == 390:
                form.screenshot(path=STAGE / 'create-mobile.png', animations='disabled')
        page.set_viewport_size({'width': 1440, 'height': 900})
        form.get_by_role('switch', name='启用任务').click()
        save.click()
        expect(form).to_have_count(0)
        tasks = page.request.get(self.url + '/api/tasks').json()
        created = next(row for row in tasks if row['name'] == '每日_渠道部_订单汇总')
        self.assertEqual(created['trigger_config']['time'], '07:30')
        self.assertFalse(created['enabled'])
        self.assertEqual(created['description'].replace('\r\n','\n'), '汇总昨日订单，更新销售明细\n入库表　daily_orders\n入库表　order_items\n项目目录　' + folder)
        page.locator('tr').filter(has_text=created['name']).get_by_role('button', name='编辑', exact=True).click()
        expect(self.dialog.locator('.description-heading label')).to_have_text(expected_labels)
        expect(self.dialog.get_by_role('textbox', name='项目目录')).to_have_value(folder)
        expect(self.dialog.get_by_role('textbox', name='关联数据表')).to_have_value('daily_orders、order_items')
        expect(self.dialog.get_by_role('textbox', name='任务说明')).to_have_value('汇总昨日订单，更新销售明细')
        self.assertEqual(self.errors, [])

    def test_create_name_follows_files_only_until_edited(self):
        self.dialog.get_by_role('button', name='取消', exact=True).click()
        new = self.page.get_by_role('button', name='新建任务', exact=True)
        new.click()
        form = self.page.get_by_role('dialog', name='新建任务')
        name = form.get_by_role('textbox', name='任务名称', exact=True)
        upload = form.locator('.script-upload input')
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as project:
            project.writestr('main.py', 'print("test")\n')

        def choose(filename):
            zipped = filename.lower().endswith('.zip')
            upload.set_input_files({
                'name': filename,
                'mimeType': 'application/zip' if zipped else 'text/x-python',
                'buffer': archive.getvalue() if zipped else b'print("test")\n',
            })
            if zipped:
                expect(form.get_by_role('combobox', name='项目入口')).to_contain_text('main.py')

        choose('订单下载.py')
        expect(name).to_have_value('订单下载')
        choose('库存.同步.PY')
        expect(name).to_have_value('库存.同步')
        choose('财务日报.zip')
        expect(name).to_have_value('财务日报')
        choose('核对.py')
        expect(name).to_have_value('核对')

        # Typing the original stem still counts as a manual choice.
        name.fill('我的标题')
        name.fill('核对')
        choose('报表.zip')
        expect(name).to_have_value('核对')
        name.fill('')
        choose('归档.py')
        expect(name).to_have_value('归档')
        form.get_by_role('button', name='取消', exact=True).click()
        self.page.get_by_role('button', name='放弃修改').click()
        new.click()
        expect(name).to_have_value('')
        custom = '每周销售汇总'
        name.fill(custom)
        choose('任务包.zip')
        choose('main.py')
        expect(name).to_have_value(custom)
        with self.page.expect_response(lambda res: res.url == self.url + '/api/apps'
                                       and res.request.method == 'POST') as saved:
            form.get_by_role('button', name='保存', exact=True).click()
        self.assertEqual(saved.value.status, 201, saved.value.text())
        expect(form).to_have_count(0)
        tasks = self.page.request.get(self.url + '/api/tasks').json()
        self.assertIn(custom, [row['name'] for row in tasks])
        self.assertEqual(self.errors, [])

    def test_new_name_conflict_is_inline_and_keeps_manual_input(self):
        page = self.page
        self.dialog.get_by_role('button', name='取消', exact=True).click()
        title = '每日订单下载'
        database.execute('UPDATE tasks SET name=? WHERE id=?', (title, self.task_id))
        page.get_by_role('button', name='刷新', exact=True).click()
        expect(page.locator('tr').filter(has_text=title)).to_have_count(1)
        page.get_by_role('button', name='新建任务', exact=True).click()
        form = page.get_by_role('dialog', name='新建任务')
        name = form.get_by_role('textbox', name='任务名称', exact=True)
        field = form.locator('.task-name-field')
        hint = field.get_by_role('status')
        save = form.get_by_role('button', name='保存', exact=True)
        upload = form.locator('.script-upload input')
        posts = []
        page.on('request', lambda r: posts.append(r.url)
                if r.method == 'POST' and r.url == self.url + '/api/apps' else None)

        def choose(filename):
            upload.set_input_files({'name': filename, 'mimeType': 'text/x-python',
                                    'buffer': b'print("name-check")\n'})

        choose(title + '.py')
        expect(name).to_have_value(title)
        expect(hint).to_contain_text('任务名称已存在')
        expect(name).to_have_attribute('aria-invalid', 'true')
        expect(save).to_be_disabled()
        name.press('Enter')
        expect(form).to_be_visible()
        expect(form.locator('.creation-feedback')).to_have_count(0)
        field.screenshot(path=STAGE / 'name-conflict.png', animations='disabled')
        choose('更新后的名称.py')
        expect(name).to_have_value('更新后的名称')
        expect(save).to_be_enabled()
        name.fill('  ' + title + '  ')
        expect(hint).to_contain_text('任务名称已存在')
        choose('再换一次文件.py')
        expect(name).to_have_value('  ' + title + '  ')
        expect(save).to_be_disabled()
        name.fill(self.name)
        expect(hint).to_contain_text('已有程序使用此名称')
        expect(save).to_be_disabled()
        for width in (1440, 390, 320):
            page.set_viewport_size({'width': width, 'height': 920})
            name.fill(self.name.upper())
            expect(hint).to_be_empty()
            expect(name).to_have_attribute('aria-invalid', 'false')
            expect(save).to_be_enabled()
            before = name.bounding_box()
            name.fill(self.name)
            expect(hint).to_contain_text('已有程序使用此名称')
            self.assertEqual(name.bounding_box(), before)
            self.assertTrue(field.evaluate('el => el.scrollWidth <= el.clientWidth + 1'))
        self.assertEqual(posts, [])
        name.fill('每日订单下载 · 下午')
        expect(hint).to_be_empty()
        expect(save).to_be_enabled()
        save.click()
        expect(form).to_have_count(0)
        self.assertEqual(len(posts), 1)
        self.assertEqual(self.errors, [])

    def test_name_taken_during_save_can_be_corrected_without_reuploading(self):
        self.dialog.get_by_role('button', name='取消', exact=True).click()
        page = self.page
        page.get_by_role('button', name='新建任务', exact=True).click()
        form = page.get_by_role('dialog', name='新建任务')
        name = form.get_by_role('textbox', name='任务名称', exact=True)
        save = form.get_by_role('button', name='保存', exact=True)
        form.locator('.script-upload input').set_input_files({
            'name': '同时保存.py', 'mimeType': 'text/x-python', 'buffer': b'print("race")\n'})
        page.route(self.url + '/api/apps', lambda route: route.fulfill(
            status=409, json={'detail': '这个任务名称已经存在'}), times=1)
        save.click()
        expect(form.locator('.task-name-field')).to_contain_text('名称已被占用')
        expect(form.locator('.creation-feedback')).to_have_count(0)
        expect(save).to_be_disabled()
        name.fill('同时保存 · 另一份')
        expect(save).to_be_enabled()
        save.click()
        expect(form).to_have_count(0)
        self.assertEqual(self.errors, [])

    def test_duplicate_warning_review_edit_and_create_anyway(self):
        self.dialog.get_by_role('button', name='取消', exact=True).click()
        page = self.page
        original = self.saved_task()
        form = page.get_by_role('dialog', name='新建任务')
        warning = page.get_by_role('dialog', name='发现可能重复的任务')
        name = form.get_by_role('textbox', name='任务名称', exact=True)
        clock = form.locator('input[type=time]')
        save = form.get_by_role('button', name='保存', exact=True)
        source = {'name': 'renamed.py', 'mimeType': 'text/x-python', 'buffer': b'print("synthetic-v1")\n'}

        def open_draft(title):
            page.get_by_role('button', name='新建任务', exact=True).click()
            form.locator('.script-upload input').set_input_files(source)
            name.fill(title)
            form.get_by_role('button', name='定时', exact=True).click()
            clock.fill('09:30')
            form.get_by_role('switch', name='启用任务').click()

        def tasks():
            return self.page.request.get(self.url + '/api/tasks').json()

        before = len(tasks())
        open_draft('库存核对 · 晚间')
        save.click()
        expect(warning).to_contain_text('主控部署机')
        expect(warning).to_contain_text('每天 09:30')
        item = warning.locator('li').filter(has_text=self.name)
        expect(item).to_contain_text('已停用')
        self.assertEqual(len(tasks()), before)
        warning.screenshot(path=STAGE / 'duplicate.png', animations='disabled')
        item.get_by_role('button', name='查看已有任务').click()
        detail = page.get_by_role('dialog', name='任务详情')
        expect(detail).to_contain_text(self.name)
        page.keyboard.press('Escape')
        expect(detail).to_have_count(0)
        expect(warning).to_be_visible()
        warning.get_by_role('button', name='返回修改').click()
        expect(name).to_have_value('库存核对 · 晚间')
        expect(clock).to_have_value('09:30')
        expect(form.locator('.script-upload')).to_contain_text('renamed.py')
        clock.fill('18:00')
        save.click()
        expect(form).to_have_count(0)
        expect(warning).to_have_count(0)
        evening = next(t for t in tasks() if t['name'] == '库存核对 · 晚间')
        self.assertEqual(evening['trigger_config']['time'], '18:00')
        self.assertFalse(evening['enabled'])

        open_draft('库存核对 · 第二组')
        save.click()
        expect(warning).to_be_visible()
        page.set_viewport_size({'width': 320, 'height': 568})
        expect(warning.get_by_role('button', name='仍然创建')).to_be_in_viewport()
        self.assertTrue(warning.evaluate('el => el.scrollWidth <= el.clientWidth + 1'))
        page.keyboard.press('Escape')
        expect(name).to_have_value('库存核对 · 第二组')
        save.click()
        warning.get_by_role('button', name='仍然创建').click()
        expect(form).to_have_count(0)
        expect(warning).to_have_count(0)
        self.assertEqual(len(tasks()), before + 2)
        copy = next(t for t in tasks() if t['name'] == '库存核对 · 第二组')
        self.assertEqual(copy['trigger_config']['time'], '09:30')
        self.assertFalse(copy['enabled'])
        self.assertEqual(self.saved_task(), original)
        self.assertEqual(self.errors, [])

    def test_create_exit_only_prompts_for_unsaved_settings(self):
        self.dialog.get_by_role('button', name='取消', exact=True).click()
        page = self.page
        new = page.get_by_role('button', name='新建任务', exact=True)
        form = page.get_by_role('dialog', name='新建任务')
        confirm = page.get_by_role('dialog', name='任务尚未保存')
        name = form.get_by_role('textbox', name='任务名称', exact=True)
        cancel = form.get_by_role('button', name='取消', exact=True)
        close = form.get_by_role('button', name='关闭', exact=True)
        discard = confirm.get_by_role('button', name='放弃修改')
        resume = confirm.get_by_role('button', name='继续编辑')
        new.click()
        form.get_by_role('combobox', name='运行电脑').click()
        page.keyboard.press('Escape')
        expect(form).to_be_visible()
        name.fill('临时文字')
        name.fill('')
        cancel.click()
        expect(form).to_have_count(0)
        expect(confirm).to_have_count(0)

        new.click()
        name.fill('订单下载')
        name.press('Escape')
        expect(confirm).to_be_visible()
        confirm.screenshot(path=STAGE / 'discard.png', animations='disabled')
        resume.click()
        expect(name).to_be_focused()
        expect(name).to_have_value('订单下载')
        close.click()
        expect(confirm).to_be_visible()
        page.keyboard.press('Escape')
        expect(name).to_have_value('订单下载')
        page.mouse.click(3, 3)
        expect(confirm).to_be_visible()
        page.mouse.click(3, 3)
        expect(form).to_be_visible()
        expect(name).to_have_value('订单下载')
        cancel.click()
        confirm.get_by_role('button', name='关闭', exact=True).click()
        expect(name).to_have_value('订单下载')
        name.fill('')
        form.get_by_role('button', name='定时', exact=True).click()
        form.locator('input[type=time]').fill('18:30')
        cancel.click()
        resume.click()
        expect(form.locator('input[type=time]')).to_have_value('18:30')
        cancel.click()
        discard.click()
        expect(form).to_have_count(0)
        new.click()
        expect(name).to_have_value('')
        expect(form.get_by_role('button', name='手动', exact=True)).to_have_attribute('aria-pressed', 'true')
        enabled = form.get_by_role('switch', name='启用任务')
        enabled.click()
        close.click()
        resume.click()
        expect(enabled).to_have_attribute('aria-checked', 'false')
        enabled.click()
        expect(form.get_by_text('飞书通知')).to_have_count(0)
        expect(form.get_by_role('checkbox', name='成功时通知')).to_have_count(0)
        expect(form.get_by_role('checkbox', name='失败时通知')).to_have_count(0)
        note = form.get_by_role('textbox', name='任务说明')
        expect(note).to_have_attribute('placeholder', '简述任务用途')
        note.fill('草稿说明\n入库表')
        expect(note).to_have_value('草稿说明\n入库表')
        cancel.click()
        discard.click()
        expect(form).to_have_count(0)
        self.assertEqual(self.errors, [])

    def test_recognition_help_and_compact_results(self):
        page = self.page
        retry = self.dialog.get_by_role("button", name="重新识别", exact=True)
        text = self.dialog.get_by_role("textbox", name="任务说明")
        tip = self.dialog.get_by_role("tooltip")
        result = page.get_by_role("dialog", name="识别结果", exact=True)
        response = {"description": "手动处理业务数据\n入库表", "notice": "业务用途待核实"}
        calls = []

        def recognize(route):
            calls.append(route.request.method)
            route.fulfill(json=response)

        page.route("**/description-preview?version=*", recognize)
        for width in (1440, 320):
            page.set_viewport_size({"width": width, "height": 820})
            retry.hover()
            expect(tip).to_have_text("识别程序用途和关联数据表，采用后更新任务说明和表名。")
            expect(tip).to_be_in_viewport(ratio=1)
            page.screenshot(path=STAGE/f"recognize-help-{width}.png", animations="disabled")
            page.mouse.move(0, 0)
            expect(tip).to_be_hidden()
        retry.evaluate("button => button.scrollIntoView({block:'start'})")
        retry.hover()
        expect(tip).to_be_in_viewport(ratio=1)
        self.assertGreater(tip.bounding_box()["y"], retry.bounding_box()["y"])
        page.mouse.move(0, 0)
        self.dialog.locator("#editing-tables").focus()
        page.keyboard.press("Shift+Tab")
        expect(retry).to_be_focused()
        expect(tip).to_be_visible()
        page.keyboard.press("Escape")
        expect(tip).to_be_hidden()
        expect(self.dialog).to_be_visible()
        self.assertEqual(calls, [])
        text.fill(response["description"])
        retry.click()
        expect(result.locator(".modal-body")).to_have_text("说明无变化")
        expect(result.get_by_role("button", name="采用说明")).to_have_count(0)
        page.keyboard.press("Escape")
        text.fill("我的草稿")
        retry.click()
        expect(result.locator(".modal-body")).to_have_text("未识别到任务用途")
        expect(result.get_by_role("button", name="采用说明")).to_have_count(0)
        page.keyboard.press("Escape")
        response.update(description="手动下载报表\n入库表", notice="已使用本地说明，可重新识别")
        retry.click()
        expect(result.locator(".modal-body")).to_have_text("手动下载报表")
        result.get_by_role("button", name="保留原文").click()
        expect(text).to_have_value("我的草稿")
        self.assertEqual(calls, ["POST"] * 3)
        self.assertEqual(self.errors, [])

    def test_auto_description_and_private_retry(self):
        from unittest.mock import patch
        from app import ai_settings
        self.enterContext(patch.object(ai_settings, "settings", return_value={"key_configured": True, "model": "test-model"}))
        response = lambda text: {"choices":[{"message":{"content":json.dumps({"business":text,"table_ids":[1]})}}]}
        model = self.enterContext(patch.object(ai_settings, "model_request", return_value=response("采集昨日京东自营评价")))
        self.dialog.get_by_role("button", name="取消", exact=True).click()
        page = self.page
        page.get_by_role("button", name="新建任务", exact=True).click()
        form = page.get_by_role("dialog", name="新建任务", exact=True)
        title = "采集昨日京东自营评价-" + secrets.token_hex(4)
        form.locator(".script-upload input").set_input_files({
            "name":title+".py", "mimeType":"text/x-python",
            "buffer": b"db=connect(dbname='demo')\ndb.execute('insert into public.feedback values (1)')\n"})
        form.get_by_role("button", name="保存", exact=True).click()
        expect(form).to_have_count(0)
        page.locator("tr").filter(has_text=title).get_by_role("button",name="编辑",exact=True).click()
        dialog = self.dialog
        text = dialog.get_by_role("textbox",name="任务说明")
        expected = "手动采集昨日京东自营评价"
        expect(dialog.locator('#editing-tables')).to_have_value('feedback')
        expect(dialog.locator('#editing-tables')).to_have_attribute('title', 'demo.public.feedback')
        expect(text).to_have_value(expected)
        model.assert_called_once()
        model.return_value = response("同步京东自营评价")
        dialog.get_by_role("button", name="重新识别",exact=True).click()
        preview = page.get_by_role("dialog", name="识别结果", exact=True)
        expect(preview.locator(".suggestion")).to_contain_text("同步京东自营评价")
        preview.get_by_role("button", name="保留原文").click()
        expect(text).to_have_value(expected)
        text.fill("未保存的说明")
        dialog.get_by_role("button", name="重新识别", exact=True).click()
        expect(preview.locator(".suggestion")).to_be_visible()
        page.keyboard.press("Escape")
        expect(text).to_have_value("未保存的说明")
        dialog.get_by_role("button", name="重新识别", exact=True).click()
        expect(preview.locator(".suggestion")).to_be_visible()
        page.screenshot(path=STAGE/"automatic-description.png",animations="disabled")
        preview.get_by_role("button", name="采用说明").click()
        expect(text).to_have_value("手动同步京东自营评价")
        expect(dialog.locator('#editing-tables')).to_have_value('feedback')
        expect(dialog.locator('#editing-tables')).to_have_attribute('title', 'demo.public.feedback')
        dialog.get_by_role("button", name="保存",exact=True).click()
        expect(dialog).to_have_count(0)
        tasks = page.request.get(self.url + "/api/tasks").json()
        saved = next(t for t in tasks if t["name"] == title)
        self.assertEqual(saved["description"],"手动同步京东自营评价\n入库表　demo.public.feedback")
        self.assertEqual(database.fetch_all("SELECT id FROM executions WHERE task_id=?",(saved["id"],)),[])
        self.assertEqual(model.call_count, 4)  # 新建一次，手动识别三次
        self.assertEqual(self.errors, [])

    def test_replace_project_and_restore_without_running(self):
        import asyncio
        from app import environments

        def project(files):
            data = io.BytesIO()
            with zipfile.ZipFile(data, "w") as archive:
                for name, source in files.items():
                    archive.writestr(name, source)
            return {"name": "日报项目.zip", "mimeType": "application/zip", "buffer": data.getvalue()}

        self.dialog.get_by_role("button", name="取消", exact=True).click()
        page, name = self.page, "日报项目-" + secrets.token_hex(4)
        response = page.request.post(self.url + "/api/apps", multipart={
            "name": name, "description": "每天 7 点采集昨日评价", "enabled": "true",
            "trigger_type": "daily", "trigger_config": '{"time":"07:00"}',
            "notify_on_success": "false", "notify_on_failure": "false",
            "project_entry": "daily.py",
            "project_archive": project({"daily.py": "raise RuntimeError('v1 must not run')"}),
        })
        self.assertEqual(response.status, 201, response.text())
        created = response.json()
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(asyncio.run, environments.build_environment(created["id"])).result()
        task_id = created["task"]["id"]

        def saved():
            return next(t for t in page.request.get(self.url + "/api/tasks").json() if t["id"] == task_id)

        before = saved()
        self.assertTrue(before["runtime_ready"])
        page.reload()
        page.get_by_role("button", name="任务中心", exact=True).click()
        page.locator("tr").filter(has_text=name).get_by_role("button", name="编辑", exact=True).click()
        form = self.dialog
        panel = form.locator(".project-versions")
        expect(panel.locator(".version")).to_have_text("v1")
        expect(panel.locator('.program-file code')).to_have_text('daily.py')
        expect(panel.get_by_role('button', name='历史版本')).to_have_attribute('aria-expanded', 'false')
        expect(form.locator('.plan-times time')).to_be_visible()
        form.screenshot(path=STAGE / "zip-current.png", animations="disabled")
        save = form.get_by_role("button", name="保存", exact=True)
        form.get_by_role("textbox", name="任务说明").fill("尚未保存的说明")
        with page.expect_file_chooser() as picker:
            panel.get_by_role("button", name="更换项目包").click()
        picker.value.set_files({"name": "bad.zip", "mimeType": "application/zip", "buffer": b"invalid"})
        expect(panel.get_by_role("alert")).to_contain_text("ZIP")
        panel.get_by_role("button", name="放弃更换").click()
        panel.locator("input[type=file]").set_input_files(project({"next.py": "raise RuntimeError('v2 must not run')",
                                                                    "lib.py": "import os", "config.json": "{}"}))
        panel.get_by_role("combobox", name="新项目入口").click()
        page.get_by_role("option", name="next.py", exact=True).click()
        confirm = panel.get_by_role("button", name="确认更新")
        expect(confirm).to_be_enabled()
        expect(panel).to_contain_text("共 3 个文件，含 2 个 Python 文件")
        expect(save).to_be_disabled()
        self.assertEqual(saved()["version"], before["version"])
        form.screenshot(path=STAGE / "zip-preview.png", animations="disabled")
        confirm.click()
        expect(panel.locator(".version")).to_have_text("v2", timeout=90000)
        expect(panel.get_by_role("status")).to_contain_text("未触发运行")
        expect(form.get_by_role("textbox", name="任务说明")).to_have_value("尚未保存的说明")
        self.assertEqual(saved()["project_entry"], "next.py")
        panel.get_by_role("button", name="历史版本").click()
        form.screenshot(path=STAGE / "zip-history.png", animations="disabled")
        page.set_viewport_size({"width": 360, "height": 730})
        self.assertTrue(form.evaluate("el => el.scrollWidth <= el.clientWidth + 1"))
        panel.get_by_role("button", name="回退到 v1").click()
        panel.get_by_role("button", name="确认回退").click()
        expect(panel.locator(".version")).to_have_text("v3", timeout=90000)
        expect(panel.get_by_role("status")).to_contain_text("已将 v1 恢复为 v3")
        after = saved()
        for field in ("id", "project_entry", "target_host_id", "description", "next_run_at", "last_run_at",
                      "trigger_type", "trigger_config", "enabled"):
            self.assertEqual(after[field], before[field])
        self.assertEqual(database.fetch_all("SELECT id FROM executions WHERE task_id=?", (task_id,)), [])
        save.click()
        expect(form).to_have_count(0)
        self.assertEqual(saved()["description"], "尚未保存的说明")
        self.assertEqual(self.errors, [])

    def test_keep_zip_entry_and_save_without_exit_prompt(self):
        self.dialog.get_by_role('button', name='取消', exact=True).click()
        page = self.page
        page.get_by_role('button', name='新建任务', exact=True).click()
        form = page.get_by_role('dialog', name='新建任务')
        confirm = page.get_by_role('dialog', name='任务尚未保存')
        name = form.get_by_role('textbox', name='任务名称', exact=True)
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as archive:
            archive.writestr('main.py', 'print("keep")\n')
            archive.writestr('other.py', 'print("test")\n')
        form.locator('.script-upload input').set_input_files(
            {'name': '库存明细.zip', 'mimeType': 'application/zip', 'buffer': data.getvalue()})
        entry = form.get_by_role('combobox', name='项目入口')
        entry.click()
        page.get_by_role('option', name='other.py', exact=True).click()
        name.fill('')
        page.set_viewport_size({'width': 320, 'height': 568})
        form.get_by_role('button', name='取消', exact=True).click()
        expect(confirm).to_be_visible()
        expect(confirm.get_by_role('button', name='继续编辑')).to_be_in_viewport()
        expect(confirm.get_by_role('button', name='放弃修改')).to_be_in_viewport()
        self.assertTrue(confirm.evaluate('el => el.scrollWidth <= el.clientWidth + 1'))
        confirm.get_by_role('button', name='继续编辑').click()
        expect(form.locator('.script-upload')).to_contain_text('库存明细.zip')
        expect(entry).to_contain_text('other.py')
        name.fill('保留项目入口')
        form.get_by_role('button', name='保存', exact=True).click()
        expect(form).to_have_count(0)
        expect(confirm).to_have_count(0)
        tasks = page.request.get(self.url + '/api/tasks').json()
        self.assertEqual([row['project_entry'] for row in tasks if row['name'] == '保留项目入口'], ['other.py'])
        self.assertEqual(self.errors, [])

    def test_create_computer_status_and_selection(self):
        self.dialog.get_by_role('button', name='取消', exact=True).click()
        page = self.page
        now = database.utc_now()
        host_id = database.execute(
            """INSERT INTO agent_hosts(machine_id,name,public_key,approval_status,dispatch_enabled,
                   agent_dispatch_enabled,interactive_session,created_at,updated_at)
               VALUES (?, '运营电脑 03', 'qa', 'approved', 1, 1, 1, ?, ?)""",
            (secrets.token_hex(8), now, now))
        calls = []
        rows = [
            dict(id=host_id + 1, name='QA-WIN-02', state='idle', approval_status='approved'),
            dict(id=host_id + 2, name='运营电脑 02', state='running', approval_status='approved'),
            dict(id=host_id, name='运营电脑 03', state='offline', approval_status='approved'),
            dict(id=host_id + 3, name='数据电脑 01', state='non_dispatch', approval_status='approved'),
            dict(id=host_id + 4, name='新电脑', state='pending', approval_status='pending'),
        ]

        def hosts(route):
            calls.append(route.request.url)
            route.fulfill(json=rows)

        page.route(self.url + '/api/hosts', hosts)
        health = {'status': 'ok', 'mode': 'shared-central-python', 'queue_worker': 'running'}
        page.route(self.url + '/health', lambda route: route.fulfill(json=health))
        page.get_by_role('button', name='刷新', exact=True).click()
        page.get_by_role('button', name='新建任务', exact=True).click()
        form = page.get_by_role('dialog', name='新建任务')
        picker = form.get_by_role('combobox', name='运行电脑')
        hint = form.locator('.schedule-target-field small')
        menu = page.get_by_role('listbox', name='运行电脑')
        expect(picker).to_contain_text('空闲')
        picker.click()
        options = menu.get_by_role('option')
        expect(options.filter(has_text='QA-WIN-02')).to_contain_text('空闲')
        expect(options.filter(has_text='数据电脑 01')).to_contain_text('暂不可调度')
        expect(options.filter(has_text='新电脑')).to_have_attribute('aria-disabled', 'true')
        busy = options.filter(has_text='运营电脑 02')
        offline = options.filter(has_text='运营电脑 03')
        expect(busy).to_contain_text('运行中')
        expect(offline).to_contain_text('离线')
        a, b = picker.bounding_box(), menu.bounding_box()
        y = min(a['y'] - 30, b['y']) - 10
        page.screenshot(path=STAGE / 'computer-picker.png', animations='disabled',
                        clip={'x': a['x'] - 7, 'y': y, 'width': a['width'] + 14,
                              'height': max(r['y'] + r['height'] for r in (a, b)) - y + 5})
        busy.click()
        expect(hint).to_contain_text('排队')
        picker.click()
        rows[1]['state'] = 'idle'
        expect(busy).to_contain_text('空闲', timeout=8500)
        expect(busy).to_have_attribute('aria-selected', 'true')
        expect(picker).to_contain_text('空闲')
        expect(hint).to_have_count(0)
        rows.extend(dict(id=host_id + n, name='新电脑名称很长的异地数据中心专用机' + str(n),
                         state='idle', approval_status='approved') for n in range(5, 16))
        expect(options).to_have_count(17, timeout=8500)
        page.set_viewport_size({'width': 320, 'height': 920})
        page.mouse.move(1, 1)
        menu.evaluate('el => { el.scrollTop = el.scrollHeight }')
        expect(options.last.locator('.computer-state')).to_be_in_viewport()
        self.assertTrue(menu.evaluate('el => el.scrollWidth <= el.clientWidth + 1'))
        self.assertTrue(options.last.locator('.computer-name').evaluate('el => el.scrollWidth > el.clientWidth'))
        rows[-1]['state'] = 'offline'
        expect(options.last).to_contain_text('离线', timeout=8500)
        expect(options.last.locator('.computer-state')).to_be_in_viewport(timeout=1000)
        page.set_viewport_size({'width': 1440, 'height': 1000})
        offline.click()
        expect(hint).to_contain_text('恢复上线')
        form.locator('.script-upload input').set_input_files({
            'name': '离线计划.py', 'mimeType': 'text/x-python', 'buffer': b'print("offline-picker")\n'})
        form.get_by_role('button', name='定时', exact=True).click()
        form.locator('input[type=time]').fill('17:45')
        form.get_by_role('button', name='保存', exact=True).click()
        expect(form).to_have_count(0)
        tasks = page.request.get(self.url + '/api/tasks').json()
        saved = next(task for task in tasks if task['name'] == '离线计划')
        self.assertEqual(saved['target_host_id'], host_id)
        self.assertEqual(saved['trigger_config']['time'], '17:45')
        count = len(calls)
        page.wait_for_timeout(5400)
        self.assertEqual(len(calls), count)
        self.assertEqual(self.errors, [])

    def test_first_run_summary_uses_controller_time_and_keeps_all_five_dates(self):
        # Browser and controller intentionally disagree about date, timezone and time of day.
        context = self.browser.new_context(storage_state=self.context.storage_state(),
                                           timezone_id='America/New_York', viewport={'width': 1440, 'height': 960})
        self.addCleanup(context.close)
        page = context.new_page()
        page.set_default_timeout(6000)
        page.on('pageerror', lambda e: self.errors.append(str(e)))
        base = '2026-12-12T14:25:00+08:00'
        previews = []

        def preview(route):
            payload = route.request.post_data_json
            previews.append(payload)
            response = route.fetch(post_data={**payload, 'after': base})
            route.fulfill(response=response)

        page.route(self.url + '/api/schedules/preview-plan', preview)
        page.goto(self.url)
        page.get_by_role('button', name='任务中心', exact=True).click()
        page.get_by_role('button', name='新建任务', exact=True).click()
        form = page.get_by_role('dialog', name='新建任务')
        summary = form.locator('.plan-times summary')
        points = form.locator('.plan-times li')
        clock = form.locator('input[type=time]')
        picker = form.get_by_role('combobox', name='定时方式')

        def select(label):
            picker.click()
            page.get_by_role('option', name=label, exact=True).click()

        expect(summary).to_have_count(0)
        form.get_by_role('button', name='定时', exact=True).click()
        expect(summary).to_contain_text('明天 09:00 首次执行')
        expect(summary).to_contain_text('未来 5 次')
        expect(points.first).to_be_hidden()
        clock.fill('18:00')
        expect(summary).to_contain_text('今天 18:00 首次执行')
        form.locator('legend').filter(has_text='执行方式').click()
        form.locator('.plan-fields').screenshot(path=STAGE / 'first-run.png', animations='disabled')
        summary.click()
        expect(points).to_have_count(5)
        expect(points.first).to_be_visible()
        expect(points.first).to_contain_text('18:00:00')
        select('每周')
        expect(summary).to_contain_text('12月14日 周一 09:00 首次执行')
        expect(points).to_have_count(5)
        expect(points.first).to_contain_text('12/14')
        summary.click()
        switch = form.get_by_role('switch', name='启用任务')
        calls = len(previews)
        switch.click()
        expect(summary).to_contain_text('已停用')
        expect(summary.locator('time')).to_have_count(0)
        switch.click()
        expect(summary).to_contain_text('12月14日 周一 09:00 首次执行')
        self.assertEqual(len(previews), calls)
        select('每月')
        expect(summary).to_contain_text('2027年1月1日 周五 09:00 首次执行')
        for width in (1440, 390, 320):
            page.set_viewport_size({'width': width, 'height': 960})
            self.assertTrue(summary.evaluate('el => el.scrollWidth <= el.clientWidth + 1'))
            self.assertLess(summary.bounding_box()['height'], 32)
            if width == 320:
                self.assertIn('2027/01/01 09:00', summary.inner_text())
        select('间隔运行')
        expect(summary).to_have_count(0)
        interval = form.get_by_role('spinbutton', name='运行间隔')
        interval.fill('10')
        unit = form.get_by_role('combobox', name='间隔单位')
        expect(unit).to_contain_text('分钟')
        self.assertLess(abs(interval.bounding_box()['y'] - unit.bounding_box()['y']), 3)
        self.assertTrue(form.locator('.modal-body').evaluate('el => el.scrollWidth <= el.clientWidth + 1'))
        help_button = form.get_by_role('button', name='计时规则')
        help_button.hover()
        tip = form.get_by_role('tooltip')
        expect(tip).to_contain_text('间隔 10 分钟')
        expect(tip).to_contain_text('手动运行')
        expect(tip).to_be_in_viewport()
        page.keyboard.press('Escape')
        expect(tip).to_have_count(0)
        expect(form).to_be_visible()
        expect(switch).to_have_text('')
        page.set_viewport_size({'width': 1440, 'height': 960})
        page.mouse.move(1, 1)
        form.screenshot(path=STAGE / 'new-interval.png', animations='disabled')
        form.get_by_role('button', name='手动', exact=True).click()
        expect(summary).to_have_count(0)
        self.assertEqual(self.errors, [])

    def test_plan_summary_rolls_over_at_next_slot_and_beijing_midnight(self):
        page = self.page
        self.dialog.get_by_role('button', name='取消', exact=True).click()
        page.get_by_role('button', name='新建任务', exact=True).click()
        form = page.get_by_role('dialog', name='新建任务')
        summary = form.locator('.plan-times summary')
        # Advance the preview clock without changing the browser or the scheduler clock.
        instants = iter(['2026-12-12T08:59:58+08:00', '2026-12-12T23:59:58+08:00',
                         '2026-12-13T00:00:01+08:00'])
        calls = []

        def preview(route):
            calls.append(route.request.post_data_json)
            route.fulfill(response=route.fetch(post_data={**calls[-1], 'after': next(instants)}))

        page.route(self.url + '/api/schedules/preview-plan', preview)
        form.get_by_role('button', name='定时', exact=True).click()
        expect(summary.locator('time')).to_have_text('今天 09:00')
        expect(summary.locator('time')).to_have_text('明天 09:00')
        self.assertTrue(summary.locator('time').get_attribute('datetime').startswith('2026-12-13'))
        expect(summary.locator('time')).to_have_text('今天 09:00')
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(body == calls[0] for body in calls))
        self.assertEqual(self.errors, [])

    def test_task_center_prompts_for_full_project_path(self):
        directory = self.dialog.get_by_role('textbox', name='项目目录')
        directory.fill('Project_15')
        self.dialog.get_by_role('button', name='保存', exact=True).click()
        expect(self.dialog).to_have_count(0)
        row = self.page.locator('tr').filter(has_text=self.name)
        row.get_by_role('button', name='更多', exact=True).click()
        actions = self.page.locator('.center-more-actions')
        expect(actions.get_by_role('link', name='打开项目')).to_have_count(0)
        actions.get_by_role('button', name='补全路径', exact=True).click()
        expect(directory).to_have_value('Project_15')
        self.assertEqual(self.errors, [])

    def test_task_center_edits_only_the_selected_task_plan(self):
        self.dialog.get_by_role('button', name='取消', exact=True).click()
        page = self.page
        row = page.locator('tr').filter(has_text=self.name)
        row.get_by_role('button', name='更多', exact=True).click()
        expect(page.get_by_role('button', name='设置定时')).to_have_count(0)
        page.get_by_role('button', name='设置目录', exact=True).click()
        editor = self.dialog
        expect(editor.locator('input[type=time]')).to_have_value('09:30')
        editor.get_by_role('textbox', name='项目目录').fill(r'D:\工作区\项目 15')
        editor.get_by_role('combobox', name='定时方式').click()
        page.get_by_role('option', name='间隔运行', exact=True).click()
        editor.get_by_role('spinbutton').fill('12')
        editor.get_by_role('button', name='保存', exact=True).click()
        expect(editor).to_have_count(0)
        from urllib.parse import unquote
        if row.get_by_role('button', name='更多', exact=True).count():
            row.get_by_role('button', name='更多', exact=True).click()
        link = page.get_by_role('link', name='打开项目', exact=True)
        expect(link).to_be_visible()
        self.assertEqual(unquote(link.get_attribute('href')), r'codex://new?path=D:\工作区\项目 15')
        saved = self.saved_task()
        self.assertEqual(saved['trigger_type'], 'interval')
        self.assertEqual(saved['trigger_config'], {'value': 12, 'unit': 'minutes'})
        self.assertFalse(saved['enabled'])
        self.assertEqual(self.errors, [])

    def test_assigned_machine_state_and_tooltip(self):
        self.dialog.get_by_role('button', name='取消', exact=True).click()
        page = self.page
        task = self.saved_task()
        task.update(target_host_id=42, target_host_name='QA-PC',
                    target_host_status={'state': 'running', 'agent_version': '0.5.3',
                                        'task_name': '合成运行', 'last_seen_at': database.utc_now()})
        page.route(self.url + '/api/tasks', lambda route: route.fulfill(json=[task]))
        refresh = page.get_by_role('button', name='刷新', exact=True)
        refresh.click()
        chip = page.locator('.task-host').filter(has_text='QA-PC')
        tip = page.get_by_role('tooltip')
        expect(chip).to_have_attribute('data-state', 'running')
        chip.hover()
        expect(tip).to_be_in_viewport()
        expect(tip).to_contain_text('合成运行')
        expect(tip).to_contain_text('0.5.3')
        page.keyboard.press('Escape')
        expect(tip).to_have_count(0)
        row = page.locator('tr').filter(has_text=self.name)
        initial = row.bounding_box()
        for status in ('offline', 'unknown', 'non_dispatch', 'idle'):
            task['target_host_status'] = {'state': status}
            refresh.click()
            expect(chip).to_have_attribute('data-state', status)
            self.assertEqual(row.bounding_box(), initial)
        chip.focus()
        expect(tip).to_contain_text('在线空闲')
        page.keyboard.press('Tab')
        expect(tip).to_have_count(0)
        page.set_viewport_size({'width': 390, 'height': 844})
        chip.click()
        expect(tip).to_be_in_viewport()
        box = tip.bounding_box()
        self.assertGreaterEqual(box['x'], 8)
        self.assertLessEqual(box['x'] + box['width'], 382)
        self.assertEqual(self.errors, [])

    def test_controller_outage_keeps_draft_and_restores_controls(self):
        note = self.dialog.get_by_role('textbox', name='任务说明')
        note.fill('断线期间保留的说明')
        save = self.dialog.get_by_role('button', name='保存', exact=True)
        banner = self.page.locator('.connection-notice')
        self.context.set_offline(True)
        expect(banner).to_contain_text('正在自动重连')
        expect(banner).to_contain_text('上次更新')
        expect(save).to_be_disabled()
        self.context.set_offline(False)
        expect(banner).to_contain_text('已恢复连接')
        expect(save).to_be_enabled()
        expect(note).to_have_value('断线期间保留的说明')
        self.assertNotEqual(self.saved_task()['description'], '断线期间保留的说明')
        expect(banner).to_have_count(0, timeout=5000)
        self.assertEqual(self.errors, [])

    def test_simultaneous_failures_retry_and_single_endpoint_error(self):
        self.dialog.get_by_role('button', name='取消', exact=True).click()
        page = self.page
        search = page.get_by_placeholder('搜索任务名称')
        search.fill(self.name)
        row = page.locator('tr').filter(has_text=self.name)
        edit = row.get_by_role('button', name='编辑', exact=True)
        refresh = page.get_by_role('button', name='刷新', exact=True)
        expect(edit).to_be_enabled()
        original = row.bounding_box()
        failed = True
        def intercept(route):
            if failed:
                route.abort('connectionrefused')
            else:
                route.continue_()
        for path in ('/api/tasks', '/api/executions?limit=100&history_snapshot=true', '/health'):
            page.route(self.url + path, intercept)
        refresh.click()
        banner = page.locator('.connection-notice')
        expect(banner).to_have_count(1)
        expect(edit).to_be_disabled()
        row.get_by_role('button',name='更多').click()
        expect(page.locator('.plan-expanded').get_by_role('switch')).to_be_disabled()
        row.get_by_role('button',name='收起').click()
        expect(page.locator('.center-feedback.error')).to_have_count(0)
        self.assertEqual(original, row.bounding_box())
        page.screenshot(path=str(STAGE / 'offline.png'))
        failed = False
        banner.get_by_role('button', name='立即重试').click()
        expect(banner).to_contain_text('已恢复连接，数据已更新')
        expect(edit).to_be_enabled()
        expect(search).to_have_value(self.name)
        expect(banner).to_have_count(0, timeout=5000)
        page.route(self.url + '/api/tasks', lambda route: route.fulfill(status=500, json={'detail':'仅任务故障'}))
        refresh.click()
        expect(page.locator('.center-feedback.error')).to_contain_text('仅任务故障')
        expect(banner).to_have_count(0)
        expect(edit).to_be_enabled()
        self.assertEqual(self.errors, [])

    def upload(self):
        self.dialog.get_by_role('button', name='更新脚本', exact=True).click()
        self.dialog.locator('input[type=file]').set_input_files({'name': 'probe.py', 'mimeType': 'text/x-python', 'buffer': b'print("synthetic-v2")\n'})
        button = self.dialog.get_by_role('button', name='保存候选版本', exact=True)
        expect(button).to_be_enabled()
        button.click()
        expect(self.dialog.get_by_role('button', name='确认使用 v2', exact=True)).to_be_visible()

    def activate(self):
        self.upload()
        self.dialog.get_by_role('button', name='确认使用 v2', exact=True).click()
        expect(self.dialog.locator('.program-panel .version')).to_have_text('v2')

    def saved_task(self):
        response = self.page.request.get(self.url + '/api/tasks')
        self.assertTrue(response.ok, response.text())
        return next(task for task in response.json() if task['id'] == self.task_id)

    def test_metadata_round_trip(self):
        full = r'D:\业务\Project_15_评价'
        self.dialog.get_by_label('项目目录', exact=True).fill(full)
        self.dialog.locator('#editing-tables').fill('public.orders,public.reviews')
        self.dialog.get_by_role('textbox', name='任务说明').fill('每日采集评价')
        self.dialog.get_by_role('button', name='保存', exact=True).click()
        expect(self.dialog).to_have_count(0)
        self.assertEqual(self.saved_task()['description'],
                         '每日采集评价\n入库表　public.orders\n入库表　public.reviews\n项目目录　' + full)
        self.page.locator('tr').filter(has_text=self.name).get_by_role('button',name='编辑',exact=True).click()
        expect(self.dialog.get_by_label('项目目录',exact=True)).to_have_value(full)
        expect(self.dialog.locator('#editing-tables')).to_have_value('orders、reviews')
        expect(self.dialog.locator('#editing-tables')).to_have_attribute('title', 'public.orders、public.reviews')
        self.dialog.screenshot(path=STAGE / 'edit-order.png', animations='disabled')
        expect(self.dialog.locator('#editing-description')).to_have_value('每日采集评价')
        self.assert_standard_note_field(self.dialog)
        self.assertEqual(self.errors, [])

    def test_activate_then_save_preserves_unsaved_settings(self):
        description = '待保存的说明\n入库表　demo.public.orders'
        note = self.dialog.get_by_role('textbox', name='任务说明')
        expect(note).to_have_attribute('placeholder', '简述任务用途')
        note.fill(description)
        self.dialog.locator('input[type=time]').fill('09:45')
        self.activate()
        self.dialog.get_by_role('button', name='保存', exact=True).click()
        expect(self.dialog).to_have_count(0)
        saved = self.saved_task()
        self.assertEqual(saved['description'], description)
        self.assertEqual(saved['trigger_config'], {'time': '09:45'})
        self.assertEqual(saved['version'], 3)
        self.assertFalse(saved['enabled'])
        self.assertEqual(self.errors, [])

    def test_external_change_still_blocks_save_and_retains_input(self):
        self.dialog.get_by_role('textbox', name='任务说明').fill('不能丢失的输入')
        self.activate()
        current = self.saved_task()
        response = self.page.request.patch(f'{self.url}/api/tasks/{self.task_id}', data={'name': self.name + '-他人修改', 'version': current['version']})
        self.assertTrue(response.ok, response.text())
        self.dialog.get_by_role('button', name='保存', exact=True).click()
        expect(self.page.locator('.toast')).to_contain_text('这项任务已被其他人修改')
        expect(self.dialog.get_by_role('textbox', name='任务说明')).to_have_value('不能丢失的输入')
        saved = self.saved_task()
        self.assertEqual(saved['name'], self.name + '-他人修改')
        self.assertEqual(saved['description'], '原说明')
        self.assertEqual(self.errors, [])

    def test_script_program_panel_and_dependencies(self):
        panel = self.dialog.locator('.task-versions')
        history = panel.get_by_role('button', name='历史版本', exact=True)
        dependencies = panel.get_by_role('button', name='依赖与环境', exact=True)
        expect(history).to_have_attribute('aria-expanded', 'false')
        expect(dependencies).to_have_attribute('aria-expanded', 'false')
        expect(panel.get_by_role('button', name='更新脚本')).to_be_visible()
        self.dialog.screenshot(path=STAGE / 'script-current.png', animations='disabled')
        history.press('Enter')
        expect(panel.locator('.version-card')).to_have_count(1)
        expect(panel.get_by_role('link', name='下载 PY')).to_be_visible()
        expect(panel).not_to_contain_text('native')
        panel.get_by_role('button', name='详情', exact=True).click()
        expect(panel.locator('.version-detail')).to_be_visible()
        panel.get_by_role('button', name='收起', exact=True).click()
        dependencies.press('Space')
        expect(panel.locator('.dependency-details')).to_contain_text('脚本依赖')
        expect(panel.locator('.dependency-details')).not_to_contain_text('ast-')
        self.dialog.screenshot(path=STAGE / 'script-history.png', animations='disabled')
        dependencies.click()
        history.click()
        expect(panel.locator('.version-card')).to_have_count(0)
        self.assertEqual(self.errors, [])

    def test_remote_script_environment_rows(self):
        import re
        data = {
            'versions': [{'id': 1, 'sequence': 1, 'analysis': {
                'requirements': '', 'parser_version': 'ast-test', 'exclusions': []}}],
            'environments': [{'version_sequence': 1, 'status': 'ready', 'completed_at': '2026-12-12T01:30:00Z',
                              'evidence': {'python': '3.12.10', 'bits': 64, 'packages': [{'name': 'pip', 'version': '25.0.1'}]}}],
            'remote_environments': [{'host_id': 7, 'host_name': '测试电脑', 'version_sequence': 1, 'run_id': 408,
                'environment': {'python': '3.12.10', 'bits': 64, 'status': 'ready', 'verified_at': '2026-12-12T05:18:05Z',
                                'packages': [{'name': 'pip', 'version': '25.0.1'}], 'requirements_hash': 'hidden-hash'}}],
        }
        data['environments'].append({'status': 'failed', 'evidence': {'error': '旧错误'}})
        data['remote_environments'].extend(
            {'host_id': 7, 'host_name': '测试电脑', 'version_sequence': 1, 'run_id': run_id,
             'environment': {'status': 'failed', 'error': '旧错误'}} for run_id in range(407, 398, -1))
        self.page.route(re.compile(r'/apps/[0-9]+/dependency-details$'), lambda r: r.fulfill(json=data))
        panel = self.dialog.locator('.task-versions')
        panel.get_by_role('button', name='依赖与环境', exact=True).click()
        deps = panel.locator('.dependency-details')
        expect(deps).to_contain_text('仅标准库')
        expect(deps).to_contain_text('已校验')
        expect(deps).to_contain_text('已就绪')
        rows = deps.locator('details > summary')
        expect(rows).to_have_count(2)
        expect(rows.locator('span:first-child')).to_have_text(['主控部署机', '测试电脑'])
        for row in rows.all():
            expect(row).not_to_contain_text(re.compile(r'#|v1|旧错误'))
        self.page.mouse.move(0, 0)
        panel.screenshot(path=STAGE / 'environment-compact.png', animations='disabled')
        for summary in rows.all():
            summary.click()
        expect(deps.locator('.env-meta').last).to_contain_text('v1')
        expect(deps.locator('.env-meta').last).to_contain_text('13:18:05')
        expect(deps).not_to_contain_text('旧错误')
        expect(deps.locator('pre')).to_have_text(['pip==25.0.1', 'pip==25.0.1'])
        expect(deps.locator('pre').first).to_have_css('color', 'rgb(41, 43, 40)')
        for detail in ('ast-test', 'hidden-hash', 'T01:30:00', '首次准备', '领取运行后'):
            expect(deps).not_to_contain_text(detail)
        self.page.mouse.move(0, 0)
        panel.screenshot(path=STAGE / 'environment.png', animations='disabled')
        self.page.set_viewport_size({'width': 320, 'height': 800})
        self.assertTrue(panel.evaluate('el => el.scrollWidth <= el.clientWidth + 1'))
        toggle = panel.get_by_role('button', name='依赖与环境', exact=True)
        toggle.click()
        data['remote_environments'].insert(0, {'host_id': 7, 'host_name': '测试电脑', 'run_id': 410,
                                               'environment': {'status': 'failed', 'error': '安装失败'}})
        data['remote_environments'].append({'host_id': 8, 'host_name': '另一台电脑', 'run_id': 409,
                                            'environment': {'status': 'ready'}})
        toggle.click()
        expect(rows).to_have_count(3)
        expect(rows.nth(1)).to_contain_text('准备失败')
        expect(rows.last).to_contain_text('另一台电脑')
        rows.nth(1).click()
        expect(deps.get_by_role('alert')).to_contain_text('安装失败')
        self.assertEqual(self.errors, [])

    def test_versions_and_upload_fit_the_editor_column(self):
        self.upload()
        self.dialog.get_by_role('button', name='更新脚本', exact=True).click()
        self.dialog.get_by_role('button', name='历史版本', exact=True).click()
        expect(self.dialog.locator('.version-card')).to_have_count(2)
        expect(self.dialog.get_by_role('button', name='暂不使用', exact=True)).to_have_count(1)
        expect(self.dialog.get_by_role('button', name='确认使用')).to_have_count(1)
        results = []
        for width in (1920, 1280, 900, 850, 720, 390, 320):
            self.page.set_viewport_size({'width': width, 'height': 1000})
            self.dialog.locator('.version-section').scroll_into_view_if_needed()
            metrics = self.dialog.evaluate('''dialog => {
                const main = dialog.querySelector('.editor-main').getBoundingClientRect();
                const nodes = dialog.querySelectorAll('.version-update-notice,.version-section,.version-card,.version-actions,.version-upload,.program-action,.program-panel,.fold-trigger');
                return {overflow: document.documentElement.scrollWidth > innerWidth,
                    outside: [...nodes].filter(e => {const r=e.getBoundingClientRect();return r.left < main.left - 1 || r.right > main.right + 1}).map(e => e.className)};
            }''')
            results.append({'width': width, **metrics})
            if width in (1920, 900, 390, 320):
                self.page.screenshot(path=str(STAGE / f'editor-{width}.png'), animations='disabled')
            (STAGE / 'layout.json').write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
            self.assertFalse(metrics['overflow'], results)
            self.assertEqual(metrics['outside'], [], results)
        self.assertEqual(self.errors, [])

    def test_switch_existing_version_keeps_count_and_current_heading_after_reload(self):
        self.activate()
        before=self.page.request.get(f'{self.url}/api/task-versions/tasks/{self.task_id}').json()
        original_files={str(p):p.read_bytes() for p in config.RPA_APPS_DIR.rglob('*.py')}
        self.dialog.get_by_role('button', name='历史版本', exact=True).click()
        for sequence in (1,2,1,2,1):
            card=self.dialog.locator('.version-card').filter(has=self.page.get_by_text(f'v{sequence}',exact=True))
            card.get_by_role('button',name='启用此版本',exact=True).click()
            expect(self.dialog.locator('.program-panel .version')).to_have_text(f'v{sequence}')
            saved=self.page.request.get(f'{self.url}/api/task-versions/tasks/{self.task_id}').json()
            self.assertEqual(len(saved['versions']),len(before['versions']))
            active=next(v for v in saved['versions'] if v['id']==saved['active_version_id'])
            self.assertEqual(active['sequence'],sequence)
            self.assertEqual({str(p):p.read_bytes() for p in config.RPA_APPS_DIR.rglob('*.py')},original_files)
        self.dialog.get_by_role('button',name='保存',exact=True).click()
        expect(self.dialog).to_have_count(0)
        self.page.reload()
        self.page.get_by_role('button',name='任务中心',exact=True).click()
        self.page.locator('tr').filter(has_text=self.name).get_by_role('button',name='编辑',exact=True).click()
        self.dialog=self.page.get_by_role('dialog',name='编辑任务',exact=True)
        expect(self.dialog.locator('.program-panel .version')).to_have_text('v1')
        expect(self.dialog.locator('.version-update-notice')).to_have_count(0)
        self.dialog.get_by_role('button', name='历史版本', exact=True).click()
        expect(self.dialog.locator('.version-card.is-current strong').first).to_have_text('v1')
        self.page.mouse.move(0,0)
        self.page.screenshot(path=str(STAGE/'direct-version-switch.png'),animations='disabled')
        self.assertEqual(self.errors,[])


if __name__ == '__main__':
    unittest.main(verbosity=2)
