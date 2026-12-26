"""Isolated Edge checks for the controller and Agent history, without scheduling runs."""
import secrets
import socket
import threading
import time
from urllib.parse import urlsplit

import uvicorn
from playwright.sync_api import expect, sync_playwright

from test_task_drawer import app, case, database, prepare


def seed_records(password):
    task = prepare(password)
    with database.connection() as conn:
        # Both tables now contain #1. These two runs are next to each other.
        conn.execute("""UPDATE executions SET created_at='2026-12-12T09:09:55+08:00',
            started_at='2026-12-12T09:09:55+08:00', ended_at='2026-12-12T09:11:07+08:00', duration_ms=72000 WHERE id=1""")
        conn.execute("UPDATE remote_runs SET notification_status='disabled', trigger_source='schedule'")
        for i in range(12):
            conn.execute("""INSERT INTO remote_runs(host_id, task_id, task_name, request_id, script, requirements,
                package_hash, timeout_seconds, status, created_at, started_at, finished_at, trigger_source,
                notification_status) VALUES (1, ?, '每日销售报表同步', ?, '', '', 'demo', 60, 'succeeded',
                ?, ?, '2026-12-12T08:10:32+08:00', 'schedule', 'disabled')""",
                (task, 'other-' + str(i), *[f'2026-12-12T08:10:{i:02d}+08:00'] * 2))
        conn.execute("""UPDATE remote_runs SET created_at='2026-12-11T23:59:55+08:00',
            started_at='2026-12-11T23:59:55+08:00', finished_at='2026-12-12T00:00:10+08:00'
            WHERE request_id='other-0'""")


