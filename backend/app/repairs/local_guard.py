"""Stop unsafe maintenance early. Business account decisions never use an AI reply or log text."""
from __future__ import annotations

from datetime import date, datetime, timedelta
import json
import re

from .. import database as db
from ..execution_results import StructuredResult
from ..services import interval_schedules
from . import local_cases, local_notice, local_outcome, triage

LIMIT = timedelta(minutes=15)
BAN_CODES = {'ACCOUNT_BANNED', 'ACCOUNT_PERMANENTLY_BANNED'}


def stop(conn, case, note):
    if expired(case['created'], db.utc_now()):
        return expire(conn, case)
    changed = conn.execute("UPDATE repair_cases SET state='human',note=? WHERE id=? AND state='queued'",
                           (note, case['id'])).rowcount
    if changed:
        local_notice.alert(conn, case['id'], note, '本次未派发排错，任务开关不变', '请核对本次运行记录')


def _pause_banned(conn, case):
    key, task_id = case['id'], case['task_id']
    if expired(case['created'], db.utc_now()):
        return expire(conn, case)
    if not conn.execute("SELECT 1 FROM repair_cases WHERE id=? AND state='queued'", (key,)).fetchone():
        return
    reason = local_cases.check(conn, case)
    if reason or json.loads(case['binding'])['baseline'] != case['baseline']:
        return stop(conn, case, reason or '执行版本与授权不符，请人工核对账号')
    # Never cancel, kill or take over another run. Re-check ownership in this write transaction.
    if (conn.execute("SELECT 1 FROM executions WHERE task_id=? AND status IN ('pending','running')",
                     (task_id,)).fetchone() or
            (db.table_exists(conn, 'remote_runs') and conn.execute("""SELECT 1 FROM remote_runs
                WHERE task_id=? AND status IN ('queued','preparing','running','stopping','uncertain')""",
                (task_id,)).fetchone())):
        return stop(conn, case, '账号报告封禁，另有执行未结束，请人工确认')
    at = db.utc_now()
    changed = conn.execute("""UPDATE tasks SET enabled=0,next_run_at=NULL,version=version+1,updated_at=?
        WHERE id=? AND version=? AND enabled=1 AND archived=0""", (at, task_id, case['version'])).rowcount
    if not changed:
        return stop(conn, case, '任务已变化，请人工核对账号')
    interval_schedules.reset(conn, task_id)
    note = '业务账号已封禁，仅停用此任务。解封后请手动启用'
    conn.execute("UPDATE repair_cases SET state='banned',note=? WHERE id=?", (note, key))
    conn.execute("""INSERT INTO audit_logs(username,action,target_type,target_id,summary,ip_address,created_at)
        VALUES('system','pause_banned_account','task',?,?,'',?)""", (task_id, note + ' · ' + case['job'], at))
    local_notice.alert(conn, key, '业务账号已封禁', f'任务 #{task_id} 已停用，本次维护已停止',
                       '确认解封后再手动启用任务')


def _result(case, row):
    if case['kind'] == 'remote':
        result = local_outcome.remote_result(case['run'])
        if not result and row['package']:
            binding = json.loads(case['binding'])
            if binding.get('t3_environment') != 'local':
                raise ValueError('项目包缺少重试终态')
        return result
    if row['result_source'] == 'result_json':
        return StructuredResult(row['business_outcome'], row['result_code'], row['result_message'],
                                None if row['retryable'] is None else bool(row['retryable']),
                                row['manual_action_url'], row['manual_code'])
    return None


def _manual_verification_note(message: str, result) -> str:
    text = ' '.join(filter(None, (message, result.code if result else '', result.manual_code if result else '')))
    if re.search(r'短信.{0,6}验证码|手机.{0,6}验证码|\bsms\b', text, re.I):
        return '需要短信验证码，未启动自动维护'
    if re.search(r'验证码|captcha|\botp\b', text, re.I):
        return '需要验证码，未启动自动维护'
    return '需要人工验证，未启动自动维护'


def screen(case):
    """Check every queued run, including those waiting for the department or an AI summary."""
    if expired(case['created'], db.utc_now()):
        with db.transaction() as conn:
            return expire(conn, case)
    with db.connection() as conn:
        row = local_cases._original(conn, case['kind'], case['run'])
    try:
        result = _result(case, row)
    except Exception:
        with db.transaction() as conn:
            return stop(conn, case, '请核对原机业务回执、重试结果或人工登录状态')
    message = (result.message or '') if result else ''
    if (result and result.code in BAN_CODES and result.outcome == 'failure' and result.retryable is False
            and not result.manual_code and not result.manual_action_url and row['status'] == 'failed'):
        with db.transaction() as conn:
            return _pause_banned(conn, case)
    if ((case['kind'] == 'local' and row['business_outcome'] == 'manual_required')
            or (result and (result.outcome == 'manual_required' or result.manual_code or result.manual_action_url))):
        with db.transaction() as conn:
            return stop(conn, case, _manual_verification_note(message, result))
    if (result and (result.outcome != 'failure' or result.retryable
                    or (case['kind'] == 'remote' and result.retryable is not False))):
        with db.transaction() as conn:
            return stop(conn, case, '请核对业务回执、人工验证或重试状态')
    # A verified program receipt takes precedence. Text can only stop dispatch.
    with db.connection() as conn:
        analysis = triage.python_run(conn, case['kind'], case['run'])
    action = triage.manual_action(message, result.code if result else '') or analysis.action
    if not action and analysis.pending:
        if datetime.fromisoformat(db.utc_now()) - datetime.fromisoformat(case['created']) < triage.ANALYSIS_WAIT:
            return
        action = '初步分析未及时完成，请人工核对本次运行'
    if action:
        with db.transaction() as conn:
            return stop(conn, case, action)
    match = re.match(r'^(\d{4}-\d{2}-\d{2})(?:\s|$)', message)
    try:
        return date.fromisoformat(match[1]).isoformat() if match else '', message
    except ValueError:
        with db.transaction() as conn:
            return stop(conn, case, '业务日期无效，请人工核对')


def expired(created, now):
    return datetime.fromisoformat(now) - datetime.fromisoformat(created) >= LIMIT


def expire(conn, case, *, pending=None):
    """End the case. Keep the desktop reserved until the outstanding thread is terminal."""
    state, key = case['state'], case['id']
    if pending is None:
        pending = state in ('analyzing', 'uncertain')
    reason = '15 分钟内未完成维护'
    action = '请先核对原对话' if pending else '请核对本次运行和验收记录'
    if conn.execute("UPDATE repair_cases SET state='failed',note=? WHERE id=? AND state=?",
                    (reason + '，' + action, key, state)).rowcount:
        conn.execute("UPDATE local_t3_runs SET finished=?,thread_pending=? WHERE case_id=?",
                     (db.utc_now(), int(pending), key))
        local_notice.alert(conn, key, reason, '本次维护已结束，请核对桌面占用', action, failed=True)


def sweep():
    """Independent of T3/Feishu calls. Leave any running conversation and desktop alone."""
    now = datetime.fromisoformat(db.utc_now())
    with db.transaction() as conn:
        rows = conn.execute("""SELECT c.id,c.state,r.kind FROM repair_cases c JOIN local_t3_runs r ON c.id=r.case_id
            WHERE c.state IN ('queued','analyzing','uncertain','review','verifying')
            AND r.kind IN ('local','remote') AND julianday(c.created)<=julianday(?)""",
            ((now-LIMIT).isoformat(),)).fetchall()
        for case in rows:
            expire(conn, case)
