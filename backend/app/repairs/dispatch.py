"""Cloud observation -> independent check -> scoped Codex candidate. No business actions."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone, date
import json
import re
from typing import Literal
from uuid import uuid4
from hashlib import sha256

from fastapi import HTTPException
from pydantic import Field, model_validator

from .. import database as db
from . import queue
from .policy import Strict, Identifier, Digest, Provider, lookup, registry

CN = timezone(timedelta(hours=8))
FRESH = timedelta(minutes=10)


def init(conn):
    queue.init(conn)
    conn.execute("""CREATE TABLE IF NOT EXISTS repair_approvals(
        watch_id INTEGER PRIMARY KEY REFERENCES repair_observers(watch_id) ON DELETE CASCADE,
        asset TEXT UNIQUE NOT NULL, policy TEXT NOT NULL, generation TEXT UNIQUE NOT NULL, since TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS repair_checks(
        watch_id INTEGER NOT NULL, job_uuid TEXT NOT NULL, generation TEXT NOT NULL,
        decision TEXT NOT NULL, checked TEXT NOT NULL, facts TEXT NOT NULL, case_id TEXT REFERENCES repair_cases,
        PRIMARY KEY(watch_id,job_uuid),
        FOREIGN KEY(watch_id,job_uuid) REFERENCES automation_jobs(watch_id,job_uuid) ON DELETE CASCADE)""")
    conn.execute("CREATE INDEX IF NOT EXISTS repair_checks_case ON repair_checks(case_id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS repair_claims(
        case_id TEXT PRIMARY KEY REFERENCES repair_cases, attempt TEXT UNIQUE NOT NULL, policy TEXT NOT NULL,
        generation TEXT NOT NULL, claimed TEXT NOT NULL, receipt TEXT, finished TEXT)""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS revoke_repair_queue AFTER DELETE ON repair_approvals
        BEGIN UPDATE repair_cases SET state='stale' WHERE asset=OLD.asset AND state='queued'; END""")


def configure(conn, owner, watch_id, enabled):
    row = conn.execute("SELECT * FROM automation_watches WHERE owner=? AND id=?", (owner, watch_id)).fetchone()
    if not row:
        raise HTTPException(404, '未找到这条关注')
    current = conn.execute("SELECT * FROM repair_approvals WHERE watch_id=?", (watch_id,)).fetchone()
    if not enabled:
        conn.execute("DELETE FROM repair_approvals WHERE watch_id=?", (watch_id,))
        return
    route = lookup(registry(), owner, row['app_uuid'], row['project'])
    if not route:
        raise HTTPException(409, '当前项目未登记独立核验和隔离工作台，不能开启自动排查')
    if current and current['policy'] == route.fingerprint:
        return
    if current:
        raise HTTPException(409, '项目登记已变更，请先停止自动排查')
    conn.execute("INSERT INTO repair_approvals VALUES (?,?,?,?,?)",
                 (watch_id, route.asset, route.fingerprint, uuid4().hex, db.utc_now()))


def _approval(conn, route):
    row = conn.execute("""SELECT p.*,w.owner,w.app_uuid,w.project FROM repair_approvals p
        JOIN repair_observers o ON o.watch_id=p.watch_id
        JOIN automation_watches w ON w.id=o.watch_id AND w.revision=o.watch_revision
        JOIN personal_yingdao a ON a.owner=w.owner AND a.revision=o.account_revision
        JOIN users u ON u.id=w.owner AND u.active=1 AND u.deleted_at IS NULL AND u.role='super_admin'
        WHERE p.asset=? AND p.policy=?""", (route.asset, route.fingerprint)).fetchone()
    if row and route.matches(row):
        return row
    return None


