"""Remote T3 maintenance bridge: dispatch simple 3-line prompts to a linked Agent host."""
from __future__ import annotations

from datetime import datetime
import json
import os
import re
from urllib.parse import quote, unquote
from uuid import UUID

from fastapi import HTTPException

from .. import database as db
from ..services import failure_reason, host_dispatch as hosts, yingdao_read
from . import cloud_proof, local_cases, local_notice, triage

PROMPT_HEADER = '按 AGENTS.md 修复异常，验证前不发业务通知，通过后发布并补发通知。'

_MANUAL_RE = re.compile(
    r'需要本人|请本人|需人工|需要人工|人工处理|人工介入|人工扫码|等待人工|请先扫码|请手动|请先登录|请重新登录|无法自动登录|需要扫码|需扫码',
    re.I,
)
_FAIL_RE = re.compile(
    r'维护失败|修复失败|无法修复|未能修复|未能完成|无法完成|未通过验证|验证失败|重跑失败|排查失败|执行失败|无法核对|未完成验证|未完成重跑|未重跑|不可用|已停止',
    re.I,
)
_SUCCESS_RE = re.compile(
    r'验证通过|核验通过|重跑成功|静默重跑成功|已重跑成功|已修复并|已发布|已补发通知|补发通知成功|发布成功|恢复成功|维护完成|维护成功',
    re.I,
)
_LINK_RE = re.compile(r'(?:https://app\.t3\.codes/threads/|t3-thread://v2/)([a-f0-9-]{36})/([\w:%.+-]+)')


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
        if row:
            return dict(row)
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


def require_online_host(conn) -> dict:
    host = require_host(conn)
    if not hosts._online(host):
        raise HTTPException(409, f'维护电脑（{host["name"]}）当前离线，请确认电脑 B 在线')
    return host


def is_target_host_id(host_id: int) -> bool:
    if not configured_host():
        return False
    with db.connection() as conn:
        host = target_host(conn)
        return bool(host and host['id'] == host_id)


def simple_prompt(path: str, summary: str = '', excerpt: str = '', *, task_name: str = '') -> str:
    clean_name = ' '.join((task_name or '').splitlines()).strip()
    target = f'目录：{path}' if path else f'任务：{clean_name}'
    clean_summary = ' '.join((summary or '').splitlines()).strip()
    if clean_summary and clean_summary != failure_reason.UNKNOWN:
        detail = f'异常：{clean_summary}'
    elif (excerpt or '').strip():
        detail = '日志：\n' + excerpt.strip()
    else:
        detail = '异常：' + failure_reason.UNKNOWN
    text = '\n'.join((PROMPT_HEADER, target, detail))
    if len(text) <= 12000:
        return text
    return text[:6000] + '\n…\n' + text[-5997:]


def format_title(conn, name: str, when_iso: str | None = None) -> str:
    when = datetime.fromisoformat(when_iso or db.utc_now()).astimezone(yingdao_read.CN)
    clean_name = ' '.join((name or '').splitlines()).strip() or '未命名任务'
    base = f"维护 {when.strftime('%m-%d')}｜{clean_name}"
    if db.table_exists(conn, 'remote_t3_jobs') and conn.execute(
        "SELECT 1 FROM remote_t3_jobs WHERE title=? LIMIT 1", (base,)
    ).fetchone():
        return f"维护 {when.strftime('%m-%d %H:%M')}｜{clean_name}"
    return base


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


def poll(host_id: int, payload: dict | None = None) -> dict:
    with db.transaction() as conn:
        host = target_host(conn)
        if not host or host['id'] != host_id or not db.table_exists(conn, 'remote_t3_jobs'):
            return {'dispatch': None, 'track': []}
        now = db.utc_now()
        row = conn.execute(
            """SELECT j.case_id, j.department, j.title, j.prompt, j.provider, j.model
               FROM remote_t3_jobs j
               JOIN repair_cases c ON c.id=j.case_id
               WHERE j.host_id=? AND j.state='queued' AND c.state='analyzing'
                 AND NOT EXISTS (
                   SELECT 1 FROM remote_t3_jobs x
                   JOIN repair_cases xc ON xc.id=x.case_id
                   WHERE x.host_id=j.host_id AND x.case_id<>j.case_id
                     AND x.state IN ('dispatched','running','waiting')
                     AND xc.state IN ('analyzing','uncertain')
                     AND (x.department=j.department OR xc.asset=c.asset)
                 )
               ORDER BY j.rowid LIMIT 1""",
            (host_id,),
        ).fetchone()
        dispatch_item = None
        if row:
            conn.execute(
                "UPDATE remote_t3_jobs SET state='dispatched', updated_at=? WHERE case_id=?",
                (now, row['case_id']),
            )
            dispatch_item = dict(row)
        track = [
            dict(item)
            for item in conn.execute(
                """SELECT j.case_id, j.department, j.title, j.thread_id, j.run_id
                   FROM remote_t3_jobs j
                   JOIN repair_cases c ON c.id=j.case_id
                   JOIN local_t3_runs r ON r.case_id=c.id
                   WHERE j.host_id=? AND j.state IN ('dispatched','running','waiting')
                     AND (c.state IN ('analyzing','uncertain') OR r.thread_pending=1)
                   ORDER BY j.rowid""",
                (host_id,),
            ).fetchall()
        ]
        return {'dispatch': dispatch_item, 'track': track}


