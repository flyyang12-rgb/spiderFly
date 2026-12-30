"""Run from an isolated build. Both browser clients use the same synthetic failure."""
from contextlib import ExitStack
import secrets
import socket
import threading
import time
from unittest.mock import patch

import uvicorn
from playwright.sync_api import expect, sync_playwright

from test_runtime import app, database as db, seed
from app import project_packages
from app.repairs import local_admin


def prepare(password):
    seed(password)
    now = db.utc_now()
    with db.transaction() as conn:
        project_packages.ensure_schema(conn)
        app_id = conn.execute("""INSERT INTO rpa_apps(name,created_at,updated_at)
            VALUES('维护测试',?,?)""", (now,now)).lastrowid
        conn.execute("INSERT INTO project_packages VALUES(?,'demo.py',?)", (app_id, 'a'*64))
        task = conn.execute("""INSERT INTO tasks(name,description,script_path,app_id,created_by,created_at,updated_at)
            VALUES('维护测试','项目目录 D:\\Workspace\\市场部\\示例','demo.py',?,1,?,?)""", (app_id,now,now)).lastrowid
        run = conn.execute("""INSERT INTO executions(task_id,status,created_at,started_at,ended_at,error_message)
            VALUES(?,'failed',?,?,?,'合成失败')""", (task,now,now,now)).lastrowid
        conn.execute("""INSERT INTO repair_cases(id,asset,department,job,batch,baseline,category,machine,owner,state,created)
            VALUES('unit','demo','市场部',?,'','base','execution','controller',1,'analyzing',?)""", (f'local:{run}',now))
        conn.execute("""INSERT INTO local_t3_runs(kind,run,task_id,generation,binding,version,case_id)
            VALUES('local',?,?,'demo','{}',1,'unit')""", (run,task))
    return task, run


def check_switch(page, drawer, task):
    original = db.fetch_one("SELECT * FROM tasks WHERE id=?", (task,))
    switch = drawer.get_by_role('switch', name='自动维护')
    heading = drawer.get_by_role('heading', name='自动维护')
    records = drawer.get_by_role('heading', name='今日运行记录')
    reason = drawer.get_by_label('初步分析')
    expect(reason).to_contain_text('合成失败')
    expect(reason).not_to_contain_text('请重新登录')
    expect(drawer.locator('.maintenance-note')).to_have_text('请重新登录')
    expect(switch).to_have_attribute('aria-checked','false')
    expect(drawer.locator('.maintenance-switch .setting')).to_have_text('自动维护关闭')
    style = '(el)=>{const s=getComputedStyle(el);return [s.color,s.fontSize,s.fontWeight]}'
    assert heading.evaluate(style) == records.evaluate(style)
    assert reason.bounding_box()['y'] < heading.bounding_box()['y'] < records.bounding_box()['y']
    with db.connection() as conn:
        identity, digest, _ = local_admin.current(conn, task)
    with patch.object(local_admin, 'prepare', return_value=dict(task=identity,baseline=digest)):
        switch.click()
        expect(switch).to_have_attribute('aria-checked','true')
        assert db.fetch_one('SELECT task_id FROM local_t3_grants')['task_id'] == task
        expect(drawer.locator('.maintenance-switch .setting')).to_have_text('自动维护开启')
        expect(drawer.get_by_text('维护中',exact=True)).to_have_count(0)
    page.set_viewport_size(dict(width=360, height=790))
    assert drawer.evaluate('e => e.scrollWidth <= e.clientWidth + 1')
    switch.click()
    expect(switch).to_have_attribute('aria-checked','false')
    assert not db.fetch_all('SELECT * FROM local_t3_grants')
    assert original == db.fetch_one("SELECT * FROM tasks WHERE id=?", (task,))
    page.set_viewport_size(dict(width=1280, height=850))


def check(browser, url, password, task, run):
    unsafe, errors = [], []
    clients = []
    with ExitStack() as stack:
        db.execute("UPDATE repair_cases SET state='human',note='请重新登录' WHERE id='unit'")
        for index in range(2):
            context = browser.new_context()
            stack.callback(context.close)
            assert context.request.post(url+'/api/auth/login',data={'username':'trend-qa','password':password}).ok
            page = context.new_page()
            page.set_default_timeout(5000)
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.route('**/api/local-t3/open', lambda r: (unsafe.append(r.request.url), r.abort()))
            page.add_init_script("Object.defineProperty(navigator,'clipboard',{value:{writeText:async s=>window.copied=s}})")
            page.goto(url)
            page.locator('.sidebar-nav button').filter(has_text='Python 任务').click()
            page.locator('.center-query input').fill('维护测试')
            page.locator(f'[data-object-key="task:{task}"] .auto-title').click()
            drawer = page.get_by_role('dialog', name='任务详情')
            if index == 0:
                check_switch(page, drawer, task)
                db.execute("UPDATE repair_cases SET state='analyzing',note='' WHERE id='unit'")
                drawer.get_by_role('button',name='关闭任务详情').click()
                expect(drawer).not_to_be_visible()
                page.locator(f'[data-object-key="task:{task}"] .auto-title').click()
            expect(drawer.locator('.maintenance-switch').get_by_role('status')).to_have_text('维护中')
            clients.append((page, drawer))
            with page.expect_request(f'**/api/local-t3/maintenance/local/{run}') as check_request:
                drawer.get_by_role('button', name='查看原对话标题').click()
            assert check_request.value.method == 'GET'
            expect(drawer.get_by_label('原对话标题')).to_have_value('自动修复 unit')
            assert page.evaluate('window.copied') is None
        from app.repairs import local_guard
        db.execute("UPDATE repair_cases SET created=datetime('now','-15 minutes') WHERE id='unit'")
        local_guard.sweep()
        assert db.fetch_one("SELECT state FROM repair_cases WHERE id='unit'")['state'] == 'failed'
        for page, drawer in clients:
            drawer.get_by_role('button', name='查看原对话标题').click()
            detail = drawer.get_by_role('button', name='维护失败，查看详情')
            badge = detail.locator('.run-badge.failed')
            expect(badge).to_have_text('失败')
            expect(badge.locator('svg')).to_be_visible()
            expect(badge).to_have_css('background-color', 'rgb(255, 231, 227)')
            expect(detail).to_have_attribute('title', '15 分钟内未完成维护，请先核对原对话')
            with page.expect_request(f'**/api/local-t3/maintenance/local/{run}') as check_request:
                detail.click()
            assert check_request.value.method == 'GET'
            assert page.evaluate('window.copied') is None
    assert not errors and not unsafe, (errors,unsafe)
    assert len(db.fetch_all('SELECT * FROM repair_cases')) == 1


if __name__ == '__main__':
    password = secrets.token_urlsafe(24)
    task, run = prepare(password)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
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
                browser = pw.chromium.launch(channel='msedge', headless=True)
                check(browser,f'http://127.0.0.1:{sock.getsockname()[1]}',password,task,run)
                browser.close()
            print('PASS two viewers, shared case, red failure badge at 15 minutes, no duplicate start or copy')
        finally:
            server.should_exit = True
            thread.join(10)
