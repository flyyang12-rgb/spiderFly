"""Durable admission and evidence for isolated repair workers, separate from cloud observation."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import json
import re
from uuid import uuid4

from .. import database as db
from . import codex, desktop


@dataclass(frozen=True)
class Event:
    asset: str
    department: str
    job: str
    batch: date
    baseline: str
    category: str
    machine: str
    owner: int


def init(conn):
    # Shared by the controller's candidate queue and offline verification drills.
    desktop.init(conn)
    conn.execute("""CREATE TABLE IF NOT EXISTS repair_cases(
        id TEXT PRIMARY KEY, asset TEXT NOT NULL, department TEXT NOT NULL, job TEXT NOT NULL,
        batch TEXT NOT NULL, baseline TEXT NOT NULL, category TEXT NOT NULL,
        machine TEXT NOT NULL, owner INTEGER NOT NULL, state TEXT NOT NULL,
        thread_id TEXT, run_id TEXT, candidate TEXT, lease TEXT, note TEXT NOT NULL DEFAULT '',
        digest TEXT, targets TEXT, tested TEXT, published TEXT,
        created TEXT NOT NULL, UNIQUE(asset,job))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS repair_events(
        asset TEXT NOT NULL, job TEXT NOT NULL, case_id TEXT NOT NULL REFERENCES repair_cases,
        PRIMARY KEY(asset,job))""")
    for column in ('asset', 'department'):
        conn.execute(f"""CREATE UNIQUE INDEX IF NOT EXISTS repair_active_{column}
            ON repair_cases({column}) WHERE state IN ('analyzing','ready','verifying','uncertain')""")
    conn.execute("""CREATE TABLE IF NOT EXISTS repair_effects(
        asset TEXT NOT NULL, batch TEXT NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL,
        case_id TEXT NOT NULL REFERENCES repair_cases, receipt TEXT,
        PRIMARY KEY(asset,batch,action,target))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS repair_notices(
        case_id TEXT NOT NULL REFERENCES repair_cases, owner INTEGER NOT NULL,
        event TEXT NOT NULL, body TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending', receipt TEXT,
        PRIMARY KEY(case_id,owner,event))""")


def enqueue(conn, event: Event, *, retry_finished, still_broken, authorized):
    """Only a trusted source with an independent business check can enqueue a case."""
    if not all(flag is True for flag in (retry_finished, still_broken, authorized)):
        return None
    if (not all((event.asset, event.department, event.job, event.machine, event.owner))
            or not re.fullmatch('[a-f0-9]{64}', event.baseline)
            or event.category not in ('missing_rows', 'mismatch', 'login', 'execution')):
        raise ValueError('修复范围或证据不完整')
    replay = conn.execute("SELECT case_id FROM repair_events WHERE asset=? AND job=?",
                          (event.asset, event.job)).fetchone()
    if replay:
        return replay['case_id']
    existing = conn.execute("""SELECT id FROM repair_cases WHERE asset=? AND batch=?
            AND state IN ('queued','analyzing','ready','verifying','uncertain')""",
            (event.asset, event.batch.isoformat())).fetchone()
    key = existing['id'] if existing else uuid4().hex
    if not existing:
        conn.execute("""INSERT INTO repair_cases
            (id,asset,department,job,batch,baseline,category,machine,owner,state,created)
            VALUES(?,?,?,?,?,?,?,?,?,'queued',?)""", (key, event.asset, event.department, event.job,
                event.batch.isoformat(), event.baseline, event.category, event.machine, event.owner, db.utc_now()))
    conn.execute("INSERT INTO repair_events VALUES (?,?,?)", (event.asset, event.job, key))
    return key


def take(conn, *, case_id=None):
    row = conn.execute("""SELECT * FROM repair_cases q WHERE state='queued' AND NOT EXISTS (
        SELECT 1 FROM repair_cases x WHERE x.state IN ('analyzing','ready','verifying','uncertain')
        AND (x.asset=q.asset OR x.department=q.department))
        AND (? IS NULL OR q.id=?) ORDER BY q.rowid LIMIT 1""", (case_id, case_id)).fetchone()
    if row:
        conn.execute("UPDATE repair_cases SET state='analyzing' WHERE id=? AND state='queued'", (row['id'],))
        return dict(row, state='analyzing')
    return None


def close(conn, case_id, state, reason, change, result):
    if state not in ('human', 'failed', 'succeeded'):
        raise ValueError('无效的修复结果')
    row = conn.execute("SELECT * FROM repair_cases WHERE id=?", (case_id,)).fetchone()
    if not row or row['state'] in ('human', 'failed', 'succeeded', 'uncertain'):
        return False
    if row['lease'] and conn.execute("SELECT 1 FROM repair_desktops WHERE token=?", (row['lease'],)).fetchone():
        raise ValueError('尚未确认电脑已释放')
    if state == 'succeeded':
        raise ValueError('成功必须通过独立验收')
    _record(conn, row, state, reason, change, result)
    return True


def _record(conn, row, state, reason, change, result):
    # Only trusted, locally generated summaries may leave this boundary, never model text or logs.
    fields = ['错误原因', '处理进度', '需要操作'] if state == 'human' else ['错误原因', '修改内容', '处理结果']
    body = json.dumps(dict(zip(fields, (reason, change, result))), ensure_ascii=False)
    conn.execute("UPDATE repair_cases SET state=?,note=? WHERE id=?", (state, body, row['id']))
    conn.execute("""INSERT OR IGNORE INTO repair_notices(case_id,owner,event,body)
        VALUES (?,?,?,?)""", (row['id'], row['owner'], state, body))


def analyze(*, recheck, bindings):
    with db.transaction() as conn:
        case = take(conn)
    if not case:
        return None
    key = case['id']
    binding = bindings.get(case['asset'])
    if not binding or not binding.matches(case):
        with db.transaction() as conn:
            close(conn, key, 'human', '修复绑定与任务不符', '未启动排查', '请核对项目、部门、负责人和执行电脑')
        return key
    try:
        current = recheck(case)
    except Exception:
        with db.transaction() as conn:
            close(conn, key, 'human', '无法核对原批次', '未启动排查', '请检查授权和核验结果')
        return key
    if current is not True:
        with db.transaction() as conn:
            conn.execute("UPDATE repair_cases SET state='stale' WHERE id=? AND state='analyzing'", (key,))
        return key
    try:
        thread, run, proposal = codex.diagnose(case, binding)
    except Exception as exc:
        with db.transaction() as conn:
            reason = str(exc) if isinstance(exc, codex.Unconfirmed) else '请检查隔离环境和原对话'
            close(conn, key, 'human', '无法确认自动排查结果', '未执行真实操作', reason)
        return key
    with db.transaction() as conn:
        if not conn.execute("""UPDATE repair_cases SET thread_id=?,run_id=?,candidate=?
                WHERE id=? AND state='analyzing'""",
                (thread, run, proposal.model_dump_json(), key)).rowcount:
            return key
        if proposal.action == 'human':
            close(conn, key, 'human', '业务证据不足', '已完成初步排查', '请核对原批次和项目规则')
        else:
            conn.execute("UPDATE repair_cases SET state='ready' WHERE id=?", (key,))
    return key


def reserve(key, *, recheck, isolated, digest, targets):
    """Invoke at the serial worker's idle boundary. No real desktop without isolation evidence."""
    if isolated is not True or not re.fullmatch('[a-f0-9]{64}', digest):
        return None
    if not isinstance(targets, (list, tuple)) or not all(isinstance(t, str) and t for t in targets):
        return None
    case = db.fetch_one("SELECT * FROM repair_cases WHERE id=? AND state='ready'", (key,))
    if not case:
        return None
    try:
        current = recheck(case)
    except Exception:
        with db.transaction() as conn:
            if conn.execute("SELECT 1 FROM repair_cases WHERE id=? AND state='ready'", (key,)).fetchone():
                close(conn, key, 'human', '验证前核对失败', '未申请电脑', '请核对版本和运行状态')
        return None
    if current is not True:
        with db.transaction() as conn:
            conn.execute("UPDATE repair_cases SET state='stale' WHERE id=? AND state='ready'", (key,))
        return None
    if case['machine'] != 'controller':
        return _reserve(key, digest, targets)
    if not desktop.controller_round.acquire(blocking=False):
        return None
    try:
        with desktop.admission:
            return _reserve(key, digest, targets)
    finally:
        desktop.controller_round.release()