def _jobs(conn, approval, job=None):
    return conn.execute("""SELECT j.job_uuid,j.started,j.triggered,j.ended,j.state,o.raw_state,
        c.decision,c.checked,c.case_id,c.facts,k.state AS phase,
        (SELECT state FROM issue_recoveries WHERE owner=? AND source='yingdao_cloud'
            AND run_key=j.watch_id||':'||j.job_uuid ORDER BY id DESC LIMIT 1) AS recovery,
        r.run_key AS resolved
        FROM repair_observations o JOIN automation_jobs j USING(watch_id,job_uuid)
        LEFT JOIN repair_checks c ON c.watch_id=j.watch_id AND c.job_uuid=j.job_uuid AND c.generation=?
        LEFT JOIN repair_cases k ON k.id=c.case_id
        LEFT JOIN issue_resolutions r ON r.scope=? AND r.source='yingdao_cloud'
            AND r.run_key=j.watch_id||':'||j.job_uuid
        WHERE j.watch_id=? AND (? IS NULL OR j.job_uuid=?) AND j.ended IS NOT NULL
          AND julianday(coalesce(nullif(j.triggered,''),j.started))>julianday(?)
          AND j.state IN ('failed','success')
        ORDER BY coalesce(j.triggered,j.started) DESC""",
        (approval['owner'], approval['generation'], 'user:' + str(approval['owner']),
         approval['watch_id'], job, job, approval['since']))


def _eligible(row):
    return row and not row['resolved'] and row['recovery'] not in ('pending', 'running', 'success')


def pending(conn, route):
    approval = _approval(conn, route)
    if not approval:
        return {'checks': []}
    checks = []
    cutoff = (datetime.fromisoformat(db.utc_now()) - FRESH/2).isoformat()
    for row in _jobs(conn, approval):
        if not _eligible(row) or row['decision'] in ('clear','stale') or row['phase'] not in (None, 'queued', 'analyzing','uncertain'):
            continue
        if row['checked'] and row['checked'] > cutoff:
            continue
        checks.append(dict(generation=approval['generation'], job=row['job_uuid'], ended=row['ended'],
                           triggered=row['triggered'] or row['started'], result=row['raw_state'],
                           log_error=row['raw_state']=='success' and row['state']=='failed'))
        if len(checks) == 50:
            break
    return {'checks': checks}


class Evidence(Strict):
    generation: Identifier
    job: Identifier
    ended: str = Field(min_length=10, max_length=50)
    checked_at: str = Field(min_length=10, max_length=50)
    batch: str = Field(pattern=r'^\d{4}-\d{2}-\d{2}$')
    baseline: Digest
    retry_finished: bool
    broken: bool
    category: Literal['missing_rows', 'mismatch', 'login', 'execution']
    expected: int | None = Field(default=None, ge=1, le=1000000)
    actual: int | None = Field(default=None, ge=0, le=1000000)

    @model_validator(mode='after')
    def validate_counts(self):
        date.fromisoformat(self.batch)
        if datetime.fromisoformat(self.checked_at).tzinfo is None:
            raise ValueError('独立核验时间必须带时区')
        if (self.expected is None) != (self.actual is None):
            raise ValueError('核验数量应成对提供')
        if self.category == 'missing_rows' and self.retry_finished and (
                self.expected is None or (self.actual < self.expected) != self.broken or self.actual > self.expected):
            raise ValueError('缺行必须提供独立核验的数量差异')
        return self


def _stale(conn, key):
    conn.execute("UPDATE repair_cases SET state='stale' WHERE id=? AND state='queued'", (key,))


def report(conn, route, body):
    approval = _approval(conn, route)
    if not approval or body.generation != approval['generation']:
        raise HTTPException(409, '自动排查授权已变更')
    row = _jobs(conn, approval, body.job).fetchone()
    if not _eligible(row) or row['ended'] != body.ended:
        raise HTTPException(409, '运行已变更、已处理或正在重跑')
    checked = datetime.fromisoformat(body.checked_at).astimezone(timezone.utc)
    age = datetime.fromisoformat(db.utc_now()) - checked
    if (not timedelta(0) <= age <= FRESH or checked < datetime.fromisoformat(body.ended)
            or (row['checked'] and checked < datetime.fromisoformat(row['checked']))):
        raise HTTPException(409, '核验回执已过期或时间与原运行不匹配')
    key = row['case_id']
    if row['decision'] in ('clear','stale') or (key and row['phase'] not in ('queued','analyzing','uncertain')):
        return {'decision': row['decision']}
    decision = 'waiting' if not body.retry_finished else 'broken' if body.broken else 'clear'
    facts = body.model_dump_json(exclude={'generation','job','checked_at'})
    # A later independently verified recovery covers the whole batch, including other job ids.
    if decision == 'clear':
        for other in conn.execute("""SELECT case_id FROM repair_checks
            WHERE generation=? AND decision='broken' AND json_extract(facts,'$.batch')=?
              AND julianday(checked)<=julianday(?)""", (body.generation, body.batch, body.checked_at)).fetchall():
            _stale(conn, other['case_id'])
            conn.execute("UPDATE repair_checks SET decision='clear' WHERE case_id=?", (other['case_id'],))
    elif decision == 'broken' and conn.execute("""SELECT 1 FROM repair_checks WHERE generation=?
            AND decision='clear' AND json_extract(facts,'$.batch')=? AND julianday(checked)>=julianday(?)""",
            (body.generation, body.batch, body.checked_at)).fetchone():
        decision = 'stale'
    if key and (decision != 'broken' or facts != row['facts']):
        _stale(conn, key)
        if decision == 'broken':
            decision = 'stale'
    elif decision == 'broken':
        event = queue.Event(route.asset, route.department, body.job, date.fromisoformat(body.batch),
                            body.baseline, body.category, 'controller', route.owner)
        key = queue.enqueue(conn, event, retry_finished=body.retry_finished, still_broken=body.broken,
                            authorized=True)
    conn.execute("""INSERT INTO repair_checks VALUES (?,?,?,?,?,?,?)
        ON CONFLICT(watch_id,job_uuid) DO UPDATE SET generation=excluded.generation,decision=excluded.decision,
        checked=excluded.checked,facts=excluded.facts,case_id=excluded.case_id""",
        (approval['watch_id'], body.job, body.generation, decision, checked.isoformat(timespec='microseconds'), facts, key))
    return {'decision': decision}


