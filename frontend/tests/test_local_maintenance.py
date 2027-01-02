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
from app.repairs import linked_t3, local_admin, local_cases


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
    pill = drawer.locator('.maintenance-switch .status-pill.manual')
    expect(pill).to_have_text('需人工处理')
    expect(pill).to_have_css('background-color', 'rgb(255, 247, 237)')
    expect(drawer.locator('.maintenance-switch .setting')).to_have_text('自动维护需人工处理关闭')
    style = '(el)=>{const s=getComputedStyle(el);return [s.color,s.fontSize,s.fontWeight]}'
    assert heading.evaluate(style) == records.evaluate(style)
    assert reason.bounding_box()['y'] < heading.bounding_box()['y'] < records.bounding_box()['y']
    with db.connection() as conn:
        identity, digest, _ = local_admin.current(conn, task)
    with patch.object(local_admin, 'prepare', return_value=dict(task=identity,baseline=digest)):
        switch.click()
        expect(switch).to_have_attribute('aria-checked','true')
        assert db.fetch_one('SELECT task_id FROM local_t3_grants')['task_id'] == task
        expect(drawer.locator('.maintenance-switch .setting')).to_have_text('自动维护需人工处理开启')
        expect(drawer.get_by_text('维护中',exact=True)).to_have_count(0)
    page.set_viewport_size(dict(width=360, height=790))
    assert drawer.evaluate('e => e.scrollWidth <= e.clientWidth + 1')
    switch.click()
    expect(switch).to_have_attribute('aria-checked','false')
    assert not db.fetch_all('SELECT * FROM local_t3_grants')
    assert original == db.fetch_one("SELECT * FROM tasks WHERE id=?", (task,))
    page.set_viewport_size(dict(width=1280, height=850))