def check(browser, url, password, member=False):
    context = browser.new_context(viewport={'width': 1704, 'height': 920}, timezone_id='America/New_York')
    user = 'detail-member' if member else 'trend-qa'
    assert context.request.post(url + '/api/auth/login', data={'username': user, 'password': password}).ok
    page = context.new_page()
    page.set_default_timeout(6500)
    errors, calls = [], []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('request', lambda r: calls.append((r.method, urlsplit(r.url).path)))

    def click(name):
        page.get_by_role('button', name=name, exact=True).click()

    def choose(label, option):
        page.get_by_role('combobox', name=label).click()
        page.get_by_role('option', name=option, exact=True).click()

    page.goto(url)
    page.locator('.sidebar-nav button').filter(has_text='运行记录' if member else '管理中心').click()
    expect(page.get_by_role('navigation', name='管理中心功能')).to_have_count(0 if member else 1)
    rows = page.locator('.execution-history-table tbody tr')
    count = page.locator('.history-count')
    expect(count).to_have_text('共 773 条')
    expect(rows.nth(0)).to_contain_text('合成任务')
    expect(rows.nth(0)).to_contain_text('QA-PC')
    expect(rows.nth(1)).to_contain_text('主控部署机')
    expect(rows.first.locator('.history-ended')).to_contain_text('09:10:02')
    expect(rows.nth(1).locator('.history-ended')).to_contain_text('09:11:07')
    expect(rows.first.locator('.history-ended')).to_have_css('font-variant-numeric', 'tabular-nums')
    expect(rows.first.locator('.history-ended')).to_have_css('font-weight', '600')
    expect(rows.nth(1).locator('.history-duration')).to_contain_text('1分12秒')
    expect(rows.nth(1).locator('.history-duration')).to_have_attribute('title', '72 秒')
    expect(rows.first.locator('.status-badge svg')).to_be_visible()
    expect(rows.first.locator('.status-badge')).to_have_css('color', 'rgb(182, 48, 41)')
    expect(rows.first.locator('.status-badge')).to_have_css('background-color', 'rgba(0, 0, 0, 0)')
    for i in (0, 1):
        expect(rows.nth(i).locator('.history-task small')).to_have_text('#1')

    if member:
        expect(rows.first).to_contain_text('仅摘要')
        expect(rows.first.get_by_role('button', name='查看详情')).to_have_count(0)
        rows.first.click()
        expect(page.locator('#remote-run-detail')).to_have_count(0)
        assert not any(path.startswith('/api/remote-runs') for _, path in calls)
        assert not errors, errors
        context.close()
        return

    page.screenshot(path=case / 'all.png')
    expect(rows.first.get_by_role('button', name='查看详情')).to_have_text('详情')
    rows.first.get_by_role('button', name='查看详情').click()
    drawer = page.locator('#remote-run-detail')
    expect(drawer).to_contain_text('远程合成输出')
    remote_log = drawer.locator('.run-output .run-log').first
    expect(remote_log).to_have_css('background-color', 'rgb(23, 35, 28)')
    expect(remote_log.get_by_text('正在读取文件夹…')).to_have_css('color', 'rgb(239, 249, 241)')
    expect(remote_log.locator('.log-error')).to_have_css('color', 'rgb(255, 181, 156)')
    expect(drawer.get_by_text('暂无文件')).to_have_count(0)
    assert ('GET', '/api/remote-runs/1') in calls and ('GET', '/api/executions/1') not in calls
    assert ('GET', '/api/remote-runs') not in calls and ('GET', '/api/hosts') not in calls
    page.keyboard.press('Escape')
    expect(drawer).to_have_count(0)
    expect(rows.first.get_by_role('button', name='查看详情')).to_be_focused()
    rows.nth(1).press('Enter')
    local_drawer = page.get_by_role('dialog', name='执行日志')
    expect(local_drawer).to_contain_text('主控合成输出')
    expect(local_drawer.locator('pre').first).to_have_css('background-color', 'rgb(23, 35, 28)')
    expect(local_drawer.locator('pre').first).to_have_css('color', 'rgb(239, 249, 241)')
    page.keyboard.press('Escape')
    expect(page.get_by_role('dialog', name='执行日志')).to_have_count(0)
    choose('执行电脑', '主控部署机')
    click('查询')
    expect(count).to_have_text('共 760 条')
    expect(page.locator('.history-host')).to_have_text(['主控部署机'] * 10)
    choose('执行电脑', 'QA-PC')
    click('查询')
    expect(count).to_have_text('共 13 条')
    click('下一页')
    expect(rows).to_have_count(3)
    expect(page.locator('.history-host')).to_have_text(['QA-PC'] * 3)
    expect(rows.last.locator('.history-ended .history-date')).to_have_text('2026-12-12')
    expect(rows.last.locator('.history-ended')).to_contain_text('00:00:10')
    rows.first.press('Enter')
    expect(drawer).to_contain_text('每日销售报表同步')
    click('关闭日志与结果')
    expect(drawer).to_have_count(0)
    expect(rows).to_have_count(3)
    expect(page.get_by_role('combobox', name='执行电脑')).to_contain_text('QA-PC')
    picker = page.get_by_role('combobox', name='运行状态')
    picker.click()
    menu = page.get_by_role('listbox', name='运行状态')
    expect(menu.get_by_role('option')).to_have_count(5)
    assert [s.replace('✓', '').strip() for s in menu.get_by_role('option').all_text_contents()] == [
        '全部状态', '进行中', '成功', '异常', '已取消']
    assert menu.evaluate('el => el.scrollHeight <= el.clientHeight')
    box, panel = picker.bounding_box(), menu.bounding_box()
    page.screenshot(path=case / 'history-status.png', animations='disabled', clip={
        'x': box['x'] - 6, 'y': box['y'] - 32, 'width': box['width'] + 12,
        'height': panel['y'] + panel['height'] - box['y'] + 40})
    menu.get_by_role('option', name='异常', exact=True).click()
    page.get_by_role('searchbox', name='搜索任务名称').fill('合成')
    page.get_by_role('searchbox', name='发起人').fill('系统调度')
    choose('提交日期', '自定义')
    for label in ('开始日期', '结束日期'):
        page.get_by_label(label).fill('2026-12-12')
    click('查询')
    expect(count).to_have_text('共 1 条')
    expect(rows.first.locator('.history-duration')).to_have_css('white-space', 'nowrap')
    expect(rows.first).to_contain_text('合成任务')
    click('清空筛选')
    expect(page.get_by_role('combobox', name='提交日期')).to_contain_text('全部日期')
    expect(page.get_by_label('开始日期')).to_have_count(0)
    expect(count).to_have_text('共 773 条')
    expect(page.get_by_role('combobox', name='执行电脑')).to_contain_text('全部电脑')

    expect(picker).to_contain_text('全部状态')
    choose('运行状态', '成功')
    click('查询')
    expect(count).to_have_text('共 770 条')
    expect(rows.locator('.status-badge')).to_have_text(['成功'] * 10)
    choose('运行状态', '异常')
    click('查询')
    expect(count).to_have_text('共 3 条')
    expect(rows.locator('.status-badge')).to_have_text(['失败', '超时', '失败'])
    expect(rows.locator('.status-badge:is(.failed, .timeout)')).to_have_count(3)
    for status, group, label in [('preparing', '进行中', '准备环境'), ('running', '进行中', '运行中'),
                                  ('stopping', '进行中', '正在停止'), ('queued', '进行中', '排队中'),
                                  ('uncertain', '异常', '状态待确认'), ('cancelled', '已取消', '已取消')]:
        finished = '2026-12-12T09:10:02+08:00' if status == 'cancelled' else None
        database.execute("UPDATE remote_runs SET status=?, finished_at=? WHERE id=1", (status, finished))
        choose('运行状态', group)
        click('查询')
        expect(rows.first.locator('.status-badge')).to_have_text(label)
        expect(rows.first.locator('.history-ended')).to_have_text('09:10:02' if finished else '—', use_inner_text=True)
        expect(rows.first.locator('.history-duration')).to_have_text('2 秒' if finished else '—', use_inner_text=True)
        expect(count).to_have_text('共 3 条' if group == '异常' else '共 1 条')
    database.execute("UPDATE remote_runs SET status='failed' WHERE id=1")
    click('清空筛选')
    expect(count).to_have_text('共 773 条')
    expect(rows.first).to_contain_text('失败')

    # Change only a remote record. Wait for the periodic refresh without any page action.
    database.execute("UPDATE remote_runs SET status='timed_out' WHERE id=1")
    expect(rows.first).to_contain_text('超时', timeout=14000)
    database.execute("UPDATE remote_runs SET status='failed' WHERE id=1")
    click('刷新')
    expect(rows.first).to_contain_text('失败')

    for width in (1920, 1704, 1366, 1280, 1195, 1101, 1024, 960, 720, 390, 320):
        height = {1280: 720, 1024: 768}.get(width, 920)
        page.set_viewport_size({'width': width, 'height': height})
        page.wait_for_timeout(120)
        if width >= 1024:
            expect(rows).to_have_count(10)
            expect(page.locator('.history-footer')).to_be_in_viewport(ratio=1)
        if width <= 390:
            expect(rows.first.locator('.history-ended .history-caption')).to_be_visible()
            expect(rows.first.locator('.history-ended')).to_contain_text('09:10:02')
        if width <= 720 and not page.get_by_role('searchbox', name='搜索任务名称').is_visible():
            click('筛选')
        expect(page.get_by_role('combobox', name='执行电脑')).to_be_visible()
        overflows = page.evaluate("""() => {
            const panel = document.querySelector('.table-wrap')
            const filters = document.querySelector('.history-filter-bar')
            const times = document.querySelectorAll('.history-time, .history-duration, .history-date')
            return [document.documentElement.scrollWidth-innerWidth,
                filters.scrollWidth-filters.clientWidth, panel.scrollWidth-panel.clientWidth,
                ...Array.from(times, cell => cell.scrollWidth - cell.clientWidth)]
        }""")
        assert max(overflows) <= 1, (width, overflows)
        if width in (390, 1366):
            page.screenshot(path=case / f'width-{width}.png')
    assert not errors, errors
    assert not [(verb, path) for verb, path in calls if path.startswith('/api/') and verb != 'GET']
    context.close()


