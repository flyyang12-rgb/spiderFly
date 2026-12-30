"""Exercise the daily workspace against an isolated controller, with synthetic desktop sources."""
import json
import secrets
import socket
import threading
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import uvicorn
from playwright.sync_api import expect, sync_playwright
from test_runtime import app, case, database, seed


def check_unsent_inputs(page, password):
    """Keep input per thread and per login. No model or real AI conversation is used."""
    threads = [dict(id=n, title=f'演示{n}', messages=[dict(id=n, role='user', content=f'对话{n}')],
                    turns=[], drafts=[]) for n in (1, 2)]
    page.route('**/api/ai/settings', lambda r: r.fulfill(json={'key_configured': True}))
    page.route('**/api/ai/threads', lambda r: r.fulfill(json=threads))
    # Exercise the standalone composer with a synthetic notice unbound to any task.
    notice = dict(id=1, task_id=None, task_name='模拟任务', status='review', ended_at=database.utc_now())
    page.route('**/api/maintenance/notices', lambda r: r.fulfill(json=dict(items=[notice], unread_count=1)))

    def open_assistant():
        page.get_by_role('button', name='运行提醒').first.click()
        click('查看维护记录')
    page.route('**/api/ai/threads/*', lambda r: r.fulfill(json=threads[int(r.request.url.split('/')[-1])-1]))
    sent = []
    page.route('**/api/ai/threads/*/messages', lambda route: sent.append(route))

    def click(label):
        page.get_by_role('button', name=label, exact=True).click()

    def switch(n):
        click('切换对话')
        page.locator('.thread-option').nth(n-1).click()
        expect(page.locator('.ai-user-content')).to_have_text(f'对话{n}')
        expect(box).to_be_focused()

    page.set_viewport_size({'width':1366, 'height':768})
    click('Python 任务')
    open_assistant()
    box = page.get_by_label('任务需求', exact=True)
    expect(box).to_be_enabled()
    box.fill('第一条未发送')
    switch(2)
    expect(box).to_have_value('')
    expect(page.locator('.ai-send')).to_be_disabled()
    box.fill('第二条未发送')
    switch(1)
    expect(box).to_have_value('第一条未发送')
    page.keyboard.press('Escape')
    expect(page.locator('.ai-dialog')).to_have_count(0)
    open_assistant()
    expect(box).to_have_value('第一条未发送')
    switch(2)
    expect(box).to_have_value('第二条未发送')
    assert not sent
    with page.expect_request('**/api/ai/threads/2/messages'):
        page.locator('.ai-send').click()
    assert sent[0].request.post_data_json['content'] == '第二条未发送'
    box.fill('发送期间新输入')
    sent[0].fulfill(json={})
    expect(page.locator('.thread-trigger')).to_be_enabled()
    expect(box).to_have_value('发送期间新输入')
    switch(1)
    expect(box).to_have_value('第一条未发送')
    click('关闭 AI 助手')
    click('退出登录')
    page.locator('[autocomplete=username]').fill('trend-qa')
    page.locator('[autocomplete=current-password]').fill(password)
    click('登录')
    click('Python 任务')
    open_assistant()
    expect(box).to_be_enabled()
    expect(box).to_have_value('')
    switch(2)
    expect(box).to_have_value('')


