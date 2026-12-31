"""Run only against an isolated build, using a synthetic, read-only ShadowBot client."""
import secrets
import socket
import threading
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

import uvicorn
from playwright.sync_api import expect, sync_playwright

from test_runtime import app, case, database, seed
from app.services import watch_sync, local_triggers


def check(browser, url, password, client):
    day = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    job = str(uuid4())
    with database.transaction() as conn:
        conn.execute("""INSERT INTO personal_yingdao(owner,credentials,revision)
                         SELECT id,?,'test' FROM users WHERE username='trend-qa'""", (b'synthetic',))
        watch = conn.execute("""INSERT INTO automation_watches(owner,app_uuid,name,project,tables_json,synced_at)
            SELECT id,?,'跨机日报',?,'[]',? FROM users WHERE username='trend-qa'""",
            (str(uuid4()), r'D:\Workspace\渠道部\日报', database.utc_now())).lastrowid
        conn.execute("""UPDATE automation_watches SET plans_json='[{"clock":"07:20","frequency":"每日","machine":"指定机器","schedule_id":"plan","client_id":"robot"}]'
                        WHERE id=?""", (watch,))
        conn.execute("""INSERT INTO automation_jobs(watch_id,job_uuid,triggered,started,ended,state,reason,machine)
            VALUES(?,?,?,?,?,'failed','缺少销售记录','A 号机')""",
            (watch, job, day+'T07:20:01+08:00', day+'T07:20:01+08:00', day+'T07:29:00+08:00'))
    client.logs.return_value = [dict(time='07:25:54', level='错误', text='旧轮报错')]
    context = browser.new_context(timezone_id='Asia/Shanghai', reduced_motion='reduce')
    assert context.request.post(url+'/api/auth/login', data={'username':'trend-qa','password':password}).ok
    page = context.new_page()
    page.route('**/api/local-t3/capabilities', lambda r: r.fulfill(json=dict(can_launch=True)))
    # Keep the drawer open and avoid using the Windows clipboard or launching a real project.
    page.add_init_script("""Object.defineProperty(navigator, 'clipboard', {
        value: { writeText: async text => { window.copiedPrompt = text } }
    })""")
    clicks = []

    def open_project(route):
        clicks.append(route.request.post_data_json)
        route.fulfill(status=409, json={'detail': '模拟项目暂时无法打开'})

    page.route('**/api/local-t3/open', open_project)
    unwanted = []
    page.on('request', lambda req: unwanted.append(req.url) if '/maintenance' in req.url and '/my-automations/' in req.url else None)
    page.set_default_timeout(6000)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(url)
    bell = page.get_by_role('button', name='维护提醒')
    notice = page.locator('.notices-body article').filter(has_text='跨机日报')
    bell.click()
    expect(page.locator('.notices-body')).to_have_text('今日暂无维护提醒')
    expect(notice).to_have_count(0)
    page.keyboard.press('Escape')
    page.locator('.sidebar-nav button').filter(has_text='影刀看板').click()
    page.locator('.auto-title').filter(has_text='跨机日报').click()
    expect(page.locator('dialog .log-msg')).to_have_text(['旧轮报错'])
    expect(page.locator('dialog .meta-card dt')).to_have_text(['调度机器', '关联数据表', '项目目录'])
    expect(page.locator('dialog .meta-card')).not_to_contain_text('同步')
    expect(page.locator('dialog article .run-machine')).to_have_text('A 号机')
    drawer = page.locator('dialog.automation-drawer')
    expect(drawer.locator('.maintenance-switch')).to_have_count(0)
    expect(drawer.get_by_role('switch', name='自动维护')).to_have_count(0)
    expect(drawer.get_by_role('button', name='标记已处理', exact=True)).to_be_visible()
    retry_row = drawer.locator('#today-records .retry-record')
    analysis = drawer.get_by_text('初步分析', exact=True)
    business_error = drawer.locator('.failure-reason strong')
    original_error = business_error.inner_text()
    assert '缺少销售记录' in original_error
    records = drawer.get_by_role('heading', name='今日运行记录')
    expect(analysis).to_be_visible()
    expect(drawer.locator('.failure-reason time')).to_have_count(0)
    assert analysis.bounding_box()['y'] < records.bounding_box()['y']

    def layout(*elements):
        # Read one layout after the resize. Separate calls can straddle the mobile breakpoint.
        return page.evaluate("""async nodes => {
            await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
            return nodes.map(node => node.getBoundingClientRect().toJSON())
        }""", [el.element_handle() for el in elements])

    def check_status(label):
        expect(retry_row.locator('.run-badge')).to_have_text(label)
        expect(retry_row.locator('.run-machine')).to_have_text('指定机器 · 重跑')
        expect(drawer.locator('.retry-summary, .retry-toggle, #retry-progress')).to_have_count(0)
        expect(drawer.get_by_role('switch', name='自动维护')).to_have_count(0)

    debug = drawer.get_by_role('button', name='去 T3 排错')
    project = dict(project_path=r'D:\Workspace\渠道部\日报')
    debug.click()
    expect(debug).to_be_enabled()
    assert clicks == [project]
    assert original_error in page.evaluate('window.copiedPrompt')
    assert '关调度' not in page.evaluate('window.copiedPrompt')
    assert not unwanted
    report = "【日报】任务失败，在【Kuaiche_Report】中第42行：出错：2026-01-02 商品效果报表等待生成超时，已检查 6 次"
    database.execute("UPDATE automation_jobs SET reason=? WHERE job_uuid=?", (report, job))

    refresh = "document.dispatchEvent(new Event('visibilitychange'))"
    page.evaluate(refresh)
    expect(business_error).to_have_text('商品效果报表超时（没找到可下载的新报表）')
    expect(business_error.locator('small')).to_have_count(1)
    expect(drawer.locator('.failure-reason')).not_to_contain_text('2026-01-02')
    for width in (1280, 390, 320):
        page.set_viewport_size({'width': width, 'height': 840})
        assert drawer.evaluate('el => el.scrollWidth <= el.clientWidth')
        title, message = layout(analysis, business_error)
        assert abs(message['y']-title['y']) < 2 and message['x'] > title['right']
        assert message['height'] <= 23
        expand_analysis = drawer.get_by_role('button', name='展开初步分析')
        if width == 320:
            expand_analysis.click()
            assert business_error.bounding_box()['height'] > 23
            drawer.get_by_role('button', name='收起初步分析').press('Enter')
            expect(business_error).to_have_css('white-space', 'nowrap')
        if width == 1280:
            expect(expand_analysis).to_have_count(0)
            assert business_error.evaluate('el => el.scrollWidth <= el.clientWidth')
    page.set_viewport_size({'width': 1280, 'height': 840})
    daily = ("【日报】任务失败，在【JD_Daily_Runner】中第45行：出错："
             "2026-01-03 10 关键词详情:部分数据未入库；16 店铺词下商品:请检查登录和权限")
    database.execute("UPDATE automation_jobs SET reason=? WHERE job_uuid=?", (daily, job))
    database.execute("UPDATE automation_watches SET tables_json=? WHERE id=?",
                     ('["daily_a","daily_b","daily_c","daily_d"]', watch))
    page.evaluate(refresh)
    expect(business_error).to_have_text('关键词详情有数据未入库，店铺词下商品需核对登录和权限', timeout=23000)
    expect(drawer.locator('.failure-reason')).not_to_contain_text('2026-01-03')
    expect(business_error).to_have_attribute('title', daily.split('出错：')[1])
    assert business_error.evaluate('el => el.scrollWidth <= el.clientWidth')
    tables = drawer.locator('.related-tables')
    expand = tables.locator('summary')
    expect(expand).to_have_text('共 4 张表')
    expect(tables.get_by_text('daily_d')).to_be_hidden()
    expand.click()
    expect(tables.get_by_text('daily_d')).to_be_visible()
    expand.press('Enter')
    expect(tables.get_by_text('daily_d')).to_be_hidden()
    page.set_viewport_size({'width': 320, 'height': 840})
    assert drawer.evaluate('el => el.scrollWidth <= el.clientWidth')
    page.set_viewport_size({'width': 1280, 'height': 840})
    database.execute("UPDATE automation_jobs SET reason=? WHERE job_uuid=?", (original_error, job))
    page.evaluate(refresh)
    expect(business_error).to_have_text(original_error, timeout=23000)
    timeline = drawer.get_by_role('button', name='今日运行记录')
    expect(timeline).to_have_attribute('aria-expanded', 'true')
    expect(drawer.locator('.log-msg')).to_be_visible()
    timeline.click()
    expect(drawer.locator('.log-msg')).not_to_be_visible()
    expect(drawer).not_to_contain_text('今日失败')
    timeline.click()
    expect(drawer.locator('.log-msg')).to_have_text(['旧轮报错'])
    # Only the mock endpoint receives these clicks. The original cloud attempt stays failed.
    retry = dict(id=9, runner='cloud_yingdao', machine='指定机器', source='yingdao_cloud', run_key=f'{watch}:{job}', state='failed',
                 created_at=day+'T11:23:30+08:00', reason='指定机器重跑的独立错误')
    saved_retry = []
    submissions = []
    def submit_retry(route):
        if route.request.url.endswith('cloud-yingdao'):
            data = route.request.post_data_json
            assert data['machine'] == '指定机器' and data['client_id'] == 'robot' and data['schedule_id'] == 'plan'
            submissions.append(data)
        saved_retry[:] = [retry.copy()]
        route.fulfill(json=saved_retry[0])
    page.route('**/api/issue-recoveries/cloud-yingdao', submit_retry)
    page.route('**/api/issue-recoveries/local-yingdao', lambda r: r.abort())
    page.route('**/api/issue-recoveries?*', lambda r: r.fulfill(json=dict(items=saved_retry, can_local_rerun=True, can_cloud_rerun=True)))
    rerun = drawer.get_by_role('button', name='重新运行', exact=True)
    rerun.click()
    confirm = drawer.locator('.confirm-rerun')
    expect(confirm.locator('strong')).to_have_text('指定机器')
    expect(confirm).not_to_contain_text('本机')
    expect(confirm).to_contain_text('跨机日报')
    assert not submissions
    page.keyboard.press('Escape')
    expect(rerun).to_be_focused()
    assert not submissions
    timeline.click()
    rerun.click()
    drawer.get_by_role('button', name='确认运行').click()
    expect(drawer.locator('.confirm-rerun')).to_have_count(0)
    check_status('失败')
    expect(retry_row.locator('.run-reason')).to_have_text('指定机器重跑的独立错误')
    expect(retry_row.get_by_role('group', name='重跑记录')).to_be_focused()
    expect(business_error).to_have_text(original_error)
    retry.update(id=10, state='running', reason='', started_at=day+'T11:24:00+08:00')
    rerun.click()
    drawer.get_by_role('button', name='确认运行').click()
    check_status('运行中')
    expect(analysis).to_have_count(0)
    expect(rerun).to_have_count(0)
    page.route('**/api/issue-recoveries/10/stop', submit_retry)
    drawer.get_by_role('button', name='停止重跑', exact=True).click()
    retry.update(state='stopped')
    drawer.get_by_role('button', name='确认停止').click()
    check_status('已停止')
    expect(business_error).to_have_text(original_error)
    login_error = '未确认demo自营店京准通登录态及原生请求客户端，请先执行Chrome登录'
    database.execute("UPDATE automation_jobs SET reason=? WHERE job_uuid=?", (login_error, job))
    page.evaluate(refresh)
    expect(business_error).to_have_text('京准通登录状态未确认', timeout=23000)
    expect(business_error).to_have_attribute('title', login_error)
    retry.update(id=11, state='success', reason='', ended_at=day+'T11:28:16+08:00')
    rerun.click()
    drawer.get_by_role('button', name='确认运行').click()
    check_status('成功')
    expect(rerun).to_be_visible()
    assert [data['previous_id'] for data in submissions] == [0,9,10]
    expect(analysis).to_have_count(0)
    expect(timeline).to_have_attribute('aria-expanded', 'true')
    expect(drawer.locator('article .run-badge')).to_be_visible()
    expect(debug).to_have_count(0)
    expect(retry_row.locator('.run-reason')).to_have_count(0)
    expect(drawer).not_to_contain_text('已重跑成功')
    pages = []

    def retry_logs(route):
        offset = int(route.request.url.split('cursor=')[-1])
        pages.append(offset)
        if offset == 0:
            rows = [dict(time='11:26:27', level='信息', text=f'重跑第{i}行') for i in range(1, 101)]
            route.fulfill(json=dict(logs=rows, more=True, cursor=100))
        else:
            route.fulfill(json=dict(logs=[dict(time='11:28:16', level='信息', text='重跑完成')], more=False))

    page.route('**/api/issue-recoveries/11/logs*', retry_logs)
    source_row = drawer.locator('article')
    retry_row.get_by_role('button', name='查看日志', exact=True).click()
    expect(retry_row.locator('.log-msg')).to_have_count(100)
    expect(retry_row.get_by_text('更多日志')).to_have_count(0)
    assert pages == [0]
    retry_row.locator('.log-box').press('End')
    expect(retry_row.locator('.log-msg')).to_have_count(101)
    expect(retry_row.locator('.log-msg').last).to_have_text('重跑完成')
    retry_row.get_by_role('button', name='收起', exact=True).click()
    assert pages == [0, 100]
    expect(source_row.locator('.run-badge')).to_have_text('失败')
    expect(retry_row.locator('.run-badge')).to_have_text('成功')
    expect(drawer).not_to_contain_text('上次维护失败')
    expect(source_row.locator('.log-msg')).to_have_text(['旧轮报错'])
    source_row.get_by_role('button', name='收起', exact=True).click()
    expect(drawer.get_by_role('button', name='查看日志', exact=True)).to_have_count(2)
    source_row.get_by_role('button', name='查看日志', exact=True).click()
    expect(source_row.locator('.log-msg')).to_have_text(['旧轮报错'])
    # A fresh visit opens the newest accessible retry. The source attempt remains available.
    page.reload()
    page.locator('.sidebar-nav button').filter(has_text='影刀看板').click()
    page.locator('.auto-title').filter(has_text='跨机日报').click()
    expect(retry_row.locator('.log-msg')).to_have_count(100)
    expect(retry_row.get_by_role('button', name='收起', exact=True)).to_be_visible()
    expect(drawer.locator('article .log')).to_have_count(0)
    # Restore the original unhandled issue for the remaining transition checks.
    database.execute("UPDATE automation_jobs SET reason=? WHERE job_uuid=?", (original_error, job))
    saved_retry.clear()
    page.reload()
    page.locator('.sidebar-nav button').filter(has_text='影刀看板').click()
    page.locator('.auto-title').filter(has_text='跨机日报').click()
    expect(debug).to_be_enabled()
    expect(retry_row).to_have_count(0)
    expect(business_error).to_have_text(original_error)
    expect(drawer.locator('article .log-msg')).to_have_text(['旧轮报错'])
    client.logs.return_value = [dict(time='10:04:31', level='信息', text='执行成功，失败0段'), *client.logs.return_value]
    database.execute("""UPDATE automation_jobs SET started=?,ended=?,state='success',reason='',machine='B 号机'
                        WHERE job_uuid=?""", (day+'T09:57:54+08:00', day+'T10:04:34+08:00', job))
    page.evaluate(refresh)
    expect(page.locator('dialog .log-msg')).to_have_text(['执行成功，失败0段'], timeout=23000)
    expect(page.locator('dialog .run-machine')).to_have_text('B 号机')
    expect(page.locator('dialog .meta-card')).to_contain_text('指定机器')
    expect(page.locator('dialog .log-line.is-error')).to_have_count(0)
    expect(analysis).to_have_count(0)
    expect(drawer.locator('.maintenance-switch')).to_have_count(0)
    expect(rerun).to_be_visible()
    expect(drawer.get_by_role('button', name='标记已处理')).to_have_count(0)
    rerun.click()
    expect(confirm.locator('strong')).to_have_text('指定机器')
    expect(confirm).not_to_contain_text('B 号机')
    expect(confirm).not_to_contain_text('发版')
    for width in (1280, 320):
        page.set_viewport_size({'width': width, 'height': 840})
        assert confirm.evaluate('el => el.scrollWidth <= el.clientWidth')
    page.set_viewport_size({'width':1280,'height':840})
    confirm.get_by_role('button',name='取消').click()
    assert len(submissions) == 3
    rerun.click()
    retry.update(id=12,state='running',created_at=day+'T12:11:00+08:00',ended_at=None)
    confirm.get_by_role('button',name='确认运行').click()
    check_status('运行中')
    assert submissions[-1]['attempt'] == day+'T09:57:54+08:00'
    expect(rerun).to_have_count(0)
    assert not unwanted
    page.unroute_all(behavior='wait')
    page.keyboard.press('Escape')
    bell.click()
    expect(page.locator('.notices-dialog')).to_be_visible()
    expect(notice).to_have_count(0)
    assert not errors, errors
    context.close()


