"""Check request counts in an isolated built UI. The server's workers stay off."""
from collections import Counter
from datetime import datetime, timedelta, timezone
import secrets
import socket
import threading
import time
from urllib.parse import urlsplit

import uvicorn
from playwright.sync_api import expect, sync_playwright

from test_runtime import app, database, seed


def check(browser, url, password):
    context = browser.new_context(viewport={'width': 1704, 'height': 920})
    assert context.request.post(url + '/api/auth/login', data={'username': 'trend-qa', 'password': password}).ok
    page = context.new_page()
    page.set_default_timeout(4500)
    errors = []
    calls = Counter()
    runtime_requests = []
    in_runtime = False
    writes = []
    page.on('pageerror', lambda error: errors.append(str(error)))

    def count(request):
        path = urlsplit(request.url).path
        if path == '/api/executions/history' and 'page_size=100' in request.url:
            assert 'date_from=' in request.url and 'date_to=' in request.url and request.method == 'GET'
            path += '/today'
        if path.startswith('/api/') or path == '/health':
            calls[path] += 1
            if in_runtime:
                runtime_requests.append(path)
            if request.method != 'GET':
                writes.append(path)

    def tick(ms=0):
        if ms:
            page.clock.fast_forward(ms)
        # Network requests go to a real local HTTP server, outside the page clock.
        page.wait_for_timeout(220)

    def click(name):
        page.get_by_role('button', name=name, exact=True).click()
        tick()

    def hidden(value):
        page.evaluate("""v => {
          Object.defineProperty(document, 'hidden', {value: v, configurable: true})
          document.dispatchEvent(new Event('visibilitychange'))
        }""", value)
        tick()

    page.on('request', count)
    now = datetime.now(timezone.utc)
    page.clock.install(time=now)
    page.clock.pause_at(now + timedelta(seconds=2))
    page.goto(url)
    expect(page.locator('.welcome')).to_be_visible()
    tick()
    overview, tasks, settings = '/api/overview', '/api/tasks', '/api/settings'
    queue, history, workflows = '/api/executions', '/api/executions/history', '/api/workflows'
    assert not calls[overview] and calls[tasks] == calls[queue] == 1 and not calls[settings], calls
    assert calls[history+'/today'] == 1, calls
    calls.clear()
    tick(14999)
    assert not calls[overview] and not calls[tasks] and not calls[queue], calls
    tick(1)
    assert not calls[overview] and calls[tasks] == calls[queue] == 1, calls

    assert not calls[history+'/today'], calls
    calls.clear()
    click('任务中心')
    expect(page.locator('.task-host').first).to_be_visible()
    assert calls[tasks] == calls[queue] == calls['/health'] == 1, calls
    assert not calls[workflows], calls
    search = page.get_by_placeholder('搜索任务名称')
    search.fill('库存')
    tick(5000)
    assert calls[tasks] == calls[queue] == calls['/health'] == 2, calls
    assert not calls[overview] and not calls[settings], calls
    hidden(True)
    calls.clear()
    tick(60000)
    assert not calls, calls
    hidden(False)
    assert calls[tasks] == calls[queue] == 1, calls
    assert not calls[workflows], calls
    expect(search).to_have_value('库存')
    click('刷新')
    assert calls[tasks] == calls[queue] == 2, calls
    assert not calls[workflows], calls
    expect(search).to_have_value('库存')
    expect(page.locator('.task-center-page .center-header')).not_to_contain_text('北京时间')

    # Use the second newest synthetic row to catch implementations that only
    # compare the highest execution ID. No scheduler or runner is started.
    run = database.fetch_one('SELECT id FROM executions ORDER BY id DESC LIMIT 1 OFFSET 1')['id']
    database.execute("UPDATE executions SET status='running' WHERE id=?", (run,))
    calls.clear()
    in_runtime = True
    click('运行中心')
    expect(page.get_by_role('navigation', name='运行中心功能')).to_have_count(0)
    expect(page.locator('.execution-history-table')).to_be_visible()
    assert calls[history] == 1 and not calls[overview], calls
    row = page.locator('tr').filter(has_text='#' + str(run))
    expect(row).to_contain_text('运行中')
    tick(1199)
    assert calls[queue] == 1, calls
    tick(1)
    assert calls[queue] == 2 and not calls[tasks] and not calls[overview] and not calls[settings], calls
    row.click()
    tick()
    tick(1200)
    assert calls[queue + '/' + str(run)] == 2, calls
    page.keyboard.press('Escape')
    tick(1200)
    assert calls[queue + '/' + str(run)] == 2, calls

    expect(page.get_by_role('combobox', name='记录类型')).to_have_count(0)
    expect(page.get_by_text('记录范围', exact=True)).to_have_count(0)
    expect(page.locator('.history-footer .history-count')).to_have_count(1)
    assert calls[history] == 1, calls
    draft = page.get_by_placeholder('输入任务名称')
    draft.fill('尚未提交的筛选条件')
    database.execute("UPDATE executions SET status='success' WHERE id=?", (run,))
    tick(1200)
    expect(row).to_contain_text('成功')
    expect(draft).to_have_value('尚未提交的筛选条件')
    assert calls[history] == 2 and not calls[overview] and not calls[tasks], calls
    tick(5000)
    assert calls[history] == 2, calls
    draft.fill('')
    click('刷新')
    assert calls[history] == 3, calls
    hidden(True)
    calls.clear()
    tick(30000)
    assert not calls, calls
    hidden(False)
    assert calls[queue] == calls[history] == 1, calls

    calls.clear()
    tick(4999)
    assert not calls[queue], calls
    tick(1)
    assert calls[queue] == 1 and not calls[history], calls
    assert not [path for path in runtime_requests if 'workflow' in path], runtime_requests
    assert '/api/schedules/cron' not in runtime_requests and tasks not in runtime_requests, runtime_requests
    in_runtime = False
    calls.clear()
    click('管理中心')
    tabs = page.get_by_role('navigation', name='管理中心功能')
    expect(tabs.get_by_role('button')).to_have_text(['宿主机', '管理配置', '操作记录'])
    expect(tabs.locator('[aria-current="page"]')).to_have_text('宿主机')
    expect(page.get_by_role('region', name='宿主机管理')).to_be_visible()
    assert not calls['/api/users'], calls
    click('管理配置')
    assert calls['/api/users'] == 1, calls
    tick(15000)
    assert calls['/api/users'] == 1 and not calls[overview] and not calls[tasks], calls
    # Exercise page boundaries with the real audit endpoint in the isolated fixture.
    with database.transaction() as conn:
        conn.executemany("""INSERT INTO audit_logs(username,action,target_type,target_id,summary,created_at)
            VALUES ('agent','remote_run_finished','agent_host',4,?,?)""",
            [(f'远程运行 {n}：succeeded', database.utc_now()) for n in range(1, 13)])
        audit_total = conn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0]
    click('操作记录')
    expect(page.get_by_role('heading', name='操作记录', exact=True)).to_be_visible()
    expect(page.get_by_text('运行信息', exact=True)).to_have_count(0)
    expect(page.locator('.runtime-settings')).to_have_count(0)
    audit = page.locator('.audit-panel')
    expect(audit.locator('tbody tr')).to_have_count(10)
    expect(audit.locator('.panel-heading')).to_have_count(0)
    expect(audit.get_by_text(f'共 {audit_total} 条', exact=True)).to_have_count(1)
    expect(audit.locator('.audit-action').first).to_have_text('远程运行结束')
    expect(audit.locator('.audit-target').first).to_have_text('宿主机 #4')
    expect(audit.locator('.audit-detail').first).to_contain_text('运行 #12')
    expect(audit.locator('.run-badge').first).to_have_text('成功')
    click('下一页')
    expect(audit.locator('.audit-detail').first).to_contain_text('运行 #2')
    click('刷新')
    expect(audit.locator('.audit-detail').first).to_contain_text('运行 #2')
    for width in (390, 320):
        page.set_viewport_size({'width':width,'height':850})
        assert audit.evaluate('el => el.scrollWidth <= el.clientWidth + 1')
        assert audit.locator('.table-wrap').evaluate('el => el.scrollWidth <= el.clientWidth + 1')
        assert abs(tabs.bounding_box()['y'] - page.locator('.audit-tools').bounding_box()['y']) < 3
    page.set_viewport_size({'width':1704,'height':920})
    click('上一页')
    expect(audit.locator('.audit-detail').first).to_contain_text('运行 #12')
    tick(15000)
    assert not calls[settings], calls
    calls.clear()
    click('工作台')
    assert not calls[overview] and calls[queue] == calls[tasks] == 1, calls

    # A manual run's receipt must still be tracked while normal polls sleep.
    user = database.fetch_one("SELECT id FROM users WHERE username='trend-qa'")['id']
    database.execute("UPDATE executions SET status='running' WHERE id=?", (run,))
    page.evaluate("""([user, id]) => sessionStorage.setItem('spiderfly.run-feedback.' + user,
        JSON.stringify([{kind: 'local', id, name: '合成执行', created: Date.now()}]))""", [user, run])
    page.reload()
    expect(page.locator('.welcome')).to_be_visible()
    tick(1)
    hidden(True)
    calls.clear()
    database.execute("UPDATE executions SET status='success' WHERE id=?", (run,))
    tick(15000)
    expect(page.locator('.toast strong')).to_have_text('运行成功')
    assert calls == {queue + '/' + str(run): 1}, calls
    hidden(False)
    assert not calls[overview] and calls[tasks] == calls[queue] == 1, calls
    assert not errors and not writes, (errors, writes)
    context.close()


if __name__ == '__main__':
    password = secrets.token_urlsafe(24)
    seed(password)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        server = uvicorn.Server(uvicorn.Config(app, lifespan='off', log_level='error'))
        thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.05)
            assert server.started
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel='msedge', headless=True)
                check(browser, 'http://127.0.0.1:' + str(sock.getsockname()[1]), password)
                browser.close()
            print('PASS scoped polling, visibility, queue, history, no calendar reads, filters, management and no writes')
        finally:
            server.should_exit = True
            thread.join(timeout=10)
