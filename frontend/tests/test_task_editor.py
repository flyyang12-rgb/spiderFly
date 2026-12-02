"""Real HTTP/browser regression. Run only from an isolated source copy with built dist."""
import os
for key in list(os.environ):
    if key.startswith(('SPIDERFLY_', 'FEISHU_', 'DEEPSEEK_')) or key in ('PYTHONPATH', 'PYTHONHOME'):
        os.environ.pop(key, None)

from pathlib import Path
import json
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
        self.name = '编辑窗口隔离检查-' + secrets.token_hex(4)
        response = self.page.request.post(self.url + '/api/apps', multipart={
            'name': self.name, 'description': '原说明', 'enabled': 'false',
            'trigger_type': 'daily', 'trigger_config': '{"time":"09:30"}',
            'notify_on_success': 'false', 'notify_on_failure': 'false',
            'script': {'name': 'probe.py', 'mimeType': 'text/x-python', 'buffer': b'print("synthetic-v1")\n'},
        })
        self.assertEqual(response.status, 201, response.text())
        self.task_id = response.json()['task_id'] if 'task_id' in response.json() else response.json()['task']['id']
        self.page.goto(self.url)
        self.page.get_by_role('button', name='任务中心', exact=True).click()
        self.page.locator('tr').filter(has_text=self.name).get_by_role('button', name='编辑', exact=True).click()
        self.dialog = self.page.get_by_role('dialog', name='编辑任务', exact=True)
        expect(self.dialog).to_be_visible()
        self.dialog.locator('.edit-code-versions > summary').click()
        self.dialog.locator('.version-section > summary').click()

    def upload(self):
        self.dialog.get_by_role('button', name='更新脚本', exact=True).click()
        self.dialog.locator('input[type=file]').set_input_files({'name': 'probe.py', 'mimeType': 'text/x-python', 'buffer': b'print("synthetic-v2")\n'})
        button = self.dialog.get_by_role('button', name='保存候选版本', exact=True)
        expect(button).to_be_enabled()
        button.click()
        expect(self.dialog.get_by_role('button', name='确认使用', exact=True)).to_be_visible()

    def activate(self):
        self.upload()
        self.dialog.get_by_role('button', name='确认使用', exact=True).click()
        expect(self.dialog.locator('.version-update-notice').first).to_have_text('当前启用 v2')

    def saved_task(self):
        response = self.page.request.get(self.url + '/api/tasks')
        self.assertTrue(response.ok, response.text())
        return next(task for task in response.json() if task['id'] == self.task_id)

    def test_activate_then_save_preserves_unsaved_settings(self):
        self.dialog.locator('.editor-main input').nth(1).fill('待保存的说明')
        self.dialog.locator('input[type=time]').fill('09:45')
        self.activate()
        self.dialog.get_by_role('button', name='保存', exact=True).click()
        expect(self.dialog).to_have_count(0)
        saved = self.saved_task()
        self.assertEqual(saved['description'], '待保存的说明')
        self.assertEqual(saved['trigger_config'], {'time': '09:45'})
        self.assertEqual(saved['version'], 3)
        self.assertFalse(saved['enabled'])
        self.assertEqual(self.errors, [])

    def test_external_change_still_blocks_save_and_retains_input(self):
        self.dialog.locator('.editor-main input').nth(1).fill('不能丢失的输入')
        self.activate()
        current = self.saved_task()
        response = self.page.request.patch(f'{self.url}/api/tasks/{self.task_id}', data={'name': self.name + '-他人修改', 'version': current['version']})
        self.assertTrue(response.ok, response.text())
        self.dialog.get_by_role('button', name='保存', exact=True).click()
        expect(self.page.locator('.toast')).to_contain_text('这项任务已被其他人修改')
        expect(self.dialog.locator('.editor-main input').nth(1)).to_have_value('不能丢失的输入')
        saved = self.saved_task()
        self.assertEqual(saved['name'], self.name + '-他人修改')
        self.assertEqual(saved['description'], '原说明')
        self.assertEqual(self.errors, [])

    def test_versions_and_upload_fit_the_editor_column(self):
        self.upload()
        self.dialog.get_by_role('button', name='更新脚本', exact=True).click()
        results = []
        for width in (1920, 1280, 900, 850, 720, 390, 320):
            self.page.set_viewport_size({'width': width, 'height': 1000})
            self.dialog.locator('.version-section').scroll_into_view_if_needed()
            metrics = self.dialog.evaluate('''dialog => {
                const main = dialog.querySelector('.editor-main').getBoundingClientRect();
                const nodes = dialog.querySelectorAll('.version-update-notice,.version-section,.version-card,.version-actions,.version-upload,.version-upload-trigger');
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
        for sequence in (1,2,1,2,1):
            card=self.dialog.locator('.version-card').filter(has=self.page.get_by_text(f'v{sequence}',exact=True))
            card.get_by_role('button',name='启用此版本',exact=True).click()
            expect(self.dialog.locator('.version-update-notice').first).to_have_text(f'当前启用 v{sequence}')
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
        self.dialog.locator('.edit-code-versions > summary').click()
        expect(self.dialog.locator('.version-update-notice').first).to_have_text('当前启用 v1')
        self.assertEqual(self.dialog.locator('.version-update-notice').count(),1)
        self.dialog.locator('.version-section > summary').click()
        self.page.mouse.move(0,0)
        self.page.screenshot(path=str(STAGE/'direct-version-switch.png'),animations='disabled')
        self.assertEqual(self.errors,[])


if __name__ == '__main__':
    unittest.main(verbosity=2)
