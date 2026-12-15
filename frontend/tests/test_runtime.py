"""Unified run history, live queue positions and detail controls in an isolated build."""
import os
import secrets
import socket
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import uvicorn
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
assert not (ROOT / '.env').exists(), 'Use an isolated project copy'
for key in list(os.environ):
    if key.startswith(('SPIDERFLY_', 'DEEPSEEK_', 'FEISHU_')) or key in ('PYTHONPATH', 'PYTHONHOME'):
        os.environ.pop(key, None)
case = Path(tempfile.mkdtemp(prefix='spiderfly-runtime-'))
os.environ['SPIDERFLY_DATA_DIR'] = str(case / 'data')
os.environ['SPIDERFLY_WORK_DIR'] = str(case / 'work')
sys.path.insert(0, str(ROOT / 'backend'))
from app import config, database, maintenance, security
from app.main import app
from app.services import host_dispatch

assert config.PROJECT_ROOT == ROOT
assert all(p.is_relative_to(case) for p in (
    config.DATA_DIR, database.DB_PATH, config.RPA_APPS_DIR, config.RPA_ENVS_DIR, config.WORK_DIR))


def seed(password):
    database.init_db()
    host_dispatch.init_tables()
    maintenance.init_tables()
    now = database.utc_now()
    database.execute("""INSERT INTO users(username,display_name,password_hash,role,active,must_change_password,
        created_at,updated_at) VALUES ('trend-qa','QA',?,'super_admin',1,0,?,?)""",
        (security._hash_password(password), now, now))
    with database.connection() as conn:
        for name, counts in [('飞书群文件夹监听下载', [55, 142, 77, 54, 143, 143, 144]), ('库存同步', [0]*8 + [2])]:
            app_id = conn.execute("INSERT INTO rpa_apps(name,environment_status,created_at,updated_at) VALUES (?,'ready',?,?)",
                                  (name, now, now)).lastrowid
            task = conn.execute("""INSERT INTO tasks(name,app_id,app_name,script_path,trigger_type,enabled,created_at,updated_at)
                VALUES (?,?,?,'demo.py','manual',0,?,?)""", (name, app_id, name, now, now)).lastrowid
            for offset, count in enumerate(counts):
                start = datetime.fromisoformat('2026-12-12T00:00:00+08:00') - timedelta(days=offset)
                for i in range(count):
                    stamp = start + timedelta(minutes=i*10, seconds=32)
                    status = ['failed', 'timeout'][i] if offset == 8 else 'success'
                    conn.execute("""INSERT INTO executions(task_id, status, trigger_source, created_at, started_at,
                        ended_at, duration_ms, error_message) VALUES (?, ?, 'schedule', ?, ?, ?, 1530, ?)""",
                        (task, status, stamp.isoformat(), stamp.isoformat(), (stamp+timedelta(milliseconds=1530)).isoformat(),
                         '模拟异常' if offset == 8 else ''))