def _reserve(key, digest, targets):
    with db.transaction() as conn:
        row = conn.execute("SELECT * FROM repair_cases WHERE id=? AND state='ready'", (key,)).fetchone()
        if not row:
            return None
        token = desktop.claim(conn, row['machine'], 'repair', key)
        if token:
            conn.execute("UPDATE repair_cases SET state='verifying',lease=?,digest=?,targets=? WHERE id=?",
                         (token, digest, json.dumps(sorted(set(targets))), key))
        return token


def intent(conn, key, token, action, target):
    """Commit before I/O. A missing receipt is not permission to submit again."""
    if action not in ('fill', 'publish', 'notify') or not target:
        raise ValueError('未登记的业务操作')
    case = conn.execute("SELECT * FROM repair_cases WHERE id=? AND state='verifying'", (key,)).fetchone()
    if not case:
        return False
    if action == 'fill' and (case['tested'] or target not in json.loads(case['targets'])):
        return False
    if action == 'publish' and (not case['tested'] or target != case['digest']):
        return False
    if action == 'notify' and (not case['published'] or target != 'business'):
        return False
    return bool(conn.execute("""INSERT OR IGNORE INTO repair_effects(asset,batch,action,target,case_id)
        SELECT c.asset,c.batch,?,?,c.id FROM repair_cases c JOIN repair_desktops d ON c.lease=d.token
        WHERE c.id=? AND c.lease=? AND c.state='verifying' AND d.uncertain=0 AND d.external_id IS NOT NULL""",
        (action, target, key, token)).rowcount)


