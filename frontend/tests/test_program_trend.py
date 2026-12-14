"""Real overview, date drill-down and drawer in a built, isolated copy."""
import os
import secrets
import socket
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import uvicorn
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
assert not (ROOT / '.env').exists(), 'Use an isolated project copy'
for key in list(os.environ):
    if key.startswith(('SPIDERFLY_', 'DEEPSEEK_', 'FEISHU_')) or key in ('PYTHONPATH', 'PYTHONHOME'):
        os.environ.pop(key, None)
case = Path(tempfile.mkdtemp(prefix='spiderfly-trend-'))
os.environ['SPIDERFLY_DATA_DIR'] = str(case / 'data')
os.environ['SPIDERFLY_WORK_DIR'] = str(case / 'work')
sys.path.insert(0, str(ROOT / 'backend'))
from app import config, database, maintenance, security
from app.main import app
from app.services import host_dispatch

assert config.PROJECT_ROOT == ROOT
assert all(p.is_relative_to(case) for p in (
    config.DATA_DIR, database.DB_PATH, config.RPA_APPS_DIR, config.RPA_ENVS_DIR, config.WORK_DIR))


def seed(password):
    database.init_db()
    host_dispatch.init_tables()
    maintenance.init_tables()
    now = database.utc_now()
    database.execute("""INSERT INTO users(username,display_name,password_hash,role,active,must_change_password,
        created_at,updated_at) VALUES ('trend-qa','QA',?,'super_admin',1,0,?,?)""",
        (security._hash_password(password), now, now))
    with database.connection() as conn:
        for name, counts in [('飞书群文件夹监听下载', [55, 142, 77, 54, 143, 143, 144]), ('库存同步', [0]*8 + [2])]:
            app_id = conn.execute("INSERT INTO rpa_apps(name,environment_status,created_at,updated_at) VALUES (?,'ready',?,?)",
                                  (name, now, now)).lastrowid
            task = conn.execute("""INSERT INTO tasks(name,app_id,app_name,script_path,trigger_type,enabled,created_at,updated_at)
                VALUES (?,?,?,'demo.py','manual',0,?,?)""", (name, app_id, name, now, now)).lastrowid
            for offset, count in enumerate(counts):
                start = datetime.fromisoformat('2026-12-12T00:00:00+08:00') - timedelta(days=offset)
                for i in range(count):
                    stamp = start + timedelta(minutes=i*10, seconds=32)
                    status = ['failed', 'timeout'][i] if offset == 8 else 'success'
                    conn.execute("""INSERT INTO executions(task_id, status, trigger_source, created_at, started_at,
                        ended_at, duration_ms, error_message) VALUES (?, ?, 'schedule', ?, ?, ?, 1530, ?)""",
                        (task, status, stamp.isoformat(), stamp.isoformat(), (stamp+timedelta(milliseconds=1530)).isoformat(),
                         '模拟异常' if offset == 8 else ''))