def check(browser, url, password):
    context = browser.new_context(viewport={'width': 1704, 'height': 920}, timezone_id='America/New_York')
    assert context.request.post(url+'/api/auth/login', data={'username':'trend-qa','password':password}).ok
    page = context.new_page()
    page.set_default_timeout(5000)
    errors, requests = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('request', lambda req: requests.append(req.url))
    page.route('**/api/local-automations*', lambda r: r.fulfill(json=dict(tasks=[], sources=[], viewer={})))
    page.route('**/api/my-automations', lambda r: r.fulfill(json=dict(watches=[], connected=False)))

    def click(label):
        page.get_by_role('button', name=label, exact=True).click()

    page.clock.set_fixed_time('2026-12-11T23:59:30+08:00')
    page.goto(url)
    click('运行中心')
    expect(page.get_by_role('navigation', name='运行中心功能')).to_have_count(0)
    expect(page.get_by_text('运行队列', exact=True)).to_have_count(0)
    expect(page.get_by_text('程序统计', exact=True)).to_have_count(0)
    history = page.locator('.execution-history-table')
    expect(history).to_contain_text('飞书群文件夹监听下载')
    expect(page.locator('.pagination-bar')).to_be_visible()
    page.screenshot(path=case/'history.png')
    expect(history.locator('tbody tr')).to_have_count(10)
    expect(history.locator('.history-source').first).to_have_text('定时调度')
    expect(history.locator('.history-open').first).to_have_text('')
    expect(page.locator('.history-count')).to_have_text('共 760 条')
    for width, height in [(1366, 768), (1280, 720), (1024, 768), (990, 768), (900, 800), (1704, 920)]:
        page.set_viewport_size({'width': width, 'height': height})
        overflow = page.evaluate("""() => {
            const p = document.querySelector('.workspace')
            const t = document.querySelector('.history-view .table-wrap')
            return [p.scrollWidth-p.clientWidth, p.scrollHeight-p.clientHeight, t.scrollWidth-t.clientWidth]
        }""")
        assert max(overflow) <= 1, (width, height, overflow)
        expect(page.locator('.pagination-bar')).to_be_in_viewport(ratio=1)
    draft = page.get_by_placeholder('输入任务名称')
    draft.fill('尚未提交的查询')
    click('下一页')
    expect(page.locator('.pagination-bar strong')).to_contain_text('2 / ')
    expect(draft).to_have_value('尚未提交的查询')
    click('查询')
    expect(page.get_by_text('没有匹配的运行记录')).to_be_visible()
    expect(page.get_by_role('button', name='清空筛选')).to_have_count(1)
    expect(page.get_by_role('button', name='重置筛选')).to_have_count(0)
    draft.fill('')
    expect(page.get_by_text('没有匹配的运行记录')).to_be_visible()
    click('清空筛选')
    expect(page.locator('.pagination-bar strong')).to_contain_text('1 / ')
    click('工作台')
    click('运行记录')
    expect(history).to_be_visible()

    # The browser is in New York. The filter must roll at Beijing midnight,
    # without a new execution or a click, and must not submit the user's draft.
    date_picker = page.get_by_role('combobox', name='提交日期')
    date_picker.click()
    page.get_by_role('option', name='今天', exact=True).click()
    click('查询')
    expect(page.locator('.history-count')).to_have_text('共 142 条')
    click('下一页')
    expect(page.locator('.pagination-bar strong')).to_contain_text('2 / ')
    draft.fill('不要自动提交')
    page.clock.set_fixed_time('2026-12-12T00:00:10+08:00')
    expect(page.locator('.history-count')).to_have_text('共 55 条', timeout=12000)
    expect(page.locator('.pagination-bar strong')).to_have_text('1 / 6')
    expect(draft).to_have_value('不要自动提交')
    draft.fill('')
    date_picker.click()
    page.get_by_role('option', name='自定义', exact=True).click()
    for label in ('开始日期', '结束日期'):
        page.get_by_label(label).fill('2026-12-12')
    click('查询')
    click('任务中心')
    click('运行中心')
    expect(date_picker).to_contain_text('自定义')
    page.clock.set_fixed_time('2026-12-13T00:01:00+08:00')
    with page.expect_response(lambda r: 'executions/history?' in r.url and 'page_size=10&' in r.url) as response:
        click('刷新')
    assert 'date_from=2026-12-12' in response.value.url and 'date_to=2026-12-12' in response.value.url
    expect(page.locator('.history-count')).to_have_text('共 55 条')
    click('清空筛选')
    expect(page.locator('.history-count')).to_have_text('共 760 条')

    # No worker runs here. Simulate a busy controller and two waiting jobs.
    last = database.fetch_one('SELECT MAX(id) AS id FROM executions')['id']
    database.execute("UPDATE executions SET status='running', ended_at=NULL, duration_ms=NULL WHERE id=?", (last-2,))
    database.execute("UPDATE executions SET status='pending', started_at=NULL, ended_at=NULL, duration_ms=NULL WHERE id>?", (last-2,))
    click('刷新')
    rows = history.locator('tbody tr')
    for index, label in enumerate(['运行中', '排队第 1 位', '排队第 2 位']):
        expect(rows.nth(index).locator('.history-state')).to_have_text(label)
        expect(rows.nth(index)).to_contain_text('#' + str(last-2+index))
    page.get_by_role('combobox', name='运行状态').click()
    page.get_by_role('option', name='进行中', exact=True).click()
    click('查询')
    expect(rows).to_have_count(3)
    expect(page.locator('.pagination-bar')).to_have_count(0)
    expect(page.locator('.history-count')).to_have_text('共 3 条')
    rows.nth(1).get_by_role('button', name='查看详情').click()
    expect(page.get_by_role('button', name='取消排队')).to_be_visible()
    page.keyboard.press('Escape')
    rows.nth(0).get_by_role('button', name='查看详情').click()
    stop = page.get_by_role('button', name='强制停止', exact=True)
    stop.click()
    confirm = page.get_by_role('alertdialog', name='强制停止任务')
    expect(confirm.get_by_role('button', name='返回')).to_be_focused()
    page.keyboard.press('Tab')
    expect(confirm.get_by_role('button', name='确认强制停止')).to_be_focused()
    page.keyboard.press('Escape')
    expect(confirm).to_have_count(0)
    expect(stop).to_be_focused()
    expect(page.get_by_role('dialog', name='执行日志')).to_be_visible()
    assert page.locator('#app').evaluate('el => el.inert')
    stop.click()
    confirm.get_by_role('button', name='返回').click()
    expect(stop).to_be_focused()
    assert not any(url.endswith('/stop') for url in requests)
    page.keyboard.press('Escape')
    expect(rows.nth(0).get_by_role('button', name='查看详情')).to_be_focused()
    assert not page.locator('#app').evaluate('el => el.inert')
    click('清空筛选')
    expect(page.locator('.pagination-bar')).to_be_visible()
    page.screenshot(path=case/'active.png')
    for width in (1101, 720, 390, 320):
        page.set_viewport_size({'width': width, 'height': 920})
        page.wait_for_timeout(100)
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1'), width
        expect(rows.nth(1).locator('.history-state')).to_have_text('排队第 1 位')
    assert not any('/api/overview' in url for url in requests)
    assert not errors, errors
    context.close()


if __name__ == '__main__':
    print(case, flush=True)
    password = secrets.token_urlsafe(24)
    seed(password)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        server = uvicorn.Server(uvicorn.Config(app, lifespan='off', log_level='error'))
        thread = threading.Thread(target=lambda:server.run(sockets=[sock]), daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.05)
            assert server.started
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel='msedge', headless=True)
                check(browser, 'http://127.0.0.1:'+str(sock.getsockname()[1]), password)
                browser.close()
            print('PASS single list, queue order, controls, refresh, shortcuts, widths, no overview requests')
        finally:
            server.should_exit = True
            thread.join(timeout=10)