class Attempt(Strict):
    attempt: str = Field(pattern='^[a-f0-9]{32}$')


class Request(Attempt):
    workspace: Identifier
    provider: Provider
    model: Identifier
    baseline: Digest


def _current(conn, approval, case):
    if not approval:
        return False
    row = _jobs(conn, approval, case['job']).fetchone()
    if (_eligible(row) and row['decision']=='broken' and row['case_id']==case['id']
            and json.loads(row['facts'])['ended']==row['ended']):
        return row
    return None


def claim(conn, route, request):
    if (request.workspace, request.provider, request.model) != (route.workspace, route.provider, route.model):
        raise HTTPException(409, '隔离工作台、实例或模型不匹配')
    approval = _approval(conn, route)
    if not approval:
        return None
    previous = conn.execute("""SELECT k.* FROM repair_claims d JOIN repair_cases k ON k.id=d.case_id
        WHERE d.attempt=? AND d.policy=? AND d.generation=? AND k.state='analyzing'""",
        (request.attempt, route.fingerprint, approval['generation'])).fetchone()
    if not previous and conn.execute("SELECT 1 FROM repair_claims WHERE attempt=?", (request.attempt,)).fetchone():
        return None
    now = datetime.fromisoformat(db.utc_now())
    if not previous:
        day = now.astimezone(CN).date().isoformat()
        count = conn.execute("""SELECT count(*) FROM repair_claims d JOIN repair_cases k ON k.id=d.case_id
            WHERE k.asset=? AND date(d.claimed,'+8 hours')=?""", (route.asset, day)).fetchone()[0]
        if count >= route.daily_limit:
            return None
    candidates = [previous] if previous else conn.execute(
        "SELECT * FROM repair_cases WHERE asset=? AND state='queued' ORDER BY rowid", (route.asset,))
    for case in candidates:
        evidence = _current(conn, approval, case)
        if not evidence:
            _stale(conn, case['id'])
            continue
        if case['baseline'] != request.baseline or now - datetime.fromisoformat(evidence['checked']) > FRESH:
            continue
        if not previous:
            if not queue.take(conn, case_id=case['id']):
                return None
            conn.execute("""INSERT INTO repair_claims(case_id,attempt,policy,generation,claimed)
                            VALUES (?,?,?,?,?)""", (case['id'], request.attempt, route.fingerprint,
                                                     approval['generation'], db.utc_now()))
        facts = json.loads(evidence['facts'])
        return dict(id=case['id'], batch=case['batch'], baseline=case['baseline'], category=case['category'],
                    expected=facts['expected'], actual=facts['actual'])
    return None


def decline(conn, route, request):
    """The worker durably knows that it never reached the launch boundary."""
    case = conn.execute("""SELECT k.id,k.state FROM repair_claims d JOIN repair_cases k ON k.id=d.case_id
        WHERE d.attempt=? AND d.policy=? AND k.asset=?""",
        (request.attempt, route.fingerprint, route.asset)).fetchone()
    if case and case['state'] != 'stale':
        if case['state'] != 'analyzing':
            raise HTTPException(409, '已进入对话核对或收到回执，不能撤销领取')
        conn.execute("UPDATE repair_cases SET state='stale' WHERE id=?", (case['id'],))
        conn.execute("UPDATE repair_claims SET finished=? WHERE case_id=?", (db.utc_now(), case['id']))
    return {'state': 'stale'}


