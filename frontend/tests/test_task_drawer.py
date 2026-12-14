"""Standalone Edge integration test, using the isolated overview fixture and real API routes."""
import json
import secrets
import socket
import threading
import time
from unittest.mock import patch

import uvicorn
from playwright.sync_api import expect, sync_playwright

from test_program_trend import app, case, database, security, seed


def prepare(password):
    seed(password)
    now = database.utc_now()
    with database.connection() as conn:
        conn.execute("""INSERT INTO users(username,display_name,password_hash,role,active,must_change_password,
            created_at,updated_at) VALUES ('detail-member','测试成员',?,'member',1,0,?,?)""",
            (security._hash_password(password), now, now))
        host = conn.execute("""INSERT INTO agent_hosts(machine_id,name,public_key,approval_status,dispatch_enabled,
            agent_dispatch_enabled,interactive_session,last_seen_at,created_at,updated_at)
            VALUES ('qa','QA-PC','test','approved',1,1,1,?,?,?)""", (now, now, now)).lastrowid
        task = conn.execute("SELECT id FROM tasks WHERE name='飞书群文件夹监听下载'").fetchone()[0]
        description = ('按计划处理测试数据。\n入库表　example_warehouse.public.product_reviews\n'
                       '入库表　example_warehouse.public.refund_records\n知识库　https://example.org/docs/写入规则.md')
        conn.execute("""UPDATE tasks SET description=?,target_host_id=?,enabled=1,trigger_type='interval',trigger_config=?,
            next_run_at='2026-12-12T09:20:00+08:00',created_by=(SELECT id FROM users WHERE username='trend-qa')
            WHERE id=?""", (description, host, json.dumps({'value':10, 'unit':'minutes'}), task))
        conn.execute("UPDATE rpa_apps SET script_filename=name||'.py'")
        conn.execute("UPDATE executions SET stdout='主控合成输出' WHERE task_id=?", (task,))
        start = '2026-12-12T09:10:00+08:00'
        run = conn.execute("""INSERT INTO remote_runs(host_id, task_id, task_name, request_id, script, requirements,
            package_hash, timeout_seconds, status, created_at, started_at, finished_at, error, ack_seq)
            VALUES (?,?,'合成任务','qa','','','qa',60,'failed',?,?,'2026-12-12T09:10:02+08:00','模拟文件读取失败',3)""",
            (host, task, start, start)).lastrowid
        for seq, (kind, text) in enumerate([('started', '开始执行'), ('stdout', '正在读取文件夹…'),
                                            ('stderr', '远程合成输出：模拟文件读取失败')], 1):
            conn.execute("INSERT INTO remote_events VALUES (?,?,?,?)", (run, seq, json.dumps({
                'kind':kind, 'text':text, 'seq':seq}), start))
        conn.execute("""INSERT INTO tasks(name,description,script_path,enabled,created_at,updated_at)
            VALUES ('空记录测试',?,'empty.py',0,?,?)""", ('仅输出文件。\n入库表\n知识库', now, now))
    return task