def _sanitize_short(value: str, fallback: str, *, limit: int = 115) -> str:
    text = re.sub(r'```[\s\S]*?```', ' ', value or '')
    text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', text)
    text = re.sub(r'https?://\S+', '', text)
    text = re.sub(r'[\w.+-]+@[\w.-]+', '', text)
    text = re.sub(r'[A-Za-z0-9_-]{36,}', '', text)
    text = re.sub(r'\d{11,}', '', text)
    text = re.sub(r'[*`#>_]+', '', text)
    text = ' '.join(text.split()).strip(' ：:；;，,。.')
    if not text:
        return fallback
    text = text[:limit].rstrip()
    try:
        local_notice.check_text(text)
        return text
    except ValueError:
        cleaned = triage.clean(text).replace('\n', ' ').strip()[:limit]
        if cleaned:
            try:
                local_notice.check_text(cleaned)
                return cleaned
            except ValueError:
                pass
        return fallback


def _extract_line(lines: list[str], keywords: tuple[str, ...]) -> str:
    for line in reversed(lines):
        if any(k in line for k in keywords):
            return line
    return ''


def _summarize_reply(assistant_text: str, original_summary: str, host_name: str) -> tuple[str, dict]:
    raw_lines = [line.strip() for line in (assistant_text or '').splitlines() if line.strip()]
    tail = '\n'.join(raw_lines[-8:])[-800:]
    has_success = bool(_SUCCESS_RE.search(tail))
    if not has_success and _MANUAL_RE.search(tail):
        line = _extract_line(raw_lines[-8:], ('本人', '人工', '扫码', '验证码', '登录', '手动')) or tail
        return 'human', {'note': _sanitize_short(line, '需要人工处理，请查看电脑 B 的 T3 对话')}
    if not has_success and _FAIL_RE.search(tail):
        line = _extract_line(raw_lines[-8:], ('失败', '无法', '未能', '未完成', '未通过', '未重跑', '不可用', '停止')) or tail
        return 'failed', {'note': _sanitize_short(line, '维护未完成，请查看电脑 B 的 T3 对话')}
    cause = _sanitize_short(
        original_summary or _extract_line(raw_lines, ('原因', '异常', '报错', '超时', '定位')),
        '影刀运行异常',
    )
    fix = _sanitize_short(
        _extract_line(raw_lines, ('修复', '修改', '调整', '改动', '重跑', '处理')),
        f'已在 {host_name} 完成排查与处理',
    )
    verification = _sanitize_short(
        _extract_line(raw_lines, ('验证', '核验', '发布', '发版', '补发', '通知', '入库', '成功', '恢复', '完成')),
        f'已在 {host_name} 完成维护',
    )
    return 'succeeded', {'错误原因': cause, '修改内容': fix, '处理结果': verification}


def _find_verified_cloud_run(conn, watch_id: int, created: str) -> dict | None:
    if not db.table_exists(conn, 'automation_jobs'):
        return None
    row = conn.execute(
        """SELECT job_uuid, started, ended, machine FROM automation_jobs
           WHERE watch_id=? AND state='success' AND started IS NOT NULL AND started>=?
           ORDER BY started DESC LIMIT 1""",
        (watch_id, created),
    ).fetchone()
    return dict(row) if row else None