def check(browser, url, password):
    day = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    stamp = lambda clock: day + 'T' + clock + ':00+08:00'
    morning = datetime.fromisoformat(stamp('07:00'))
    tomorrow = (morning + timedelta(days=1)).isoformat()
    name = '每日_示例商城_商品评价采集入库'
    note = '项目目录　D:\\业务\\Project_15_示例商品评价\n关联数据　demo.public.sample_product_reviews\n定时计划　每天7点采集昨日商品评价'
    with database.connection() as conn:
        conn.execute("UPDATE users SET display_name='系统管理员' WHERE username='trend-qa'")
        conn.execute("UPDATE tasks SET archived=1")
        for index, (task_name, clock, status) in enumerate([
            (name, '07:00', 'success'), ('每日_仓储部_库存日报同步','08:00','failed'),
            ('每日_财务部_结算明细采集','08:30','success'),('每周_运营部_店铺销售周报','10:00','timeout'),
            ('每日_售后部_退款明细同步','14:00',None)]):
            config = {'time':clock}
            if index == 3:
                config['weekdays'] = [1]
            description = note if not index else '项目目录　Project_08_库存同步\n入库表　stock_daily'
            next_run = tomorrow if index == 0 else None
            if not status:
                next_run = stamp(clock)
            task = conn.execute("""INSERT INTO tasks(name, description,script_path,trigger_type,trigger_config,
                enabled,next_run_at,created_at,updated_at) VALUES (?,?, 'demo.py',?,?,1,?,?,?)""",
                (task_name,description,'weekly' if index == 3 else 'daily',json.dumps(config),
                 next_run, stamp('01:00'), stamp('01:00'))).lastrowid
            if index == 0:
                program = conn.execute("""INSERT INTO rpa_apps(name,script_filename,environment_status,created_at,updated_at)
                    VALUES (?, 'reviews.py', 'ready', ?, ?)""", (name, stamp('01:00'), stamp('01:00'))).lastrowid
                conn.execute("""UPDATE tasks SET app_id=?,app_name=?,created_by=(SELECT id FROM users WHERE username='trend-qa')
                    WHERE id=?""", (program, name, task))
                yesterday = (morning - timedelta(days=1)).isoformat()
                conn.execute("""INSERT INTO executions(task_id,status,trigger_source,created_at,started_at,ended_at,
                    duration_ms,error_message) VALUES (?,'failed','schedule',?,?,?,3200,'昨日示例异常')""",
                    (task,yesterday,yesterday,yesterday))
            if status:
                conn.execute("""INSERT INTO executions(task_id,status,trigger_source,created_at,started_at,ended_at,duration_ms,
                    error_message,stdout) VALUES (?,?,'schedule',?,?,?,?,?,?)""",
                    (task,status,stamp(clock),stamp(clock),stamp(clock),1200,
                     {'failed':'库存数据源连接超时','timeout':'超过 10 分钟，任务已停止'}.get(status,''),'开始执行\n采集数据'))
    context = browser.new_context(viewport={'width':1560,'height':900},timezone_id='America/New_York')
    assert context.request.post(url+'/api/auth/login',data={'username':'trend-qa','password':password}).ok
    page = context.new_page()
    page.set_default_timeout(5000)
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('console', lambda msg: errors.append(msg.text) if msg.type == 'error' else None)
    page.clock.install(time=datetime.fromisoformat(stamp('10:30')))
    watches = []
    for i,(title,clock,state) in enumerate([('每日_示例商城_销售额汇总','07:20','success'),
            ('每日_渠道部_平台账单下载','10:02','failed'), ('每日_市场部_店铺备货通知','16:30',None),
            ('每日_运营部_工作周报整理','17:00',None)]):
        run = dict(job_uuid='job'+str(i),started=stamp(clock),state=state,
                   reason='平台登录已过期，账单未下载' if state=='failed' else '') if state else None
        watches.append(dict(id=i+1,origin='cloud',name=title,project='D:\\项目\\Project_00'+str(i)+'_'+title,tables=[],
            synced_at=stamp('10:28'),latest=run,failures=int(state=='failed'),
            plans=[dict(name=title,frequency='每日',clock=clock,enabled=True,machine='指定机器',schedule_id='plan',client_id='robot')]))
    page.route('**/api/task-versions/tasks/*',lambda r:r.fulfill(json=dict(active_version_id=1,
        versions=[dict(id=1,sequence=1,requirements='')],updates=[])))
    page.route('**/api/my-automations/apps',lambda r:r.fulfill(json=[]))
    page.route('**/api/my-automations',lambda r:r.fulfill(json=dict(watches=watches,connected=True)))
    page.route('**/api/my-automations/*/history*',lambda r:r.fulfill(json=dict(runs=[watches[1]['latest'],
        dict(job_uuid='previous',started='2000-12-01T16:00:00Z',state='failed')],more=False)))
    page.route('**/api/my-automations/*/jobs/*/logs*',lambda r:r.fulfill(json=dict(logs=[
        dict(time=day+' 10:02:55',text='平台登录已过期',level='错误'),
        dict(time=day+' 10:02:00',text='开始执行',level='信息'),
        dict(time='2000-12-01 10:02:00',text='旧日志',level='信息')],more=False)))
    def click(text):
        page.get_by_role('button',name=text,exact=True).click()
    def shot(key):
        page.evaluate('document.fonts.ready')
        page.screenshot(path=case/(key+'.png'),animations='disabled')
    page.goto(url)
    expect(page.locator('.figure strong')).to_have_text(['9','3','3','3'])
    expect(page.locator('.partial')).to_have_count(0)
    expect(page.locator('.issue-count')).to_have_count(2)
    expect(page.locator('.queue-overview')).to_have_count(0)
    expect(page.locator('.part').first.locator('.entry time')).to_have_text(['08:00','10:00'])
    expect(page.locator('.pager')).to_have_count(0)
    expect(page.locator('.point small')).to_have_text(['Python · 每天', '影刀 · 每日', '影刀 · 每日'])
    shot('home')
    click('最近完成')
    expect(page.locator('.entry')).to_have_count(3)
    expect(page.locator('.part').first.locator('.entry time')).to_have_text(['07:00','08:30'])
    shot('done')
    click('待处理')
    page.set_viewport_size({'width':1366,'height':768})
    source = page.locator('.entry').filter(has_text='库存日报')
    source.click()
    expect(page.locator('.task-log')).to_contain_text('采集数据')
    expect(page.locator('.task-drawer .meta-card dd:first-of-type')).to_contain_text('主控部署机')
    assert page.locator('.task-drawer .meta-card dd:first-of-type').inner_text().count('主控') == 1
    expect(page.locator('.task-title')).to_be_in_viewport(ratio=1)
    expect(page.locator('.task-log .log-error')).to_be_in_viewport(ratio=1)
    expect(page.locator('.task-log .log-error')).to_have_text('库存数据源连接超时')
    shot('pydetail')
    page.keyboard.press('Escape')
    expect(page.locator('.task-drawer')).to_have_count(0)
    expect(page.locator('h1')).to_have_text('工作台')
    expect(source).to_be_focused()
    page.set_viewport_size({'width':375,'height':812})
    source.click()
    expect(page.locator('.task-log .log-error')).to_be_in_viewport(ratio=1)
    click('关闭任务详情')
    expect(source).to_be_focused()
    page.set_viewport_size({'width':1560,'height':900})
    expect(page.locator('.center-count')).to_have_count(0)
    shot('python')
    page.locator('#tasks-issues').click()
    expect(page.locator('tr[data-object-key]')).to_have_count(2)
    click('全部周期')
    page.get_by_placeholder('搜任务名、表名或 Ego').fill('sample_product_reviews')
    expect(page.locator('tr[data-object-key]')).to_have_count(1)
    expect(page.locator('.center-count')).to_have_text('匹配 1 项')
    click('更多')
    expect(page.locator('.plan-expanded')).to_contain_text('负责人')
    expect(page.locator('.plan-expanded')).not_to_contain_text('sample_product_reviews')
    click('收起')
    page.locator('.task-detail-link').click()
    drawer = page.locator('.task-drawer')
    expect(drawer.locator('.meta-card dt')).to_have_text(['执行电脑', 'Ego 账号', '执行程序', '负责人', '关联数据表', '项目目录'])
    expect(drawer.locator('.meta-card dd').nth(0)).to_contain_text('主控部署机')
    expect(drawer.locator('.meta-card dd').nth(2)).to_have_text('reviews.py')
    expect(drawer.locator('.meta-card dd').nth(4)).to_have_text('sample_product_reviews')
    expect(drawer.locator('.meta-card dd').nth(5)).to_have_text('Project_15_示例商品评价')
    expect(drawer.locator('.meta-card')).not_to_contain_text('D:\\')
    expect(drawer.locator('.meta-card')).not_to_contain_text('demo.public.')
    expect(drawer.locator('.run-row')).to_have_count(1)
    expect(drawer).not_to_contain_text('昨日示例异常')
    drawer.screenshot(path=case/'task-summary.png', animations='disabled')
    for phrase in ('主控部署机', 'sample_product_reviews', 'Project_15_示例商品评价'):
        assert drawer.inner_text().count(phrase) == 1, phrase
    click('最近记录')
    expect(drawer.locator('.run-row')).to_have_count(2)
    drawer.locator('.run-row').last.get_by_role('button', name='查看日志').click()
    expect(drawer.locator('.task-log .log-error')).to_contain_text('昨日示例异常')
    click('返回今日')
    expect(drawer.locator('.run-row')).to_have_count(1)
    expect(drawer.locator('.task-log .log-error')).to_have_count(0)
    click('编辑任务')
    expect(page.get_by_label('项目目录',exact=True)).to_have_value('D:\\业务\\Project_15_示例商品评价')
    expect(page.locator('#editing-tables')).to_have_value('sample_product_reviews')
    shot('edit')
    click('取消')
    click('工作台')
    page.locator('.entry').filter(has_text='账单').click()
    expect(page.locator('.automation-drawer article')).to_have_count(1)
    expect(page.locator('.automation-drawer .log-box')).to_contain_text('开始执行')
    text = page.locator('.automation-drawer .log-box').inner_text()
    assert '旧日志' not in text and text.index('开始执行') < text.index('平台登录')
    shot('autodetail')
    click('重新运行')
    expect(page.locator('.confirm-rerun')).to_contain_text(watches[1]['name'])
    expect(page.locator('.confirm-rerun')).to_contain_text('指定机器')
    expect(page.get_by_role('button',name='确认运行')).to_be_enabled()
    page.keyboard.press('Escape')
    expect(page.get_by_role('button',name='重新运行')).to_be_focused()
    expect(page.locator('.automation-drawer')).to_be_visible()
    page.keyboard.press('Escape')
    expect(page.locator('.entry').filter(has_text='账单')).to_be_focused()
    expect(page.locator('h1')).to_have_text('工作台')
    page.locator('.entry').filter(has_text='账单').click()
    click('编辑关注')
    expect(page.locator('#watch-path')).to_have_value(watches[1]['project'])
    shot('autoedit')
    click('取消')
    shot('auto')
    page.locator('#local-automations-issues').click()
    expect(page.locator('.auto-row')).to_have_count(1)
    click('工作台')
    click('新增关注')
    expect(page.locator('#watch-edit')).to_be_visible()
    click('取消')
    click('工作台')
    click('新建任务')
    expect(page.get_by_role('dialog',name='新建任务')).to_be_visible()
    click('取消')
    for width in (1366, 1024, 390, 320):
        page.set_viewport_size({'width':width,'height':900})
        for label,key in [('工作台','home'),('Python 任务','tasks'),('影刀看板','auto')]:
            click(label)
            page.wait_for_timeout(160)
            if width in (1366,390): shot(key+str(width))
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth+1'), (width,label)

    # More than four completed programs, with an odd count in the first group.
    with database.connection() as conn:
        for i in range(9):
            start = stamp('09:' + str(10 + i * 5))
            title = ['库存对账','费用明细同步','门店日报','渠道订单采集','退货查询','运费核算','销量汇总','补货明细','售后订单同步'][i]
            task = conn.execute("""INSERT INTO tasks(name, description, script_path, trigger_type, enabled,
                created_at, updated_at) VALUES (?, ?, 'demo.py', 'manual', 1, ?, ?)""",
                ('每日_运营部_' + title,'入库表　operations_' + str(i),start,start)).lastrowid
            conn.execute("""INSERT INTO executions(task_id,status,trigger_source,created_at,started_at,ended_at,
                duration_ms,stdout) VALUES (?,'success','manual',?,?,?,1200,'采集完成')""", (task,start,start,start))
    for i, title in enumerate(['商品清单','店铺数据','销售明细','退款记录','平台余额','订单汇总','库存核对']):
        clock = '10:' + str(10 + i * 3)
        watches.append(dict(watches[0],id=10+i, name='每日_渠道部_'+title,
            latest=dict(job_uuid='complete'+str(i),started=stamp(clock),state='success'),
            plans=[dict(name=title,frequency='每日',clock=clock,enabled=True,machine='指定机器',schedule_id='plan',client_id='robot')]))
    page.set_viewport_size({'width':1560,'height':900})
    click('工作台')
    click('刷新')
    expect(page.locator('.figure strong')).to_have_text(['25','19','3','3'])
    click('最近完成')
    python, auto = page.locator('.part').first, page.locator('.part').last
    expect(page.locator('.entry')).to_have_count(4)
    expect(python.locator('.entry time')).to_have_text(['09:45','09:50'])
    expect(auto.locator('.entry time')).to_have_text(['10:25','10:28'])
    expect(python.locator('.pager span')).to_have_text('6 / 6')
    expect(page.get_by_role('button',name='Python 任务下一页')).to_be_disabled()
    page.mouse.move(0,0)
    shot('many')
    panel = page.locator('.activity')
    panel.screenshot(path=case/'activity.png', animations='disabled')
    height = panel.bounding_box()['height']
    click('Python 任务上一页')
    expect(python.locator('.entry time')).to_have_text(['09:35','09:40'])
    click('刷新')
    expect(python.locator('.pager span')).to_have_text('5 / 6')
    expect(auto.locator('.entry time')).to_have_text(['10:25','10:28'])
    for _ in range(4): click('Python 任务上一页')
    expect(python.locator('.entry time')).to_have_text(['07:00'])
    expect(page.get_by_role('button',name='Python 任务上一页')).to_be_disabled()
    assert panel.bounding_box()['height'] == height
    click('影刀看板上一页')
    expect(auto.locator('.entry time')).to_have_text(['10:19','10:22'])
    click('待处理')
    expect(page.locator('.pager')).to_have_count(0)
    click('最近完成')
    expect(python.locator('.pager span')).to_have_text('6 / 6')
    for width in (390,320):
        page.set_viewport_size({'width':width,'height':900})
        assert page.locator('.source').evaluate_all("""els=>els.every(el =>
            el.querySelector('.source-link span').getBoundingClientRect().right <=
            el.querySelector('.pager').getBoundingClientRect().left)""")
        click('Python 任务上一页')
        click('Python 任务下一页')
        if width == 390: shot('many-mobile')
    click('Python 任务上一页')
    page_before = python.locator('.pager span').inner_text()
    python.locator('.entry').first.click()
    expect(page.locator('.task-log')).to_contain_text('采集完成')
    page.keyboard.press('Escape')
    expect(python.locator('.entry').first).to_be_focused()
    expect(python.locator('.pager span')).to_have_text(page_before)
    expect(page.locator('.toggle .on')).to_have_text('最近完成')
    database.execute("UPDATE executions SET status='running', ended_at=NULL WHERE error_message='库存数据源连接超时'")
    click('刷新')
    expect(page.locator('.figure span')).to_have_text(['今日计划', '已成功', '进行中', '待运行', '异常'])
    expect(page.locator('.figure strong')).to_have_text(['25','19','1','3','2'])
    assert page.locator('.welcome').evaluate('el => el.scrollWidth <= el.clientWidth && el.scrollHeight <= el.clientHeight')
    check_unsent_inputs(page, password)
    assert not errors, errors
    context.close()


if __name__ == '__main__':
    print(case, flush=True)
    password = secrets.token_urlsafe(24)
    seed(password)
    fixed_now = datetime.now(timezone(timedelta(hours=8))).replace(hour=10, minute=30).isoformat()
    with socket.socket() as sock, patch('app.api.tasks.utc_now', return_value=fixed_now):
        sock.bind(('127.0.0.1',0))
        server = uvicorn.Server(uvicorn.Config(app,lifespan='off',log_level='error'))
        thread = threading.Thread(target=lambda:server.run(sockets=[sock]),daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started: break
                time.sleep(.05)
            assert server.started
            with sync_playwright() as pw:
                browser=pw.chromium.launch(channel='msedge',headless=True)
                check(browser,'http://127.0.0.1:'+str(sock.getsockname()[1]),password)
                browser.close()
            print('PASS today, issue filters, logs, metadata, shortcuts, mobile')
        finally:
            server.should_exit=True
            thread.join(10)
