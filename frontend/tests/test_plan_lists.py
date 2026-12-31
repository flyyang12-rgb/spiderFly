"""Compare the two schedule lists using an isolated controller and synthetic data."""
import json
import secrets
import socket
import threading
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

import uvicorn
from playwright.sync_api import expect, sync_playwright

from test_runtime import app, case, database
from test_task_drawer import prepare, check_switch_layout
from app.services import local_triggers, watch_sync, yingdao_read


def check_plan_refresh(browser, url, password):
    """Exercise the real refresh route and store, replacing only external calls."""
    owner = database.fetch_one("SELECT id FROM users WHERE username='trend-qa'")['id']
    app_id = str(uuid4())
    with database.transaction() as conn:
        conn.execute("INSERT INTO personal_yingdao VALUES(?,?,'test')", (owner, b'synthetic'))
        conn.execute("""INSERT INTO automation_watches(owner,app_uuid,name,project,tables_json,synced_at)
                        VALUES(?,?,'云计划刷新测试','','[]',?)""", (owner, app_id, database.utc_now()))
    client = yingdao_read.Client('demo', 'test')
    client._cache.update(plans={}, plans_until=time.monotonic()+300)
    release = threading.Event()

    def query(path, body):
        assert path.endswith('schedule/list') and body['enabled']
        assert release.wait(10)
        return {'data':[dict(scheduleUuid='test', robotList=[dict(robotUuid=app_id)],
                             robotClientList=[dict(robotClientName='测试机')],
                             cronInterface=dict(type='day', hour=17, minute=35))]}

    with patch.dict(watch_sync._clients, {owner:('test', client)}), \
            patch.object(local_triggers, 'current', return_value=('mock', {})), \
            patch.object(client, 'query', side_effect=query) as calls:
        context = browser.new_context()
        try:
            assert context.request.post(url+'/api/auth/login', data={'username':'trend-qa','password':password}).ok
            page = context.new_page()
            page.set_default_timeout(5000)
            page.goto(url)
            page.locator('.sidebar-nav button').filter(has_text='影刀看板').click()
            row = page.locator('.auto-row').filter(has_text='云计划刷新测试')
            expect(row.locator('.enabled-cell')).to_have_text('—')
            calls.assert_not_called()
            button = page.get_by_role('button', name='刷新', exact=True)
            page.locator('.center-tabs button').filter(has_text='个人触发器').click()
            with page.expect_response('**/api/my-automations/personal-apps'):
                button.click()
            calls.assert_not_called()
            page.locator('.center-tabs button').filter(has_text='云触发器').click()
            with page.expect_request('**/api/my-automations/refresh-plans') as request:
                button.click()
            assert request.value.method == 'POST' and request.value.post_data_json == {}
            expect(button).to_be_disabled()
            expect(page.get_by_text('正在从影刀获取最新云计划…')).to_be_visible()
            expect(row).to_be_visible()
            release.set()
            expect(row.locator('.enabled-cell')).to_have_text('已启用')
            expect(row.locator('.trigger-cell')).to_have_text('每日 17:35')
            expect(row.locator('.auto-machine')).to_have_text('测试机')
            expect(button).to_be_enabled()
            calls.assert_called_once()
            calls.side_effect = yingdao_read.Unavailable('模拟异常')
            button.click()
            expect(page.get_by_text('云计划刷新失败，请稍后重试')).to_be_visible()
            expect(row.locator('.enabled-cell')).to_have_text('—')
            expect(row.locator('.auto-machine')).to_have_text('测试机')
            calls.side_effect = query
            button.click()
            expect(row.locator('.enabled-cell')).to_have_text('已启用')
            assert calls.call_count == 3
            page.route('**/api/my-automations/refresh-plans', lambda route: route.fulfill(status=404))
            button.click()
            expect(page.get_by_text('主控尚未加载云计划刷新功能，当前显示上次同步的计划')).to_be_visible()
            expect(row.locator('.enabled-cell')).to_have_text('已启用')
        finally:
            release.set()
            context.close()