def check(browser, url, password, task, member=False):
    context = browser.new_context(viewport={'width':1704,'height':940}, timezone_id='America/New_York')
    user = 'detail-member' if member else 'trend-qa'
    assert context.request.post(url+'/api/auth/login', data={'username':user,'password':password}).ok
    page = context.new_page()
    page.set_default_timeout(5000)
    errors, calls = [], []
    page.on('pageerror',lambda err:errors.append(str(err)))
    page.on('request',lambda req:calls.append(req.url))
    page.goto(url)
    page.get_by_role('button',name='任务中心',exact=True).click()
    trigger = page.locator('.task-detail-link').filter(has_text='文件夹监听')
    dialog = page.get_by_role('dialog',name='任务详情')
    trigger.wait_for()
    expect(trigger).to_have_css('text-decoration-line', 'none')
    assert trigger.evaluate("el => getComputedStyle(el, '::after').content !== 'none'")
    expect(trigger).to_have_css('cursor', 'pointer')
    assert not any(path.endswith('/activity') for path in calls)
    query = page.get_by_placeholder('搜索任务名称')
    query.fill('文件夹')
    bounds = trigger.bounding_box()
    trigger.click()
    expect(dialog).to_be_visible()
    dialog.get_by_text('最近记录 〉',exact=True).click()
    dialog.locator('summary').first.click()
    expect(dialog.locator('.run-row')).to_have_count(10)
    expect(dialog.locator('.stats dd').first).to_have_text('759次')
    expect(dialog.locator('.stats dt')).to_have_text(['调用次数', '关联数据表', '平均耗时'])
    expect(dialog).not_to_contain_text('成功率')
    expect(dialog.locator('.stats dd').nth(1).locator('span')).to_have_text([
        'product_reviews', 'refund_records'])
    expect(dialog.locator('.stats dd').nth(1).locator('span').first).to_have_attribute('title', 'example_warehouse.public.product_reviews')
    assert dialog.locator('.description').inner_text().splitlines() == [
        '按计划处理测试数据。', '入库表　product_reviews', '入库表　refund_records']
    expect(dialog.locator('.description a')).to_have_count(0)
    expect(dialog.locator('.facts')).to_contain_text('结束后间隔 10 分钟')
    expect(dialog.locator('.facts')).to_contain_text('09:20:00')
    expect(dialog.locator('.facts')).to_contain_text('QA-PC')
    if member:
        expect(dialog).not_to_contain_text('最近心跳')
        expect(dialog).not_to_contain_text('模拟文件读取失败')
        expect(dialog.locator('.run-row').first).to_contain_text('仅管理员')
        assert not any('/api/remote-runs/' in path for path in calls)
        context.close()
        return
    expect(dialog.locator('.latest-error')).to_contain_text('模拟文件读取失败')
    expect(dialog).to_contain_text('最近心跳')
    expect(dialog).to_have_css('transform','none')
    assert dialog.locator('.task-profile').evaluate('(el)=>el.clientHeight>=el.scrollHeight-1')
    page.screenshot(path=case/'task-desktop.png')
    dialog.locator('.run-row').first.click()
    expect(dialog.locator('.task-log')).to_contain_text('远程合成输出')
    remote_log = dialog.locator('.task-log .run-log')
    expect(remote_log).to_have_css('background-color', 'rgb(23, 35, 28)')
    expect(remote_log.locator('pre').nth(1)).to_have_css('color', 'rgb(239, 249, 241)')
    expect(remote_log.locator('.log-error')).to_have_css('color', 'rgb(255, 181, 156)')
    remote_log.screenshot(path=case/'agent-log.png', animations='disabled')
    dialog.locator('.run-row').nth(1).get_by_text('查看日志').click()
    expect(dialog.locator('.task-log')).to_contain_text('主控合成输出')
    expect(dialog.locator('.task-log > pre').first).to_have_css('color', 'rgb(239, 249, 241)')
    page.keyboard.press('Escape')
    expect(dialog).to_have_count(0)
    expect(trigger).to_be_focused()
    assert trigger.bounding_box()==bounds
    expect(query).to_have_value('文件夹')
    trigger.press('Enter')
    dialog.get_by_text('最近记录 〉',exact=True).click()
    dialog.locator('summary').first.click()
    expect(dialog.locator('.run-row')).to_have_count(10)
    page.mouse.click(50,400)
    expect(dialog).to_have_count(0)
    query.fill('')
    page.locator('.task-detail-link').filter(has_text='空记录').click()
    expect(dialog).to_contain_text('今日暂无运行记录')
    dialog.locator('summary').first.click()
    expect(dialog.locator('.latest-error')).to_have_count(0)
    expect(dialog.locator('.stats dd')).to_have_text(['0次','-','—'])
    expect(dialog.locator('.related-tables dd span')).to_have_count(0)
    dialog.locator('.stats').screenshot(path=case/'empty-tables.png', animations='disabled')
    assert dialog.locator('.description').inner_text() == '仅输出文件。\n入库表'
    dialog.locator('.modal-close').click()
    expect(dialog).to_have_count(0)
    page.route(url+f'/api/tasks/{task}/activity',lambda route:route.fulfill(status=500, json={'detail':'读取出错'}))
    trigger.click()
    expect(dialog.get_by_role('alert')).to_contain_text('读取出错')
    page.unroute(url+f'/api/tasks/{task}/activity')
    dialog.get_by_text('重试',exact=True).click()
    dialog.get_by_text('最近记录 〉',exact=True).click()
    dialog.locator('summary').first.click()
    expect(dialog.locator('.run-row')).to_have_count(10)
    for width in (1101,720,390,320):
        page.set_viewport_size({'width':width,'height':844})
        expect(dialog).to_have_css('transform','none')
        assert dialog.locator('.task-detail-body').evaluate('(el)=>el.scrollWidth<=el.clientWidth+1')
        assert dialog.locator('.related-tables').evaluate('(el)=>el.scrollWidth<=el.clientWidth+1')
        assert dialog.locator('.history-wrap').evaluate('(el)=>el.scrollWidth<=el.clientWidth+1')
        assert dialog.locator('.task-profile').evaluate('(el)=>el.clientHeight>=el.scrollHeight-1')
        assert dialog.locator('.task-detail-body').evaluate('(el)=>el.scrollHeight>el.clientHeight')
        if width==390:
            dialog.locator('.task-detail-body').evaluate('(el)=>el.scrollTop=0')
            dialog.screenshot(path=case/'task-phone.png')
    page.keyboard.press('Escape')
    expect(dialog).to_have_count(0)
    assert not errors, errors
    context.close()


