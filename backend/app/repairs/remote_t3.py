"""Host-bound T3 dispatch for Python tasks only."""
from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import json
import os
import re
from fastapi import HTTPException

from .. import database as db
from ..services import yingdao_read
from . import linked_t3, local_cases, local_notice

_MANUAL_RE = re.compile(
    r'需要本人|请本人|需人工|需要人工|人工处理|人工介入|人工扫码|等待人工|请先扫码|请手动|请先登录|请重新登录|无法自动登录|需要扫码|需扫码',
    re.I,
)
_FAIL_RE = re.compile(
    r'维护失败|修复失败|发布失败|发版失败|补发失败|通知未发送|无法修复|未能修复|未能完成|无法完成|未通过验证|验证失败|重跑失败|排查失败|执行失败|无法核对|未完成验证|未完成重跑|未重跑|不可用|已停止',
    re.I,
)


def init(conn) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS remote_t3_jobs (
        case_id TEXT PRIMARY KEY REFERENCES repair_cases(id) ON DELETE CASCADE,
        host_id INTEGER NOT NULL REFERENCES agent_hosts(id),
        department TEXT NOT NULL,
        title TEXT NOT NULL,
        prompt TEXT NOT NULL,
        provider TEXT NOT NULL,
        model TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'queued',
        thread_id TEXT,
        run_id TEXT,
        thread_link TEXT NOT NULL DEFAULT '',
        assistant_text TEXT NOT NULL DEFAULT '',
        error TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_remote_t3_jobs_host_state ON remote_t3_jobs(host_id, state)")


def configured_host() -> str:
    target = linked_t3.environment()
    if target:
        return str(linked_t3.agent_id(target) or '')
    return os.getenv('SPIDERFLY_T3_REMOTE_HOST', '').strip()


def target_host(conn) -> dict | None:
    target = configured_host()
    if not target or not db.table_exists(conn, 'agent_hosts'):
        return None
    if target.isdigit():
        row = conn.execute(
            "SELECT * FROM agent_hosts WHERE id=? AND approval_status='approved' AND deleted_at IS NULL",
            (int(target),),
        ).fetchone()
        if row or linked_t3.environment():
            # A pinned Agent ID must never fall back to a display name.
            return dict(row) if row else None
    row = conn.execute(
        """SELECT * FROM agent_hosts
           WHERE (name=? OR machine_id=?) AND approval_status='approved' AND deleted_at IS NULL
           ORDER BY id LIMIT 1""",
        (target, target),
    ).fetchone()
    return dict(row) if row else None


def require_host(conn) -> dict:
    target = configured_host()
    host = target_host(conn)
    if not host:
        raise HTTPException(409, f'未找到已批准的维护电脑（{target}），请检查宿主机配置')
    return host


def is_target_host_id(host_id: int) -> bool:
    if not configured_host():
        return False
    with db.connection() as conn:
        host = target_host(conn)
        return bool(host and host['id'] == host_id)


def _title_exists(conn, title: str) -> bool:
    if db.table_exists(conn, 'remote_t3_jobs') and conn.execute(
        "SELECT 1 FROM remote_t3_jobs WHERE title=? LIMIT 1", (title,)
    ).fetchone():
        return True
    if db.table_exists(conn, 'local_t3_runs') and conn.execute(
        "SELECT 1 FROM local_t3_runs WHERE json_extract(binding, '$.title')=? LIMIT 1", (title,)
    ).fetchone():
        return True
    return False


def format_title(conn, name: str, when_iso: str | None = None) -> str:
    when = datetime.fromisoformat(when_iso or db.utc_now()).astimezone(yingdao_read.CN)
    clean_name = ' '.join((name or '').splitlines()).strip() or '未命名任务'
    base = f"维护 {when.strftime('%m-%d')}｜{clean_name}"
    if not _title_exists(conn, base):
        return base
    minute = f"维护 {when.strftime('%m-%d %H:%M')}｜{clean_name}"
    if not _title_exists(conn, minute):
        return minute
    return f"维护 {when.strftime('%m-%d %H:%M:%S')}｜{clean_name}"


def enqueue_job(conn, case_id: str, host_id: int, binding: dict, prompt_text: str) -> None:
    now = db.utc_now()
    title = binding.get('title') or format_title(conn, binding.get('task', {}).get('name', ''), now)
    if binding.get('title') != title:
        binding['title'] = title
        conn.execute('UPDATE local_t3_runs SET binding=? WHERE case_id=?',
                     (json.dumps(binding, ensure_ascii=False), case_id))
    conn.execute(
        """INSERT OR REPLACE INTO remote_t3_jobs
           (case_id, host_id, department, title, prompt, provider, model, state, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,'queued',?,?)""",
        (case_id, host_id, binding['department'], title, prompt_text,
         binding['provider'], binding['model'], now, now),
    )


def busy(conn, host_id):
    if not db.table_exists(conn, 'remote_t3_jobs'):
        return False
    return bool(conn.execute("""SELECT 1 FROM remote_t3_jobs j JOIN local_t3_runs r ON r.case_id=j.case_id
        WHERE j.host_id=? AND r.kind IN ('local','remote') AND j.state IN ('dispatched','running','waiting')""",
        (host_id,)).fetchone())


def available(conn, host):
    from ..services import host_dispatch
    return (host['approval_status'] == 'approved' and host['deleted_at'] is None
            and (host_dispatch._version_tuple(host['agent_version']) or ()) >= (0, 5, 8)
            and host['dispatch_enabled'] and host['agent_dispatch_enabled'] and host['interactive_session']
            and host_dispatch._online(host) and not host_dispatch._upgrading(host)
            and host['active_run_id'] is None and not busy(conn, host['id']))


def _case(conn, key):
    return conn.execute("""SELECT c.*, r.kind, r.task_id, r.generation, r.binding, r.version,
        r.run, r.thread_pending FROM repair_cases c JOIN local_t3_runs r ON r.case_id=c.id
        WHERE c.id=? AND r.kind IN ('local','remote')""", (key,)).fetchone()


def _item(job):
    return dict(case_id=job['case_id'], department=job['department'], title=job['title'],
                provider=job['provider'], model=job['model'], kind='python',
                await_start=job['state'] == 'dispatched', prompt_hash=sha256(job['prompt'].encode()).hexdigest(),
                request=job['case_id'], thread_id=job['thread_id'], run_id=job['run_id'])


def _end(conn, case, state, note):
    key = case['id']
    now = db.utc_now()
    conn.execute("UPDATE remote_t3_jobs SET state=?,updated_at=? WHERE case_id=?",
                 ('failed' if state == 'failed' else 'completed', now, key))
    conn.execute("UPDATE repair_cases SET state=?, note=? WHERE id=?", (state, note, key))
    if state != 'review':
        conn.execute("UPDATE local_t3_runs SET finished=?,thread_pending=0 WHERE case_id=?", (now, key))
    if state in ('failed', 'human'):
        if linked_t3.agent_id(json.loads(case['binding']).get('t3_environment')):
            from . import project_finish
            project_finish.cleanup_backup(key)
        local_notice.alert(conn, key, note, '本次维护已停止', '请核对原维护对话', failed=state == 'failed')


def poll(host_id: int, *, ready=True) -> dict:
    from . import local_guard
    response = {'dispatch': None, 'track': []}
    with db.transaction() as conn:
        host = target_host(conn)
        if not host or host['id'] != host_id or not db.table_exists(conn, 'remote_t3_jobs'):
            return response
        jobs = conn.execute("""SELECT j.* FROM remote_t3_jobs j JOIN local_t3_runs r ON j.case_id=r.case_id
            WHERE j.host_id=? AND r.kind IN ('local','remote') AND j.state IN ('dispatched','running','waiting','queued')
            ORDER BY j.state='queued',j.rowid""", (host_id,)).fetchall()
        for job in jobs:
            key = job['case_id']
            if job['state'] != 'queued':
                response['track'].append(_item(job))
                continue
            row = _case(conn, key)
            if row['state'] != 'analyzing' or local_guard.expired(row['created'], db.utc_now()):
                if row['state'] == 'analyzing':
                    local_guard.expire(conn, row, pending=False)
                conn.execute("UPDATE remote_t3_jobs SET state='failed' WHERE case_id=?", (key,))
                conn.execute('UPDATE local_t3_runs SET thread_pending=0 WHERE case_id=?', (key,))
                continue
            if not ready or response['dispatch'] or not available(conn, host):
                continue
            reason = local_cases.check(conn, row)
            if reason or json.loads(row['binding']).get('remote_host_id') != host_id:
                _end(conn, row, 'human', reason or '维护电脑与授权不一致')
                continue
            conn.execute("UPDATE remote_t3_jobs SET state='dispatched',updated_at=? WHERE case_id=?",
                         (db.utc_now(), key))
            response['dispatch'] = dict(_item(job), prompt=job['prompt'])
        return response


def _agent_result(conn, row, binding, text):
    if reason := local_cases.check(conn, row):
        return 'human', reason
    conclusion = text.strip().rsplit('\n', 1)[-1].strip(' *。')
    if conclusion == '需人工':
        return 'human', '需本人处理，请查看原维护对话'
    action = {'已修复': 'repair', '原版可安全重跑': 'retry'}.get(conclusion)
    if not action:
        return 'failed', '维护电脑未确认修复结果，未重跑'
    binding['agent_action'] = action
    conn.execute('UPDATE local_t3_runs SET binding=? WHERE case_id=?',
                 (json.dumps(binding, ensure_ascii=False), row['id']))
    return 'review', '排错已完成，准备在原执行机重跑'


def report(host_id: int, case_id: str, payload: dict) -> dict:
    from . import local_guard
    event, status = payload.get('event'), payload.get('status')
    thread, run = payload.get('thread_id'), payload.get('run_id')
    text = (payload.get('assistant_text') or '')[-8000:]
    now = db.utc_now()
    with db.transaction() as conn:
        host = target_host(conn)
        if not host or host['id'] != host_id:
            raise HTTPException(403, '非指定维护电脑')
        job = conn.execute("SELECT * FROM remote_t3_jobs WHERE case_id=? AND host_id=?",
                           (case_id, host_id)).fetchone()
        row = _case(conn, case_id)
        if not job or not row:
            raise HTTPException(404, '维护记录不存在')
        if (job['state'] not in ('dispatched', 'running', 'waiting')
                or payload.get('request') != case_id):
            return {'ok': True, 'state': row['state']}
        if event == 'busy' and job['state'] == 'dispatched' and not job['thread_id']:
            conn.execute("UPDATE remote_t3_jobs SET state='queued',updated_at=? WHERE case_id=?", (now, case_id))
            return {'ok': True, 'state': row['state']}
        if event == 'started':
            if (not thread or not run or (job['thread_id'] and job['thread_id'] != thread)
                    or (job['state'] == 'dispatched' and job['run_id'] == run)
                    or (job['state'] != 'dispatched' and job['run_id'] != run)):
                raise HTTPException(409, '维护对话或轮次不匹配')
            conn.execute("""UPDATE remote_t3_jobs SET state='running',thread_id=?,run_id=?,thread_link=?,updated_at=?
                WHERE case_id=?""", (thread, run, payload.get('thread_link') or '', now, case_id))
            conn.execute("UPDATE repair_cases SET thread_id=?,run_id=? WHERE id=?", (thread, run, case_id))
            return {'ok': True, 'state': row['state']}
        if event not in ('finished','error','waiting'):
            raise HTTPException(422, '未知的维护回传事件')
        if event != 'error' and (job['state'] == 'dispatched' or not thread or not run
                or thread != job['thread_id'] or run != job['run_id']):
            raise HTTPException(409, '请先核对原维护对话和轮次')
        if event == 'waiting':
            if row['state'] in ('analyzing','uncertain'):
                conn.execute("UPDATE remote_t3_jobs SET state='waiting', updated_at=? WHERE case_id=?", (now, case_id))
                conn.execute("UPDATE repair_cases SET state='uncertain',note='原对话等待回答或审批' WHERE id=?", (case_id,))
                local_notice.alert(conn, case_id, '原对话等待回答或审批', '已暂停自动处理', '请查看维护电脑的 T3 对话')
            return {'ok': True, 'state': 'uncertain'}
        if row['state'] not in ('analyzing','uncertain'):
            conn.execute("UPDATE remote_t3_jobs SET state='completed',updated_at=? WHERE case_id=?", (now, case_id))
            conn.execute("UPDATE local_t3_runs SET thread_pending=0 WHERE case_id=?", (case_id,))
            return {'ok': True, 'state': row['state']}
        if local_guard.expired(row['created'], now):
            local_guard.expire(conn, row, pending=False)
            conn.execute("UPDATE remote_t3_jobs SET state='failed',updated_at=? WHERE case_id=?", (now, case_id))
            return {'ok': True, 'state': 'failed'}
        binding = json.loads(row['binding'])
        if event == 'error' or status != 'completed':
            state, note = 'failed', '未确认维护电脑上的对话，请核对原记录'
        elif linked_t3.agent_id(binding.get('t3_environment')) == host_id:
            state, note = _agent_result(conn, row, binding, text)
        elif not text.strip() or _FAIL_RE.search(text):
            state, note = 'failed', '远程排查未完成或没有返回结果，请核对原对话'
        elif _MANUAL_RE.search(text):
            state, note = 'human', '需本人处理，请查看原维护对话'
        else:
            state, note = 'review', '待核对业务结果、版本审批和通知回执'
        _end(conn, row, state, note)
        return {'ok': True, 'state': state}
