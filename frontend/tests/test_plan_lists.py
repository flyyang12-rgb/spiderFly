"""Compare the two schedule lists using an isolated controller and synthetic data."""
import json
import secrets
import socket
import threading
import time

import uvicorn
from playwright.sync_api import expect, sync_playwright

from test_runtime import app, case, database
from test_task_drawer import prepare


def check(browser, url, password):
    now = database.utc_now()
    with database.connection() as conn:
        for i in range(1, 19):
            description = f'入库表　demo.public.product_appraise_{i:02d}\n入库表　demo.public.extra_{i:02d}'
            task = conn.execute("""INSERT INTO tasks(name,description,script_path,trigger_type,trigger_config,
                enabled,created_at,updated_at) VALUES (?,?,'demo.py','daily',?,1,?,?)""",
                (f'每日_市场部_示例商品评价采集入库_{i:02d}', description, json.dumps({'time': f'07:{i:02d}'}), now, now)).lastrowid
            if i <= 2:
                conn.execute("""INSERT INTO executions(task_id,status,trigger_source,created_at,started_at,ended_at)
                    VALUES (?,?,'schedule',?,?,?)""", (task, 'success' if i == 1 else 'failed', now, now, now))
    watches = [dict(id=i, origin='cloud', name=f'应用 {i:02d}', tables=[f'table_{i:02d}', f'extra_{i:02d}'],
                    plans=[dict(frequency='每日', clock=f'07:{i:02d}', enabled=True)], synced_at=now)
               for i in range(1, 22)]
    for watch, state in zip(watches, ('success', 'failed')):
        watch.update(latest=dict(job_uuid=state, started=now, state=state), failures=int(state == 'failed'))
    context = browser.new_context()
    assert context.request.post(url+'/api/auth/login', data={'username': 'trend-qa', 'password': password}).ok
    page = context.new_page()
    page.set_default_timeout(5000)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.route('**/api/my-automations', lambda r: r.fulfill(json=dict(watches=watches, connected=True)))
    page.goto(url)
    rows = page.locator('.auto-row')
    bar = page.locator('.auto-pagination')
    tabs = page.locator('.center-tabs')
    search = page.locator('.center-query input')
    layouts = {}
    for label in ('影刀看板', 'Python 任务'):
        page.set_viewport_size({'width': 1704, 'height': 920})
        page.locator('.sidebar-nav button').filter(has_text=label).click()
        expect(rows).to_have_count(8)
        expect(bar).to_contain_text('共 21 条')
        expect(rows.first.locator('.auto-title')).to_have_css('cursor', 'pointer')
        expect(rows.first.locator('.run-badge')).to_have_text('成功')
        expect(rows.first.locator('.run-badge')).to_have_css('background-color', 'rgba(0, 0, 0, 0)')
        page.evaluate('document.fonts.ready')
        for width, height in [(1704, 920), (1366, 768), (1280, 720), (1024, 768), (390, 844), (320, 700)]:
            page.set_viewport_size({'width': width, 'height': height})
            assert page.locator('.workspace-header, .auto-row, .center-object-actions, .auto-pagination, .auto-toolbar').evaluate_all(
                'es => es.every(e => e.scrollWidth <= e.clientWidth + 1)'), (label, width)
            layout = page.locator('.workspace-header, .center-header, .center-actions, .auto-toolbar, .auto-table, .auto-labels th').evaluate_all(
                'es => es.map(e => { const r = e.getBoundingClientRect(); return [r.x, r.y, r.width] })')
            layout.append(rows.first.locator('.auto-title span').bounding_box()['x'])
            assert layout == layouts.setdefault(width, layout), (label, width, layouts[width], layout)
            if width >= 1280:
                assert rows.first.bounding_box()['height'] == 56
                assert bar.bounding_box()['y'] + bar.bounding_box()['height'] <= height
        page.set_viewport_size({'width': 1704, 'height': 920})
        bar.get_by_text('下一页').click()
        expect(bar.locator('strong')).to_have_text('2 / 3')
        page.get_by_label('刷新', exact=True).click()
        expect(bar.locator('strong')).to_have_text('2 / 3')
        bar.get_by_text('下一页').click()
        expect(rows).to_have_count(5)
        expect(bar.get_by_text('下一页')).to_be_disabled()
        search.fill('extra_17')
        expect(rows).to_have_count(1)
        expect(bar.locator('nav')).to_have_count(0)
        expect(rows.locator('.auto-tables button')).to_have_text('+1')
        search.press('Escape')
        expect(bar.locator('strong')).to_have_text('1 / 3')
        expect(bar.get_by_text('上一页')).to_be_disabled()
        bar.get_by_text('下一页').click()
        page.locator('.auto-labels button').click()
        expect(bar.locator('strong')).to_have_text('1 / 3')
        page.locator('.auto-labels button').click()
        bar.get_by_text('下一页').click()
        tabs.locator('button').nth(1).click()
        expect(bar.locator('strong')).to_have_text('1 / 3')
        tabs.locator('button').first.click()
        page.locator('.auto-fail').click()
        expect(rows).to_have_count(1)
        expect(rows.locator('.run-badge')).to_have_text('失败')
        expect(rows.get_by_text('查看日志')).to_be_visible()
        page.locator('.auto-periods').get_by_text('全部周期').click()

    page.locator('.center-actions').get_by_text('新建任务').click()
    page.get_by_role('dialog', name='新建任务').get_by_text('取消', exact=True).click()
    bar.get_by_text('下一页').click()
    page.locator('.auto-periods').get_by_text('每日', exact=True).click()
    expect(bar.locator('strong')).to_have_text('1 / 3')
    page.locator('.auto-periods').get_by_text('全部周期').click()
    rows.first.locator('.auto-title').click()
    expect(page.get_by_role('dialog', name='任务详情')).to_be_visible()
    page.get_by_role('button', name='关闭任务详情').click()
    expect(rows.first.locator('.auto-title')).to_be_focused()
    rows.first.locator('.auto-tables button').click()
    expect(page.locator('.related-tables')).to_contain_text('extra_01')
    page.keyboard.press('Escape')
    rows.first.get_by_role('button', name='更多', exact=True).click()
    expect(page.locator('.plan-expanded')).to_contain_text('下次执行')
    bar.get_by_text('下一页').click()
    expect(page.locator('.plan-expanded')).to_have_count(0)
    more = page.get_by_role('button', name='更多筛选')
    more.click()
    page.get_by_role('combobox', name='执行电脑').click()
    page.get_by_role('option', name='QA-PC').click()
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text('文件夹监听')
    more.click()
    assert more.evaluate("e => e.classList.contains('selected')")
    more.click()
    page.locator('#task-center-filters').get_by_text('清空筛选').click()
    expect(bar.locator('strong')).to_have_text('1 / 3')
    assert not errors, errors
    context.close()


if __name__ == '__main__':
    print(case, flush=True)
    password = secrets.token_urlsafe(24)
    prepare(password)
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
                check(browser, f'http://127.0.0.1:{sock.getsockname()[1]}', password)
                browser.close()
            print('PASS schedule lists')
        finally:
            server.should_exit = True
            thread.join(10)
