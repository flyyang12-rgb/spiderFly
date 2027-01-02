"""Host details in an isolated build with synthetic Agent heartbeats."""
import secrets
import socket
import threading
import time

import uvicorn
from playwright.sync_api import expect, sync_playwright

from test_runtime import app, case, database, seed
from app.api import host_presence
from app.services.host_dispatch import CURRENT_AGENT_VERSION


def check(browser, url, password):
    context = browser.new_context(viewport={"width": 1500, "height": 960})
    assert context.request.post(url+'/api/auth/login', data={"username": "trend-qa", "password": password}).ok
    states = [("ready", "可调用"), ("missing", "未找到"), ("stopped", "未启动"),
              ("unreachable", "连接失败"), ("old", "需升级 Agent"), ("offline", "—")]
    now = database.utc_now()
    with database.connection() as conn:
        for state, _ in states:
            host_id = conn.execute("""INSERT INTO agent_hosts(machine_id,name,public_key,approval_status,
                dispatch_enabled,agent_dispatch_enabled,interactive_session,agent_version,last_seen_at,created_at,updated_at)
                VALUES (?,?, 'test','approved',1,1,1,?,?,?,?)""", (
                state, 'QA-'+state, '0.5.4' if state == 'old' else '0.5.5',
                None if state == 'offline' else now, now, now)).lastrowid
            if state in ("ready", "missing"):
                conn.execute("""UPDATE agent_hosts SET computer_name=?,remote_upgrade_ready=1,agent_version=?
                             WHERE id=?""", ("DESKTOP-TEST01", CURRENT_AGENT_VERSION if state == "missing" else "0.5.5", host_id))
            host_presence._ego[host_id] = (state if state not in ('old', 'offline') else 'ready', time.monotonic()+60)
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.add_init_script("""Object.defineProperty(navigator, 'clipboard', { value: {
        writeText: async text => { window.copiedName = text }
    } })""")
    page.goto(url)
    page.get_by_text('管理中心', exact=True).first.click(timeout=5000)
    page.locator('.management-tabs').get_by_text('宿主机', exact=True).click(timeout=5000)
    finder_button = page.get_by_role('button', name='查找接入程序')
    first = page.locator('.host-card').first
    expect(first).to_be_visible()
    before = first.bounding_box()
    finder_button.click()
    finder = page.get_by_role('dialog', name='查找接入程序')
    expect(finder).to_be_visible()
    assert first.bounding_box() == before
    expect(finder).to_contain_text('安装并接入Agent.bat')
    expect(finder).not_to_contain_text('Win + E')
    expect(finder).not_to_contain_text('Ctrl + J')
    assert finder.get_by_role('link', name='Windows 搜索').get_attribute('href').startswith('search-ms:query=')
    expect(finder.get_by_role('link', name='重新下载')).to_have_attribute('href', '/api/hosts/agent-download')
    page.mouse.move(0, 0)
    finder.screenshot(path=case / 'finder.png', animations='disabled')
    page.screenshot(path=case / 'finder-desktop.png', animations='disabled')
    finder.get_by_role('button', name='复制文件名').click()
    expect(finder.get_by_role('status')).to_have_text('已复制')
    assert page.evaluate('window.copiedName') == '安装并接入Agent.bat'
    page.keyboard.press('Escape')
    expect(finder).to_have_count(0)
    expect(finder_button).to_be_focused()
    finder_button.click()
    files = case / 'finder-samples'
    files.mkdir()
    (files / 'other.bat').touch()
    pick = finder.get_by_role('button', name='选择文件夹')
    def choose_folder():
        with page.expect_file_chooser() as chooser:
            pick.click()
        chooser.value.set_files(str(files))
    choose_folder()
    expect(finder).to_contain_text('未找到接入程序或安装包')
    nested = files / ('程序备份' * 8)
    nested.mkdir()
    (nested / '安装并接入Agent.bat').touch()
    (files / 'SpiderFlyAgent-0.5.5.zip').touch()
    choose_folder()
    expect(finder.get_by_role('listitem')).to_have_count(2)
    expect(finder).to_contain_text('SpiderFlyAgent-0.5.5.zip')
    expect(finder).not_to_contain_text('other.bat')
    for width in (390, 320):
        page.set_viewport_size({'width': width, 'height': 760})
        assert finder.evaluate('(el) => el.scrollWidth <= el.clientWidth && el.getBoundingClientRect().right <= innerWidth')
        finder.screenshot(path=case / f'finder-results-{width}.png', animations='disabled')
    finder.get_by_role('button', name='关闭').click()
    expect(finder).to_have_count(0)
    finder_button.click()
    expect(finder.get_by_role('listitem')).to_have_count(0)
    page.mouse.click(2, 2)
    expect(finder).to_have_count(0)
    page.set_viewport_size({'width': 1500, 'height': 960})
    for state, label in states:
        card = page.locator('.host-card').filter(has_text='QA-'+state)
        expect(card.locator('.ego-state')).to_have_text(label)
        if state in ('ready', 'offline'):
            expect(card.locator('.host-card-hint')).to_have_count(0)
        card.locator('.host-details-toggle').click(timeout=4000)
        drawer = page.get_by_role('dialog', name='电脑详情')
        expect(drawer).to_be_visible()
        expect(drawer.locator('.ego-state')).to_have_text(label)
        if state in ('ready', 'missing'):
            expect(drawer.locator('.computer-name')).to_have_text('DESKTOP-TEST01')
            expect(drawer.get_by_text('桌面会话')).to_have_count(0)
        expect(drawer.locator('.source-pill, .host-identity')).to_have_count(0)
        for caption in ('高级信息', 'Agent 版本', '电脑编号', '设备标识'):
            expect(drawer.get_by_text(caption, exact=True)).to_have_count(0)
        upgrade = drawer.locator('.host-info-footer .host-upgrade')
        expect(upgrade).to_be_visible()
        expect(upgrade).to_have_text('升级')
        if state in ('old', 'offline'):
            expect(upgrade).to_be_disabled()
        if state == 'ready':
            upgrade = drawer.get_by_role('button', name=f'QA-ready：升级至 Agent {CURRENT_AGENT_VERSION}')
            expect(upgrade).to_be_enabled()
            expect(upgrade).to_have_css('background-color', 'rgb(255, 218, 89)')
        if state == 'missing':
            expect(drawer.get_by_text('调度', exact=True)).to_have_count(1)
            expect(drawer.get_by_text('主控调度', exact=True)).to_have_count(0)
            expect(drawer.get_by_text('本机调度', exact=True)).to_have_count(0)
            drawer.get_by_role('button', name='关闭调度', exact=True).click()
            expect(drawer.get_by_text('已关闭', exact=True)).to_be_visible()
            drawer.get_by_role('button', name='开启调度', exact=True).click()
            expect(drawer.get_by_text('已开启', exact=True)).to_be_visible()
            expect(card.locator('.host-card-version')).to_have_text(f'Agent {CURRENT_AGENT_VERSION}')
            expect(upgrade).to_be_disabled()
            expect(upgrade).to_have_attribute('title', '已是最新版本')
            expect(upgrade).to_have_css('background-color', 'rgb(255, 240, 184)')
            expect(upgrade).to_have_css('opacity', '1')
            drawer.screenshot(path=case / 'agent-2.png', animations='disabled')
        drawer.get_by_role('button', name='关闭电脑详情').click()
        expect(drawer).to_have_count(0)
    ready = page.locator('.host-card').filter(has_text='QA-ready')
    ready.locator('.host-details-toggle').click(timeout=4000)
    drawer = page.get_by_role('dialog', name='电脑详情')
    for width in (1500, 980, 390, 320):
        page.set_viewport_size({"width": width, "height": 920})
        drawer.screenshot(path=case / f'ego-{width}.png')
        assert drawer.evaluate('(el) => el.scrollWidth <= el.clientWidth+1')
    assert not errors, errors
    context.close()


if __name__ == "__main__":
    print(case, flush=True)
    password = secrets.token_urlsafe(24)
    seed(password)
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
                check(browser, 'http://127.0.0.1:'+str(sock.getsockname()[1]), password)
                browser.close()
            print('PASS Ego status, stale/legacy hosts and responsive details')
        finally:
            server.should_exit = True
            thread.join(timeout=10)