def check_switch_layout(browser, url, password, task):
    # The synthetic Agent task does not use a local Python environment.
    with database.connection() as conn:
        conn.execute("UPDATE tasks SET first_environment_ready=0 WHERE id=?", (task,))
    context = browser.new_context(viewport={'width':1704,'height':920})
    assert context.request.post(url+'/api/auth/login', data={'username':'trend-qa','password':password}).ok
    page = context.new_page()
    page.set_default_timeout(5000)
    page.goto(url)
    page.get_by_role('button',name='任务中心',exact=True).click()
    row = page.locator(f'[data-object-key="task:{task}"]')
    row.get_by_role('button',name='更多',exact=True).click()
    switch = page.locator('.plan-expanded').get_by_role('switch')
    next_time = page.locator('.plan-expanded .next-run')
    expect(switch).to_have_text('已启用')
    page.evaluate('document.fonts.ready')

    def bounds():
        return row.locator('th, td, .center-object-actions button:nth-child(n+2)').evaluate_all(
            'els => els.map(e => { const {x, width, height} = e.getBoundingClientRect(); return [x, width, height] })')

    for width in (1704, 1536, 1366, 1280, 1100, 900, 390, 320):
        page.set_viewport_size({'width':width, 'height':920})
        switch.scroll_into_view_if_needed()
        before = bounds()
        assert page.locator('.plan-scroll').evaluate('el => el.scrollWidth <= el.clientWidth + 1'), width
        assert row.locator('.center-object-actions').evaluate('el => el.scrollWidth <= el.clientWidth + 1'), width
        if width >= 1280:
            widths = row.locator('th, td').evaluate_all('cells => cells.map(c => c.getBoundingClientRect().width)')
            assert widths[-1] <= sum(widths) * .21, (width, widths)
        expect(switch.locator('i')).to_have_css('width', '24px')
        switch.click()
        expect(switch).to_have_text('已停用')
        expect(next_time).to_have_text('—')
        after = bounds()
        expect(switch.locator('i')).to_have_css('width', '24px')
        switch.click()
        expect(switch).to_have_text('已启用')
        expect(next_time).not_to_have_text('—')
        assert before == after == bounds(), (width, before, after, bounds())
        expect(page.locator('.plan-expanded')).to_be_visible()
        assert page.locator('.plan-scroll').evaluate('el => el.scrollWidth <= el.clientWidth + 1'), width
        row.get_by_role('button', name='收起', exact=True).click()
        expect(page.locator('.plan-expanded')).to_have_count(0)
        row.get_by_role('button',name='更多',exact=True).click()
    context.close()


if __name__ == '__main__':
    print(case, flush=True)
    password = secrets.token_urlsafe(24)
    task = prepare(password)
    with socket.socket() as sock, patch('app.api.tasks.utc_now',return_value='2026-12-12T01:12:00+00:00'):
        sock.bind(('127.0.0.1',0))
        url = 'http://127.0.0.1:'+str(sock.getsockname()[1])
        server = uvicorn.Server(uvicorn.Config(app,lifespan='off',log_level='error'))
        thread = threading.Thread(target=lambda:server.run(sockets=[sock]),daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.05)
            assert server.started
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel='msedge',headless=True)
                check(browser,url,password,task)
                check(browser,url,password,task,member=True)
                check_switch_layout(browser,url,password,task)
                browser.close()
            print('PASS task drawer, mixed history, logs, member permissions, retry, responsive layout and close')
        finally:
            server.should_exit=True
            thread.join(10)
