"""Headless Edge, isolated controller, no scheduler, external services or real credentials."""
import re
import secrets
import socket
import threading
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import uvicorn
from playwright.sync_api import expect, sync_playwright
from test_runtime import app, case, database, seed
from app.services import failure_reason


def check_prompt(text, project, analysis=None):
    lines = text.splitlines()
    assert '关调度' not in text and '恢复原模式' not in text
    shadowbot = len(lines) > 2 and lines[2].startswith('应用：')
    assert lines[0] == '按 AGENTS.md 修复异常，验证前不发业务通知，通过后发布并补发通知。'
    assert text.count('AGENTS.md') == 1
    assert lines[1] == '目录：' + project
    assert '任务：' not in text
    if shadowbot:
        assert lines.pop(2) == '应用：报表测试'
    if analysis and shadowbot:
        assert lines[2:4] == ['异常：' + analysis, '日志：'] and '模拟日志行' in lines[4]
    elif analysis:
        assert lines[2:] == ['异常：' + analysis], lines[2:]
    else:
        assert lines[2] == '日志：' and len(lines) > 3


def check(browser, url, password):
    now = database.utc_now()
    clock = datetime.now(timezone(timedelta(hours=8))).isoformat()
    fact = "点击日期框后 8 秒内未展开日历"
    result = fact + "（页面卡顿或弹窗遮挡）"
    watch_fact = "推广下载中心未刷出报表"
    with database.transaction() as conn:
        conn.execute("UPDATE tasks SET archived=1")
        owner = conn.execute("SELECT id FROM users WHERE username='trend-qa'").fetchone()[0]
        app_id = conn.execute("INSERT INTO rpa_apps(name,environment_status,created_at,updated_at) VALUES (?,'ready',?,?)",
                              ('日期测试',now,now)).lastrowid
        task = conn.execute("""INSERT INTO tasks(name,app_id,script_path,trigger_type,created_by,enabled,created_at,updated_at)
            VALUES ('日期测试',?,'demo.py','manual',?,1,?,?)""", (app_id,owner,now,now)).lastrowid
        watch = conn.execute("""INSERT INTO automation_watches(owner,app_uuid,name,project,tables_json,synced_at)
            VALUES (?,'test','报表测试','','[]',?)""",(owner,now)).lastrowid
        conn.execute("""INSERT INTO automation_jobs VALUES (?,'test',?,?,?,'failed',?,'QA')""",
                     (watch,clock,clock,clock,'【】任务失败，在【主流程】中第11行：出错：'+watch_fact))
        project = r"D:\Workspace\公共\Project_001"
        conn.execute("UPDATE tasks SET description=? WHERE id=?", ("项目目录　"+project, task))
        conn.execute("UPDATE automation_watches SET project=? WHERE id=?", (project, watch))
        assert not conn.execute("SELECT 1 FROM failure_reasons").fetchone()
    with patch.object(failure_reason.ai_settings,'settings',return_value={'key_configured': True}):
        failure_reason.refresh_settings()
        failed_id = database.execute("""INSERT INTO executions(task_id,status,created_at,started_at,ended_at,stderr,trigger_source)
            VALUES (?,'failed',?,?,?,?,'schedule')""",(task,now,now,now,'[09:12:03] RuntimeError: '+fact))
        # A cancelled retry stays in the timeline but cannot clear the scheduled failure.
        retry_time = database.utc_now()
        database.execute("""INSERT INTO executions(task_id,status,created_at,started_at,ended_at,trigger_source)
            VALUES (?,'cancelled',?,?,?,'manual')""", (task,retry_time,retry_time,retry_time))
        context = browser.new_context(viewport={'width':1440,'height':900})
        assert context.request.post(url+'/api/auth/login',data={'username':'trend-qa','password':password}).ok
        page = context.new_page()
        errors = []
        reads = []
        page.on('request', lambda req: reads.append(req.url) if re.search(
            r'/api/(?:my-automations/[^/]+/jobs/[^/]+/logs|executions/\d+)(?:\?|$)', req.url) else None)
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.route('**/api/my-automations/*/jobs/*/logs*',lambda r:r.fulfill(json=dict(logs=[dict(time=clock, level='error', text='模拟日志行')],more=False)))
        page.route('**/api/my-automations/personal-apps*',lambda r:r.fulfill(json=dict(watches=[])))
        calls = []
        available = False
        maintenance_reads = []
        def fake_t3(route):
            if '/maintenance/' in route.request.url:
                maintenance_reads.append(route.request.url)
                return route.continue_()
            action = route.request.url.rsplit('/', 1)[-1]
            if action == 'capabilities':
                return route.fulfill(json={'can_launch': available, 'cli_available': True})
            calls.append((action, route.request.post_data_json))
            if len(calls) in (2, 5):
                return route.fulfill(status=400, json={'detail': '模拟目录错误'})
            route.fulfill(json={'ok': True, 'workspace_name': '公共'})
        page.route('**/api/local-t3/**', fake_t3)
        page.add_init_script('''Object.defineProperty(navigator, 'clipboard', {value: {writeText: async s => {
          if (window.denyCopy) throw Error('denied')
          window.copied = s
        }}})
        document.execCommand = () => false''')
        # Capture the assigned custom URL without launching a desktop application.
        def capture_navigation(route):
            response = route.fetch()
            route.fulfill(response=response, body=response.text().replace('window.location.href=', 'window.openedUrl='))
        page.route('**/assets/index-*.js', capture_navigation)
        page.goto(url)
        def shot(name):
            page.screenshot(path=case/(name+'.png'),animations='disabled')
        def bar(text):
            line = page.locator('.failure-reason strong')
            expect(line).to_have_text(text,timeout=25000)
            expect(line).to_have_attribute('title', text)
            expect(line).to_be_in_viewport()
            expect(line).to_have_css('overflow-wrap','anywhere')
            expect(page.locator('.reason-pending')).to_have_count(0)
        cloud = page.locator('.entry').filter(has_text='报表测试')
        local = page.locator('.entry').filter(has_text='日期测试')
        expect(cloud.locator('.message')).to_have_text(watch_fact)
        expect(local.locator('.message')).to_have_text(fact)
        expect(local.locator('.message em')).to_have_attribute('title',fact)
        reason = local.locator('.message .fail')
        expect(reason).to_have_css('white-space', 'nowrap')
        expect(local.locator('time')).to_have_css('font-variant-numeric', 'tabular-nums')
        page.set_viewport_size({'width': 320, 'height': 780})
        expect(reason).to_have_css('-webkit-line-clamp', '2')
        page.evaluate('document.fonts.ready')
        assert reason.evaluate("""el => {
            const line = parseFloat(getComputedStyle(el).lineHeight)
            return el.clientHeight > line && el.clientHeight <= 2 * line + 1 &&
                el.scrollWidth <= el.clientWidth + 1 && el.scrollHeight <= el.clientHeight + 1
        }""")
        expect(reason).to_have_text(fact)
        page.set_viewport_size({'width': 1440, 'height': 900})
        copy_open = page.get_by_role('button', name='复制并打开', exact=True)
        def copy_to_codex(drawer, analysis=None):
            href = page.locator(drawer + ' .meta-project-link').get_attribute('href')
            assert href.startswith('codex://new?path=')
            page.evaluate('window.copied = window.openedUrl = null')
            before = len(reads)
            copy_open.click()
            expect(page.locator(drawer)).to_have_count(0)
            assert page.evaluate('window.openedUrl') == href
            check_prompt(page.evaluate('window.copied'), project, analysis)
            assert len(reads) == before + int(not analysis)
        cloud.click()
        bar(watch_fact)
        page.evaluate('window.denyCopy = true')
        copy_open.click()
        check_prompt(page.locator('.ui-dialog textarea').input_value(), project, watch_fact)
        assert not page.evaluate('window.openedUrl')
        page.keyboard.press('Escape')
        page.evaluate('window.denyCopy = false')
        cloud.click()
        bar(watch_fact)
        expect(page.locator('.automation-drawer .log-msg')).to_have_text('模拟日志行')
        copy_to_codex('.automation-drawer', watch_fact)
        local.click()
        expect(page.locator('.task-log .log-error')).to_contain_text(fact)
        copy_to_codex('.task-drawer', fact)
        database.execute("UPDATE tasks SET description='' WHERE id=?", (task,))
        page.reload()
        local.click()
        expect(page.locator('.task-log .log-error')).to_contain_text(fact)
        before = len(reads)
        page.get_by_role('button', name='复制异常', exact=True).click()
        expect(page.get_by_role('button', name='已复制异常', exact=True)).to_be_visible()
        expect(page.locator('.task-drawer .toast strong')).to_have_text('已复制异常')
        assert page.evaluate('window.copied').splitlines() == [
            '按 AGENTS.md 修复异常，验证前不发业务通知，通过后发布并补发通知。', '任务：日期测试', '异常：' + fact]
        assert len(reads) == before and not calls and not page.evaluate('window.openedUrl')
        database.execute("UPDATE tasks SET description=? WHERE id=?", ("项目目录　"+project, task))
        # Use the cloud failure footer as the layout reference. Only the left action differs.
        def footer_geometry(drawer, left):
            footer = drawer.locator('footer.issue-actions')
            expect(footer.locator('.button')).to_have_text([left, '标记已处理', '重新运行', '去 T3 排错'])
            drawer.evaluate("el => Promise.all(el.getAnimations().map(a => a.finished))")
            page.mouse.move(1, 1)
            layout = {}
            for width in [320, 390, 534, 535, 1920]:
                page.set_viewport_size({'width':width, 'height':865})
                boxes = footer.locator('.button').evaluate_all("""els => els.map(el => {
                    const box = el.getBoundingClientRect(), style = getComputedStyle(el)
                    return [box.x, box.y, box.width, box.height, style.color, style.backgroundColor,
                            style.borderColor, style.fontSize, style.borderRadius, el.scrollWidth - el.clientWidth]
                })""")
                assert all(b[0] >= 0 and b[0] + b[2] <= width and b[-1] <= 1 for b in boxes), (width, boxes)
                assert len({b[1] for b in boxes[1:]}) == 1
                layout[width] = boxes
            footer.screenshot(path=case / (left + '.png'), animations='disabled')
            page.set_viewport_size({'width':1440, 'height':900})
            return layout

        available = True
        page.route('**/api/issue-recoveries?*', lambda r: r.fulfill(json=dict(can_local_rerun=True, items=[])))
        page.reload()
        shot('01-home')
        cloud.click()
        bar(watch_fact)
        shot('02-cloud-no-key')
        reference = footer_geometry(page.locator('.automation-drawer'), '取消关注')
        link = page.locator('.automation-drawer .meta-project-link')
        assert link.get_attribute('href').startswith('codex://new?path=')
        link.click()
        success = '已切「公共」频道，请 Ctrl+V'
        expect(page.locator('.automation-drawer .toast strong')).to_have_text(success)
        assert page.evaluate('window.copied') == '先读 AGENTS.md\n目录：' + project
        debug = page.get_by_role('button', name='去 T3 排错', exact=True)
        expect(page.locator('.automation-drawer .log-msg')).to_have_text('模拟日志行')
        before = len(reads)
        debug.click()
        expect(page.locator('.automation-drawer .toast')).to_contain_text('T3 打开失败（指令已复制）：模拟目录错误')
        prompt = page.evaluate('window.copied')
        check_prompt(prompt, project, watch_fact)
        assert len(reads) == before
        page.evaluate('window.denyCopy = true')
        debug.click()
        expect(page.locator('.ui-dialog textarea')).to_have_value(prompt)
        expect(page.locator('.toast').last).to_contain_text('已切「公共」频道，请手动复制')
        page.keyboard.press('Escape')
        page.evaluate('window.denyCopy = false')
        cloud.click()
        debug.click()
        expect(page.locator('.automation-drawer')).to_have_count(0)
        expect(page.locator('.toast strong').last).to_have_text(success)
        local.click()
        expect(page.locator('.task-log .log-error')).to_contain_text(fact)
        bar(fact)
        python = page.locator('.task-drawer')
        buttons = python.locator('footer button')
        expect(python.locator('.run-badge')).to_have_text(['已取消', '失败'])
        expect(python.locator('article.opened .run-badge')).to_have_text('失败')
        expect(buttons).to_have_text(['标记已处理', '重新运行', '去 T3 排错'])
        expect(python.locator('footer .secondary')).to_have_text(['标记已处理', '重新运行'])
        expect(python.locator('footer .primary')).to_have_text('去 T3 排错')
        expect(buttons.nth(1)).to_be_enabled()
        actual = footer_geometry(python, '打开项目')
        for width, boxes in reference.items():
            assert actual[width] == boxes, (width, actual[width], boxes)
        expect(python.locator('footer a svg')).to_have_count(0)
        shot('03-python')
        before = len(reads)
        page.evaluate('window.denyCopy = true')
        debug.click()
        expect(page.locator('.task-drawer .toast')).to_contain_text('T3 打开失败（请手动复制）：模拟目录错误')
        manual = page.get_by_label('手动复制异常信息').input_value()
        check_prompt(manual, project, fact)
        assert len(reads) == before
        page.evaluate('window.denyCopy = false')
        debug.click()
        expect(page.locator('.task-drawer')).to_have_count(0)
        expect(page.locator('.toast strong').last).to_have_text(success)
        assert page.evaluate('window.copied') == manual
        assert calls == [('open', {'project_path': project})] * 6
        local.click()
        bar(fact)
        python_link = page.locator('.task-drawer .meta-project-link')
        page.evaluate('window.denyCopy = true')
        python_link.click()
        expect(page.locator('.task-drawer .toast strong')).to_have_text('已切「公共」频道，路径复制失败')
        page.evaluate('window.denyCopy = false')
        python.locator('footer').get_by_role('link', name='打开项目').click()
        expect(page.locator('.task-drawer .toast strong')).to_have_text(success)
        assert page.evaluate('window.copied') == '先读 AGENTS.md\n目录：' + project
        with patch.object(failure_reason.ai_settings,'model_request',return_value={'choices':[
            {'finish_reason':'stop','message':{'content':'{"reason":"页面卡顿或弹窗遮挡"}'}}]}) as model:
            assert failure_reason.process_next()
            model.assert_called_once()
        bar(result)
        expect(page.locator('.task-log .log-error')).to_contain_text(fact)
        shot('04-async')
        page.get_by_role('button',name='标记已处理',exact=True).click()
        expect(page.get_by_text('今日已处理',exact=True)).to_be_visible()
        expect(page.locator('.failure-reason')).to_have_count(0)
        expect(buttons).to_have_text(['运行任务'])
        expect(python.locator('article.opened .run-badge')).to_have_text('失败')
        shot('05-handled')
        page.keyboard.press('Escape')
        expect(page.locator('.task-drawer')).to_have_count(0)
        page.unroute('**/api/issue-recoveries?*')
        # A local recovery is represented by a read-only fixture, never a rerun action.
        page.route('**/api/issue-recoveries?*', lambda r: r.fulfill(json={'items':[{
            'source':'yingdao_cloud', 'run_key':f'{watch}:test', 'state':'success', 'id':8, 'ended_at':now}]}))
        page.reload()
        page.get_by_role('button',name='最近完成',exact=True).click()
        cloud.click()
        details = page.locator('.automation-drawer')
        expect(details.get_by_role('button', name='今日运行记录')).to_have_attribute('aria-expanded', 'true')
        expect(details.locator('article .log-msg')).to_have_text('模拟日志行')
        expect(details.locator('.retry-summary, #retry-progress')).to_have_count(0)
        expect(details.locator('#today-records .retry-record .run-badge')).to_have_text('成功')
        expect(details.locator('#today-records .retry-record .run-machine')).to_have_text('本机重跑')
        expect(details.locator('#today-records .retry-record .log-access')).to_have_text('请在主控电脑查看日志')
        expect(details.locator('article .run-badge')).to_have_text('失败')
        expect(page.locator('.failure-reason')).to_have_count(0)
        shot('06-recovered')
        page.keyboard.press('Escape')
        expect(page.locator('.automation-drawer')).to_have_count(0)
        repeat = database.utc_now()
        database.execute("""INSERT INTO executions(task_id,status,created_at,started_at,ended_at,stderr)
            VALUES (?,'failed',?,?,?,'Python 退出码 1')""",(task,repeat,repeat,repeat))
        page.reload()
        expect(local.locator('.message')).to_have_text(failure_reason.UNKNOWN)
        local.click()
        expect(page.locator('.reason-pending')).to_have_text('正在补充原因…')
        expect(page.locator('.failure-reason')).to_have_count(0)
        shot('07-empty-pending')
        expect(page.locator('.task-log')).to_contain_text('Python 退出码 1')
        before = len(reads)
        debug.click()
        expect(page.locator('.task-drawer')).to_have_count(0)
        assert len(reads) == before + 1
        prompt = page.evaluate('window.copied')
        check_prompt(prompt, project)
        assert 'Python 退出码 1' in prompt
        page.unroute('**/api/issue-recoveries?*')
        database.execute("UPDATE automation_jobs SET state='success', reason='' WHERE watch_id=?", (watch,))
        # A later successful run and the failed attempt must keep distinct debug actions.
        earlier = (datetime.fromisoformat(clock) - timedelta(seconds=1)).isoformat()
        database.execute("""INSERT INTO automation_jobs VALUES (?,'previous',?,?,?,'failed','','QA')""",
                         (watch, earlier, earlier, earlier))
        requests = []
        def paged_logs(route):
            requests.append(route.request.url)
            early = 'page=2' in route.request.url
            line = dict(time=earlier if '/previous/' in route.request.url else clock, level='错误' if early else '信息',
                        text='等待触发文件下载超时' if early else '正常结束')
            route.fulfill(json=dict(logs=[line], more=not early))
        page.route('**/api/my-automations/*/jobs/*/logs*', paged_logs)
        page.reload()
        page.get_by_role('button',name='最近完成',exact=True).click()
        cloud.click()
        drawer = page.locator('.automation-drawer')
        footer = drawer.locator('footer')
        expect(drawer.locator('.log-line')).to_contain_text('正常结束')
        expect(footer.get_by_text('打开项目')).to_be_visible()
        expect(debug).to_have_count(0)
        drawer.get_by_text('更早日志', exact=True).click()
        expect(drawer.locator('.log-line.is-error')).to_contain_text('等待触发文件下载超时')
        expect(debug).to_have_count(0)
        expect(footer.get_by_text('打开项目')).to_be_visible()
        previous = drawer.locator('article').filter(has=page.locator('.run-badge.failed'))
        previous.get_by_text('查看日志').click()
        previous.get_by_text('更早日志').click()
        expect(previous.locator('.log-line.is-error')).to_contain_text('等待触发文件下载超时')
        expect(drawer.get_by_role('button', name='去 T3 排错')).to_have_count(1)
        expect(footer.get_by_text('打开项目')).to_have_count(0)
        expect(link).to_be_visible()
        footer.get_by_text('去 T3 排错').click()
        expect(drawer).to_have_count(0)
        assert len(requests) == 4 and calls == [('open', {'project_path': project})] * 10
        prompt = page.evaluate('window.copied')
        check_prompt(prompt, project)
        assert '\n异常：' not in prompt
        assert '等待触发文件下载超时' in prompt and '正常结束' not in prompt
        cloud.click()
        expect(drawer.locator('.log-line')).to_contain_text('正常结束')
        previous.get_by_text('查看日志').click()
        previous.get_by_text('更早日志').click()
        expect(previous.locator('.log-line.is-error')).to_contain_text('等待触发文件下载超时')
        drawer.get_by_role('button', name='去 T3 排错').click()
        expect(drawer).to_have_count(0)
        assert len(requests) == 7 and page.evaluate('window.copied') == prompt
        assert calls[-1] == ('open', {'project_path': project})
        available = False
        page.reload()
        local.click()
        expect(page.locator('.task-log')).to_contain_text('Python 退出码 1')
        copy_to_codex('.task-drawer')
        assert 'Python 退出码 1' in page.evaluate('window.copied')
        assert len(calls) == 11

        available = True
        database.execute("DELETE FROM automation_jobs WHERE watch_id=? AND job_uuid='previous'", (watch,))
        database.execute("UPDATE automation_jobs SET state='failed', reason=? WHERE watch_id=?", (watch_fact, watch))
        page.reload()
        page.locator('.sidebar-nav button').filter(has_text='影刀看板').click()
        page.locator('.auto-title').filter(has_text='报表测试').click()
        footer.get_by_role('button', name='标记已处理', exact=True).click()
        expect(drawer.get_by_text('今日已处理', exact=True)).to_be_visible()
        open_project = footer.get_by_role('link', name='打开项目')
        expect(open_project).to_be_visible()
        expect(drawer.get_by_role('button', name='今日运行记录')).to_have_attribute('aria-expanded', 'true')
        expect(drawer.locator('.log-line')).to_contain_text('正常结束')
        drawer.get_by_text('更早日志', exact=True).click()
        expect(drawer.locator('.log-line.is-error')).to_contain_text('等待触发文件下载超时')
        expect(drawer.get_by_text('去 T3 排错')).to_have_count(0)
        expect(footer.get_by_text('去 T3 排错')).to_have_count(0)
        expect(open_project).to_be_visible()
        shot('08-cloud-handled')
        open_project.click()
        expect(drawer.locator('.toast strong')).to_have_text(success)
        assert page.evaluate('window.copied') == '先读 AGENTS.md\n目录：' + project
        drawer.get_by_role('button', name='撤销', exact=True).click()
        expect(footer.get_by_text('去 T3 排错')).to_be_visible()
        expect(open_project).to_have_count(0)
        page.keyboard.press('Escape')
        expect(drawer).to_have_count(0)

        # Open by task name. An expanded older failure may only debug its own run.
        page.locator('.sidebar-nav button').filter(has_text='Python 任务').click()
        row = page.locator(f'tr[data-object-key="task:{task}"]')
        expect(row.locator('.auto-status')).to_contain_text('失败')
        row.locator('.task-detail-link').click()
        expect(python.locator('.task-log')).to_contain_text('Python 退出码 1')
        previous = python.locator('article').last
        previous.get_by_text('查看日志').click()
        expect(previous.locator('.task-log')).to_contain_text(fact)
        expect(buttons).to_have_text(['去 T3 排错'])
        buttons.click()
        expect(python).to_have_count(0)
        assert maintenance_reads[-1].endswith(f'/maintenance/local/{failed_id}')
        check_prompt(page.evaluate('window.copied'), project, result)

        # Intercept the normal Python run endpoint. No job is submitted.
        row.locator('.task-detail-link').click()
        expect(python.locator('.task-log')).to_contain_text('Python 退出码 1')
        run_url = url + f'/api/tasks/{task}/run'
        page.route(run_url, lambda route: route.fulfill(json={'queue_position':1}))
        with page.expect_request(run_url) as submitted:
            python.get_by_role('button', name='重新运行', exact=True).click()
        assert submitted.value.method == 'POST' and submitted.value.post_data_json['request_id']
        expect(python).to_have_count(0)

        success_time = database.utc_now()
        database.execute("""INSERT INTO executions(task_id,status,created_at,started_at,ended_at)
            VALUES (?,'success',?,?,?)""", (task,success_time,success_time,success_time))
        page.reload()
        page.locator('.sidebar-nav button').filter(has_text='Python 任务').click()
        expect(row.locator('.auto-status')).to_contain_text('成功')
        row.locator('.task-detail-link').click()
        expect(buttons).to_have_text(['运行任务'])
        expect(python.locator('article.opened .run-badge')).to_have_text('成功')
        previous.get_by_text('查看日志').click()
        expect(buttons).to_have_text(['去 T3 排错'])
        # A managed historical run must reuse its conversation, even after a success.
        page.route(f'**/api/local-t3/maintenance/local/{failed_id}', lambda route: route.fulfill(
            json={'repair': {'label':'维护中', 'title':'原维护对话'}}))
        count = len(calls)
        buttons.click()
        expect(python.get_by_label('原对话标题')).to_have_value('原维护对话')
        assert len(calls) == count
        previous.get_by_text('收起').click()
        expect(python.get_by_label('原对话标题')).to_have_count(0)
        expect(buttons).to_have_text(['运行任务'])
        assert not errors, errors
        context.close()


if __name__ == '__main__':
    print(case,flush=True)
    password = secrets.token_urlsafe(24)
    seed(password)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        server = uvicorn.Server(uvicorn.Config(app,lifespan='off',log_level='error'))
        thread = threading.Thread(target=lambda: server.run(sockets=[sock]),daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.05)
            assert server.started
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel='msedge',headless=True)
                check(browser, f'http://127.0.0.1:{sock.getsockname()[1]}', password)
                browser.close()
            print('PASS failure states and successful run with paged errors')
        finally:
            server.should_exit = True
            thread.join(10)