def check_version_note(page, drawer, task, run):
    original = '项目源码或执行版本与确认时不同，请核对'
    expected = '版本不一致，未启动自动修复，请人工处理。'
    db.execute("UPDATE repair_cases SET note=? WHERE id='unit'", (original,))
    with patch.object(linked_t3, 'environment', return_value='test'), db.connection() as conn:
        repair = local_cases.status(conn, 'local', run)
        assert repair['label'] == '需人工处理' and repair['note'] == expected
    # A running controller can still return the previous wording on both reads.
    legacy = dict(repair, note='该次运行因旧版源码检查转人工。新运行按实际执行版本排错。')
    legacy.pop('timings', None)
    with patch.object(local_cases, 'status', return_value=legacy):
        drawer.get_by_role('button', name='关闭任务详情').click()
        expect(drawer).to_have_count(0)
        page.locator(f'[data-object-key="task:{task}"] .auto-title').click()
        expect(drawer.locator('.maintenance-note')).to_have_text(expected)
        expect(drawer.locator('.maintenance-timings')).to_have_count(0)
        expect(drawer.get_by_label('初步分析')).to_contain_text('合成失败')
        # No thread was created for this historical failure. Allow a manual launch.
        page.route('**/api/local-t3/open', lambda r: r.fulfill(json={}), times=1)
        with page.expect_request('**/api/local-t3/open') as launch:
            drawer.locator('footer .primary').click()
        assert launch.value.post_data_json == {'project_path': r'D:\Workspace\市场部\示例'}
        expect(drawer).not_to_be_visible()
        assert '合成失败' in page.evaluate('window.copied')
        page.evaluate('window.copied = null')
    assert db.fetch_one("SELECT note FROM repair_cases WHERE id='unit'")['note'] == original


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
            page.route('**/api/local-t3/capabilities', lambda r: r.fulfill(json={'can_launch':True, 'cli_available':True}))
            page.goto(url)
            page.locator('.sidebar-nav button').filter(has_text='Python 任务').click()
            page.locator('.center-query input').fill('维护测试')
            page.locator(f'[data-object-key="task:{task}"] .auto-title').click()
            drawer = page.get_by_role('dialog', name='任务详情')
            if index == 0:
                check_switch(page, drawer, task)
                check_version_note(page, drawer, task, run)
                db.execute("UPDATE repair_cases SET state='analyzing',note='' WHERE id='unit'")
                page.locator(f'[data-object-key="task:{task}"] .auto-title').click()
            expect(drawer.locator('.maintenance-switch').get_by_role('status')).to_have_text('维护中')
            footer = drawer.locator('footer.issue-actions')
            expect(footer.locator('.button')).to_have_text(['打开项目', '标记已处理', '重新运行', '去 T3 排错'])
            expect(drawer.locator('.maintenance-switch').get_by_role('button', name='查看原对话标题')).to_be_visible()
            with page.expect_request(f'**/api/local-t3/maintenance/local/{run}') as request:
                footer.get_by_role('button', name='去 T3 排错').click()
            assert request.value.method == 'GET'
            expect(drawer.get_by_label('原对话标题')).to_have_value('自动修复 unit')
            clients.append((page, drawer))
            with page.expect_request(f'**/api/local-t3/maintenance/local/{run}') as check_request:
                drawer.get_by_role('button', name='查看原对话标题').click()
            assert check_request.value.method == 'GET'
            expect(drawer.get_by_label('原对话标题')).to_have_value('自动修复 unit')
            assert page.evaluate('window.copied') is None
        from app.repairs import local_guard
        db.execute("UPDATE repair_cases SET state='verifying' WHERE id='unit'")
        for page, drawer in clients:
            drawer.get_by_role('button', name='查看原对话标题').click()
            expect(drawer.locator('.maintenance-switch').get_by_role('status')).to_have_text('原机验证中')
        db.execute("UPDATE repair_cases SET state='analyzing' WHERE id='unit'")
        db.execute("UPDATE repair_cases SET created=datetime('now','-15 minutes') WHERE id='unit'")
        local_guard.sweep()
        assert db.fetch_one("SELECT state FROM repair_cases WHERE id='unit'")['state'] == 'failed'
        for page, drawer in clients:
            drawer.get_by_role('button', name='查看原对话标题').click()
            detail = drawer.get_by_role('button', name='维护失败，查看详情')
            badge = detail.locator('.run-badge.failed')
            expect(badge).to_have_text('失败')
            expect(drawer.locator('footer .primary')).to_have_text('去 T3 排错')
            expect(badge.locator('svg')).to_be_visible()
            expect(badge).to_have_css('background-color', 'rgb(255, 231, 227)')
            expect(detail).to_have_attribute('title', '15 分钟内未完成维护，请先核对原对话')
            with page.expect_request(f'**/api/local-t3/maintenance/local/{run}') as check_request:
                detail.click()
            assert check_request.value.method == 'GET'
            assert page.evaluate('window.copied') is None
        # Remote viewers have no switch. Their single failure badge stays outside the footer.
        def no_switch(route):
            response = route.fetch()
            activity = response.json()
            activity.pop('maintenance', None)
            activity['failure']['local_repair']['timings'] = [
                dict(label='排队', seconds=12), dict(label='排错', seconds=95), dict(label='重跑', seconds=48)]
            route.fulfill(response=response, json=activity)
        page.route(f'**/api/tasks/{task}/activity', no_switch)
        drawer.get_by_role('button', name='关闭任务详情').click()
        expect(drawer).to_have_count(0)
        page.locator(f'[data-object-key="task:{task}"] .auto-title').click()
        record = drawer.get_by_label('维护记录', exact=True)
        expect(record.locator('.maintenance-timings')).to_have_text('排队 12秒 · 排错 1分35秒 · 重跑 48秒')
        expect(record.get_by_role('button')).to_have_count(1)
        expect(record.get_by_role('button', name='维护失败，查看详情')).to_be_visible()
        expect(drawer.locator('footer .button')).to_have_text(['打开项目', '标记已处理', '重新运行', '去 T3 排错'])
        # Check the successful path with a normal execution row and its real stdout.
        page, drawer = clients[0]
        drawer.get_by_role('button', name='关闭任务详情').click()
        now = db.utc_now()
        with db.transaction() as conn:
            rerun = conn.execute("""INSERT INTO executions(task_id,status,trigger_source,created_at,started_at,
                ended_at,duration_ms,stdout) VALUES(?,'success','maintenance',?,?,?,42000,'新增 2 条')""",
                (task, now, now, now)).lastrowid
            conn.execute("UPDATE repair_cases SET machine='t3:local',state='succeeded',note='' WHERE id='unit'")
            conn.execute("""UPDATE local_t3_runs SET finished=?,binding=json_object('title','维护 12-31｜维护测试'),
                evidence=json_object('kind','local','run',?) WHERE case_id='unit'""", (now, rerun))
        page.reload()
        page.locator('.sidebar-nav button').filter(has_text='Python 任务').click()
        page.locator(f'[data-object-key="task:{task}"] .auto-title').click()
        rows = drawer.locator('.run-row')
        expect(rows.first).to_contain_text('成功')
        expect(rows.first).to_contain_text('42秒 · 重跑调度')
        expect(rows.nth(1)).to_contain_text('失败')
        expect(rows.first.locator('.task-log')).to_contain_text('新增 2 条')
        rows.first.get_by_role('button', name='收起').click()
        rows.first.get_by_role('button', name='查看日志').click()
        expect(rows.first.locator('.task-log')).to_contain_text('新增 2 条')
        drawer.get_by_role('button', name='关闭任务详情').click()
        page.get_by_role('button', name='维护提醒').click()
        notice = page.get_by_role('dialog', name='维护提醒').locator('article')
        expect(notice).to_have_count(1)
        expect(notice.locator('p')).to_have_text('「维护 12-31｜维护测试」重跑成功了，请查收')
        expect(notice.locator('.notice-dot.succeeded')).to_be_visible()
        notice.get_by_role('button', name='查看重跑日志').click()
        expect(page.get_by_role('dialog', name='执行日志')).to_contain_text('新增 2 条')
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