def confirm(conn, key, action, target, receipt):
    if not isinstance(receipt, str) or not receipt.strip() or not conn.execute("""UPDATE repair_effects SET receipt=? WHERE case_id=?
            AND action=? AND target=? AND receipt IS NULL""", (receipt, key, action, target)).rowcount:
        raise ValueError('回执缺失或重复')


def interrupt(conn):
    """Run once when recovering a stopped worker, before dispatching any new operation."""
    for row in conn.execute("SELECT * FROM repair_cases WHERE state IN ('analyzing','verifying')").fetchall():
        if row['state'] == 'analyzing':
            close(conn, row['id'], 'human', '排查中断', '启动结果待核对', '请确认原 T3 对话')
        else:
            desktop.uncertain(conn, row['lease'])
            conn.execute("UPDATE repair_cases SET state='uncertain' WHERE id=?", (row['id'],))
    conn.execute("UPDATE repair_notices SET state='uncertain' WHERE state='sending'")


def deliver_one(send):
    """The receiver is bound to the owner at creation, never sourced from a message."""
    with db.transaction() as conn:
        row = conn.execute("""SELECT rowid,* FROM repair_notices WHERE state='pending'
                            ORDER BY rowid LIMIT 1""").fetchone()
        if not row:
            return None
        conn.execute("UPDATE repair_notices SET state='sending' WHERE rowid=?", (row['rowid'],))
    receipt = None
    try:
        receipt = send(row['owner'], row['case_id'], row['event'], json.loads(row['body']))
        if not isinstance(receipt, str) or not receipt.strip():
            receipt = None
        state = 'sent' if receipt else 'uncertain'
    except Exception:
        state = 'uncertain'
    with db.transaction() as conn:
        conn.execute("UPDATE repair_notices SET state=?,receipt=? WHERE rowid=? AND state='sending'",
                     (state, receipt, row['rowid']))
    return state