def check_hosts(browser, url, password):
    """Host cards use current run IDs only. History and the direct log link still work."""
    context = browser.new_context(viewport={'width': 1704, 'height': 920})
    assert context.request.post(url + '/api/auth/login', data={'username': 'trend-qa', 'password': password}).ok
    page = context.new_page()
    calls, errors = [], []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('request', lambda r: calls.append((r.method, urlsplit(r.url).path)))
    page.goto(url)
    # The landing page and default management tab read history. The hosts
    # view and its direct deep link must not start a history request.
    expect(page.locator('.figure strong').first).not_to_have_text('—')
    page.locator('.sidebar-nav button').filter(has_text='管理中心').click()
    expect(page.locator('.history-count')).to_be_visible()
    calls.clear()
    page.get_by_role('button', name='宿主机', exact=True).click()
    host = page.locator('.host-card').filter(has_text='QA-PC')
    expect(host).to_be_visible()
    expect(page.locator('.hosts-page .host-panel')).to_have_count(1)
    expect(page.get_by_text('远程运行记录', exact=True)).to_have_count(0)
    expect(page.get_by_role('combobox', name='远程运行状态')).to_have_count(0)
    expect(page.get_by_role('combobox', name='接入范围')).to_be_visible()
    host.locator('.host-details-toggle').click()
    host_details = page.get_by_role('dialog', name='电脑详情')
    expect(host_details).to_contain_text('电脑编号')
    host_details.get_by_role('button', name='关闭电脑详情').click()
    expect(host_details).to_have_count(0)
    assert not any(path.startswith('/api/remote-runs') for _, path in calls)

    # Simulate a live task and a normal completion without dispatching any job.
    with database.connection() as conn:
        conn.execute("UPDATE remote_runs SET status='running', finished_at=NULL WHERE id=1")
        conn.execute("UPDATE agent_hosts SET active_run_id=1, last_seen_at=? WHERE id=1", (database.utc_now(),))
    refresh = page.locator('.host-toolbar').get_by_role('button', name='刷新', exact=True)
    refresh.click()
    link = host.locator('.host-task-link')
    expect(link).to_have_text('合成任务')
    with page.expect_response(lambda response: urlsplit(response.url).path == '/api/hosts'):
        refresh.click()
    expect(refresh).to_be_enabled()
    assert calls.count(('GET', '/api/remote-runs/1')) == 1
    link.click()
    drawer = page.locator('#remote-run-detail')
    expect(drawer).to_contain_text('远程合成输出')
    remote_log = drawer.locator('.run-output .run-log').first
    expect(remote_log).to_have_css('background-color', 'rgb(23, 35, 28)')
    expect(remote_log.get_by_text('正在读取文件夹…')).to_have_css('color', 'rgb(239, 249, 241)')
    expect(remote_log.locator('.log-error')).to_have_css('color', 'rgb(255, 181, 156)')
    expect(drawer.get_by_text('暂无文件')).to_have_count(0)
    page.keyboard.press('Escape')
    expect(drawer).to_have_count(0)
    with database.connection() as conn:
        conn.execute("UPDATE remote_runs SET status='succeeded', finished_at=? WHERE id=1", (database.utc_now(),))
        conn.execute("UPDATE agent_hosts SET active_run_id=NULL WHERE id=1")
    expect(link).to_have_count(0, timeout=8000)
    page.goto(url + '/?remote_run=1')
    expect(drawer).to_contain_text('远程合成输出')
    remote_log = drawer.locator('.run-output .run-log').first
    expect(remote_log).to_have_css('background-color', 'rgb(23, 35, 28)')
    expect(remote_log.get_by_text('正在读取文件夹…')).to_have_css('color', 'rgb(239, 249, 241)')
    expect(remote_log.locator('.log-error')).to_have_css('color', 'rgb(255, 181, 156)')
    expect(drawer.get_by_text('暂无文件')).to_have_count(0)
    page.keyboard.press('Escape')
    expect(drawer).to_have_count(0)
    expect(host).to_be_visible()
    assert ('GET', '/api/remote-runs') not in calls
    assert ('GET', '/api/executions/history') not in calls
    assert not [(verb, path) for verb, path in calls if path.startswith('/api/') and verb != 'GET']
    assert not errors, errors
    context.close()