def check(browser, url, password):
    context = browser.new_context(viewport={'width': 1704, 'height': 920}, timezone_id='America/New_York')
    assert context.request.post(url+'/api/auth/login', data={'username':'trend-qa','password':password}).ok
    page = context.new_page()
    page.set_default_timeout(5000)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(url)
    page.get_by_role('button',name='运行中心',exact=True).click()
    page.get_by_role('button',name='程序统计',exact=True).click()
    area = page.locator('.queue-overview')
    chart = page.locator('.usage-chart')
    tip = page.get_by_role('tooltip')
    dialog = page.locator('.program-history-dialog')
    expect(page.locator('.single-stats strong')).to_have_text(['758', '100'])
    expect(page.locator('.single-footer')).to_contain_text('09:00:32')
    expect(page.locator('.as-of')).to_have_text('截至 09:12')
    expect(page.locator('.today-summary strong')).to_have_text('55')
    before = page.locator('.overview-metrics').bounding_box()
    chart.hover(position={'x': chart.bounding_box()['width']/2, 'y': 12})
    expect(tip).to_contain_text('12/09')
    expect(tip).to_contain_text('成功 54')
    area.screenshot(path=case/'hover.png')
    chart.click(position={'x': chart.bounding_box()['width']/2, 'y': 12})
    expect(dialog.locator('h2')).to_contain_text('2026-12-09')
    expect(dialog.locator('.history-scope')).to_contain_text('54 次')
    expect(dialog.locator('.record-toggle')).to_have_count(10)
    expect(dialog.locator('tbody tr').first).to_contain_text('定时调度')
    expect(dialog).to_have_css('transform','none')
    dialog.screenshot(path=case/'records.png')
    dialog.locator('.record-toggle').first.click()
    expect(dialog.locator('.record-detail')).to_contain_text('主控本机')
    dialog.get_by_text('下一页').click()
    expect(dialog.locator('footer strong')).to_have_text('2 / 6')
    page.keyboard.press('Escape')
    expect(dialog).to_have_count(0)
    expect(chart).to_be_focused()
    page.mouse.move(0, 0)
    page.locator('.history-link').click()
    expect(dialog.locator('.history-scope')).to_contain_text('758 次')
    page.mouse.click(20, 350)
    expect(dialog).to_have_count(0)
    area.screenshot(path=case/'single.png')
    page.get_by_text('近 30 天', exact=True).click()
    expect(page.locator('.program-ranking button')).to_have_count(2)
    assert before == page.locator('.overview-metrics').bounding_box()
    chart.focus()
    chart.press('End')
    for _ in range(8):
        chart.press('ArrowLeft')
    expect(tip).to_contain_text('失败 1')
    expect(tip).to_contain_text('超时 1')
    chart.press('Enter')
    expect(dialog.locator('.history-scope')).to_contain_text('全部程序')
    expect(dialog.locator('.record-toggle')).to_have_count(2)
    dialog.locator('.record-toggle').first.click()
    expect(dialog.locator('.record-error')).to_have_text('模拟异常')
    dialog.locator('.modal-close').click()
    expect(dialog).to_have_count(0)
    page.locator('.program-ranking button').last.click()
    expect(page.locator('.trend-program')).to_contain_text('库存同步')
    page.mouse.move(0, 0)
    area.screenshot(path=case/'multiple.png')
    chart.focus()
    chart.press('Home')
    chart.press('Enter')
    expect(dialog).to_contain_text('暂无已开始')
    page.keyboard.press('Escape')
    expect(dialog).to_have_count(0)
    expect(page.locator('.trend-program')).to_contain_text('库存同步')
    page.get_by_text('近 7 天', exact=True).click()
    expect(page.locator('.single-program')).to_be_visible()
    for width in (1101, 720, 390, 320):
        page.set_viewport_size({'width':width, 'height':920})
        page.mouse.move(0,0)
        area.screenshot(path=case/f'cards-{width}.png')
        assert area.evaluate('(el) => el.scrollWidth <= el.clientWidth+1')
        chart.click(position={'x':chart.bounding_box()['width']-4, 'y': 50})
        expect(dialog.locator('.history-scope')).to_contain_text('55 次')
        expect(dialog).to_have_css('transform','none')
        assert dialog.locator('.program-history-body').evaluate('(el)=>el.scrollWidth<=el.clientWidth+1')
        page.keyboard.press('Escape')
        expect(dialog).to_have_count(0)
    assert not errors, errors
    context.close()


if __name__ == '__main__':
    print(case, flush=True)
    password = secrets.token_urlsafe(24)
    seed(password)
    with socket.socket() as sock, patch('app.api.overview.utc_now', return_value='2026-12-12T01:12:00+00:00'):
        sock.bind(('127.0.0.1', 0))
        server = uvicorn.Server(uvicorn.Config(app, lifespan='off', log_level='error'))
        thread = threading.Thread(target=lambda:server.run(sockets=[sock]), daemon=True)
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
            print('PASS overview, date drill-down, paging, keyboard, responsive layout')
        finally:
            server.should_exit = True
            thread.join(timeout=10)