def check_personal(browser, url, password):
    # Successful personal runs must remain usable with the previous controller.
    context = browser.new_context(timezone_id='Asia/Shanghai', reduced_motion='reduce')
    assert context.request.post(url+'/api/auth/login', data={'username':'trend-qa','password':password}).ok
    page = context.new_page()
    page.set_default_timeout(6000)
    app, job = str(uuid4()), str(uuid4())
    stamp = datetime.now(timezone(timedelta(hours=8))).isoformat()
    item = dict(id='personal-test', app_uuid=app, origin='personal', tables=[], project='',
                name='不定时_京东自营_示例长名称_退货下退单、预约03', synced_at=stamp,
                plans=[dict(frequency='每日', clock='07:00', enabled=True)],
                latest=dict(job_uuid=job, started=stamp, ended=stamp, state='success'))
    page.route('**/api/my-automations', lambda r:r.fulfill(json=dict(watches=[],personal_available=True)))
    page.route('**/api/my-automations/personal-apps', lambda r:r.fulfill(json=dict(watches=[item])))
    page.route('**/api/my-automations/*/jobs/*/logs*', lambda r:r.fulfill(json=dict(logs=[],more=False)))
    page.route('**/api/issue-recoveries?*', lambda r:r.fulfill(json=dict(items=[],can_local_rerun=True)))
    attempts = []
    def post(route):
        data = route.request.post_data_json
        attempts.append((route.request.url.split('/')[-1], data))
        route.fulfill(json=dict(id=75, source=data['source'],run_key=data['run_key'],runner='local_yingdao',
                                state='running',created_at=stamp))
    page.route('**/api/issue-recoveries/*-yingdao', post)
    page.goto(url)
    page.locator('.sidebar-nav button').filter(has_text='影刀看板').click()
    page.locator('.auto-title').filter(has_text=item['name']).click()
    drawer = page.locator('dialog.automation-drawer')
    rerun = drawer.get_by_role('button',name='重新运行',exact=True)
    rerun.click()
    confirm = drawer.locator('.confirm-rerun')
    expect(confirm.locator('strong')).to_have_text('本机')
    expect(confirm).to_contain_text(item['name'])
    expect(confirm).not_to_contain_text('发版')
    for width in (1300,320):
        page.set_viewport_size({'width':width,'height':800})
        assert confirm.evaluate('el=>el.scrollWidth <= el.clientWidth')
        confirm.screenshot(path=case / f'confirm-{width}.png')
    confirm.get_by_role('button', name='取消').click()
    assert not attempts
    rerun.click()
    confirm.get_by_role('button',name='确认运行').click()
    expect(drawer.locator('#today-records .retry-record .run-badge')).to_have_text('运行中')
    expect(drawer.locator('article .run-machine')).to_have_text('本机')
    expect(drawer.locator('.retry-record .run-machine')).to_have_text('本机重跑')
    expect(drawer.locator('.meta-card dt')).to_have_text(['调度机器', '关联数据表', '项目目录'])
    expect(rerun).to_have_count(0)
    assert len(attempts)==1 and attempts[0][0]=='local-yingdao'
    assert attempts[0][1]['run_key']==app+':'+job and 'machine' not in attempts[0][1]
    context.close()


if __name__ == '__main__':
    password = secrets.token_urlsafe(24)
    seed(password)
    with socket.socket() as sock, patch.object(local_triggers, 'current', return_value=('mock', {})), \
            patch.object(watch_sync, 'connection') as connection:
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
                check(browser, 'http://127.0.0.1:' + str(sock.getsockname()[1]), password, connection.return_value[1])
                check_personal(browser, 'http://127.0.0.1:' + str(sock.getsockname()[1]), password)
                browser.close()
            print('PASS 影刀失败不进维护提醒，看板可查跨机日志与恢复记录')
        finally:
            server.should_exit = True
            thread.join(10)
