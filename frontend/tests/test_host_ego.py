"""Host details in an isolated build with synthetic Agent heartbeats."""
import secrets
import socket
import threading
import time

import uvicorn
from playwright.sync_api import expect, sync_playwright

from test_program_trend import app, case, database, seed
from app.api import host_presence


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
            host_presence._ego[host_id] = (state if state not in ('old', 'offline') else 'ready', time.monotonic()+60)
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(url)
    page.get_by_text('管理中心', exact=True).first.click(timeout=5000)
    page.locator('.management-tabs').get_by_text('宿主机', exact=True).click(timeout=5000)
    for state, label in states:
        card = page.locator('.host-card').filter(has_text='QA-'+state)
        expect(card.locator('.host-facts')).not_to_be_visible()
        card.locator('.host-details-toggle').click(timeout=4000)
        expect(card.locator('.ego-state')).to_have_text(label)
    ready = page.locator('.host-card').filter(has_text='QA-ready')
    for width in (1500, 980, 390):
        page.set_viewport_size({"width": width, "height": 920})
        ready.screenshot(path=case / f'ego-{width}.png')
        assert page.locator('.host-facts').evaluate_all('(els) => els.every(el => el.scrollWidth <= el.clientWidth+1)')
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
