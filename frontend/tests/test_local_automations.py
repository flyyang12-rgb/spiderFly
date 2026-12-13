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
from app.api import local_automations as local_api
from app.services import host_dispatch, local_automation_sources as sources, local_automations as actions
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

    def test_settings_only_connect_shadowbot_cloud(self):
        self.page.get_by_role('button',name='自动化设置').click()
        dialog = self.page.get_by_role('dialog', name='自动化设置')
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

    def paste_reference(self, form, key):
        link = form.get_by_label('应用链接')
        link.evaluate("""(el, key) => {
            const clipboardData = new DataTransfer()
            clipboardData.setData('text/plain', 'https://example.test/app/' + key)
            el.dispatchEvent(new ClipboardEvent('paste', { clipboardData, bubbles:true, cancelable:true }))
        }""",key)
        expect(link).to_have_value('已识别应用')
        expect(form.get_by_placeholder('应用 UUID')).to_have_count(0)
        self.assertNotIn(key, form.inner_text())

    def test_draft_survives_settings_and_link_never_submits(self):
        from urllib.parse import parse_qs, urlparse
        path = r'D:\项目\订单 & 退款'
        uid = 'a5b9f86d-c79d-477b-a30f-8ba2cdc34f43'
        state = dict(connected=False, watches=[])
        def connect(route):
            state['connected'] = True
            route.fulfill(json={'connected': True})
        self.page.route('**/api/my-automations', lambda r: r.fulfill(json=state))
        self.page.route('**/api/my-automations/projects', lambda r: r.fulfill(json=[]))
        self.page.route('**/api/my-automations/connect', connect)
        self.page.route('**/api/my-automations/apps', lambda r: r.fulfill(json=[dict(name='日报', id=uid)]))
        self.page.get_by_role('button', name='新增关注', exact=True).first.click()
        form = self.page.locator('#watch-edit')
        name = form.locator('#watch-name')
        form.get_by_role('button',name='手动添加').click()
        project = form.locator('#watch-path')
        tables = form.locator('#watch-tables')
        name.fill('手动输入的名称')
        self.paste_reference(form, uid)
        project.fill('相对目录')
        link = form.get_by_role('link', name='试打开')
        expect(link).to_have_count(0)
        project.fill(path)
        tables.fill('订单、退款')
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
                settings.get_by_role('button',name='连接影刀').click()
                expect(form.get_by_text('从目录选择')).to_be_visible()
            else:
                self.page.keyboard.press('Escape')
            expect(name).to_have_value('手动输入的名称')
            expect(form.get_by_label('应用链接')).to_have_value('已识别应用')
            expect(project).to_have_value(path)
            expect(tables).to_have_value('订单、退款')
        self.assertFalse(database.fetch_all('SELECT id FROM automation_watches'))
        self.page.keyboard.press('Escape')
        self.page.get_by_role('button',name='新增关注',exact=True).first.click()
        expect(form.locator('#watch-tables')).to_have_value('')
        expect(link).to_have_count(0)

    def test_add_preview_edit_remove(self):
        path = r'D:\项目\订单同步'
        calls = []
        self.page.route('**/api/my-automations/projects',lambda route:route.fulfill(json=[path]))
        def preview(route):
            calls.append(1)
            route.fulfill(json={'tables':['订单', '退款'], 'source':'AGENTS.md', 'partial':False})
        self.page.route('**/api/my-automations/recognize',preview)
        self.page.get_by_text('新增关注',exact=True).first.click()
        form = self.page.locator('#watch-edit')
        form.get_by_role('button',name='手动添加').click()
        form.get_by_placeholder('应用名称',exact=True).fill('订单同步')
        self.paste_reference(form,'a5b9f86d-c79d-477b-a30f-8ba2cdc34f43')
        form.locator('.ui-select button').first.click()
        self.page.get_by_role('option',name=path).click()
        box = form.locator('textarea')
        box.fill('原表')
        self.assertFalse(calls)
        form.get_by_text('重新识别').click()
        self.page.get_by_text('保留原文').click()
        expect(box).to_have_value('原表')
        form.get_by_text('重新识别').click()
        expect(self.page.get_by_text('采用表名')).to_be_visible()
        self.page.screenshot(path=str(STAGE/'preview.png'), animations='disabled')
        self.page.get_by_text('采用表名').click()
        expect(box).to_have_value('订单、退款')
        self.page.get_by_role('button',name='保存',exact=True).click()
        row = self.page.get_by_role('article', name='订单同步')
        expect(row).to_be_visible()
        expect(row.get_by_text('打开项目')).to_have_attribute('href','codex://new?path=D%3A%5C%E9%A1%B9%E7%9B%AE%5C%E8%AE%A2%E5%8D%95%E5%90%8C%E6%AD%A5')
        row.locator('.auto-title').click()
        self.page.get_by_text('编辑关注').click()
        box.fill('单表')
        self.page.get_by_role('button',name='保存',exact=True).click()
        expect(row.get_by_text('单表')).to_be_visible()
        row.locator('.auto-title').click()
        self.page.get_by_text('取消关注').click()
        self.page.get_by_text('确认移除').click()
        expect(row).to_have_count(0)
        self.assertEqual(len(calls),2)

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
        self.page.screenshot(path=str(STAGE/'connected.png'),animations='disabled')
        self.page.keyboard.press('Escape')
        expect(form).not_to_be_visible()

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
        self.page.keyboard.press('Escape')
        expect(binding).not_to_be_visible()
        item.locator('.auto-title').click()
        detail=self.page.get_by_role('dialog',name='订单每日采集')
        expect(detail).to_contain_text('SpiderFly 联调测试')
        expect(detail).to_contain_text('每月 1 日 08:00')
        for hidden in [app,'UUID','0 0 8 1 * ?','最近同步','暂无运行记录']:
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
        expect(item.locator('.run-badge')).to_have_text('失败')
        expect(item).to_contain_text('已停用')
        expect(item.locator('time')).to_have_attribute('datetime','2026-11-01T08:00:00+08:00')
        desktop['watches']=[]
        self.refresh()
        expect(rows).to_have_count(1)
        expect(item).to_have_count(0)
        expect(rows.filter(has_text='云触发器')).to_have_count(1)

    def test_personal_latest_returns_after_unavailable_without_false_all_clear(self):
        row = dict(id='personal-test',origin='personal',name='个人计划',project='',tables=[],failures=0,
                   plans=[dict(name='个人计划',enabled=True,frequency='每周')],
                   latest=dict(job_uuid='old',state='failed',started='2026-12-01T08:00:00+08:00'))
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

    def test_mixed_layout_and_logs(self):
        rows = []
        for n, name in enumerate(['订单每日采集', '商品经营明细', '上架状态同步', '月末对账', '每周库存快照']):
            run = dict(job_uuid='synthetic',state='failed' if n==1 else 'success',started=f'2026-12-03T0{9-n}:12:00+08:00', reason='报表下载超时' if n==1 else '',machine='工作站')
            rows.append(dict(id=n+1,origin='personal' if n in (2,4) else 'cloud',app_uuid='example', project='D:\\项目\\'+name, name=name,latest=run,
                             synced_at=run['started'],tables=[['订单明细','退款明细'],['商品经营日报'],[],['月度对账结果'],['商品库存快照']][n],
                             plans=[dict(name=name,frequency=['每日','每日','不定时','每月','每周'][n])],failures=1 if n in [0,1] else 0))
        self.page.route('**/api/my-automations',lambda r:r.fulfill(json={'connected':True,'watches':rows}))
        self.page.route('**/api/my-automations/2/history*',lambda r:r.fulfill(json={'runs':[rows[1]['latest']],'more':False}))
        self.page.route('**/api/my-automations/2/jobs/*/logs*',lambda r:r.fulfill(json={'logs':[dict(level='ERROR',text='模拟日志输出')],'more':False}))
        self.refresh()
        expect(self.page.locator('.auto-row')).to_have_count(7)
        expect(self.page.locator('#automation-issues')).to_contain_text('2')
        expect(self.page.locator('.trigger-heading')).to_have_text('触发器')
        expect(self.page.locator('.auto-status').filter(has_text='今日失败')).to_have_count(0)
        expect(self.page.locator('.auto-row').filter(has_text='商品经营明细').locator('.auto-status')).to_have_text('失败')
        expect(self.page.locator('.auto-trigger')).to_have_count(7)
        expect(self.page.locator('.auto-title .trigger-tag')).to_have_count(0)
        expect(self.page.locator('.auto-trigger .personal')).to_have_count(2)
        expect(self.page.locator('.auto-trigger .no-trigger')).to_have_count(2)
        for width in (1440, 1195, 980, 390, 320):
            self.page.set_viewport_size({'width':width,'height':900})
            self.assertLessEqual(self.page.evaluate('document.documentElement.scrollWidth'),width+1)
            self.assertTrue(self.page.locator('.auto-row').evaluate_all('rows => rows.every(e => e.scrollWidth<=e.clientWidth+1)'))
            if width > 900:
                self.assertTrue(self.page.locator('.auto-trigger').evaluate_all(
                    'nodes => nodes.every(n => n.getBoundingClientRect().left === nodes[0].getBoundingClientRect().left)'))
            self.page.screenshot(path=str(STAGE/f'mixed-{width}.png'))
        self.page.set_viewport_size({'width':1440,'height':900})
        self.page.get_by_role('button',name='每周',exact=True).click()
        expect(self.page.locator('.auto-row')).to_have_count(1)
        self.page.locator('.auto-fail').click()
        expect(self.page.locator('.auto-row')).to_have_count(2)
        self.page.get_by_text('商品经营明细',exact=True).click()
        self.page.get_by_text('查看日志',exact=True).click()
        expect(self.page.locator('.log pre')).to_contain_text('模拟日志输出')
        for hidden in ['UUID','synthetic','example']:
            expect(self.page.get_by_role('dialog')).not_to_contain_text(hidden)
        self.page.screenshot(path=str(STAGE/'detail.png'))
        self.page.keyboard.press('Escape')
        rows[1]['project']=''
        self.refresh()
        expect(self.page.get_by_role('button',name='复制异常',exact=True)).to_be_visible()
        self.page.evaluate("Object.defineProperty(navigator,'clipboard',{value:{writeText:async s=>window.copied=s}})")
        self.page.get_by_role('button',name='复制异常',exact=True).click()
        self.page.wait_for_function("window.copied && window.copied.includes('模拟日志输出')")
        self.assertIn('商品经营明细',self.page.evaluate('window.copied'))
        self.assertNotIn('synthetic', self.page.evaluate('window.copied'))
        self.page.get_by_role('button', name='管理中心', exact=True).click()
        expect(self.page.locator('#automation-issues')).to_contain_text('2')
        self.page.get_by_role('button', name='退出登录', exact=True).click()
        expect(self.page.locator('#automation-issues')).to_have_count(0)

if __name__ == '__main__':
    unittest.main()
