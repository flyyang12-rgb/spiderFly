"""Read-only watch evidence. A separate approval and independent check are required for dispatch."""
from datetime import datetime
import json

from fastapi import HTTPException

from .. import database as db


def configure(conn, owner, watch_id, revision, enabled):
    row = conn.execute("""SELECT w.project,w.revision,a.revision AS account
        FROM automation_watches w LEFT JOIN personal_yingdao a ON a.owner=w.owner
        WHERE w.id=? AND w.owner=?""", (watch_id, owner)).fetchone()
    if not row:
        raise HTTPException(404, '未找到这条关注')
    if row['revision'] != revision:
        raise HTTPException(409, '关注已变更，请刷新后重试')
    if not enabled:
        conn.execute('DELETE FROM repair_observers WHERE watch_id=?', (watch_id,))
    elif not row['account'] or not row['project']:
        raise HTTPException(409, '请先连接影刀并绑定项目')
    else:
        enabled_now = conn.execute("""INSERT OR IGNORE INTO repair_observers
            (watch_id,watch_revision,account_revision,enabled_at) VALUES (?,?,?,?)""",
                     (watch_id, revision, row['account'], db.utc_now()))
        if enabled_now.rowcount:
            conn.execute('DELETE FROM repair_observations WHERE watch_id=?', (watch_id,))


def classify(raw_state, display_state, *, resolved=False, recovered=False, active=False):
    if resolved or recovered:
        return 'handled'
    if active:
        return 'running'
    if raw_state == 'success':
        return 'check_log' if display_state == 'failed' else 'no_error'
    return 'check_failure' if raw_state == 'failed' else 'skip'


def observe(conn, watch, jobs, original):
    """Do not promote red log lines to source failures. Only consider new, ended runs."""
    row = conn.execute("""SELECT o.enabled_at FROM repair_observers o
        JOIN automation_watches w ON w.id=o.watch_id
        JOIN users u ON u.id=w.owner
        WHERE o.watch_id=? AND w.owner=? AND w.revision=o.watch_revision
          AND o.account_revision=? AND u.role='super_admin' AND u.active=1 AND u.deleted_at IS NULL""",
                       (watch['id'], watch['owner'], watch['key_revision'])).fetchone()
    if not row:
        return
    since = datetime.fromisoformat(row['enabled_at'])
    now = db.utc_now()
    records = []
    for job in jobs:
        key = job['job_uuid']
        if original[key] not in ('failed', 'success') or not job.get('ended'):
            continue
        try:
            started = datetime.fromisoformat(job.get('triggered') or job.get('started') or '')
            ended = datetime.fromisoformat(job['ended'])
            if not since < started <= ended:
                continue
        except (TypeError, ValueError):
            continue
        records.append((watch['id'], key, original[key], classify(original[key], job['state']), now))
    # The source cache may have trimmed an older page in the same transaction.
    conn.executemany("""INSERT OR IGNORE INTO repair_observations
        SELECT j.watch_id,j.job_uuid,?,?,? FROM automation_jobs j WHERE j.watch_id=? AND j.job_uuid=?""",
                     [(raw, result, stamp, wid, key) for wid, key, raw, result, stamp in records])


def attach(conn, owner, watches, jobs):
    """Attach evidence to the exact run. Handled/recovery status may change after ingestion."""
    enabled = {r['watch_id']: r['enabled_at'] for r in conn.execute("""
        SELECT o.watch_id,o.enabled_at FROM repair_observers o
        JOIN automation_watches w ON w.id=o.watch_id AND w.revision=o.watch_revision
        JOIN personal_yingdao a ON a.owner=w.owner AND a.revision=o.account_revision
        JOIN users u ON u.id=w.owner AND u.role='super_admin' AND u.active=1 AND u.deleted_at IS NULL
        WHERE w.owner=?""", (owner,))}
    for wid, watch in watches.items():
        if wid in enabled:
            watch['observing'] = True
    candidates = {(j['watch_id'], j['job_uuid']): j for j in jobs if j['watch_id'] in enabled}
    if not candidates:
        return
    # Keep query size bounded independently of how many cloud watches exist.
    keys = list(candidates)
    for offset in range(0, len(keys), 300):
        batch = keys[offset:offset + 300]
        pairs = ','.join('(?,?)' for _ in batch)
        for item in conn.execute(f"""WITH selected(wid,job) AS (VALUES {pairs})
            SELECT o.*, r.run_key IS NOT NULL AS resolved, a.since, c.decision AS verdict,
              k.state AS phase,k.note,k.id AS ticket,k.digest,
              (SELECT state FROM issue_recoveries WHERE owner=? AND source='yingdao_cloud'
               AND run_key=o.watch_id||':'||o.job_uuid ORDER BY id DESC LIMIT 1) AS recovery
            FROM selected s JOIN repair_observations o ON o.watch_id=s.wid AND o.job_uuid=s.job
            JOIN automation_jobs j ON j.watch_id=o.watch_id AND j.job_uuid=o.job_uuid
            LEFT JOIN repair_approvals a ON a.watch_id=o.watch_id
                AND julianday(coalesce(nullif(j.triggered,''),j.started))>julianday(a.since)
            LEFT JOIN repair_checks c ON c.watch_id=a.watch_id AND c.generation=a.generation AND c.job_uuid=o.job_uuid
            LEFT JOIN repair_cases k ON k.id=c.case_id AND k.asset=a.asset
            LEFT JOIN issue_resolutions r ON r.scope=? AND r.source='yingdao_cloud'
                AND r.run_key=o.watch_id||':'||o.job_uuid""",
                [n for pair in batch for n in pair] + [owner, f'user:{owner}']):
            if item['observed_at'] < enabled[item['watch_id']]:
                continue
            job = candidates[item['watch_id'], item['job_uuid']]
            decision = classify(item['raw_state'], job['state'], resolved=item['resolved'],
                                recovered=item['recovery'] == 'success',
                                active=item['recovery'] in ('pending', 'running'))
            job['observation'] = dict(raw_state=item['raw_state'], decision=decision)
            if item['since']:
                phase = item['verdict'] if item['verdict'] in ('clear','stale','waiting') else item['phase']
                job['observation']['diagnosis'] = dict(state=phase or 'checking', case=item['ticket'],
                    digest=item['digest'], summary=json.loads(item['note']) if item['note'] else None)