def check(browser, url, password):
    now = database.utc_now()
    with database.connection() as conn:
        for i in range(1, 19):
            description = f'入库表　demo.public.product_appraise_{i:02d}\n入库表　demo.public.extra_{i:02d}'
            task = conn.execute("""INSERT INTO tasks(name,description,script_path,trigger_type,trigger_config,
                enabled,created_at,updated_at) VALUES (?,?,'demo.py','daily',?,1,?,?)""",
                (f'每日_市场部_示例商品评价采集入库_{i:02d}', description, json.dumps({'time': f'07:{i:02d}'}), now, now)).lastrowid
            if i == 1:
                tomorrow = datetime.now(timezone(timedelta(hours=8))) + timedelta(days=1)
                conn.execute("""UPDATE tasks SET created_by=(SELECT id FROM users WHERE username='trend-qa'),
                    next_run_at=? WHERE id=?""", (tomorrow.replace(hour=7, minute=1, second=0).isoformat(), task))
            if i in (4, 5):
                conn.execute("UPDATE tasks SET enabled=0 WHERE id=?", (task,))
            if i in (1, 2, 4):
                conn.execute("""INSERT INTO executions(task_id,status,trigger_source,created_at,started_at,ended_at)
                    VALUES (?,?,'schedule',?,?,?)""", (task, 'failed' if i == 2 else 'success', now, now, now))
    watches = [dict(id=i, origin='cloud', name=f'应用 {i:02d}', tables=[f'table_{i:02d}', f'extra_{i:02d}'],
                    plans=[dict(frequency='每日', clock=f'07:{i:02d}', enabled=True)], synced_at=now)
               for i in range(1, 22)]
    for watch, state in zip(watches, ('success', 'failed')):
        watch.update(latest=dict(job_uuid=state, started=now, state=state), failures=int(state == 'failed'))
    watches[3]['sync_error'] = '模拟同步延迟'
    watches[3]['plan_error'] = '模拟计划读取失败'
    watches[4]['latest'] = dict(job_uuid='stopped', started=now, state='stopped')
    watches[5]['latest'] = dict(job_uuid='retry', started=now, state='failed')
    watches[6]['latest'] = dict(job_uuid='recovered', started=now, state='failed')
    watches[7]['latest'] = dict(job_uuid='resolved', started=now, state='failed')
    watches[0]['project'] = r'D:\Workspace\公共\Project_001'
    watches[0]['latest']['machine'] = '曾经的执行机'
    watches[0]['plans'][0]['machine'] = '计划甲机'
    watches[2]['plans'][0]['machine'] = '首次运行前的乙机'
    context = browser.new_context()
    assert context.request.post(url+'/api/auth/login', data={'username': 'trend-qa', 'password': password}).ok
    page = context.new_page()
    page.set_default_timeout(5000)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.route('**/api/my-automations', lambda r: r.fulfill(json=dict(watches=watches, connected=True)))
    # Even the previous controller's payload must not bring back the retired switch.
    watches[0].update(can_maintain=True, maintenance_enabled=True, revision=1)
    page.route('**/api/issue-recoveries?*', lambda r: r.fulfill(json=dict(can_local_rerun=True, items=[
        dict(source='yingdao_cloud', run_key='6:retry', state='pending', created_at=now),
        dict(source='yingdao_cloud', run_key='7:recovered', state='success', ended_at=now),
    ])))
    page.route('**/api/issue-resolutions?*', lambda r: r.fulfill(json=dict(items=[
        dict(source='yingdao_cloud', run_key='8:resolved', note='已核对'),
    ])))
    available = False
    page.route('**/api/local-t3/capabilities', lambda r: r.fulfill(json={'can_launch': available}))
    page.route('**/api/local-t3/open', lambda r: r.fulfill(json={'workspace_name': '公共'}))
    page.add_init_script("Object.defineProperty(navigator, 'clipboard', {value: {writeText: async s => window.copied = s}})")
    page.goto(url)
    page.locator('.sidebar-nav button').filter(has_text='影刀看板').click()
    machines = page.locator('.auto-row .auto-machine')
    expect(machines.nth(0)).to_have_text('计划甲机')
    expect(machines.nth(2)).to_have_text('首次运行前的乙机')
    page.locator('.auto-row .auto-title').first.click()
    expect(page.locator('dialog .meta-card')).to_contain_text('计划甲机')
    page.get_by_role('button', name='重新运行', exact=True).click()
    expect(page.locator('.confirm-rerun')).to_contain_text('主控重启后可在调度机运行')
    expect(page.get_by_role('button', name='确认运行')).to_have_count(0)
    page.keyboard.press('Escape')
    page.get_by_role('button', name='编辑关注').click()
    trial = page.get_by_role('link', name='试打开')
    assert trial.get_attribute('href').startswith('codex://new?path=')
    # Observe the Vue handler, then suppress external protocol navigation in the test.
    assert trial.evaluate("""a => {
        let handled
        a.addEventListener('click', e => { handled = e.defaultPrevented; e.preventDefault() }, {once:true})
        a.click()
        return handled === false
    }""")
    assert page.evaluate('window.copied') == '先读 AGENTS.md\n目录：' + watches[0]['project']
    page.keyboard.press('Escape')
    link = page.locator('.auto-row').first.get_by_role('link', name='打开项目')
    assert link.evaluate('''a => {
        window.copied = null
        let handled
        a.addEventListener('click', e => { handled = e.defaultPrevented; e.preventDefault() }, {once:true})
        a.click()
        return !handled && window.copied
    }''') == '先读 AGENTS.md\n目录：' + watches[0]['project']
    available = True
    page.goto(url)
    rows = page.locator('.auto-row')
    bar = page.locator('.auto-pagination')
    tabs = page.locator('.center-tabs')
    search = page.locator('.center-query input')
    layouts = {}
    typography = {}
    for label in ('影刀看板', 'Python 任务'):
        page.set_viewport_size({'width': 1704, 'height': 920})
        page.locator('.sidebar-nav button').filter(has_text=label).click()
        expect(rows).to_have_count(8)
        expect(bar).to_contain_text('共 21 条')
        expect(rows.first.locator('.auto-title')).to_have_css('cursor', 'pointer')
        expect(rows.first.locator('.run-badge')).to_have_text('成功')
        expect(page.locator('.plans-table')).not_to_contain_text('下次执行')
        expect(page.locator('.plans-table [title*="下次执行"]')).to_have_count(0)
        python_tasks = label == 'Python 任务'
        expect(rows.locator('.enabled-cell')).to_have_count(8)
        expect(rows.first.locator('.enabled-cell')).to_have_text('已启用')
        expect(rows.get_by_role('switch')).to_have_count(8 if python_tasks else 0)
        expect(rows.first.locator('.run-badge')).to_have_css('background-color', 'rgb(231, 247, 237)')
        expect(rows.first.locator('.run-badge svg')).to_be_visible()
        expect(rows.nth(1).locator('.run-badge.failed')).to_have_text('失败')
        expect(rows.nth(1).get_by_text('查看日志')).to_have_css('color', 'rgb(182, 48, 41)')
        run_time = rows.nth(1).locator('.status-time')
        expect(run_time).to_have_css('font-variant-numeric', 'tabular-nums')
        expect(run_time).to_have_css('font-size', '15px')
        expect(run_time).to_have_css('font-weight', '600')
        expect(rows.first.locator('.auto-tables')).to_have_css('font-size', '14px')
        expect(rows.first.locator('.auto-title span')).to_have_css('font-weight', '500')
        expect(page.locator('.auto-labels .sort')).to_have_css('font-weight', '500')
        expect(rows.nth(2).locator('.run-badge.waiting')).to_have_text('待运行')
        if python_tasks:
            expect(page.get_by_role('button', name='更多筛选')).to_have_text('筛选')
            expect(rows.nth(3).get_by_role('switch')).to_have_attribute('aria-checked', 'false')
            expect(rows.nth(3).locator('.run-badge')).to_have_text('成功')
            expect(rows.nth(4).get_by_role('switch')).to_have_text('已停用')
            expect(rows.nth(4).locator('.run-badge')).to_have_text('今日未运行')
        else:
            expect(page.get_by_role('button', name='自动化设置')).to_have_text('设置')
            expect(rows.nth(2).get_by_role('button', name='绑定项目')).to_be_visible()
            expect(rows.nth(3).locator('.run-badge.unknown')).to_have_text('待同步')
            expect(rows.nth(3).locator('.enabled-cell')).to_have_text('—')
            expect(rows.nth(4).locator('.run-badge.stopped')).to_have_text('已停止')
            expect(rows.nth(5).locator('.run-badge.running')).to_have_text('重跑中')
            expect(rows.nth(6).locator('.run-badge.success')).to_have_text('已重跑成功')
            expect(rows.nth(7).locator('.run-badge.resolved')).to_have_text('已处理')
            expect(rows.filter(has=page.locator('.run-badge.failed'))).to_have_count(1)
            link = rows.first.get_by_role('link', name='打开项目')
            assert link.get_attribute('href').startswith('codex://new?path=')
            with page.expect_request('**/api/local-t3/open') as opened:
                link.click()
            assert opened.value.post_data_json == {'project_path': watches[0]['project']}
            expect(page.locator('.toast strong')).to_have_text('已切「公共」频道，请 Ctrl+V')
            assert page.evaluate('window.copied') == '先读 AGENTS.md\n目录：' + watches[0]['project']
            draft = r'D:\Workspace\公共\Project_002_(微)不定时_市场部_企微收发缺补单'
            rows.first.locator('.auto-title').click()
            expect(page.locator('.automation-drawer')).to_be_visible()
            expect(page.locator('.automation-drawer .maintenance-switch')).to_have_count(0)
            expect(page.get_by_role('switch', name='自动维护')).to_have_count(0)
            page.get_by_role('button', name='编辑关注').click()
            page.locator('#watch-path').fill(draft)
            trial = page.get_by_role('link', name='试打开')
            assert trial.get_attribute('href').startswith('codex://new?path=')
            with page.expect_request('**/api/local-t3/open') as opened:
                trial.click()
            assert opened.value.post_data_json == {'project_path': draft}
            assert page.evaluate('window.copied') == '先读 AGENTS.md\n目录：' + draft
            expect(page.locator('.toast strong').last).to_have_text('已切「公共」频道，请 Ctrl+V')
            expect(page.locator('.toast strong').last).to_have_css('white-space', 'nowrap')
            page.keyboard.press('Escape')
        page.evaluate('document.fonts.ready')
        for width, height in [(1704, 920), (1366, 768), (1280, 720), (1024, 768), (390, 844), (320, 700)]:
            page.set_viewport_size({'width': width, 'height': height})
            if python_tasks and width in (1366, 390):
                page.screenshot(path=case / f'task-switch-{width}.png', animations='disabled')
            fonts = page.evaluate("""() => {
                const fields = ['.center-tabs button', '.auto-periods button', '.center-query input',
                    '.auto-labels .sort', '.trigger-cell', '.auto-title span', '.auto-status .run-badge',
                    '.status-time', '.auto-tables > span', '.host-cell > :first-child', '.auto-row .row-action',
                    '.auto-pagination span']
                return Object.fromEntries(fields.map(selector => {
                    const s = getComputedStyle(document.querySelector(selector))
                    return [selector, [s.fontFamily, s.fontSize, s.fontWeight, s.lineHeight, s.fontVariantNumeric]]
                }))
            }""")
            assert fonts == typography.setdefault(width, fonts), (label, width, fonts)
            expect(rows.nth(1).locator('.plan-time')).to_be_visible()
            assert run_time.evaluate("""time => {
                const cell = time.closest('td').getBoundingClientRect()
                const text = time.getBoundingClientRect()
                return text.left >= cell.left - 1 && text.right <= cell.right + 1
            }"""), (label, width)
            assert page.locator('.workspace-header, .auto-row, .center-object-actions, .auto-operation, .auto-pagination, .auto-toolbar').evaluate_all(
                'es => es.every(e => e.scrollWidth <= e.clientWidth + 1)'), (label, width)
            layout = page.locator('.workspace-header, .center-header, .center-actions, .auto-toolbar, .auto-table').evaluate_all(
                'es => es.map(e => { const r = e.getBoundingClientRect(); return [r.x, r.width] })')
            sort = page.locator('.auto-labels .sort')
            expect(sort).to_be_visible()
            if width == 390:
                sort.click()
                expect(sort).to_contain_text('↓')
                sort.click()
                expect(sort).to_contain_text('↑')
            if width >= 1280:
                layout.extend(page.locator('.auto-labels th').evaluate_all(
                    'es => es.map(e => { const r = e.getBoundingClientRect(); return [r.x, r.width] })'))
            layout.append(rows.first.locator('.auto-title span').bounding_box()['x'])
            assert layout == layouts.setdefault(width, layout), (label, width, layouts[width], layout)
            if width >= 1280:
                assert rows.first.bounding_box()['height'] == (60 if height > 760 else 56)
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
    create = page.get_by_role('dialog', name='新建任务')
    owner = create.get_by_role('combobox', name='负责人')
    expect(owner).to_be_enabled()
    expect(owner).to_have_text('QA（我）')
    owner.click()
    page.get_by_role('option', name='测试成员').click()
    expect(owner).to_have_text('测试成员')
    owner.click()
    page.get_by_role('option', name='QA（我）').click()
    create.get_by_text('取消', exact=True).click()
    bar.get_by_text('下一页').click()
    page.locator('.auto-periods').get_by_text('每日', exact=True).click()
    expect(bar.locator('strong')).to_have_text('1 / 3')
    page.locator('.auto-periods').get_by_text('全部周期').click()
    rows.first.locator('.auto-title').click()
    detail = page.get_by_role('dialog', name='任务详情')
    expect(detail).to_be_visible()
    metadata = detail.locator('.meta-card')
    expect(metadata).to_contain_text('执行程序')
    expect(metadata).to_contain_text('负责人QA')
    expect(metadata.get_by_text('创建人', exact=True)).to_have_count(0)
    expect(detail.get_by_role('button', name='变更记录')).to_have_count(0)
    page.get_by_role('button', name='关闭任务详情').click()
    expect(rows.first.locator('.auto-title')).to_be_focused()
    rows.first.locator('.auto-tables button').click()
    expect(page.locator('.related-tables')).to_contain_text('extra_01')
    page.keyboard.press('Escape')
    # Delay the picker response. Its first click should open even while members are loading.
    waiting = []
    page.route('**/api/users', lambda route: waiting.append(route))
    with page.expect_request('**/api/users'):
        rows.first.get_by_role('button', name='更多', exact=True).click()
    expanded = page.locator('.plan-expanded')
    expect(expanded).not_to_contain_text('下次执行')
    expect(expanded.locator('.next-run')).to_have_count(0)
    assert all(label not in expanded.inner_text() for label in ('删除', '打开项目', '创建人', '执行程序'))
    expect(expanded.get_by_role('switch')).to_have_count(0)
    expect(rows.first.get_by_role('switch').locator('i')).to_have_css('width', '36px')
    expect(rows.first.get_by_role('switch').locator('i')).to_have_css('height', '20px')
    page.screenshot(path=case / 'task-expanded.png', animations='disabled')
    expect(rows.first.locator('.auto-title')).to_have_text('每日_市场部_示例商品评价采集入库_01')
    assert '每日_' in rows.first.locator('.auto-title').get_attribute('title')
    transfer = expanded.get_by_role('button', name='转交负责人，当前为QA', exact=True)
    expect(transfer).to_have_text('QA')
    assert '转交' not in expanded.inner_text() and expanded.inner_text().count('QA') == 1
    expect(expanded.locator('.ego-fact + .owner-fact')).to_have_count(1)
    menu = expanded.get_by_role('dialog', name='转交')
    confirm = menu.get_by_role('button', name='确认转交')
    transfer.click()
    expect(menu).to_contain_text('正在加载成员')
    request = waiting.pop()
    members = request.fetch().json()
    extras = [dict(id=1000+i, display_name=f'示例组员{i}', username=f'member{i}', active=True) for i in range(10)]
    request.fulfill(json=members + extras)
    expect(menu.get_by_role('option', name='QA（我）')).to_have_count(0)
    search_owner = menu.get_by_role('searchbox', name='搜索成员')
    search_owner.fill('示例组员8')
    search_owner.press('Enter')
    expect(confirm).to_be_enabled()
    search_owner.fill('示例组员9')
    expect(confirm).to_be_disabled()
    page.keyboard.press('Escape')
    expect(menu).to_have_count(0)
    page.unroute('**/api/users')
    positions = '''e => [e, ...e.querySelectorAll('.ego-fact,.owner-name,.transfer')].map(item => {
        const r = item.getBoundingClientRect(); return [r.x,r.y,r.width,r.height]
    })'''
    for width in (1704, 390, 320, 1024):
        page.set_viewport_size({'width': width, 'height': 920})
        assert expanded.evaluate("""el => {
            const owner = el.querySelector('.owner-fact').getBoundingClientRect()
            const ego = el.querySelector('.ego-fact').getBoundingClientRect()
            return innerWidth <= 390
                ? owner.top > ego.bottom && owner.left === ego.left
                : ego.right < owner.left && owner.left - ego.right < 60
        }""")
        assert expanded.evaluate('el => el.scrollWidth <= el.clientWidth + 1')
        transfer.scroll_into_view_if_needed()
        original = expanded.evaluate(positions)
        transfer.click()
        expect(menu).to_be_visible()
        expect(confirm).to_be_disabled()
        menu.get_by_role('option', name='测试成员').click()
        expect(confirm).to_be_enabled()
        assert expanded.evaluate(positions) == original
        assert expanded.evaluate('el => el.scrollWidth <= el.clientWidth + 1')
        assert menu.evaluate('el => { const r = el.getBoundingClientRect(); return r.left >= 0 && r.right <= innerWidth && r.bottom <= innerHeight }')
        if width == 1704:
            page.keyboard.press('Escape')
            expect(transfer).to_be_focused()
        elif width == 1024:
            page.locator('.center-query input').click()
        else:
            menu.get_by_text('取消').click()
        expect(menu).to_have_count(0)
    page.set_viewport_size({'width': 1704, 'height': 920})
    expect(expanded.locator('.owner-name')).to_have_text('QA')
    rows.nth(1).get_by_text('更多', exact=True).click()
    assign = expanded.get_by_role('button', name='分配负责人，待分配')
    expect(assign).to_have_text('待分配')
    assign.click()
    expect(expanded.get_by_role('option', name='QA（我）')).to_be_visible()
    page.keyboard.press('Escape')
    rows.nth(1).locator('.auto-title').click()
    expect(metadata).to_contain_text('负责人待分配')
    page.get_by_role('button', name='关闭任务详情').click()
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
    more.click()
    mine = page.get_by_role('checkbox', name='只看我的')
    mine.check()
    expect(rows).to_have_count(2)
    rows.first.get_by_text('编辑', exact=True).click()
    editor = page.get_by_role('dialog', name='编辑任务')
    editor.get_by_text('删除任务', exact=True).click()
    confirmation = page.get_by_role('alertdialog', name='删除任务')
    expect(confirmation.get_by_text('确认删除')).to_be_visible()
    page.keyboard.press('Escape')
    expect(confirmation).to_have_count(0)
    expect(editor).to_be_visible()
    editor.get_by_text('取消', exact=True).click()
    rows.first.get_by_text('更多', exact=True).click()
    transfer.click()
    menu.get_by_role('option', name='测试成员').click()
    confirm.click()
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text('文件夹监听')
    mine.uncheck()
    rows.first.get_by_text('更多', exact=True).click()
    expect(expanded.locator('.owner-name')).to_have_text('测试成员')
    rows.first.locator('.auto-title').click()
    expect(metadata).to_contain_text('负责人测试成员')
    page.get_by_role('button', name='关闭任务详情').click()
    more.click()
    page.get_by_role('combobox', name='负责人', exact=True).click()
    page.get_by_role('option', name='测试成员').click()
    expect(rows).to_have_count(1)
    task_id = int(rows.first.get_attribute('data-object-key').split(':')[1])

    # Only the isolated controller sees this file. Its scheduler is disabled.
    page.locator('#task-center-filters').get_by_text('清空筛选').click()
    page.locator('.center-actions').get_by_text('新建任务').click()
    create.locator('.script-upload input').set_input_files({
        'name': '代建检查.py', 'mimeType': 'text/x-python', 'buffer': b'print("synthetic test")\n'})
    owner.click()
    page.get_by_role('option', name='测试成员').click()
    with page.expect_response(lambda r: r.url.endswith('/api/apps') and r.request.method == 'POST') as created:
        create.get_by_role('button', name='保存', exact=True).click()
    assert created.value.status == 201
    item = created.value.json()['task']
    assert item['owner_name'] == '测试成员' and item['created_by_name'] == 'QA'
    expect(create).to_have_count(0)
    search.fill('代建检查')
    expect(rows).to_have_count(1)
    rows.first.get_by_text('更多', exact=True).click()
    expect(expanded.locator('.next-run')).to_have_count(0)
    expect(expanded.locator('.ego-fact + .owner-fact .owner-name')).to_have_text('测试成员')
    rows.first.get_by_text('编辑', exact=True).click()
    editor.get_by_text('删除任务', exact=True).click()
    def is_delete(response):
        return response.url.endswith('/api/tasks/' + str(item['id'])) and response.request.method == 'DELETE'

    with page.expect_response(is_delete) as pending:
        confirmation.get_by_text('确认删除').click()
    assert pending.value.status == 409 and '准备运行环境' in pending.value.text()
    expect(confirmation).to_be_visible()
    # No environment worker runs in this fixture. Finish preparation without running any uploaded code.
    database.execute("UPDATE rpa_apps SET environment_status='ready' WHERE id=?", (item['app_id'],))
    with page.expect_response(is_delete) as deleted:
        confirmation.get_by_text('确认删除').click()
    assert deleted.value.status == 204
    expect(confirmation).to_have_count(0)
    expect(editor).to_have_count(0)
    expect(rows).to_have_count(0)
    context.close()

    # The recipient sees the assigned task and its new failure but cannot transfer it.
    reason = "Ego 空间 43 需要验证码，在原空间完成后用 --resume 继续。诊断文件 private.png"
    failed_run = database.execute("""INSERT INTO executions(task_id,status,created_at,ended_at,stderr,result_code,
                        business_outcome,result_source,result_message)
                        VALUES(?, 'failed',?,?,?,'JD_LOGIN_REQUIRED','manual_required','result_json',?)""",
                     (task_id, now, now, reason, reason))
    context = browser.new_context()
    assert context.request.post(url+'/api/auth/login', data={'username': 'detail-member', 'password': password}).ok
    page = context.new_page()
    page.set_default_timeout(5000)
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.route('**/api/my-automations', lambda r: r.fulfill(json=dict(watches=[], connected=True)))
    page.goto(url)
    page.locator('.sidebar-nav button').filter(has_text='Python 任务').click()
    page.get_by_role('checkbox', name='只看我的').check()
    expect(page.locator('.auto-row')).to_have_count(1)
    page.locator('.auto-row').get_by_text('更多', exact=True).click()
    expect(page.locator('.plan-expanded .owner-name')).to_have_text('测试成员')
    expect(page.locator('.plan-expanded button[aria-haspopup="dialog"]')).to_have_count(0)
    expect(page.locator('.plan-expanded .transfer')).to_have_count(0)
    bell = page.get_by_role('button', name='维护提醒')
    bell.click()
    expect(page.locator('.notices-body')).to_have_text('今日暂无维护提醒')
    page.keyboard.press('Escape')
    # A normal failure stays out of the bell. Only the linked maintenance result is shown.
    with database.transaction() as conn:
        owner_id = conn.execute('SELECT COALESCE(owner_id,created_by) FROM tasks WHERE id=?', (task_id,)).fetchone()[0]
        conn.execute("""INSERT INTO repair_cases(id,asset,department,job,batch,baseline,category,machine,owner,state,note,created)
            VALUES('notice-case','test','测试部',?,'','base','execution','t3:local',?,'human','需要验证码',?)""",
            (f'local:{failed_run}', owner_id, database.utc_now()))
        conn.execute("""INSERT INTO local_t3_runs(kind,run,task_id,generation,binding,version,case_id,evidence,finished)
            VALUES('local',?,?,'test','{}',1,'notice-case',json_object('kind','local','run',?),?)""",
            (failed_run, task_id, failed_run, database.utc_now()))
    bell.click()
    notice = page.get_by_role('dialog', name='维护提醒').locator('article')
    expect(notice).to_have_count(1)
    expect(notice).to_contain_text('自动维护需人工处理')
    expect(notice.locator('p')).to_contain_text('需要验证码')
    expect(notice).not_to_contain_text('private.png')
    notice.get_by_text('标为已读').click()
    expect(notice.get_by_text('已读', exact=True)).to_be_visible()
    notice.get_by_text('查看重跑日志').click()
    detail = page.get_by_role('dialog', name='执行日志')
    expect(detail.get_by_label('初步分析')).to_contain_text('需要验证码')
    expect(detail.locator('.error-log')).to_contain_text('private.png')
    expect(detail.get_by_text(reason, exact=True)).to_have_count(1)
    assert not errors, errors
    context.close()


if __name__ == '__main__':
    print(case, flush=True)
    password = secrets.token_urlsafe(24)
    task = prepare(password)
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
                check_switch_layout(browser, f'http://127.0.0.1:{sock.getsockname()[1]}', password, task)
                check(browser, f'http://127.0.0.1:{sock.getsockname()[1]}', password)
                check_plan_refresh(browser, f'http://127.0.0.1:{sock.getsockname()[1]}', password)
                browser.close()
            print('PASS schedule lists')
        finally:
            server.should_exit = True
            thread.join(10)
