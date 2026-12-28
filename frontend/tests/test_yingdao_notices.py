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


def check(browser, url, password, client):
    day = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    job = str(uuid4())
    with database.transaction() as conn:
        watch = conn.execute("""INSERT INTO automation_watches(owner,app_uuid,name,project,tables_json,synced_at)
            SELECT id,?,'跨机日报','','[]',? FROM users WHERE username='trend-qa'""",
            (str(uuid4()), database.utc_now())).lastrowid
        conn.execute("""INSERT INTO automation_jobs(watch_id,job_uuid,triggered,started,ended,state,reason,machine)
            VALUES(?,?,?,?,?,'failed','缺少销售记录','A 号机')""",
            (watch, job, day+'T07:20:01+08:00', day+'T07:20:01+08:00', day+'T07:29:00+08:00'))
    client.logs.return_value = [dict(time='07:25:54', level='错误', text='旧轮报错')]
    context = browser.new_context(timezone_id='Asia/Shanghai', reduced_motion='reduce')
    assert context.request.post(url+'/api/auth/login', data={'username':'trend-qa','password':password}).ok
    page = context.new_page()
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
    client.logs.return_value = [dict(time='10:04:31', level='信息', text='执行成功，失败0段'), *client.logs.return_value]
    database.execute("""UPDATE automation_jobs SET started=?,ended=?,state='success',reason='',machine='B 号机'
                        WHERE job_uuid=?""", (day+'T09:57:54+08:00', day+'T10:04:34+08:00', job))
    expect(page.locator('dialog .log-msg')).to_have_text(['执行成功，失败0段'], timeout=23000)
    expect(page.locator('dialog .run-machine')).to_have_text('B 号机')
    expect(page.locator('dialog .log-line.is-error')).to_have_count(0)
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
