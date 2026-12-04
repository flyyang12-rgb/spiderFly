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
from app.services import local_automation_monitor as monitor
from tests import test_local_automations as fixtures
from tests.test_local_automations import writable
from tests.test_local_deepseek import add_deepseek
from tests.test_local_codex_account import plan
from tests.test_local_automation_judge import response as judge_response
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
        self.addCleanup(self.stack.close)
        self.fixture = fixtures.LocalAutomationTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.stack.enter_context(patch.object(review, 'DATA_DIR', self.fixture.root / 'review'))
        self.stack.enter_context(patch.object(review, '_failures', {}))
        self.stack.enter_context(patch.object(monitor, 'DATA_DIR', self.fixture.root / 'monitor'))
        self.stack.enter_context(patch.object(monitor, 'configured', return_value=True))
        self.notifier = self.stack.enter_context(patch.object(monitor, 'FeishuNotifier'))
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
        self.page.get_by_role('button', name='本机定时任务', exact=True).click()
        expect(self.page.locator('.local-task-card')).to_have_count(3)
        self.addCleanup(self.drain_reviews)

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

    def set_qoder_state(self, state):
        with writable(self.fixture.src('qoder-cn')['db']) as conn:
            conn.execute("UPDATE scheduled_task_run_logs SET status=?,error='',started_at=1796256000000,finished_at=1796256001000", (state,))

    def test_card_has_status_and_direct_link_without_details_or_actions(self):
        self.set_qoder_state('completed')
        self.refresh()
        card = self.page.get_by_role('article', name='日更', exact=True)
        expect(card).to_contain_text('今日待确认')
        expect(card.locator('.frequency-badge')).to_have_text('每日')
        expect(card.locator('.run-time')).to_contain_text('运行时间')
        expect(card.locator('.run-time time')).to_have_text('2026/12/03 08:00')
        expect(card).not_to_contain_text('下一次')
        badge = card.locator('.frequency-badge').bounding_box()
        bounds = card.bounding_box()
        self.assertGreater(badge['x'], bounds['x'] + bounds['width'] / 2)
        expect(card.get_by_role('link')).to_have_attribute('href', 'qoder-cn://chat/open?sessionId=actual-session')
        expect(self.page.locator('select,textarea,pre,.local-run-panel,.integration-note,.schedule-facts')).to_have_count(0)
        expect(self.page.get_by_role('button', name='AI 解读', exact=True)).to_have_count(0)
        expect(card).not_to_contain_text('合成任务说明')
        self.queue.assert_not_called()
        self.model.assert_not_called()
        self.assertEqual(self.errors, [])
        self.page.screenshot(path=str(STAGE / 'simple-desktop.png'), full_page=True)
        for width in (390, 320):
            self.page.set_viewport_size({'width': width, 'height': 844})
            self.assertLessEqual(self.page.evaluate('document.documentElement.scrollWidth'), width + 1)
        self.page.screenshot(path=str(STAGE / 'simple-mobile.png'), full_page=True)

    def test_codex_link_targets_its_original_run_and_pending_task_has_no_link(self):
        card = self.page.get_by_role('article', name='项目 A', exact=True)
        expect(card.get_by_role('link')).to_have_attribute('href', 'codex://threads/' + self.fixture.run_id)
        pending = self.page.get_by_role('article', name='每日晨报 · 尚未开始', exact=True)
        expect(pending).to_contain_text('今日未开始')
        expect(pending.locator('.run-time')).to_contain_text('尚未运行')
        expect(pending.get_by_role('link')).to_have_count(0)
        expect(pending.get_by_role('button', name='暂无对话', exact=True)).to_be_disabled()

    def test_three_software_filters_keep_project_tags_and_fifth_navigation(self):
        self.assertEqual(self.page.locator('.source-filters button[aria-label]').evaluate_all('(nodes)=>nodes.map(node=>node.getAttribute("aria-label"))'), ['Codex', 'DeepSeek Harness', 'Qoder CN'])
        self.assertEqual([text.strip() for text in self.page.get_by_role('navigation', name='主导航').get_by_role('button').all_text_contents()], ['工作台', '任务中心', '运行中心', '管理中心', '本机定时任务'])
        self.page.get_by_role('button', name='Qoder CN', exact=True).click()
        expect(self.page.locator('.local-task-card')).to_have_count(1)
        expect(self.page.locator('.project-tag')).to_contain_text('日更')
        self.page.get_by_role('button', name='Codex', exact=True).click()
        expect(self.page.locator('.local-task-card')).to_have_count(2)
        self.page.get_by_role('button', name='全部', exact=True).click()
        expect(self.page.locator('.local-task-card')).to_have_count(3)

    def test_uninstalled_labels_are_small_and_independent_of_task_files(self):
        self.fixture.src('deepseek-harness')['db'].unlink()
        self.refresh()
        expect(self.page.locator('.installation-label')).to_have_count(0)
        self.fixture.installations.return_value = {item['id']: 'not_installed' for item in self.fixture.catalog}
        self.refresh()
        expect(self.page.locator('.local-task-card')).to_have_count(0)
        expect(self.page.locator('.installation-label')).to_have_count(3)
        for name in ('Codex', 'DeepSeek Harness', 'Qoder CN'):
            expect(self.page.get_by_role('button', name=name, exact=True)).to_contain_text('未安装')
        expect(self.page.locator('.partial-label,.source-coverage')).to_have_count(0)
        self.page.screenshot(path=str(STAGE / 'uninstalled-desktop.png'), full_page=True)
        self.page.set_viewport_size({'width': 320, 'height': 844})
        self.assertLessEqual(self.page.evaluate('document.documentElement.scrollWidth'), 321)
        self.page.screenshot(path=str(STAGE / 'uninstalled-mobile.png'), full_page=True)
        self.fixture.installations.return_value['codex'] = 'unknown'
        self.refresh()
        expect(self.page.get_by_role('button', name='Codex', exact=True)).to_contain_text('待检测')

    def test_deleted_task_and_its_open_dialog_disappear_on_refresh(self):
        card = self.page.get_by_role('article', name='日更', exact=True)
        card.get_by_role('button', name='查看状态：日更', exact=True).click()
        dialog = self.page.get_by_role('dialog', name='日更', exact=True)
        expect(dialog).to_be_visible()
        with writable(self.fixture.src('qoder-cn')['db']) as conn:
            conn.execute('UPDATE scheduled_tasks SET deleted_at=1796256100000')
        self.page.clock.fast_forward(15000)
        expect(card).to_have_count(0)
        expect(dialog).not_to_be_visible()
        with self.page.expect_request(lambda request: '/api/local-automations?refresh=true' in request.url):
            self.refresh()
        expect(self.page.locator('.local-task-card')).to_have_count(2)
        self.assertEqual(self.errors, [])

    def test_refresh_updates_failure_running_success_and_conversation(self):
        card = self.page.get_by_role('article', name='日更', exact=True)
        for state, label in [('failed', '今日异常'), ('running', '今日运行中'), ('completed', '今日待确认')]:
            self.set_qoder_state(state)
            self.refresh()
            expect(card).to_contain_text(label)
        with writable(self.fixture.src('qoder-cn')['db']) as conn:
            conn.execute("UPDATE scheduled_task_run_logs SET execution_session_id='new-run-session'")
        self.page.clock.fast_forward(15000)
        expect(card.get_by_role('link')).to_have_attribute('href', 'qoder-cn://chat/open?sessionId=new-run-session')
        self.assertEqual(self.errors, [])

    def test_remote_browser_does_not_open_the_wrong_computers_harness(self):
        with patch.object(local_api, 'viewer', return_value={'can_open_local_apps': False, 'data_scope': 'controller'}):
            self.refresh()
            expect(self.page.locator('.local-error')).to_contain_text('当前电脑的本机任务读取器')
            expect(self.page.locator('.local-task-card')).to_have_count(0)

    def test_source_failure_and_missing_plans_are_not_success(self):
        with writable(self.fixture.src('qoder-cn')['db']) as conn:
            conn.execute('DROP TABLE scheduled_tasks')
        self.refresh()
        self.page.get_by_role('button', name='Qoder CN', exact=True).click()
        expect(self.page.locator('.local-error')).to_be_visible()
        expect(self.page.locator('.local-empty')).to_have_text('暂时无法读取任务')
        self.fixture.src('deepseek-harness')['db'].unlink()
        self.refresh()
        self.page.get_by_role('button', name='DeepSeek Harness', exact=True).click()
        expect(self.page.locator('.local-empty')).to_have_text('尚未读到计划')

    def test_codex_empty_local_database_preserves_partial_coverage(self):
        with writable(self.fixture.src('codex')['db']) as conn:
            conn.execute('DELETE FROM automation_runs')
            conn.execute('DELETE FROM automations')
        self.refresh()
        self.page.get_by_role('button', name='Codex', exact=True).click()
        expect(self.page.get_by_role('button', name='Codex', exact=True)).to_contain_text('部分接入')
        expect(self.page.locator('.source-coverage')).to_contain_text('登录 Codex')
        expect(self.page.locator('.local-empty')).to_have_text('暂无已接入的任务')

    def test_deepseek_delivery_cannot_be_presented_as_completion(self):
        add_deepseek(self.fixture, deliveries=1)
        self.refresh()
        self.page.get_by_role('button', name='DeepSeek Harness', exact=True).click()
        expect(self.page.locator('.local-task-card')).to_contain_text('今日待确认')
        expect(self.page.locator('.local-task-card')).not_to_contain_text('已完成')
        expect(self.page.locator('.local-task-card a')).to_have_count(0)
        expect(self.page.get_by_role('button', name='暂不可跳转', exact=True)).to_be_disabled()

    def test_every_role_can_open_and_read_local_automations(self):
        for role in ('operator', 'admin', 'super_admin'):
            with self.subTest(role=role):
                self.page.request.post(self.url + '/api/auth/logout')
                response = self.page.request.post(self.url + '/api/auth/login', data={'username': role, 'password': self.password})
                self.assertTrue(response.ok)
                self.page.reload()
                button = self.page.get_by_role('button', name='本机定时任务', exact=True)
                expect(button).to_have_count(1)
                button.click()
                expect(self.page.locator('.local-task-card')).to_have_count(3)
                self.assertEqual(self.page.request.get(self.url + '/api/local-automations').status, 200)

    def test_notification_switch_persists_without_sending_and_fits_mobile(self):
        button = self.page.get_by_role('button', name='飞书通知 · 关', exact=True)
        expect(button).to_have_attribute('aria-pressed', 'false')
        button.click()
        enabled = self.page.get_by_role('button', name='飞书通知 · 开', exact=True)
        expect(enabled).to_have_attribute('aria-pressed', 'true')
        self.refresh(); expect(enabled).to_have_attribute('aria-pressed', 'true')
        self.page.set_viewport_size({'width': 320, 'height': 844})
        self.assertLessEqual(self.page.evaluate('document.documentElement.scrollWidth'), 321)
        self.page.screenshot(path=str(STAGE / 'monitor-notifications-mobile.png'), full_page=True)
        enabled.click()
        expect(button).to_have_attribute('aria-pressed', 'false')
        self.notifier.assert_not_called()

    def test_lan_http_keeps_local_conversation_links(self):
        lan = socket.gethostbyname(socket.gethostname())
        if lan.startswith('127.'):
            self.skipTest('No WLAN address')
        url = 'http://' + lan + ':' + str(self.sock.getsockname()[1])
        self.assertTrue(self.page.request.post(url + '/api/auth/login', data={'username': 'super_admin', 'password': self.password}).ok)
        self.page.goto(url)
        self.page.get_by_role('button', name='本机定时任务', exact=True).click()
        expect(self.page.get_by_role('article', name='日更', exact=True).get_by_role('link')).to_have_attribute('href', 'qoder-cn://chat/open?sessionId=actual-session')
        self.assertEqual(self.errors, [])

    def test_device_snapshot_and_disconnection_clear_previous_computers_cards(self):
        task = account._task(plan())
        task.update(name='测试账号计划', frequency='每天')
        value = {'machine': 'test-device-a', 'tasks': [task], 'sources': [
            {'id': 'codex', 'label': 'Codex', 'family': 'codex', 'status': 'ready', 'installation': 'installed'}],
            'viewer': {'can_open_local_apps': True, 'data_scope': 'viewer-device', 'host_id': 4}}
        self.page.route('**/api/local-automations**', lambda route: route.fulfill(status=200, json=value))
        self.refresh()
        expect(self.page.locator('.source-machine')).to_have_text('test-device-a')
        expect(self.page.get_by_role('article', name='测试账号计划', exact=True)).to_be_visible()
        expect(self.page.get_by_role('article', name='项目 A', exact=True)).to_have_count(0)
        self.page.unroute('**/api/local-automations**')
        self.page.route('**/api/local-automations**', lambda route: route.fulfill(status=409, json={'detail': '当前电脑读取器未连接'}))
        self.refresh()
        expect(self.page.locator('.local-error')).to_contain_text('当前电脑读取器未连接')
        expect(self.page.locator('.local-task-card')).to_have_count(0)

    def test_current_account_tasks_are_labelled_and_visible_with_local_tasks(self):
        value = account._task(plan())
        value['name'] = '账号计划'
        with patch.object(account, 'snapshot', return_value={'status': 'ready', 'tasks': [value], 'message': ''}) as read:
            self.refresh()
            self.page.get_by_role('button', name='Codex', exact=True).click()
            card = self.page.get_by_role('article', name='账号计划', exact=True)
            expect(card).to_be_visible()
            expect(card.locator('.project-tag')).to_have_text('账号任务')
            expect(self.page.locator('.local-task-card')).to_have_count(3)
            expect(self.page.get_by_role('article', name='项目 A', exact=True)).to_be_visible()
            self.assertGreaterEqual(read.call_count, 1)

    def test_deepseek_results_show_only_health_and_network_errors_remain_unconfirmed(self):
        self.set_qoder_state('completed')
        original_run = sources._run
        def with_frozen_instruction(row, source):
            return original_run({**row, 'task_snapshot_json': '{"instruction":{"text":"合成任务说明"}}'}, source)
        self.stack.enter_context(patch.object(sources, '_run', side_effect=with_frozen_instruction))
        self.settings.return_value['key_configured'] = True
        with patch.object(ai_settings, 'model_request', return_value=judge_response()) as judge:
            self.refresh()
            card = self.page.get_by_role('article', name='日更', exact=True)
            self.page.wait_for_timeout(300)
            self.refresh()
            expect(card).to_contain_text('今日正常')
            self.assertEqual(judge.call_count, 1)
            card.get_by_role('button', name='查看状态：日更', exact=True).click()
            dialog = self.page.get_by_role('dialog', name='日更', exact=True)
            expect(dialog).to_contain_text('成功')
            expect(dialog).to_contain_text('DeepSeek 判定')
            expect(dialog).to_contain_text('已生成所需简报，内容符合任务要求。')
            expect(dialog.locator('.status-run-time time')).to_have_text('2026/12/03 08:00')
            expect(dialog.locator('.frequency-badge')).to_have_text('每日')
            self.page.screenshot(path=str(STAGE / 'judgment-detail.png'), full_page=True)
            dialog.get_by_role('button', name='关闭状态').click()
            for index, values, expected in [(1, (True, False, True), '今日异常'), (2, (False, None, None), '今日待确认')]:
                reason = '数据读取失败，未生成报表。' if index == 1 else '只有投递回执，尚无实际成果。'
                judge.return_value = judge_response(*values, reason=reason)
                with writable(self.fixture.src('qoder-cn')['db']) as conn:
                    conn.execute('UPDATE scheduled_task_run_logs SET run_log_id=?', ('new-' + str(index),))
                self.refresh()
                self.page.wait_for_timeout(300)
                self.refresh()
                expect(card).to_contain_text(expected)
                card.get_by_role('button', name='查看状态：日更', exact=True).click()
                expect(dialog).to_contain_text(reason)
                dialog.get_by_role('button', name='关闭状态').click()
            judge.return_value = judge_response(reason='问题已修复，简报已完整生成。')
            with writable(self.fixture.src('qoder-cn')['db']) as conn:
                conn.execute("UPDATE scheduled_task_run_logs SET run_log_id='fixed-run'")
            self.refresh()
            self.page.wait_for_timeout(300)
            self.refresh()
            expect(card).to_contain_text('今日正常')
            card.get_by_role('button', name='查看状态：日更', exact=True).click()
            expect(dialog).to_contain_text('问题已修复，简报已完整生成。')
            self.page.screenshot(path=str(STAGE / 'monitor-recovered-dialog.png'), full_page=True)
            dialog.get_by_role('button', name='关闭状态').click()
            judge.side_effect = ValueError('服务不可用')
            with writable(self.fixture.src('qoder-cn')['db']) as conn:
                conn.execute("UPDATE scheduled_task_run_logs SET run_log_id='network-failure'")
            self.refresh()
            self.page.wait_for_timeout(300)
            self.refresh()
            expect(card).to_contain_text('今日待确认')
            expect(card).not_to_contain_text('合成结果')
            expect(self.page.locator('pre,textarea')).to_have_count(0)

    def test_status_opens_compact_dialog_updates_and_restores_focus(self):
        self.set_qoder_state('completed')
        self.refresh()
        card = self.page.get_by_role('article', name='日更', exact=True)
        trigger = card.get_by_role('button', name='查看状态：日更', exact=True)
        trigger.click()
        dialog = self.page.get_by_role('dialog', name='日更', exact=True)
        expect(dialog).to_be_visible()
        expect(dialog).to_contain_text('待确认')
        expect(dialog).to_contain_text('请先在管理配置中设置 DeepSeek')
        expect(dialog.get_by_role('link', name='打开原对话 ↗')).to_have_attribute('href', 'qoder-cn://chat/open?sessionId=actual-session')
        expect(dialog.locator('pre,textarea,input,select')).to_have_count(0)
        expect(dialog).not_to_contain_text('合成任务说明')
        expect(dialog).not_to_contain_text('合成结果')
        close = dialog.get_by_role('button', name='关闭状态')
        expect(close).to_be_focused()
        self.page.keyboard.press('Shift+Tab')
        expect(dialog.get_by_role('link')).to_be_focused()
        self.page.keyboard.press('Tab')
        expect(close).to_be_focused()
        self.set_qoder_state('failed')
        self.page.clock.fast_forward(15000)
        expect(dialog).to_contain_text('失败')
        expect(dialog).to_contain_text('原软件记录运行失败')
        self.page.screenshot(path=str(STAGE / 'status-dialog.png'), full_page=True)
        self.page.keyboard.press('Escape')
        expect(dialog).not_to_be_visible()
        expect(trigger).to_be_focused()
        card.get_by_role('button', name='日更', exact=True).click()
        expect(dialog).to_be_visible()
        close.click()
        expect(dialog).not_to_be_visible()
        self.page.set_viewport_size({'width': 320, 'height': 844})
        trigger.click()
        expect(dialog).to_be_visible()
        self.assertLessEqual(self.page.evaluate('document.documentElement.scrollWidth'), 321)
        self.page.screenshot(path=str(STAGE / 'status-dialog-mobile.png'), full_page=True)
        self.page.mouse.click(2, 2)
        expect(dialog).not_to_be_visible()
        self.assertEqual(self.errors, [])


    def prepare_rejudge(self):
        self.set_qoder_state('completed')
        self.settings.return_value = {'model': 'test-model', 'key_configured': True}
        original_run = sources._run
        self.stack.enter_context(patch.object(sources, '_run', side_effect=lambda row, source: original_run(
            {**row, 'task_snapshot_json': '{"instruction":{"text":"合成任务说明"}}'}, source)))
        self.model.side_effect = None
        self.model.return_value = judge_response(True, False, True, reason='文件没找到，这次没检查成。')
        self.refresh()
        self.page.wait_for_timeout(250)
        self.refresh()
        card = self.page.get_by_role('article', name='日更', exact=True)
        expect(card).to_contain_text('今日异常')
        card.get_by_role('button', name='日更', exact=True).click()
        return card, self.page.get_by_role('dialog', name='日更', exact=True)

    def test_manual_rejudge_updates_cached_failure_without_running_the_task(self):
        card, dialog = self.prepare_rejudge()
        button = dialog.get_by_role('button', name='重新判断', exact=True)
        expect(button).to_be_enabled()
        entered, release = threading.Event(), threading.Event()
        def delayed(*args, **kwargs):
            entered.set()
            assert release.wait(10), 'Synthetic model was not released'
            return judge_response(reason='检查完了，没有需要清理的旧分支。')
        self.model.side_effect = delayed
        requests = []
        self.page.on('request', lambda req: requests.append(req.url) if req.method == 'POST' and req.url.endswith('/rejudge') else None)
        try:
            # Two immediate clicks still submit only one request.
            button.evaluate('(button) => { button.click(); button.click() }')
            self.assertTrue(entered.wait(3))
            expect(dialog.get_by_role('button', name='判断中…', exact=True)).to_be_disabled()
            self.page.clock.fast_forward(2000)
            self.assertEqual(len(requests), 1)
            self.assertEqual(self.model.call_count, 2)
            release.set()
            self.page.wait_for_timeout(250)
            self.page.clock.fast_forward(2000)
            expect(dialog).to_contain_text('检查完了，没有需要清理的旧分支。')
            expect(card).to_contain_text('今日正常')
            expect(button).to_be_enabled()
            self.assertEqual(self.model.call_count, 2)
            self.queue.assert_not_called()
            self.notifier.assert_not_called()
            self.page.screenshot(path=str(STAGE / 'manual-rejudge-success.png'), full_page=True)
            self.page.set_viewport_size({'width': 320, 'height': 844})
            self.assertLessEqual(self.page.evaluate('document.documentElement.scrollWidth'), 321)
            for control in (button, dialog.get_by_role('link')):
                bounds = control.bounding_box()
                self.assertGreaterEqual(bounds['x'], 0)
                self.assertLessEqual(bounds['x'] + bounds['width'], 320)
            self.page.screenshot(path=str(STAGE / 'manual-rejudge-mobile.png'), full_page=True)
        finally:
            release.set()

    def test_manual_rejudge_request_error_is_visible_only_in_its_own_dialog(self):
        card, dialog = self.prepare_rejudge()
        self.page.route('**/api/local-automations/qoder-cn/tasks/same/rejudge',
                        lambda route: route.fulfill(status=503, json={'detail': '暂时连不上，请稍后再试'}))
        dialog.get_by_role('button', name='重新判断', exact=True).click()
        expect(dialog.get_by_role('alert')).to_contain_text('暂时连不上，请稍后再试')
        expect(dialog.get_by_role('button', name='重新判断', exact=True)).to_be_enabled()
        expect(card).to_contain_text('今日异常')
        self.assertEqual(self.model.call_count, 1)
        dialog.get_by_role('button', name='关闭状态').click()
        self.page.get_by_role('article', name='项目 A', exact=True).get_by_role('button', name='项目 A', exact=True).click()
        expect(self.page.get_by_role('dialog', name='项目 A', exact=True)).not_to_contain_text('暂时连不上')

    def test_manual_rejudge_disabled_before_run_or_without_model_configuration(self):
        self.page.get_by_role('article', name='每日晨报 · 尚未开始', exact=True).get_by_role('button', name='每日晨报 · 尚未开始', exact=True).click()
        dialog = self.page.get_by_role('dialog', name='每日晨报 · 尚未开始', exact=True)
        expect(dialog.get_by_role('button', name='重新判断', exact=True)).to_be_disabled()
        dialog.get_by_role('button', name='关闭状态').click()
        self.page.get_by_role('article', name='日更', exact=True).get_by_role('button', name='日更', exact=True).click()
        expect(self.page.get_by_role('dialog', name='日更', exact=True).get_by_role('button', name='重新判断', exact=True)).to_be_disabled()
        self.model.assert_not_called()


if __name__ == '__main__':
    unittest.main()
