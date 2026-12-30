"""Browser acceptance using isolated synthetic sources; never send to a real Agent."""
import os
for key in list(os.environ):
    if key.startswith(('SPIDERFLY_', 'FEISHU_', 'DEEPSEEK_', 'TYPESAFE_')) or key in ('PYTHONPATH', 'PYTHONHOME'):
        os.environ.pop(key, None)

from pathlib import Path
from contextlib import ExitStack
from datetime import datetime, timezone
import secrets
import socket
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
assert not (ROOT / '.env').exists(), 'Use an isolated source copy'
STAGE = Path(tempfile.mkdtemp(prefix='spiderfly-local-automations-ui-'))
os.environ['SPIDERFLY_DATA_DIR'] = str(STAGE / 'data')
os.environ['SPIDERFLY_WORK_DIR'] = str(STAGE / 'work')
sys.path.insert(0, str(ROOT / 'backend'))
from app import config, database, security, maintenance, ai_settings
from app.main import app
from app.services import host_dispatch, local_automations as actions
from app.services import local_codex_account as account, local_automation_review as review
from tests import test_local_automations as fixtures
from tests.test_local_automations import writable
from tests.test_local_codex_account import plan
import uvicorn
from playwright.sync_api import sync_playwright, expect

assert config.PROJECT_ROOT == ROOT
assert all(p.is_relative_to(STAGE) for p in (config.DATA_DIR, config.RPA_APPS_DIR, config.RPA_ENVS_DIR, config.WORK_DIR))


class LocalAutomationBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        database.init_db()
        host_dispatch.init_tables()
        maintenance.init_tables()
        cls.password = secrets.token_urlsafe(24)
        now = database.utc_now()
        for role in ('super_admin', 'admin', 'operator'):
            database.execute("INSERT INTO users(username,display_name,password_hash,role,active,must_change_password,created_at,updated_at) VALUES(?,?,?, ?,1,0,?,?)", (role, role, security._hash_password(cls.password), role, now, now))
        cls.sock = socket.socket()
        cls.sock.bind(('0.0.0.0', 0))
        cls.url = 'http://127.0.0.1:' + str(cls.sock.getsockname()[1])
        cls.server = uvicorn.Server(uvicorn.Config(app, lifespan='off', log_level='error'))
        cls.thread = threading.Thread(target=lambda: cls.server.run(sockets=[cls.sock]), daemon=True)
        cls.thread.start()
        for _ in range(100):
            if cls.server.started: break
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
        print('LOCAL_AUTOMATIONS_ARTIFACTS=' + str(STAGE))

    def setUp(self):
        self.stack = ExitStack()
        # Isolated browser tests should never inspect the user's live desktop.
        self.stack.enter_context(patch('app.api.my_automations.local_triggers.current',return_value=('mock', {})))
        self.addCleanup(self.stack.close)
        database.execute("DELETE FROM automation_watches")
        self.fixture = fixtures.LocalAutomationTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.stack.enter_context(patch.object(review, 'DATA_DIR', self.fixture.root / 'review'))
        self.stack.enter_context(patch.object(review, '_failures', {}))
        self.fixture.add_task('codex', 'not-started', '每日晨报 · 尚未开始')
        for item in self.fixture.catalog:
            if item['family'] == 'deepseek':
                continue
            with writable(item['db']) as conn:
                if item['family'] == 'codex':
                    conn.execute("UPDATE automations SET next_run_at=1796266800000")
                    conn.execute("UPDATE automation_runs SET created_at=1796176800000")
                elif item['family'] == 'qoder':
                    conn.execute("UPDATE scheduled_tasks SET next_run_at=1796266800000")
        self.queue = self.stack.enter_context(patch.object(actions.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='', stderr='')))
        self.settings = self.stack.enter_context(patch.object(ai_settings, 'settings', return_value={'model': 'test-model', 'key_configured': False}))
        self.model = self.stack.enter_context(patch.object(ai_settings, 'model_request', side_effect=ValueError('测试禁止真实模型请求')))
        self.context = self.browser.new_context(viewport={'width': 1440, 'height': 1080}, timezone_id='Asia/Shanghai')
        self.addCleanup(self.context.close)
        self.page = self.context.new_page()
        self.page.clock.install(time=datetime(2026, 12, 3, 0, 0, tzinfo=timezone.utc))
        self.page.set_default_timeout(10000)
        self.errors = []
        self.page.on('pageerror', lambda error: self.errors.append(str(error)))
        self.assertTrue(self.page.request.post(self.url + '/api/auth/login', data={'username': 'super_admin', 'password': self.password}).ok)
        self.page.goto(self.url)
        if self._testMethodName not in ('test_mixed_layout_and_logs', 'test_cloud_history_only_today_in_shanghai',
                                       'test_default_log_matches_selected_plan', 'test_failed_history_keeps_summary_in_analysis'):
            self.page.get_by_role('button', name='我的自动化', exact=True).click()
            expect(self.page.locator('.auto-row')).to_have_count(2)
        self.addCleanup(self.drain_reviews)
        self.addCleanup(lambda: self.assertEqual(self.errors, []))

    def drain_reviews(self):
        self.context.close()
        for _ in range(100):
            with review._lock:
                pending = bool(review._pending)
            if not pending: return
            time.sleep(.05)
        self.fail('测试的语义判断线程没有结束')

    def refresh(self):
        self.page.get_by_role('button', name='刷新', exact=True).click()
    def test_setup_link_opens_my_automations_and_shows_desktop_without_agent(self):
        self.page.route('**/api/local-automations*',lambda r:r.fulfill(status=409,
            json=dict(detail='请在这台电脑连接 Agent 后刷新')))
        self.page.route('**/api/my-automations',lambda r:r.fulfill(json=dict(
            connected=False,personal_desktop=True,personal_available=True,watches=[])))
        desktop = dict(watches=[dict(id='personal-test',name='本机日报',origin='personal',project='',tables=[],
            failures=0,latest=None,plans=[dict(name='每日',enabled=True,frequency='每日')])])
        self.page.route('**/api/my-automations/personal-apps',lambda r:r.fulfill(json=desktop))
        self.page.goto(self.url+'/?from=setup#my-automations')
        expect(self.page.get_by_text('本机日报',exact=True)).to_be_visible()
        expect(self.page.locator('.auto-note').filter(has_text='连接 Agent')).to_have_count(0)
        desktop['watches']=[]
        self.refresh()
        expect(self.page.get_by_text('本机日报',exact=True)).not_to_be_visible()
        self.page.get_by_role('button',name='Codex 0').click()
        expect(self.page.locator('.auto-note').filter(has_text='连接 Agent')).to_be_visible()

    def test_setup_download_and_automatic_return_without_agent(self):
        overview = dict(connected=False,personal_desktop=False,personal_available=False,watches=[])
        self.page.route('**/api/local-automations*',lambda r:r.fulfill(status=409,
            json=dict(detail='请在这台电脑连接 Agent 后刷新')))
        self.page.route('**/api/my-automations',lambda r:r.fulfill(json=overview))
        self.page.route('**/api/my-automations/personal-apps',lambda r:r.fulfill(json=dict(watches=[dict(
            id='personal-lan',origin='personal',name='本机配置成功后的日报',project='',tables=[],latest=None,failures=0,
            plans=[dict(name='晨报',frequency='每日',clock='09:00')])])))
        # Native browser downloads can bypass page.route. Exercise the real handler with a harmless fixture.
        package = STAGE / 'test-download.bin'
        package.write_bytes(b'synthetic download only')
        self.stack.enter_context(patch('app.api.yingdao_desktop.SETUP',package))
        self.refresh()
        panel = self.page.locator('.setup-panel')
        link = panel.get_by_role('link',name='下载配置工具')
        expect(link).to_have_attribute('href','/api/yingdao-lan/download')
        expect(self.page.locator('.auto-note').filter(has_text='连接 Agent')).to_have_count(0)
        self.page.get_by_role('button',name='Codex 0').click()
        expect(panel).to_have_count(0)
        self.page.get_by_role('button',name='影刀 0').click()
        for width in (320,1440):
            self.page.set_viewport_size({'width':width,'height':845})
            expect(link).to_be_visible()
            self.assertLessEqual(self.page.evaluate('document.documentElement.scrollWidth'),width+1)
            self.page.screenshot(path=str(STAGE/f'setup-first-{width}.png'))
        with self.page.expect_download() as event:
            link.click()
        download = event.value
        self.assertEqual(download.suggested_filename,'SpiderFly-Yingdao.exe')
        self.assertEqual(download.path().read_bytes(),b'synthetic download only')
        expect(panel).to_contain_text('SpiderFly-Yingdao.exe')
        expect(self.page.locator('.auto-row')).to_have_count(0)
        overview.update(personal_desktop=True,personal_available=True)
        self.page.clock.fast_forward(3000)
        expect(self.page.get_by_text('本机配置成功后的日报', exact=True)).to_be_visible()
        expect(panel).to_have_count(0)
        self.page.get_by_role('button',name='自动化设置').click()
        dialog = self.page.get_by_role('dialog',name='自动化设置')
        expect(dialog.get_by_role('link',name='下载配置工具')).to_have_attribute('download','SpiderFly-Yingdao.exe')
        expect(dialog.locator('.desktop-setup p')).to_have_text('换网后无法读取时，用工具修复。')
        expect(dialog).to_contain_text('HTTPS')
        self.page.screenshot(path=str(STAGE/'setup-configured.png'),animations='disabled')

    def test_every_role_can_open_and_read_local_automations(self):
        for role in ('operator', 'admin', 'super_admin'):
            with self.subTest(role=role):
                self.page.request.post(self.url + '/api/auth/logout')
                response = self.page.request.post(self.url + '/api/auth/login', data={'username': role, 'password': self.password})
                self.assertTrue(response.ok)
                self.page.reload()
                button = self.page.get_by_role('button', name='我的自动化', exact=True)
                expect(button).to_have_count(1)
                button.click()
                expect(self.page.locator('.auto-row')).to_have_count(2)
                self.assertEqual(self.page.request.get(self.url + '/api/local-automations').status, 200)

    def test_lan_http_keeps_local_conversation_links(self):
        lan = socket.gethostbyname(socket.gethostname())
        if lan.startswith('127.'):
            self.skipTest('No WLAN address')
        url = 'http://' + lan + ':' + str(self.sock.getsockname()[1])
        self.assertTrue(self.page.request.post(url + '/api/auth/login', data={'username': 'super_admin', 'password': self.password}).ok)
        self.page.goto(url)
        self.page.get_by_role('button', name='我的自动化', exact=True).click()
        expect(self.page.get_by_role('article', name='项目 A', exact=True).get_by_role('link')).to_have_attribute('href', 'codex://threads/' + self.fixture.run_id)
        self.assertEqual(self.errors, [])

    def test_device_snapshot_and_disconnection_clear_previous_computers_cards(self):
        task = account._task(plan())
        task.update(name='测试账号计划', frequency='每天')
        value = {'machine': 'test-device-a', 'tasks': [task], 'sources': [
            {'id': 'codex', 'label': 'Codex', 'family': 'codex', 'status': 'ready', 'installation': 'installed'}],
            'viewer': {'can_open_local_apps': True, 'data_scope': 'viewer-device', 'host_id': 4}}
        self.page.route('**/api/local-automations**', lambda route: route.fulfill(status=200, json=value))
        self.refresh()
        expect(self.page.get_by_role('article', name='测试账号计划', exact=True)).to_be_visible()
        expect(self.page.get_by_role('article', name='项目 A', exact=True)).to_have_count(0)
        self.page.unroute('**/api/local-automations**')
        self.page.route('**/api/local-automations**', lambda route: route.fulfill(status=409, json={'detail': '当前电脑读取器未连接'}))
        self.refresh()
        expect(self.page.locator('.auto-note')).to_contain_text('当前电脑读取器未连接')
        expect(self.page.locator('.auto-row')).to_have_count(0)


    def test_filters_details_and_conversation(self):
        card = self.page.get_by_role('article', name='项目 A', exact=True)
        expect(card.get_by_role('link')).to_have_attribute('href', 'codex://threads/' + self.fixture.run_id)
        expect(self.page.get_by_text('Qoder CN',exact=True)).to_have_count(0)
        expect(self.page.get_by_text('DeepSeek Harness',exact=True)).to_have_count(0)
        expect(self.page.locator('.auto-row').last.get_by_role('link')).to_have_count(0)
        search = self.page.get_by_placeholder('搜索应用名称')
        search.fill('项目 A')
        expect(self.page.locator('.auto-row')).to_have_count(1)
        card.locator('.auto-status').click()
        detail = self.page.get_by_role('dialog', name='项目 A')
        expect(detail).to_be_visible()
        expect(detail.get_by_text('重新判断')).to_be_disabled()
        expect(detail.get_by_text('打开原对话')).to_have_attribute('href','codex://threads/' + self.fixture.run_id)
        self.page.keyboard.press('Escape')
        expect(detail).not_to_be_visible()
        with writable(self.fixture.src('codex')['db']) as conn:
            conn.execute("DELETE FROM automations WHERE id='same'")
        self.refresh()
        expect(card).to_have_count(0)

    def test_management_keeps_members_and_ai_without_platform_notifications(self):
        calls = []
        self.page.on('request', lambda request: calls.append(request.url))
        self.page.get_by_text('管理中心', exact=True).first.click()
        self.page.get_by_role('button', name='管理配置', exact=True).click()
        panel = self.page.locator('.service-settings-page')
        expect(panel.locator('.members-panel')).to_be_visible()
        expect(panel.locator('.ai-settings')).to_be_visible()
        expect(panel).not_to_contain_text('飞书')
        expect(panel).not_to_contain_text('Webhook')
        expect(panel).not_to_contain_text('App Secret')
        for width in (1320, 390):
            self.page.set_viewport_size({'width':width, 'height':950})
            self.assertLessEqual(self.page.evaluate('document.documentElement.scrollWidth'), width)
        self.assertFalse(any('/feishu' in url for url in calls))

    def test_settings_offer_installer_and_keep_cloud_credentials_separate(self):
        expect(self.page.locator('.setup-panel')).to_have_count(0)
        self.page.get_by_role('button',name='自动化设置').click()
        dialog = self.page.get_by_role('dialog', name='自动化设置')
        expect(dialog.get_by_role('link',name='下载配置工具')).to_have_attribute('href','/api/yingdao-lan/download')
        hint = dialog.locator('.desktop-setup p')
        expect(hint).to_have_text('本机免配置，其他电脑运行一次即可。')
        for width in (320,390,520,1440):
            self.page.set_viewport_size({'width':width,'height':900})
            self.assertTrue(hint.evaluate('e=>e.offsetHeight<=parseFloat(getComputedStyle(e).lineHeight)+1'))
            self.assertTrue(dialog.evaluate('e=>e.scrollWidth<=e.clientWidth+1'))
            if width==320:
                self.page.screenshot(path=str(STAGE/'settings-320.png'),animations='disabled')
        expect(dialog).not_to_contain_text('HTTPS')
        self.page.screenshot(path=str(STAGE/'setup-controller.png'),animations='disabled')
        expect(dialog.get_by_label('Access Key ID')).to_be_visible()
        expect(dialog.get_by_label('Access Key Secret')).to_be_visible()
        link = dialog.get_by_role('link', name='去影刀查看密钥')
        target = 'https://console.yingdao.com/advanced-setting/api-key'
        expect(link).to_have_attribute('href', target)
        expect(link).to_have_attribute('target', '_blank')
        expect(link).to_have_attribute('rel', 'noopener noreferrer')
        self.context.route('https://console.yingdao.com/**', lambda route: route.fulfill(body='API Key 管理'))
        dialog.get_by_label('Access Key ID').fill('test-id')
        with self.page.expect_popup() as popup:
            link.click()
        expect(popup.value).to_have_url(target)
        popup.value.close()
        expect(dialog.get_by_label('Access Key ID')).to_have_value('test-id')
        expect(dialog).not_to_contain_text('飞书')
        expect(dialog.locator('.notify')).to_have_count(0)
        self.page.keyboard.press('Escape')
        expect(dialog).not_to_be_visible()

    def test_manual_project_survives_settings_and_application_requires_directory(self):
        from urllib.parse import parse_qs, urlparse
        path = r'D:\项目\订单 & 退款'
        uid = 'a5b9f86d-c79d-477b-a30f-8ba2cdc34f43'
        state = dict(connected=False, watches=[])
        def connect(route):
            state['connected'] = True
            route.fulfill(json={'connected': True})
        self.page.route('**/api/my-automations', lambda r: r.fulfill(json=state))
        self.page.route('**/api/my-automations/connect', connect)
        self.page.route('**/api/my-automations/apps', lambda r: r.fulfill(json=[dict(name='日报', id=uid)]))
        self.page.get_by_role('button', name='新增关注', exact=True).first.click()
        form = self.page.locator('#watch-edit')
        project = form.locator('#watch-path')
        tables = form.locator('#watch-tables')
        expect(form.locator('input#watch-path')).to_be_editable()
        expect(form.get_by_text('手动添加', exact=True)).to_have_count(0)
        expect(form.get_by_label('应用链接')).to_have_count(0)
        expect(form.locator('.ui-select')).to_have_count(0)
        expect(self.page.get_by_role('button',name='保存',exact=True)).to_be_disabled()
        for width in (320,390,1440):
            self.page.set_viewport_size({'width':width,'height':900})
            self.assertTrue(form.evaluate('el=>el.scrollWidth<=el.clientWidth+1'))
            self.assertTrue(form.locator('.app-copy p').evaluate('el=>el.offsetHeight<=parseFloat(getComputedStyle(el).lineHeight)+1'))
            self.page.screenshot(path=str(STAGE/f'watch-new-{width}.png'),animations='disabled')
        project.fill('相对目录')
        link = form.get_by_role('link', name='试打开')
        expect(link).to_have_count(0)
        project.fill(path)
        tables.fill('订单、退款')
        expect(form.get_by_text('查看识别结果')).to_have_count(0)
        expect(link).to_be_visible()
        parsed = urlparse(link.get_attribute('href'))
        self.assertEqual((parsed.scheme, parsed.netloc, parse_qs(parsed.query)), ('codex','new',{'path':[path]}))
        self.page.set_viewport_size({'width': 360, 'height': 800})
        self.assertTrue(form.evaluate('el=>el.scrollWidth<=el.clientWidth+1'))
        self.page.screenshot(path=str(STAGE / 'trial-360.png'), animations='disabled')
        self.page.set_viewport_size({'width': 1440, 'height': 900})
        self.page.screenshot(path=str(STAGE / 'trial.png'), animations='disabled')
        for save in (False, True):
            form.get_by_role('button',name='连接影刀').click()
            expect(form).not_to_be_visible()
            settings = self.page.locator('#connect-yd')
            if save:
                settings.get_by_label('Access Key ID').fill('fake-id')
                settings.get_by_label('Access Key Secret').fill('fake-secret')
                self.page.get_by_role('dialog',name='自动化设置').get_by_role('button',name='连接影刀').click()
                expect(form.get_by_role('combobox',name='选择影刀应用')).to_be_visible()
                expect(form.get_by_role('combobox')).to_have_count(1)
                expect(form.get_by_text('手动添加', exact=True)).to_have_count(0)
                expect(form.get_by_text('最近项目', exact=True)).to_have_count(0)
            else:
                self.page.keyboard.press('Escape')
            expect(project).to_have_value(path)
            expect(tables).to_have_value('订单、退款')
        self.assertFalse(database.fetch_all('SELECT id FROM automation_watches'))
        self.page.keyboard.press('Escape')
        self.page.get_by_role('button',name='新增关注',exact=True).first.click()
        expect(form.locator('#watch-tables')).to_have_value('')
        expect(link).to_have_count(0)

    def test_add_preview_edit_remove(self):
        path = r'D:\项目\订单同步'
        self.page.route('**/api/my-automations',lambda r:r.fulfill(json=dict(connected=True,watches=[])))
        self.page.route('**/api/my-automations/apps',lambda r:r.fulfill(json=[dict(
            id='a5b9f86d-c79d-477b-a30f-8ba2cdc34f43',name='订单同步')]))
        self.refresh()
        self.page.get_by_text('新增关注',exact=True).first.click()
        form = self.page.locator('#watch-edit')
        form.get_by_role('combobox',name='选择影刀应用').click()
        self.page.get_by_role('option',name='订单同步',exact=True).click()
        self.page.unroute('**/api/my-automations')
        expect(form.locator('input#watch-path')).to_be_editable()
        project = form.locator('#watch-path')
        project.fill(path)
        box = form.locator('textarea')
        box.fill('订单、退款')
        expect(self.page.get_by_role('dialog',name='识别结果')).to_have_count(0)
        self.page.get_by_role('button',name='保存',exact=True).click()
        row = self.page.get_by_role('article', name='订单同步')
        expect(row).to_be_visible()
        expect(row.get_by_text('打开项目')).to_have_attribute('href','codex://new?path=D%3A%5C%E9%A1%B9%E7%9B%AE%5C%E8%AE%A2%E5%8D%95%E5%90%8C%E6%AD%A5')
        row.locator('.auto-title').click()
        directory = self.page.locator('.automation-drawer .project-name')
        expect(directory).to_have_text('订单同步')
        expect(directory).to_have_attribute('title', path)
        self.page.locator('.automation-drawer').screenshot(path=str(STAGE/'project-detail.png'))
        self.page.get_by_text('编辑关注').click()
        expect(form.locator('input#watch-path')).to_have_value(path)
        expect(form.get_by_role('combobox')).to_have_count(0)
        self.page.screenshot(path=str(STAGE/'watch-edit.png'),animations='disabled')
        box.fill('单表')
        self.page.get_by_role('button',name='保存',exact=True).click()
        expect(row.get_by_text('单表')).to_be_visible()
        row.locator('.auto-title').click()
        self.page.get_by_text('取消关注').click()
        self.page.get_by_text('确认移除').click()
        expect(row).to_have_count(0)

    def test_personal_directory_and_lan_independent(self):
        uuid='a5b9f86d-c79d-477b-a30f-8ba2cdc34f43'
        self.page.route('**/api/my-automations',lambda r:r.fulfill(json={'connected':True,'watches':[]}))
        self.page.route('**/api/my-automations/apps', lambda r:r.fulfill(json=[dict(name='业务日报',id=uuid)]))
        self.page.route('**/api/local-automations**', lambda r:r.fulfill(status=409,json={'detail':'读取器离线'}))
        self.refresh()
        expect(self.page.get_by_text('读取器离线')).to_be_visible()
        self.page.get_by_text('新增关注',exact=True).first.click()
        form = self.page.locator('#watch-edit')
        form.locator('.ui-select button').first.click()
        form.get_by_placeholder('搜索应用名称').fill('日报')
        self.page.get_by_role('option',name='业务日报',exact=True).click()
        self.assertNotIn(uuid[:8], form.inner_text())
        expect(self.page.get_by_role('button',name='保存',exact=True)).to_be_enabled()
        expect(form.get_by_role('combobox')).to_have_count(1)
        expect(form.locator('input#watch-path')).to_be_editable()
        self.page.screenshot(path=str(STAGE/'connected.png'),animations='disabled')
        self.page.keyboard.press('Escape')
        expect(form).not_to_be_visible()

    def test_two_daily_triggers_sort_by_schedule_and_show_separate_results(self):
        early = dict(job_uuid='one',state='success',started='2026-12-03T16:45:00+08:00')
        late = dict(job_uuid='two',state='failed',started='2026-12-03T16:32:00+08:00')
        common = dict(origin='personal',project='',tables=['缺补单'],failures=0,selection='desktop')
        app = dict(common,id='first',name='企微收发缺补单（微）',latest=early,plans=[
            dict(id='p1',frequency='每日',name='缺补单',rule='0 30 16 * * ?',clock='16:30',latest=late),
            dict(id='p2',frequency='每日',name='缺补单',rule='0 0 11 * * ?',clock='11:00',latest=early)])
        items = [app]
        for i,clock in enumerate(['11:40','08:20','11:30','09:05','10:05','09:50','17:33']):
            items.append(dict(common,id=str(i),name='日报 '+str(i),latest=None,
                              plans=[dict(name='日报',frequency='每日',clock=clock)]))
        self.page.route('**/api/my-automations',lambda r:r.fulfill(json=dict(connected=False,personal_available=True,
                        personal_desktop=True,watches=[])))
        self.page.route('**/api/my-automations/personal-apps',lambda r:r.fulfill(json=dict(watches=items)))
        self.page.route('**/api/local-automations**',lambda r:r.fulfill(status=409,json={'detail':'请连接 Agent'}))
        self.refresh()
        self.page.get_by_role('button',name='影刀 9').click()
        rows=self.page.locator('.auto-row')
        clocks=['08:20','09:05','09:50','10:05','11:00','11:30','11:40','16:30','17:33']
        expect(rows.locator('time')).to_have_text(['每日 '+c for c in clocks])
        pair=rows.filter(has_text=app['name'])
        expect(pair.locator('.run-badge')).to_have_text(['成功','失败'])
        expect(pair.locator('.auto-tables')).to_have_text(['缺补单','缺补单'])
        self.page.screenshot(path=str(STAGE/'schedule-list.png'),animations='disabled')
        pair.first.locator('.auto-title').click()
        detail=self.page.get_by_role('dialog')
        expect(detail).to_contain_text('每日 11:00')
        expect(detail).not_to_contain_text('每日 16:30')
        expect(detail).to_contain_text('16:45')
        self.page.keyboard.press('Escape')
        self.page.get_by_role('button',name='计划运行时间，升序').click()
        expect(rows.locator('time')).to_have_text(['每日 '+c for c in reversed(clocks)])
        self.page.locator('.auto-fail').click()
        expect(rows).to_have_count(1)
        expect(rows.locator('time')).to_have_text('每日 16:30')
        self.page.get_by_role('button',name='每日',exact=True).click()
        items.append(dict(common,id='event',name='收到邮件',latest=early,plans=[dict(frequency='不定时',rule='邮件')]))
        self.refresh()
        expect(rows).to_have_count(9)
        self.page.get_by_role('button',name='全部周期').click()
        expect(rows.last.locator('time')).to_have_text('邮件')
        self.page.get_by_role('button',name='计划运行时间，降序').click()
        expect(rows.last.locator('time')).to_have_text('邮件')

    def test_cloud_fixed_clock_without_cron_sorts_before_later_personal_trigger(self):
        cloud = dict(origin='cloud', id=8, name='早报', project='', failures=0, tables=[],
                     latest=dict(state='success', started='2026-12-03T13:00:00+08:00'),
                     plans=[dict(frequency='每日', rule='', clock='08:35')])
        personal = dict(origin='personal', id='personal-test', name='库存', project='', failures=0, tables=[],
                        latest=None, plans=[dict(frequency='每日', clock='09:00')])
        self.page.route('**/api/my-automations', lambda r: r.fulfill(
            json=dict(connected=True, personal_available=True, watches=[cloud])))
        self.page.route('**/api/my-automations/personal-apps', lambda r: r.fulfill(json=dict(watches=[personal])))
        self.refresh()
        self.page.get_by_role('button', name='影刀 2').click()
        rows = self.page.locator('.auto-row')
        expect(rows.locator('time')).to_have_text(['每日 08:35', '每日 09:00'])
        header = self.page.locator('.my-automations .center-header')
        expect(header).not_to_contain_text('北京时间')
        expect(header.locator('.center-actions button')).to_have_count(3)
        expect(header.locator('.center-actions button').nth(0)).to_have_accessible_name('刷新')
        expect(header.locator('.center-actions button').nth(1)).to_have_accessible_name('自动化设置')
        expect(header.locator('.center-actions button').nth(2)).to_have_accessible_name('新增关注')
        expect(self.page.locator('.table-summary')).to_have_text('共 2 项')
        expect(rows.first).to_contain_text('云触发器')
        expect(rows.first.locator('.run-badge')).to_have_text('成功')
        self.page.mouse.move(2, 2)
        self.page.screenshot(path=str(STAGE/'automations-list.png'), animations='disabled')
        self.page.get_by_role('searchbox', name='搜索应用名称').fill('库存')
        expect(self.page.locator('.table-summary')).to_have_text('共 1 项')

    def test_personal_switch_is_automatic_and_independent_of_cloud(self):
        app='b7c3989c-eb10-4902-b486-c98015573052'
        shared=dict(app_uuid=app, project='', name='订单每日采集', latest=None, failures=0, tables=[],
                    plans=[dict(frequency='每月',enabled=False,name='SpiderFly 联调测试',rule='0 0 8 1 * ?')])
        desktop=dict(watches=[dict(shared,origin='personal',id='personal-test',selection='scope')])
        self.page.route('**/api/my-automations',lambda r:r.fulfill(json=dict(connected=True,personal_available=True,
            watches=[dict(shared, origin='cloud',id=8)])))
        self.page.route('**/api/my-automations/personal-apps',lambda r:r.fulfill(json=desktop))
        self.refresh()
        self.page.get_by_role('button',name='影刀 2').click()
        rows=self.page.locator('.auto-row')
        expect(rows).to_have_count(2)
        item=rows.filter(has_text='个人触发器')
        expect(item).to_contain_text('已停用')
        expect(rows.filter(has_text='云触发器')).to_have_count(1)
        item.get_by_role('button', name='绑定项目', exact=True).click()
        binding = self.page.get_by_role('dialog', name='关联项目')
        expect(binding).to_contain_text('订单每日采集')
        expect(binding.locator('input#watch-path')).to_be_editable()
        expect(binding.get_by_role('combobox')).to_have_count(0)
        self.page.keyboard.press('Escape')
        expect(binding).not_to_be_visible()
        item.locator('.auto-title').click()
        detail=self.page.get_by_role('dialog',name='订单每日采集')
        detail.locator('summary').click()
        expect(detail).to_contain_text('SpiderFly 联调测试')
        expect(detail).to_contain_text('每月 1 日 08:00')
        for hidden in [app,'UUID','0 0 8 1 * ?','最近同步']:
            expect(detail).not_to_contain_text(hidden)
        self.page.screenshot(path=str(STAGE/'personal-clean.png'),animations='disabled')
        expect(detail.get_by_text('取消关注')).to_have_count(0)
        detail.get_by_text('关联项目').click()
        form=self.page.get_by_role('dialog',name='关联项目')
        expect(form).to_be_visible()
        expect(form).to_contain_text('个人触发器')
        self.page.keyboard.press('Escape')
        desktop['watches'][0]['latest']=dict(job_uuid='old',state='failed',started='2026-11-01T08:00:00+08:00')
        self.refresh()
        expect(item.locator('.enabled-cell')).to_have_text('已停用')
        expect(item.locator('.run-badge')).to_have_text('今日未运行')
        expect(item).not_to_contain_text('失败')
        expect(item.locator('time')).to_have_attribute('datetime','08:00')
        expect(item.locator('time')).to_have_attribute('title','最近运行 2026-11-01 08:00')
        desktop['watches']=[]
        self.refresh()
        expect(rows).to_have_count(1)
        expect(item).to_have_count(0)
        expect(rows.filter(has_text='云触发器')).to_have_count(1)

    def test_personal_latest_returns_after_unavailable_without_false_all_clear(self):
        row = dict(id='personal-test',origin='personal',name='个人计划',project='',tables=[],failures=0,
                   plans=[dict(name='个人计划',enabled=True,frequency='每周')],
                   latest=dict(job_uuid='old',state='failed',started='2026-12-03T08:00:00+08:00'))
        self.page.route('**/api/my-automations',lambda r:r.fulfill(json=dict(connected=False,personal_available=True,watches=[])))
        unavailable = False
        def read(route):
            if unavailable:
                return route.fulfill(status=503,json={'detail':'读取中断'})
            route.fulfill(json={'watches':[row]})
        self.page.route('**/api/my-automations/personal-apps',read)
        self.refresh()
        item=self.page.locator('.auto-row').filter(has_text='个人触发器')
        expect(item.locator('.run-badge')).to_have_text('失败')
        self.page.locator('.auto-fail').click()
        unavailable=True
        self.refresh()
        expect(self.page.get_by_text('个人触发器暂不可用',exact=True)).to_be_visible()
        expect(item).to_have_count(0)
        expect(self.page.get_by_text('暂无异常记录')).to_have_count(0)
        unavailable=False
        self.refresh()
        expect(item.locator('.run-badge')).to_have_text('失败')
        expect(self.page.get_by_text('个人触发器暂不可用',exact=True)).to_have_count(0)

    def test_cloud_history_only_today_in_shanghai(self):
        old = dict(job_uuid='old', state='failed', reason='昨日错误', started='2026-12-02T15:59:59Z')
        today = dict(job_uuid='now', state='success', started='2026-12-02T16:00:00Z')
        cloud = dict(origin='cloud', id=8, name='补单', project='', tables=[], plans=[],
                     synced_at='2026-12-03T07:00:00+08:00', latest=old, failures=0)
        self.page.route('**/api/my-automations', lambda r: r.fulfill(json=dict(connected=True, watches=[cloud])))
        runs = [old]
        self.page.route('**/api/my-automations/8/history*', lambda r: r.fulfill(json=dict(runs=runs, more=True)))
        self.page.route('**/api/my-automations/personal-apps*', lambda r: r.fulfill(json={'watches': []}))
        requests = []
        def show_logs(route):
            requests.append(route.request.url)
            route.fulfill(json=dict(logs=[dict(time=today['started'], text='今日同步完成')], more=False))
        self.page.route('**/api/my-automations/8/jobs/*/logs*', show_logs)
        self.page.reload()
        self.page.locator('.sidebar-nav button').filter(has_text='影刀看板').click()
        row = self.page.locator('.auto-row').filter(has_text='补单')
        row.locator('.auto-title').click()
        drawer = self.page.locator('.automation-drawer')
        expect(drawer.get_by_text('今日暂无运行记录')).to_be_visible()
        expect(drawer).not_to_contain_text('昨日错误')
        expect(drawer).not_to_contain_text('更早记录')
        self.assertEqual(requests, [])
        self.page.keyboard.press('Escape')
        cloud['latest'] = today
        runs.insert(0, today)
        self.refresh()
        expect(row.locator('.auto-status')).to_contain_text('成功')
        for entry in ('.auto-title', '.auto-status'):
            row.locator(entry).click()
            expect(drawer.locator('article')).to_have_count(1)
            expect(drawer.locator('article')).to_contain_text('00:00:00')
            expect(drawer.locator('.log-msg')).to_have_text('今日同步完成')
            expect(drawer.locator('.log-msg')).to_be_visible()
            expect(drawer).not_to_contain_text('更早记录')
            if entry == '.auto-title':
                drawer.get_by_role('button', name='收起', exact=True).click()
                cloud['synced_at'] = '2026-12-03T07:30:00+08:00'
                cloud['tables'] = ['updated_report']
                self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
                expect(drawer.locator('.meta-card')).to_contain_text('updated_report')
                expect(drawer.locator('.meta-card')).not_to_contain_text('日志来源')
                expect(drawer.locator('.meta-card')).not_to_contain_text('07:30:00')
                expect(drawer.get_by_role('button', name='查看日志', exact=True)).to_be_visible()
                self.page.keyboard.press('Escape')
        self.assertEqual(len(requests), 2)
        self.assertTrue(all('/jobs/now/' in url for url in requests))
        self.page.clock.fast_forward(16 * 3600 * 1000)
        expect(drawer.get_by_text('今日暂无运行记录')).to_be_visible()
        expect(drawer.locator('.log-msg')).to_have_count(0)

    def test_failed_history_keeps_summary_in_analysis(self):
        reason = '待处理或异常 3 单'
        runs = [dict(job_uuid=job, state='failed', started=f'2026-12-03T{clock}+08:00',
                     machine='执行机', reason=reason)
                for job, clock in [('latest', '07:41:16'), ('second', '07:37:26'), ('first', '07:37:17')]]
        cloud = dict(origin='cloud', id=8, name='退货预约', project='', tables=[], plans=[],
                     synced_at=runs[0]['started'], latest=runs[0], failures=3)
        self.page.route('**/api/my-automations', lambda r: r.fulfill(json=dict(connected=True, watches=[cloud])))
        self.page.route('**/api/my-automations/personal-apps*', lambda r: r.fulfill(json=dict(watches=[])))
        self.page.route('**/api/my-automations/8/history*', lambda r: r.fulfill(json=dict(runs=runs, more=False)))
        self.page.route('**/api/my-automations/8/jobs/*/logs*', lambda r: r.fulfill(
            json=dict(logs=[dict(time='07:37:27', text='原始错误日志')], more=False)))
        self.page.reload()
        self.page.locator('.sidebar-nav button').filter(has_text='影刀看板').click()
        self.page.locator('.auto-title').filter(has_text='退货预约').click()
        drawer = self.page.locator('.automation-drawer')
        rows = drawer.locator('#today-records article')
        expect(rows.locator('.run-badge')).to_have_text(['失败'] * 3)
        expect(drawer.locator('.failure-reason')).to_contain_text(reason)
        expect(drawer.locator('#today-records')).not_to_contain_text(reason)
        older = rows.nth(1)
        older.get_by_role('button', name='查看日志').click()
        expect(older.locator('.log-msg')).to_have_text('原始错误日志')
        older.get_by_role('button', name='收起').click()
        expect(older.locator('.log')).to_have_count(0)
        expect(older).not_to_contain_text(reason)

    def test_default_log_matches_selected_plan(self):
        early = dict(job_uuid='early', state='success', started='2026-12-03T06:00:00+08:00')
        late = dict(job_uuid='late', state='success', started='2026-12-03T07:00:00+08:00')
        cloud = dict(origin='cloud', id=8, name='分时取数', project='', tables=[], synced_at=late['started'],
                     latest=late, plans=[dict(clock=clock, frequency='每日', latest=latest)
                                         for clock, latest in [('06:00', early), ('07:00', late), ('09:00', None)]])
        self.page.route('**/api/my-automations', lambda r: r.fulfill(json=dict(connected=True, watches=[cloud])))
        self.page.route('**/api/my-automations/personal-apps*', lambda r: r.fulfill(json={'watches': []}))
        def history(route):
            first = 'page=1' in route.request.url
            route.fulfill(json=dict(runs=[late if first else early], more=first))
        self.page.route('**/api/my-automations/8/history*', history)
        reads = []
        def logs(route):
            reads.append(route.request.url)
            route.fulfill(json=dict(logs=[dict(time=early['started'], text='六点同步完成')], more=False))
        self.page.route('**/api/my-automations/8/jobs/*/logs*', logs)
        self.page.reload()
        self.page.locator('.sidebar-nav button').filter(has_text='影刀看板').click()
        rows = self.page.locator('.auto-row')
        drawer = self.page.locator('.automation-drawer')
        rows.filter(has_text='06:00').locator('.auto-title').click()
        expect(drawer.locator('article').filter(has_text='06:00:00').locator('.log-msg')).to_have_text('六点同步完成')
        self.page.keyboard.press('Escape')
        rows.filter(has_text='09:00').locator('.auto-title').click()
        expect(drawer.locator('article')).to_be_visible()
        expect(drawer.locator('article .log')).to_have_count(0)
        self.assertEqual(len(reads), 1)
        self.assertIn('/jobs/early/', reads[0])

    def test_mixed_layout_and_logs(self):
        rows = []
        for n, name in enumerate(['订单每日采集', '商品经营明细', '上架状态同步', '月末对账', '每周库存快照']):
            run = dict(job_uuid='synthetic',state='failed' if n==1 else 'success',started=f'2026-12-03T0{9-n}:12:00+08:00', reason='报表下载超时' if n==1 else '',machine='工作站')
            rows.append(dict(id=n+1,origin='personal' if n in (2,4) else 'cloud',app_uuid='example', project='D:\\项目\\'+name, name=name,latest=run,
                             synced_at=run['started'],tables=[['订单明细','退款明细'],['商品经营日报'],[],['月度对账结果'],['商品库存快照']][n],
                             plans=[dict(name=name,frequency=['每日','每日','不定时','每月','每周'][n])],failures=1 if n in [0,1] else 0))
        rows[2]['plans'][0]['enabled'] = False
        rows[4]['plans'][0]['enabled'] = True
        self.page.route('**/api/my-automations',lambda r:r.fulfill(json={'connected':True,'watches':rows}))
        self.page.route('**/api/my-automations/2/history*',lambda r:r.fulfill(json={'runs':[rows[1]['latest']],'more':False}))
        copying = False
        def cloud_logs(route):
            first = 'page=1' in route.request.url
            lines = [dict(time='08:36:09', text='执行结束'), dict(time='08:36:02', level='ERROR', text='模拟日志输出')] if first else [
                dict(time='08:35:36', text='采集数据'), dict(time='12/03/2026 08:34:59', text='开始执行'),
                dict(time='12/02/2026 23:59:59', text='昨天')]

            if copying:
                lines.extend([dict(time='08:35:59', level='ERROR', text='首次报错'),
                              dict(time='12/02/2026 23:59:59', level='ERROR', text='昨日报错')])
            route.fulfill(json=dict(logs=lines, more=True))
        self.page.route('**/api/my-automations/2/jobs/*/logs*', cloud_logs)
        self.page.route('**/api/local-t3/capabilities', lambda r:r.fulfill(json={'can_launch':False}))
        self.page.route('**/api/my-automations/personal-apps*', lambda r:r.fulfill(json={'watches':[]}))
        self.page.reload()
        self.page.locator('.sidebar-nav button').filter(has_text='影刀看板').click()
        expect(self.page.locator('.auto-row')).to_have_count(5)
        expect(self.page.locator('.auto-fail')).to_contain_text('1')
        expect(self.page.locator('.auto-row').filter(has_text='商品经营明细').locator('.auto-status')).to_contain_text('失败')
        disabled = self.page.locator('.auto-row').filter(has_text='上架状态同步')
        expect(disabled.locator('.enabled-cell')).to_have_text('已停用')
        expect(disabled.locator('.run-badge')).to_have_text('成功')
        expect(disabled.get_by_text('已停用', exact=True)).to_have_count(1)
        expect(self.page.locator('.auto-row').get_by_role('switch')).to_have_count(0)
        expect(self.page.locator('.trigger-cell').filter(has=self.page.locator('time'))).to_have_count(5)
        for width in (1440, 1195, 980, 390, 320):
            self.page.set_viewport_size({'width':width,'height':900})
            self.assertLessEqual(self.page.evaluate('document.documentElement.scrollWidth'),width+1)
            self.assertTrue(self.page.locator('.auto-row').evaluate_all('rows => rows.every(e => e.scrollWidth<=e.clientWidth+1)'))
            if width > 900:
                self.assertTrue(self.page.locator('.auto-row .trigger-cell').evaluate_all(
                    'nodes => nodes.every(n => n.getBoundingClientRect().left === nodes[0].getBoundingClientRect().left)'))
            self.page.screenshot(path=str(STAGE/f'mixed-{width}.png'))
        self.page.set_viewport_size({'width':1440,'height':900})
        self.page.get_by_role('button',name='每周',exact=True).click()
        expect(self.page.locator('.auto-row')).to_have_count(1)
        self.page.locator('.auto-fail').click()
        expect(self.page.locator('.auto-row')).to_have_count(1)
        self.page.get_by_text('商品经营明细',exact=True).click()
        drawer = self.page.locator('.automation-drawer')
        history = drawer.get_by_role('button', name='今日运行记录')
        expect(history).to_have_attribute('aria-expanded', 'true')
        expect(drawer).not_to_contain_text('今日失败')
        log = self.page.locator('.automation-drawer .log-msg')
        expect(log).to_have_text(['模拟日志输出', '执行结束'])
        self.page.get_by_text('更早日志', exact=True).click()
        expect(log).to_have_text(['开始执行', '采集数据', '模拟日志输出', '执行结束'])
        expect(self.page.get_by_text('更早日志', exact=True)).to_have_count(0)
        for hidden in ['UUID','synthetic','example']:
            expect(self.page.get_by_role('dialog')).not_to_contain_text(hidden)
        self.page.screenshot(path=str(STAGE/'detail.png'))
        self.page.keyboard.press('Escape')
        rows[1]['project']=''
        self.refresh()
        self.page.locator('.auto-title').filter(has_text='商品经营明细').click()
        expect(self.page.get_by_role('button',name='复制异常',exact=True)).to_be_visible()
        self.page.evaluate("Object.defineProperty(navigator,'clipboard',{value:{writeText:async s=>window.copied=s}})")
        self.page.get_by_role('button',name='复制异常',exact=True).click()
        self.page.wait_for_function("window.copied && window.copied.includes('模拟日志输出')")
        self.assertIn('任务：商品经营明细\n异常：报表下载超时\n日志：\n08:36:02 ERROR 模拟日志输出',
                      self.page.evaluate('window.copied'))
        self.page.evaluate("window.copied = ''")
        rows[1]['latest']['reason'] = '原因待确认，请查看日志'
        copying = True
        self.refresh()
        self.page.locator('.auto-title').filter(has_text='商品经营明细').click()
        self.page.get_by_role('button',name='复制异常',exact=True).click()
        self.page.wait_for_function("window.copied && window.copied.includes('模拟日志输出')", timeout=4000)
        self.assertIn('商品经营明细',self.page.evaluate('window.copied'))
        copied = self.page.evaluate('window.copied')
        self.assertNotIn('synthetic', copied)
        self.assertNotIn('昨日报错', copied)
        self.assertLess(copied.index('首次报错'), copied.index('模拟日志输出'))
        self.assertIn('任务：商品经营明细\n日志：\n', copied)

if __name__ == '__main__':
    unittest.main()
