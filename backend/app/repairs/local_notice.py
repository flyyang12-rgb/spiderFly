"""New personal maintenance log only. Never reuse or modify a project's group sender."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from .. import database as db

CN = timezone(timedelta(hours=8))
_PRIVATE = re.compile(r'[\r\n]|[A-Za-z]:[\\/]|https?://|(?:token|secret|password|密钥|密码)\s*[：:=]', re.I)


def cli_binary() -> Path | None:
    """Probe the executable without starting a process or using the npm .cmd shim."""
    binary = shutil.which('lark-cli.exe')
    if binary and Path(binary).is_file():
        return Path(binary)
    if appdata := os.environ.get('APPDATA'):
        path = Path(appdata) / 'npm/node_modules/@larksuite/cli/bin/lark-cli.exe'
        if path.is_file():
            return path
    return None


def cli(args):
    binary = cli_binary()
    if not binary:
        raise ValueError('找不到飞书 CLI 可执行文件')
    result = subprocess.run([str(binary), *args], shell=False, capture_output=True,
                            encoding='utf-8', timeout=30, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        raise ValueError('飞书 CLI 未确认')
    return json.loads(result.stdout)


_DEFAULT_CLI = cli


def account(call):
    auth = call(['auth','status','--json'])
    user = auth['identities']['user']
    if (not auth['identities']['bot']['available'] or not user['available']
            or not re.fullmatch(r'ou_[\w-]+', user['openId']) or not re.fullmatch(r'cli_[\w-]+', auth['appId'])):
        raise ValueError('请核对当前飞书 CLI 机器人和本人账号')
    # Freeze the app and its own user's open id without persisting either credential or contact.
    return sha256((auth['appId'] + '\0' + user['openId']).encode()).hexdigest(), user['openId']


def cancel_attention(conn, key):
    conn.execute("""UPDATE repair_notices SET state='cancelled'
        WHERE case_id=? AND event='attention' AND state='pending'""", (key,))


def enqueue(conn, key, event, body):
    # An unbound grant is web-only until an administrator re-enables it after login.
    # Never infer a recipient from the account signed in when a run finishes.
    conn.execute("""INSERT OR IGNORE INTO repair_notices(case_id,owner,event,body)
        SELECT c.id,c.owner,?,? FROM repair_cases c JOIN local_t3_runs r ON r.case_id=c.id
        JOIN local_t3_grants g ON g.generation=r.generation AND g.task_id=r.task_id
        WHERE c.id=? AND r.kind IN ('local','remote') AND json_extract(r.binding,'$.account')<>''""",
        (event, body, key))


def alert(conn, key, reason, progress, action, *, failed=False):
    """Only locally authored short text. Repeated polls share one alert per event."""
    event = 'failed' if failed else 'attention'
    if failed:
        cancel_attention(conn, key)
    body = json.dumps({'错误原因': reason, '处理进度': progress, '需要操作': action,
                       'at': db.utc_now()}, ensure_ascii=False)
    enqueue(conn, key, event, body)


def check_text(*values):
    if any(not v.strip() or len(v) > 220 or _PRIVATE.search(v) or re.search(r'[\w.-]+@|[\d]{11,}|[A-Za-z0-9_-]{36,}', v)
           for v in values):
        raise ValueError('个人维护日志需使用脱敏短文')


def card(name, fields, at, event='succeeded'):
    color, title = {'succeeded': ('green', '维护成功'), 'attention': ('orange', '需要人工处理'),
                    'failed': ('red', '维护失败')}[event]
    success = event == 'succeeded'
    labels = ((('异常原因', '错误原因'), ('修复内容', '修改内容'), ('处理结果', '处理结果')) if success else
              (('异常原因', '错误原因'), ('处理进度', '处理进度'), ('需要操作', '需要操作')))
    check_text(name, *(fields[k] for _, k in labels))
    when = datetime.fromisoformat(at).astimezone(CN)
    text = '\n'.join(f'{label}　{fields[key]}' for label, key in labels)
    stamp = '完成时间' if success else '记录时间'
    return {'schema': '2.0', 'header': {'template': color,
            'title': {'tag': 'plain_text', 'content': name + ' ' + title}},
            'body': {'elements': [
                {'tag': 'column_set', 'background_style': 'grey', 'columns': [
                    {'tag': 'column', 'width': 'weighted', 'weight': 1, 'elements': [
                        {'tag': 'div', 'text': {'tag': 'plain_text', 'content': text}}]}]},
                {'tag': 'div', 'text': {'tag': 'plain_text', 'text_size': 'notation', 'text_color': 'grey',
                 'content': f'程序名称 · {name}\n{stamp}　{when:%Y-%m-%d %H:%M:%S}（北京时间）'}}]}}


def deliver(call=None):
    """Claim one personal card. Green always requires independent evidence."""
    if call is None:
        call = cli
    if call is _DEFAULT_CLI and not cli_binary():
        return
    with db.transaction() as conn:
        row = conn.execute("""SELECT n.rowid,n.case_id,n.event,n.body,r.binding,r.finished FROM repair_notices n
            JOIN local_t3_runs r ON r.case_id=n.case_id JOIN repair_cases c ON c.id=r.case_id
            JOIN local_t3_grants g ON g.generation=r.generation AND r.kind IN ('local','remote')
            WHERE n.state='pending' AND c.owner=n.owner AND json_extract(r.binding,'$.account')<>'' AND (
              (n.event='succeeded' AND c.state='succeeded' AND r.evidence IS NOT NULL AND r.finished IS NOT NULL)
              OR (n.event='failed' AND c.state='failed')
              OR (n.event='attention' AND c.state IN ('human','banned','uncertain','review')))
            ORDER BY n.rowid LIMIT 1""").fetchone()
        if not row:
            return
        event = row['event']
        key = row['case_id'] + {'succeeded': '', 'attention': '-a', 'failed': '-f'}[event]
        conn.execute("UPDATE repair_notices SET state='sending' WHERE rowid=?", (row['rowid'],))
    receipt, state = None, 'uncertain'
    try:
        binding = json.loads(row['binding'])
        target, recipient = account(call)
        if target != binding['account']:
            raise ValueError('飞书应用或本人账号已变化')
        fields = json.loads(row['body'])
        content = card(binding['task']['name'], fields, row['finished'] if event == 'succeeded' else fields['at'], event)
        response = call(['im','+messages-send','--as','bot','--user-id',recipient,
                         '--msg-type','interactive','--content',json.dumps(content, ensure_ascii=False),
                         '--idempotency-key', 'sf-maint-' + key,'--format','json'])
        if response.get('ok') is True and re.fullmatch(r'om_[\w-]+', response['data']['message_id']):
            receipt, state = response['data']['message_id'], 'sent'
    except Exception:
        # An interrupted response may already have delivered. No retry or group fallback.
        pass
    with db.transaction() as conn:
        conn.execute("""UPDATE repair_notices SET state=?,receipt=?
            WHERE rowid=? AND state='sending'""", (state, receipt, row['rowid']))
    return state