def report(host_id: int, case_id: str, payload: dict) -> dict:
    event = payload.get('event') or ''
    status = payload.get('status') or ''
    thread_id = (payload.get('thread_id') or '').strip() or None
    run_id = (payload.get('run_id') or '').strip() or None
    thread_link = (payload.get('thread_link') or '').strip()
    assistant_text = (payload.get('assistant_text') or '')[:8000]
    error_text = (payload.get('error') or '').strip()[:500]
    now = db.utc_now()
    changelog_args = None
    refresh_baseline = None

    with db.transaction() as conn:
        host = target_host(conn)
        if not host or host['id'] != host_id:
            raise HTTPException(403, '非指定维护电脑')
        job = conn.execute(
            "SELECT * FROM remote_t3_jobs WHERE case_id=? AND host_id=?",
            (case_id, host_id),
        ).fetchone()
        if not job:
            raise HTTPException(404, '维护任务不存在')
        row = conn.execute(
            """SELECT c.*, r.kind, r.task_id, r.generation, r.binding
               FROM repair_cases c JOIN local_t3_runs r ON r.case_id=c.id
               WHERE c.id=?""",
            (case_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, '维护记录不存在')
        binding = json.loads(row['binding'])
        if row['state'] not in ('analyzing', 'uncertain', 'queued'):
            new_job_state = 'completed' if (event == 'finished' and status == 'completed') else (
                'failed' if event in ('finished', 'error') else job['state']
            )
            conn.execute(
                """UPDATE remote_t3_jobs SET state=?, thread_id=COALESCE(?,thread_id), run_id=COALESCE(?,run_id),
                   thread_link=CASE WHEN ?<>'' THEN ? ELSE thread_link END, updated_at=? WHERE case_id=?""",
                (new_job_state, thread_id, run_id, thread_link, thread_link, now, case_id),
            )
            if event in ('finished', 'error'):
                conn.execute("UPDATE local_t3_runs SET thread_pending=0 WHERE case_id=? AND thread_pending=1", (case_id,))
            return {'ok': True, 'state': row['state']}

        if event == 'started':
            conn.execute(
                """UPDATE remote_t3_jobs SET state='running', thread_id=COALESCE(?,thread_id),
                   run_id=COALESCE(?,run_id), thread_link=CASE WHEN ?<>'' THEN ? ELSE thread_link END,
                   updated_at=? WHERE case_id=?""",
                (thread_id, run_id, thread_link, thread_link, now, case_id),
            )
            conn.execute(
                """UPDATE repair_cases SET state='analyzing', note='', thread_id=COALESCE(?,thread_id),
                   run_id=COALESCE(?,run_id) WHERE id=?""",
                (thread_id, run_id, case_id),
            )
            return {'ok': True, 'state': 'analyzing'}

        if event == 'waiting':
            conn.execute(
                """UPDATE remote_t3_jobs SET state='waiting', thread_id=COALESCE(?,thread_id),
                   run_id=COALESCE(?,run_id), thread_link=CASE WHEN ?<>'' THEN ? ELSE thread_link END,
                   updated_at=? WHERE case_id=?""",
                (thread_id, run_id, thread_link, thread_link, now, case_id),
            )
            conn.execute(
                """UPDATE repair_cases SET state='uncertain', note='原对话等待回答或审批',
                   thread_id=COALESCE(?,thread_id), run_id=COALESCE(?,run_id) WHERE id=?""",
                (thread_id, run_id, case_id),
            )
            if not binding.get('manual_account'):
                local_notice.alert(conn, case_id, '原对话等待回答或审批', '已暂停自动处理', '请查看电脑 B 的 T3 对话')
            return {'ok': True, 'state': 'uncertain'}

        if event == 'error' or (event == 'finished' and status != 'completed'):
            note = _sanitize_short(error_text, '原对话未正常完成') if error_text else '原对话未正常完成'
            conn.execute(
                """UPDATE remote_t3_jobs SET state='failed', thread_id=COALESCE(?,thread_id),
                   run_id=COALESCE(?,run_id), thread_link=CASE WHEN ?<>'' THEN ? ELSE thread_link END,
                   assistant_text=CASE WHEN ?<>'' THEN ? ELSE assistant_text END,
                   error=?, updated_at=? WHERE case_id=?""",
                (thread_id, run_id, thread_link, thread_link, assistant_text, assistant_text, note, now, case_id),
            )
            conn.execute(
                """UPDATE repair_cases SET state='failed', note=?, thread_id=COALESCE(?,thread_id),
                   run_id=COALESCE(?,run_id) WHERE id=?""",
                (note, thread_id, run_id, case_id),
            )
            conn.execute("UPDATE local_t3_runs SET finished=? WHERE case_id=?", (now, case_id))
            if not binding.get('manual_account'):
                local_notice.alert(conn, case_id, note, '本次维护已停止', '请查看电脑 B 的 T3 对话', failed=True)
            return {'ok': True, 'state': 'failed'}

        if event != 'finished':
            raise HTTPException(422, '未知的维护回传事件')

        original_summary = binding.get('original_summary') or ''
        outcome, info = _summarize_reply(assistant_text, original_summary, host['name'])
        conn.execute(
            """UPDATE remote_t3_jobs SET state=?, thread_id=COALESCE(?,thread_id),
               run_id=COALESCE(?,run_id), thread_link=CASE WHEN ?<>'' THEN ? ELSE thread_link END,
               assistant_text=?, error=?, updated_at=? WHERE case_id=?""",
            ('completed' if outcome == 'succeeded' else 'failed', thread_id, run_id,
             thread_link, thread_link, assistant_text, info.get('note', ''), now, case_id),
        )
        if outcome == 'human':
            conn.execute(
                """UPDATE repair_cases SET state='human', note=?, thread_id=COALESCE(?,thread_id),
                   run_id=COALESCE(?,run_id) WHERE id=?""",
                (info['note'], thread_id, run_id, case_id),
            )
            conn.execute("UPDATE local_t3_runs SET finished=? WHERE case_id=?", (now, case_id))
            if not binding.get('manual_account'):
                local_notice.alert(conn, case_id, info['note'], '已暂停维护', '请查看电脑 B 的 T3 对话')
            return {'ok': True, 'state': 'human'}

        if outcome == 'failed':
            conn.execute(
                """UPDATE repair_cases SET state='failed', note=?, thread_id=COALESCE(?,thread_id),
                   run_id=COALESCE(?,run_id) WHERE id=?""",
                (info['note'], thread_id, run_id, case_id),
            )
            conn.execute("UPDATE local_t3_runs SET finished=? WHERE case_id=?", (now, case_id))
            if not binding.get('manual_account'):
                local_notice.alert(conn, case_id, info['note'], '本次维护已停止', '请查看电脑 B 的 T3 对话', failed=True)
            return {'ok': True, 'state': 'failed'}

        verified_run = _find_verified_cloud_run(conn, row['task_id'], row['created']) if row['kind'] == 'cloud' else None
        evidence = {
            'verification': info['处理结果'],
            'machine': host['name'],
            'thread_link': thread_link or job['thread_link'],
        }
        if verified_run:
            evidence.update(
                successful_run=verified_run['job_uuid'],
                started=verified_run['started'],
                ended=verified_run['ended'],
                cloud_machine=verified_run['machine'] or '',
            )
        note_json = json.dumps(info, ensure_ascii=False)
        conn.execute(
            """UPDATE repair_cases SET state='succeeded', note=?, thread_id=COALESCE(?,thread_id),
               run_id=COALESCE(?,run_id) WHERE id=?""",
            (note_json, thread_id, run_id, case_id),
        )
        conn.execute(
            "UPDATE local_t3_runs SET finished=?, evidence=? WHERE case_id=?",
            (now, json.dumps(evidence, ensure_ascii=False), case_id),
        )
        local_notice.cancel_attention(conn, case_id)
        if not binding.get('manual_account'):
            conn.execute(
                """INSERT OR IGNORE INTO repair_notices(case_id, owner, event, body)
                   SELECT id, owner, 'succeeded', ? FROM repair_cases WHERE id=?""",
                (note_json, case_id),
            )
        changelog_args = (binding, case_id, info)
        if row['kind'] == 'cloud' and not binding.get('manual_account'):
            refresh_baseline = (row['task_id'], row['generation'], binding['task']['path'])

    if refresh_baseline:
        watch_id, generation, proj_path = refresh_baseline
        try:
            from .local_admin import source_digest
            path, _ = local_cases.project(proj_path)
            digest = source_digest(path)
            with db.transaction() as conn:
                conn.execute(
                    """UPDATE cloud_t3_grants
                       SET binding=json_set(binding, '$.source', ?, '$.baseline', ?)
                       WHERE watch_id=? AND generation=?""",
                    (digest, digest, watch_id, generation),
                )
        except Exception:
            pass
    if changelog_args:
        b, key, fields = changelog_args
        b_copy = dict(b, workflow={'cause': fields['错误原因'], 'fix': fields['修改内容'], 'verification': fields['处理结果']})
        cloud_proof.changelog(b_copy, key, '电脑B维护')
    return {'ok': True, 'state': 'succeeded'}


def open_thread(case_id: str, thread_id: str) -> None:
    row = db.fetch_one("SELECT thread_link, thread_id FROM remote_t3_jobs WHERE case_id=?", (case_id,))
    link = (row['thread_link'] if row else '') or ''
    match = _LINK_RE.search(link)
    if not match:
        raise ValueError('缺少远程对话链接')
    if match[2] != thread_id and unquote(match[2]) != thread_id:
        raise ValueError('对话编号不匹配')
    os.startfile(f't3code://threads/{UUID(match[1])}/{quote(thread_id, safe="")}')
