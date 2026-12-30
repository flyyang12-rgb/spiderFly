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

from test_runtime import app, database, seed
from app.services import watch_sync, local_triggers
from app.repairs import cloud_maintenance


def check(browser, url, password, client):
    day = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    job = str(uuid4())
    with database.transaction() as conn:
        conn.execute("""INSERT INTO personal_yingdao(owner,credentials,revision)
                         SELECT id,?,'test' FROM users WHERE username='trend-qa'""", (b'synthetic',))
        watch = conn.execute("""INSERT INTO automation_watches(owner,app_uuid,name,project,tables_json,synced_at)
            SELECT id,?,'跨机日报',?,'[]',? FROM users WHERE username='trend-qa'""",
            (str(uuid4()), r'D:\Workspace\渠道部\日报', database.utc_now())).lastrowid
        conn.execute("""UPDATE automation_watches SET plans_json='[{"clock":"07:20","frequency":"每日","machine":"指定机器"}]'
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
    def open_t3(route):
        clicks.append(route.request.post_data_json)
        route.fulfill(json=dict(opened=True, title='维护 12-30｜跨机日报'))
    page.route(f'**/api/my-automations/{watch}/maintenance/debug', open_t3)
    page.set_default_timeout(6000)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(url)
    bell = page.locator('button').filter(has_text='运行提醒').first
    notice = page.locator('.notices-body article').filter(has_text='跨机日报')
    bell.click()
    expect(notice).to_have_count(1)
    expect(notice).to_contain_text('云触发器 · A 号机')
    notice.get_by_text('标为已读').click()
    expect(notice.get_by_text('已读', exact=True)).to_be_visible()
    page.reload()
    bell.click()
    expect(notice.get_by_text('已读', exact=True)).to_be_visible()
    notice.get_by_text('查看运行日志').click()
    expect(page.locator('dialog .log-msg')).to_have_text(['旧轮报错'])
    expect(page.locator('dialog .meta-card')).to_contain_text('影刀控制台')
    drawer = page.locator('dialog.automation-drawer')
    maintenance = drawer.locator('.maintenance-switch')
    analysis = drawer.get_by_text('初步分析', exact=True)
    business_error = drawer.locator('.failure-reason strong')
    original_error = business_error.inner_text()
    assert '缺少销售记录' in original_error
    heading = maintenance.get_by_text('自动维护', exact=True)
    records = drawer.get_by_role('heading', name='今日运行记录')
    expect(analysis).to_be_visible()
    expect(drawer.locator('.failure-reason time')).to_have_count(0)
    assert analysis.bounding_box()['y'] < heading.bounding_box()['y'] < records.bounding_box()['y']
    assert abs(heading.bounding_box()['x'] - records.bounding_box()['x']) < 1
    style = 'el => {const s=getComputedStyle(el); return [s.color,s.fontSize,s.fontWeight]}'
    assert heading.evaluate(style) == records.evaluate(style)
    switch = page.get_by_role('switch', name='自动维护')

    def layout(*elements):
        # Read one layout after the resize. Separate calls can straddle the mobile breakpoint.
        return page.evaluate("""async nodes => {
            await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
            return nodes.map(node => node.getBoundingClientRect().toJSON())
        }""", [el.element_handle() for el in elements])

    def check_status(label):
        status = maintenance.get_by_role('status')
        expect(status).to_have_text(label, timeout=23000)
        result_button = maintenance.locator('.status-toggle')
        expect(status).to_have_css('background-color', 'rgba(0, 0, 0, 0)')
        expect(status).to_have_css('border-top-width', '0px')
        boxes = layout(heading, switch, result_button, records)
        assert 6 <= boxes[1]['x'] - boxes[0]['right'] <= 12, boxes
        record = boxes.pop()
        centers = [box['y'] + box['height'] / 2 for box in boxes]
        assert max(centers) - min(centers) < 1, boxes
        assert all(a['x'] + a['width'] < b['x'] for a, b in zip(boxes, boxes[1:])), boxes
        assert abs(boxes[-1]['right'] - record['right']) < 1, (boxes, record)

    expect(switch).to_have_attribute('aria-checked', 'false')
    expect(maintenance.get_by_role('status')).to_have_count(0)
    with patch.object(cloud_maintenance, 'prepare', return_value={'synthetic': True}):
        switch.click()
        expect(switch).to_have_attribute('aria-checked', 'true')
        expect(switch).to_have_attribute('title', '自动维护已开启')
        expect(maintenance.locator('.setting')).to_have_text('自动维护')
    assert database.fetch_one('SELECT count(*) n FROM cloud_t3_grants')['n'] == 1
    assert database.fetch_one('SELECT count(*) n FROM repair_cases')['n'] == 0
    switch.click()
    expect(switch).to_have_attribute('aria-checked', 'false')
    assert database.fetch_one('SELECT count(*) n FROM cloud_t3_grants')['n'] == 0
    debug = drawer.get_by_role('button', name='去 T3 排错')
    project = dict(project_path=r'D:\Workspace\渠道部\日报')
    debug.click()
    expect(debug).to_be_enabled()
    assert clicks == [project]
    assert original_error in page.evaluate('window.copiedPrompt')
    # Refresh the analysis and maintenance status independently without reloading the page.
    result = dict(label='T3 排错中', busy=True, has_thread=True)

    report = "【日报】任务失败，在【Kuaiche_Report】中第42行：出错：2026-01-02 商品效果报表等待生成超时，已检查 6 次"
    database.execute("UPDATE automation_jobs SET reason=? WHERE job_uuid=?", (report, job))

    def show_result(route):
        response = route.fetch()
        payload = response.json()
        if 'watches' in payload:
            payload['watches'][0]['latest']['maintenance'] = result
        else:
            payload['runs'][0]['maintenance'] = result
        route.fulfill(response=response, json=payload)

    page.route('**/api/my-automations', show_result)
    page.route(f'**/api/my-automations/{watch}/history?*', show_result)
    refresh = "document.dispatchEvent(new Event('visibilitychange'))"
    page.evaluate(refresh)
    check_status('维护中')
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
    expect(maintenance.locator('.maintenance-detail')).to_have_count(0)
    maintenance.get_by_role('button', name='维护中，查看进度').click()
    expect(maintenance).to_contain_text('正在排查报错原因')
    expect(debug).to_have_count(1)
    debug.click()
    expect(debug).to_be_enabled()
    reopen = dict(job=job, started=day+'T07:20:01+08:00', revision=1, open_only=True)
    assert clicks == [project, reopen]
    expect(maintenance).not_to_contain_text('T3 排错中')
    expect(drawer.get_by_text('重新运行', exact=True)).to_have_count(0)
    result = dict(label='需核对原对话', note='未收到可靠的发送回执，请核对原对话，勿重复发送', busy=True)
    page.evaluate(refresh)
    expect(maintenance).to_contain_text('请核对原对话', timeout=23000)
    expect(timeline).to_have_attribute('aria-expanded', 'false')
    timeline.click()
    expect(drawer.locator('.log-msg')).to_be_visible()
    expect(business_error).to_have_text(original_error)
    expect(drawer.locator('.failure-reason')).to_have_count(1)
    expect(maintenance.get_by_role('status')).to_have_count(0)
    expect(drawer.get_by_text('重新运行', exact=True)).to_have_count(0)
    note = '远程排查中断，未完成验证。'
    result = {'label': '失败', 'title': '维护 12-30｜跨机日报', 'note': note, 'has_thread': True}
    page.evaluate(refresh)
    check_status('维护失败')
    expect(business_error).to_have_text(original_error)
    details = maintenance.get_by_role('button', name='维护失败原因')
    expect(details).to_have_attribute('title', '本次维护失败，查看原因')
    expect(switch).to_have_attribute('title', '自动维护已关闭')
    maintenance.locator('.setting').click()  # Middle gap between the switch and the result.
    expect(details).to_have_attribute('aria-expanded', 'false')
    expect(drawer.get_by_text(note, exact=True)).to_have_count(0)
    details.click()
    expect(details).to_have_attribute('aria-expanded', 'true')
    expect(maintenance.get_by_text(note, exact=True)).to_be_visible()
    expect(switch).to_have_attribute('aria-checked', 'false')
    assert database.fetch_one('SELECT count(*) n FROM cloud_t3_grants')['n'] == 0
    expect(business_error).to_have_attribute('title', original_error)
    details.press('Enter')
    expect(maintenance.get_by_text(note, exact=True)).to_have_count(0)
    details.click()
    debug.click()
    expect(debug).to_be_enabled()
    assert clicks == [project, reopen, project]
    expect(analysis).to_be_visible()
    expect(drawer.locator('.failure-reason')).to_have_count(1)
    expect(drawer.locator('.maintenance-card')).to_have_count(0)
    expect(maintenance.get_by_role('status')).to_have_css('color', 'rgb(195, 55, 46)')
    expect(maintenance).not_to_contain_text('核对原对话')
    expect(drawer).not_to_contain_text('复制 T3 对话标题')
    expect(drawer.locator('.log-msg')).to_have_text(['旧轮报错'])
    # Only the mock endpoint receives these clicks. The original cloud attempt stays failed.
    retry = dict(id=9, source='yingdao_cloud', run_key=f'{watch}:{job}', state='failed',
                 created_at=day+'T11:23:30+08:00', reason='本机重跑的独立错误')
    saved_retry = []
    def submit_retry(route):
        saved_retry[:] = [retry.copy()]
        route.fulfill(json=saved_retry[0])
    page.route('**/api/issue-recoveries/local-yingdao', submit_retry)
    page.route('**/api/issue-recoveries?*', lambda r: r.fulfill(json=dict(items=saved_retry, can_local_rerun=True)))
    rerun = drawer.get_by_role('button', name='重新运行', exact=True)
    rerun.click()
    drawer.get_by_role('button', name='确认在本机运行').click()
    expect(drawer.locator('.confirm-rerun')).to_have_count(0)
    progress = drawer.get_by_role('region', name='本机重跑进展')
    check_status('维护失败')
    expect(progress).to_have_count(0)
    details.click()
    expect(progress).to_contain_text('本机重跑的独立错误')
    expect(business_error).to_have_text(original_error)
    retry.update(id=10, state='running', reason='', started_at=day+'T11:24:00+08:00')
    rerun.click()
    drawer.get_by_role('button', name='确认在本机运行').click()
    check_status('维护中')
    expect(analysis).to_have_count(0)
    expect(rerun).to_have_count(0)
    maintenance.get_by_role('button', name='维护中，查看进度').click()
    expect(progress).to_contain_text('正在本机重跑')
    page.route('**/api/issue-recoveries/10/stop', submit_retry)
    drawer.get_by_role('button', name='停止重跑', exact=True).click()
    retry.update(state='stopped')
    drawer.get_by_role('button', name='确认停止重跑').click()
    expect(progress).to_contain_text('已停止')
    expect(business_error).to_have_text(original_error)
    login_error = '未确认demo自营店京准通登录态及原生请求客户端，请先执行Chrome登录'
    database.execute("UPDATE automation_jobs SET reason=? WHERE job_uuid=?", (login_error, job))
    page.evaluate(refresh)
    expect(business_error).to_have_text('京准通登录状态未确认', timeout=23000)
    expect(business_error).to_have_attribute('title', login_error)
    retry.update(id=11, state='success', reason='', ended_at=day+'T11:28:16+08:00')
    rerun.click()
    drawer.get_by_role('button', name='确认在本机运行').click()
    check_status('维护成功')
    expect(progress).to_have_count(0)
    expect(analysis).to_have_count(0)
    expect(maintenance).not_to_contain_text('维护失败')
    expect(switch).to_have_attribute('aria-checked', 'false')
    expect(timeline).to_have_attribute('aria-expanded', 'true')
    expect(drawer.locator('article .run-badge')).to_be_visible()
    expect(debug).to_have_count(0)
    summary = maintenance.get_by_role('button', name='维护成功，查看摘要')
    summary.press('Enter')
    expect(progress.locator('dd')).to_have_text(['京准通登录状态未确认', '本机重跑', '运行成功'])
    expect(progress).not_to_contain_text('原生请求客户端')
    expect(progress).not_to_contain_text('已发布')
    expect(progress).not_to_contain_text('已发送')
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
    expect(progress.locator('dt')).to_have_text(['原因', '处理', '验证'])
    expect(progress.locator('button, a')).to_have_count(0)
    summary.click()
    retry_row = drawer.locator('.retry-record')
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
    expect(drawer).not_to_contain_text(note)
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
    expect(drawer).not_to_contain_text(note)
    expect(drawer.locator('article .log')).to_have_count(0)
    # Restore the original unhandled issue for the remaining transition checks.
    database.execute("UPDATE automation_jobs SET reason=? WHERE job_uuid=?", (original_error, job))
    saved_retry.clear()
    page.reload()
    bell.click()
    notice.get_by_text('查看运行日志').click()
    check_status('维护失败')
    result = dict(label='需人工处理', note='请完成验证', has_thread=True, busy=False)
    page.evaluate(refresh)
    expect(maintenance).to_contain_text('请完成验证', timeout=23000)
    expect(maintenance).not_to_contain_text(note)
    expect(business_error).to_have_text(original_error)
    expect(maintenance.get_by_role('status')).to_have_count(0)
    debug.click()
    expect(debug).to_be_enabled()
    assert clicks == [project, reopen, project, project]
    result = dict(label='维护成功', original=job, summary=dict(
        cause='日期重置', fix='先选商品', verification='783 条已核对，v9 已发布', elapsed='23 分钟'))
    page.evaluate(refresh)
    check_status('维护成功')
    expect(analysis).to_have_count(0)
    expect(debug).to_have_count(0)
    expect(timeline).to_have_attribute('aria-expanded', 'true')
    expect(drawer.locator('.hint')).to_have_count(0)
    summary.click()
    expect(maintenance).to_contain_text('783 条已核对')
    expect(drawer.get_by_text('783 条已核对，v9 已发布', exact=True)).to_have_count(1)
    expect(drawer.locator('.log-msg')).to_have_text(['旧轮报错'])
    expect(drawer.locator('article .run-badge')).to_have_text('失败')
    result = None
    client.logs.return_value = [dict(time='10:04:31', level='信息', text='执行成功，失败0段'), *client.logs.return_value]
    database.execute("""UPDATE automation_jobs SET started=?,ended=?,state='success',reason='',machine='B 号机'
                        WHERE job_uuid=?""", (day+'T09:57:54+08:00', day+'T10:04:34+08:00', job))
    page.evaluate(refresh)
    expect(page.locator('dialog .log-msg')).to_have_text(['执行成功，失败0段'], timeout=23000)
    expect(page.locator('dialog .run-machine')).to_have_text('B 号机')
    expect(page.locator('dialog .meta-card')).to_contain_text('指定机器')
    expect(page.locator('dialog .log-line.is-error')).to_have_count(0)
    expect(analysis).to_have_count(0)
    expect(maintenance.get_by_role('status')).to_have_count(0)
    expect(drawer).not_to_contain_text('维护成功')
    result = dict(label='维护成功', original=job, summary=dict(
        cause='日期取值错误', fix='修正日期匹配', verification='4 家店铺全部通过', elapsed='4 分 12 秒'))
    client.logs.return_value.insert(0, dict(time='10:04:33', level='信息', text='核验已完成'))
    page.evaluate(refresh)
    article = drawer.locator('article').first
    check_status('维护成功')
    summary.click()
    expect(maintenance.get_by_text('4 家店铺全部通过', exact=True)).to_be_visible(timeout=23000)
    expect(drawer.get_by_text('维护成功', exact=True)).to_have_count(1)
    expect(analysis).to_have_count(0)
    expect(maintenance.locator('.detail-rows dt')).to_have_text(['原因', '处理', '验证'])
    expect(maintenance).not_to_contain_text('4 分 12 秒')
    for content in ('日期取值错误', '修正日期匹配'):
        expect(maintenance).to_contain_text(content)
        expect(article).not_to_contain_text(content)
    expect(article.locator('.log-msg')).to_have_text(['执行成功，失败0段', '核验已完成'])
    expect(article.locator('.log-box')).not_to_contain_text('维护成功')
    assert maintenance.bounding_box()['y'] < article.locator('.log-box').bounding_box()['y']
    for width in (390, 320):
        page.set_viewport_size({'width': width, 'height': 800})
        check_status('维护成功')
        assert drawer.evaluate('el => el.scrollWidth <= el.clientWidth')
    page.unroute_all(behavior='wait')
    page.keyboard.press('Escape')
    bell.click()
    expect(page.locator('.notices-dialog')).to_be_visible()
    expect(notice).to_have_count(0)
    assert not errors, errors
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
                browser.close()
            print('PASS 影刀跨机运行提醒、已读、日志与恢复')
        finally:
            server.should_exit = True
            thread.join(10)