class Receipt(Attempt):
    case: str = Field(pattern='^[a-f0-9]{32}$')
    state: Literal['review', 'human', 'uncertain', 'failed']
    thread: Identifier | None = None
    run: Identifier | None = None
    digest: Digest | None = None
    reason: str = Field(default='', max_length=180)
    change: str = Field(default='', max_length=180)

    @model_validator(mode='after')
    def complete(self):
        if self.state != 'uncertain' and not (self.thread and self.run):
            raise ValueError('缺少原对话与运行编号')
        if self.state == 'review' and not (self.digest and self.reason and self.change):
            raise ValueError('缺少候选摘要')
        return self


def _safe(value):
    if re.search(r'[\x00-\x1f]|[a-z]:[\\/]|[/\\]|https?:|token|secret|password|密钥|密码|[\w.-]+@|[a-z0-9_-]{26,}', value, re.I):
        return '含敏感信息，详情请在隔离工作台核对'
    return value


def finish(conn, route, result):
    case = conn.execute("""SELECT k.*,d.generation,d.receipt FROM repair_cases k
        JOIN repair_claims d ON d.case_id=k.id WHERE k.id=? AND d.attempt=? AND d.policy=? AND k.asset=?""",
        (result.case, result.attempt, route.fingerprint, route.asset)).fetchone()
    if not case:
        raise HTTPException(409, '找不到匹配的派单')
    receipt = sha256(result.model_dump_json().encode()).hexdigest()
    if case['receipt'] == receipt:
        return {'state': case['state']}
    if (case['receipt'] or case['state'] not in ('analyzing','uncertain')
            or (case['thread_id'] and case['thread_id'] != result.thread)
            or (case['run_id'] and case['run_id'] != result.run)):
        raise HTTPException(409, '已收到终态或对话不匹配')
    if result.thread and conn.execute("SELECT 1 FROM repair_cases WHERE thread_id=? AND id<>?",
                                     (result.thread, result.case)).fetchone():
        raise HTTPException(409, '对话已用于另一张修复单')
    state, note = result.state, ''
    if state != 'uncertain':
        approval = _approval(conn, route)
        if (not registry().enabled or not approval or approval['generation'] != case['generation']
                or not _current(conn, approval, case)):
            state = 'stale'
        elif state == 'review':
            note = json.dumps({'错误原因': _safe(result.reason), '修改内容': _safe(result.change),
                               '处理结果': '隔离区已生成候选，待独立验证，未发布。'}, ensure_ascii=False)
        elif state == 'human':
            note = json.dumps({'错误原因': _safe(result.reason) or '原对话缺少可核验的候选',
                               '处理进度': '已停止自动排查，未发布。', '需要操作': '请在隔离工作台核对原对话。'},
                              ensure_ascii=False)
        else:
            note = json.dumps({'错误原因': 'Codex 排查未完成', '修改内容': '未采用候选',
                               '处理结果': '未发布，请核对原对话。'}, ensure_ascii=False)
        conn.execute("UPDATE repair_claims SET receipt=?,finished=? WHERE case_id=?",
                     (receipt, db.utc_now(), result.case))
    conn.execute("""UPDATE repair_cases SET state=?,thread_id=?,run_id=?,digest=?,note=? WHERE id=?""",
                 (state, result.thread, result.run, result.digest if state=='review' else None, note, result.case))
    return {'state': state}


def describe(conn, owner, watches):
    settings = registry()
    rows = {r['watch_id']: r for r in conn.execute("""SELECT a.* FROM repair_approvals a
        JOIN automation_watches w ON w.id=a.watch_id WHERE w.owner=?""", (owner,))}
    for watch in watches:
        route = lookup(settings, owner, watch['app_uuid'], watch['project'])
        grant = rows.get(watch['id'])
        if route:
            watch['diagnosis_target'] = dict(department=route.department, model=route.model,
                                              daily_limit=route.daily_limit)
        if grant:
            watch['diagnosis'] = 'active' if route and grant['policy'] == route.fingerprint else 'paused'