def check_removed_computer(browser, url, password):
    """Deletion in a second session should clear stale rows, even on a later page."""
    from app.services import host_dispatch

    context = browser.new_context(viewport={'width': 1704, 'height': 920})
    assert context.request.post(url + '/api/auth/login', data={'username': 'trend-qa', 'password': password}).ok
    page = context.new_page()
    page.set_default_timeout(6500)
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))

    def click(label):
        page.get_by_role('button', name=label, exact=True).click()

    def choose(label, value):
        page.get_by_role('combobox', name=label).click()
        page.get_by_role('option', name=value, exact=True).click()

    database.execute("UPDATE tasks SET target_host_id=NULL WHERE target_host_id=1")
    database.execute("UPDATE agent_hosts SET approval_status='revoked' WHERE id=1")
    page.goto(url)
    page.locator('.sidebar-nav button').filter(has_text='管理中心').click()
    count = page.locator('.history-count')
    expect(count).to_have_text('共 773 条')
    choose('执行电脑', 'QA-PC')
    choose('运行状态', '成功')
    click('查询')
    expect(count).to_have_text('共 13 条')
    click('下一页')
    rows = page.locator('.execution-history-table tbody tr')
    expect(rows).to_have_count(3)
    query = page.get_by_role('searchbox', name='搜索任务名称')
    query.fill('未提交的搜索内容')
    rows.first.get_by_role('button', name='查看详情').click()
    drawer = page.locator('#remote-run-detail')
    expect(drawer).to_be_visible()
    actor = database.fetch_one("SELECT id, username FROM users WHERE username='trend-qa'")
    host_dispatch.delete_host(1, actor)
    expect(drawer).to_have_count(0, timeout=14000)
    expect(count).to_have_text('共 758 条')
    expect(query).to_have_value('未提交的搜索内容')
    expect(page.get_by_role('combobox', name='运行状态')).to_contain_text('成功')
    expect(page.locator('.history-host')).to_have_text(['主控部署机'] * 10)
    computer = page.get_by_role('combobox', name='执行电脑')
    expect(computer).to_contain_text('全部电脑')
    computer.click()
    expect(page.get_by_role('option')).to_have_count(2)
    expect(page.get_by_role('option', name='QA-PC')).to_have_count(0)
    page.keyboard.press('Escape')
    click('清空筛选')
    expect(count).to_have_text('共 760 条')
    assert not errors, errors
    context.close()


if __name__ == '__main__':
    print(case, flush=True)
    password = secrets.token_urlsafe(24)
    seed_records(password)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        url = 'http://127.0.0.1:' + str(sock.getsockname()[1])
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
                check(browser, url, password)
                check(browser, url, password, member=True)
                check_hosts(browser, url, password)
                check_removed_computer(browser, url, password)
                browser.close()
            print('PASS host cards without history, direct links, dates, identity, pagination, drawers, access, layout and removed computers')
        finally:
            server.should_exit = True
            thread.join(timeout=10)
