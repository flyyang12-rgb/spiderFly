"""Controller-only ShadowBot maintenance. A watch is not a Python task or an editor session."""
from datetime import datetime, timedelta
from hashlib import sha256
import json
import re
from threading import Lock
from uuid import uuid4

from fastapi import HTTPException

from .. import config, database as db
from . import local_cases, local_dispatch, local_guard, local_notice, triage

_toggle = Lock()
_RETRY = re.compile(r'等待重试|即将重试|正在重试|稍后重试|重试中|等待重跑|retrying|retry scheduled', re.I)


def init(conn):
    # Deleting an observer on rebind, disconnect or unfollow also revokes the stronger permission.
    conn.execute("""CREATE TABLE IF NOT EXISTS cloud_t3_grants(
        watch_id INTEGER PRIMARY KEY REFERENCES repair_observers(watch_id) ON DELETE CASCADE,
        generation TEXT UNIQUE NOT NULL, since TEXT NOT NULL, binding TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS cloud_t3_attempts(
        id INTEGER PRIMARY KEY, app_uuid TEXT NOT NULL, job_uuid TEXT NOT NULL,
        started TEXT NOT NULL, ended TEXT NOT NULL, first_seen TEXT NOT NULL,
        case_id TEXT UNIQUE NOT NULL REFERENCES repair_cases(id),
        UNIQUE(app_uuid,job_uuid,started))""")
    conn.execute("""CREATE VIEW IF NOT EXISTS current_t3_generations AS
        SELECT generation FROM local_t3_grants UNION ALL SELECT generation FROM cloud_t3_grants""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS revoke_cloud_maintenance AFTER DELETE ON cloud_t3_grants
        BEGIN
        UPDATE repair_cases SET state='stale',note='已关闭自动维护'
            WHERE state IN ('queued','review') AND id IN
            (SELECT case_id FROM local_t3_runs WHERE kind='cloud' AND generation=OLD.generation);
        UPDATE repair_notices SET state='cancelled' WHERE state='pending' AND case_id IN
            (SELECT case_id FROM local_t3_runs WHERE kind='cloud' AND generation=OLD.generation);
        END""")


def prepare(row):
    from .local_admin import source_digest
    try:
        path, root = local_cases.project(row['project'])
        workspace = next((p for p in config.PROJECT_ROOT.parents if p.name.casefold() == 'workspace'), None)
        if not workspace or root.parent != workspace:
            raise ValueError()
        source = source_digest(path)
    except (ValueError, OSError, HTTPException):
        raise HTTPException(409, '请核对主控部门目录、项目源码和 AGENTS.md') from None
    try:
        target = local_dispatch.workspace(local_dispatch.transport(path), root, allow_empty=True)
    except Exception:
        raise HTTPException(409, '请在主控打开 T3，确认已添加该部门工作台') from None
    try:
        account, _ = local_notice.account(local_notice.cli)
    except Exception:
        raise HTTPException(409, '请检查主控飞书 CLI 本人账号和机器人登录状态') from None
    return dict(task=dict(path=str(path), name=row['name'], owner=row['owner'], app=row['app_uuid']),
                account=account, workspace=target, department=root.name, baseline=source, source=source,
                provider='codex', model='gpt-6.3-astra')


def configure(owner, wid, revision, enabled, audit):
    from ..services import repair_observation
    with _toggle:
        before = db.fetch_one("""SELECT w.*,a.revision AS account FROM automation_watches w
            LEFT JOIN personal_yingdao a ON a.owner=w.owner WHERE w.id=? AND w.owner=?""", (wid, owner))
        if not before:
            raise HTTPException(404, '未找到这条关注')
        if before['revision'] != revision:
            raise HTTPException(409, '关注已变更，请刷新')
        if enabled:
            if not before['project'] or not before['account']:
                raise HTTPException(409, '请先连接影刀并绑定项目目录')
            if db.fetch_one('SELECT 1 FROM cloud_t3_grants WHERE watch_id=?', (wid,)):
                return
            binding = prepare(before)  # filesystem and CLI work outside SQLite's write lock
        with db.transaction() as conn:
            if enabled:
                if not conn.execute("""SELECT 1 FROM automation_watches w JOIN personal_yingdao a ON a.owner=w.owner
                    JOIN users u ON u.id=w.owner WHERE w.id=? AND w.owner=? AND w.revision=? AND a.revision=?
                    AND w.app_uuid=? AND w.project=? AND u.role='super_admin' AND u.active=1 AND u.deleted_at IS NULL""",
                    (wid, owner, revision, before['account'], before['app_uuid'], before['project'])).fetchone():
                    raise HTTPException(409, '账号或项目已变更，请刷新')
                if conn.execute("SELECT 1 FROM repair_approvals WHERE watch_id=?", (wid,)).fetchone():
                    raise HTTPException(409, '请先关闭原自动排查')
            repair_observation.configure(conn, owner, wid, revision, enabled)
            if enabled:
                conn.execute("INSERT INTO cloud_t3_grants VALUES(?,?,?,?)",
                             (wid, uuid4().hex, db.utc_now(), json.dumps(binding, ensure_ascii=False)))
            audit(conn)


def _grant(conn, wid):
    return conn.execute("""SELECT g.*,w.owner,w.app_uuid,w.project,w.revision,w.sync_error,a.revision AS account
        FROM cloud_t3_grants g JOIN repair_observers o ON o.watch_id=g.watch_id
        JOIN automation_watches w ON w.id=g.watch_id AND w.revision=o.watch_revision
        JOIN personal_yingdao a ON a.owner=w.owner AND a.revision=o.account_revision
        JOIN users u ON u.id=w.owner AND u.role='super_admin' AND u.active=1 AND u.deleted_at IS NULL
        WHERE g.watch_id=?""", (wid,)).fetchone()


def _latest(conn, wid):
    return conn.execute("""SELECT * FROM automation_jobs WHERE watch_id=?
        ORDER BY coalesce(started,triggered) DESC,triggered DESC,ended DESC,job_uuid DESC LIMIT 1""",
        (wid,)).fetchone()


def handled(conn, grant, job):
    key = f"{grant['watch_id']}:{job['job_uuid']}"
    return conn.execute("""SELECT 1 FROM issue_resolutions WHERE source='yingdao_cloud' AND scope=?
        AND run_key=? AND julianday(resolved_at)>=julianday(?)
        UNION ALL SELECT 1 FROM issue_recoveries WHERE app_uuid=? AND (state IN ('pending','running')
        OR (owner=? AND source='yingdao_cloud' AND run_key=? AND julianday(created_at)>=julianday(?))) LIMIT 1""",
        (f"user:{grant['owner']}", key, job['started'], grant['app_uuid'], grant['owner'], key, job['started'])).fetchone()


def observe(conn, watch, jobs, original):
    """Called only from the controller's successful cloud sync, never from a page read."""
    grant = _grant(conn, watch['id'])
    if not grant or grant['account'] != watch['key_revision'] or grant['owner'] != watch['owner']:
        return
    latest = _latest(conn, watch['id'])
    if not latest:
        return
    job = next((j for j in jobs if j['job_uuid'] == latest['job_uuid'] and j['started'] == latest['started']
                and j['ended'] == latest['ended'] and j['state'] == latest['state']), None)
    if not job:
        return
    conn.execute("""UPDATE repair_cases SET state='stale',note='原运行已恢复或已有新的执行'
        WHERE state='queued' AND id IN (SELECT a.case_id FROM cloud_t3_attempts a
        JOIN local_t3_runs r ON r.case_id=a.case_id WHERE r.generation=?
        AND (a.job_uuid<>? OR a.started IS NOT ? OR a.ended IS NOT ? OR ?<>'failed'))""",
        (grant['generation'], job['job_uuid'], job['started'], job['ended'], job['state']))
    if job['state'] != 'failed' or not job['started'] or not job['ended']:
        return
    now = db.utc_now()
    try:
        trigger = datetime.fromisoformat(job.get('triggered') or job['started'])
        start, end = map(datetime.fromisoformat, (job['started'], job['ended']))
        if not (datetime.fromisoformat(grant['since']) < trigger <= start <= end <= datetime.fromisoformat(now)):
            return
    except (ValueError, TypeError):
        return
    app, uid = grant['app_uuid'], job['job_uuid']
    if (local_guard.expired(job['ended'], now) or handled(conn, grant, job)
            or conn.execute("SELECT 1 FROM cloud_t3_attempts WHERE app_uuid=? AND job_uuid=? AND started=?",
                            (app, uid, job['started'])).fetchone()):
        return
    binding = json.loads(grant['binding'])
    asset = local_cases.project_asset(binding['task']['path'])
    if original[uid] != 'failed':
        reason = '控制台返回成功但日志有异常，请核对业务结果'
    else:
        reason = triage.assess(conn, latest).action
    if not reason and local_cases.project_busy(conn, asset):
        reason = '项目已有维护记录，请核对原对话'
    signature = sha256(f"{asset}\0{binding['source']}\0{job['reason'] or uid}".encode()).hexdigest()
    if not reason and conn.execute("""SELECT 1 FROM local_t3_runs r JOIN repair_cases c ON c.id=r.case_id
            JOIN cloud_t3_attempts a ON a.case_id=c.id WHERE c.asset=? AND
            (a.job_uuid=? OR (r.fingerprint=? AND julianday(c.created)>julianday(?)-1))
            AND (c.thread_id IS NOT NULL OR r.thread_pending=1 OR c.state IN ('analyzing','uncertain'))""",
            (asset, uid, signature, now)).fetchone():
        reason = '同一故障已派过单，请核对原对话'
    key = uuid4().hex
    conn.execute("""INSERT INTO repair_cases(id,asset,department,job,batch,baseline,category,machine,owner,state,note,created)
        VALUES (?,?,?,?,'',?,'cloud','controller',?,?,?,?)""",
        (key, asset, binding['department'], f"cloud:{app}:{uid}:{job['started']}", binding['source'],
         grant['owner'], 'human' if reason else 'queued', reason, job['ended']))
    run = conn.execute("""INSERT INTO cloud_t3_attempts(app_uuid,job_uuid,started,ended,first_seen,case_id)
        VALUES (?,?,?,?,?,?)""", (app, uid, job['started'], job['ended'], now, key)).lastrowid
    conn.execute("""INSERT INTO local_t3_runs(kind,run,task_id,generation,binding,version,case_id,fingerprint)
        VALUES ('cloud',?,?,?,?,?,?,?)""",
        (run, watch['id'], grant['generation'], grant['binding'], grant['revision'], key, signature))
    if reason:
        local_notice.alert(conn, key, reason, '本次未自动派单', '请查看影刀运行记录')


def check(conn, case):
    grant = _grant(conn, case['task_id'])
    if not grant or grant['generation'] != case['generation']:
        return '已关闭自动维护或绑定已变更'
    job = _latest(conn, case['task_id'])
    attempt = conn.execute("SELECT * FROM cloud_t3_attempts WHERE id=?", (case['run'],)).fetchone()
    task = json.loads(case['binding'])['task']
    if task['app'] != grant['app_uuid'] or task['path'] != grant['project'] or task['owner'] != grant['owner']:
        return '账号或项目已变化'
    if case['state'] in ('analyzing', 'uncertain') and job and job['state'] == 'success':
        # A later success is only evidence for the verifier, never success by itself.
        return ''
    if (grant['sync_error'] or not job or job['state'] != 'failed' or not attempt
            or any(job[k] != attempt[k] for k in ('job_uuid','started','ended')) or handled(conn, grant, job)):
        return '原运行已变化、已处理或正在重跑'
    return ''


def screen(case):
    with db.connection() as conn:
        conn.execute('BEGIN')
        reason = check(conn, case)
        if not reason:
            analysis = triage.assess(conn, _latest(conn, case['task_id']))
            seen = conn.execute('SELECT first_seen FROM cloud_t3_attempts WHERE id=?', (case['run'],)).fetchone()
            age = datetime.fromisoformat(db.utc_now()) - datetime.fromisoformat(seen[0])
            if analysis.action:
                reason = analysis.action
            elif analysis.pending:
                if age < triage.ANALYSIS_WAIT:
                    return
                reason = '初步分析未及时完成，请人工核对本次运行'
    if reason:
        with db.transaction() as conn:
            local_guard.stop(conn, case, reason)
        return
    # The first snapshot alone cannot distinguish a terminal failure from a retry in progress.
    if age >= timedelta(seconds=30):
        return '', analysis.summary


def evidence(case, summary):
    """Confirm the same final error from the control plane immediately before admission."""
    from ..services import watch_sync
    with db.connection() as conn:
        if check(conn, case):
            return None
        grant = _grant(conn, case['task_id'])
        job = dict(_latest(conn, case['task_id']))
    revision, client = watch_sync.connection(grant['owner'])
    if revision != grant['account']:
        return None
    jobs = client.jobs(grant['app_uuid'])
    current = max(jobs, key=lambda j: (j.get('started') or j.get('triggered') or '',
                  j.get('triggered') or '', j.get('ended') or '', j['job_uuid']), default=None)
    if (not current or current['state'] != 'failed'
            or any(job[k] != current[k] for k in ('job_uuid','started','ended','triggered'))
            or _RETRY.search(current['reason'] or '')):
        return None
    if action := triage.manual_action(current['reason']):
        raise triage.ManualRequired(action)
    if summary:
        return {'异常': summary}
    lines, _ = watch_sync.attempt_logs(client.logs(job['job_uuid'], 1), job)
    timed = [l for l in lines if watch_sync._log_time(l.get('time'), job['started'][:10])]
    selected = [l for l in timed if l['is_error']] or timed
    if action := triage.manual_action(*(line['text'] for line in selected)):
        raise triage.ManualRequired(action)
    excerpt = triage.clean('\n'.join(l['text'] for l in reversed(selected[:6])))
    return {'日志': excerpt}


def confirmed(conn, case, expected):
    """Recheck after external reads, in the same transaction that takes the case."""
    analysis = triage.assess(conn, _latest(conn, case['task_id']))
    if analysis.action:
        local_guard.stop(conn, case, analysis.action)
        return False
    return not analysis.pending and analysis.summary == expected


def describe(conn, owner, watches):
    enabled = {r[0] for r in conn.execute("""SELECT g.watch_id FROM cloud_t3_grants g
        JOIN automation_watches w ON w.id=g.watch_id WHERE w.owner=?""", (owner,))}
    for watch in watches:
        watch['maintenance_enabled'] = watch['id'] in enabled or watch.get('diagnosis') == 'active'
        watch['can_maintain'] = True
        for item in (watch, *watch['plans']):
            job = item.get('latest')
            if not job:
                continue
            attempt = conn.execute("""SELECT a.id FROM cloud_t3_attempts a
                JOIN repair_cases c ON a.case_id=c.id JOIN local_t3_runs r ON c.id=r.case_id
                WHERE a.app_uuid=? AND c.owner=? AND r.task_id=? AND (
                  (a.job_uuid=? AND a.started=?) OR
                  (c.state='succeeded' AND json_extract(r.evidence,'$.successful_run')=?
                    AND json_extract(r.evidence,'$.started')=?))
                ORDER BY c.state='succeeded' DESC LIMIT 1""",
                (watch['app_uuid'], owner, watch['id'], job['job_uuid'], job['started'],
                 job['job_uuid'], job['started'])).fetchone()
            if attempt:
                status = local_cases.status(conn, 'cloud', attempt['id'])
                if status and status['label'] == '等待排错' and (
                        job.get('failure_pending') or triage.action_for(job)):
                    # Keep manual-start protection without showing "维护中" before triage.
                    status['label'] = ''
                job['maintenance'] = status


def _elapsed(created, finished):
    seconds = int((datetime.fromisoformat(finished) - datetime.fromisoformat(created)).total_seconds())
    if seconds < 0:
        return ''
    minutes, seconds = divmod(seconds, 60)
    return (f'{minutes} 分 ' if minutes else '') + f'{seconds} 秒'


def attach_history(conn, watch, jobs):
    """Only the failed attempt and its independently verified run share a result."""
    runs = {(job['job_uuid'], job['started']): job for job in jobs}
    if not runs:
        return
    # A console retry can reuse the same UUID with a new start time. Never match by UUID alone.
    rows = conn.execute("""WITH page AS (SELECT value FROM json_each(?))
        SELECT a.job_uuid,a.started,c.state,c.created,c.note,r.finished,
               json_extract(r.evidence,'$.successful_run') AS verified_job,
               json_extract(r.evidence,'$.started') AS verified_start,
               json_extract(r.evidence,'$.verification') AS verification
        FROM local_t3_runs r JOIN cloud_t3_attempts a ON a.case_id=r.case_id AND a.id=r.run
        JOIN repair_cases c ON c.id=r.case_id
        WHERE r.kind='cloud' AND r.task_id=? AND a.app_uuid=? AND c.owner=?
          AND (c.state='failed' OR (c.state='succeeded' AND r.finished IS NOT NULL AND r.evidence IS NOT NULL))
          AND (a.job_uuid IN page OR json_extract(r.evidence,'$.successful_run') IN page)""",
        (json.dumps([job['job_uuid'] for job in jobs]), watch['id'], watch['app_uuid'], watch['owner']))
    for row in rows:
        original = runs.get((row['job_uuid'], row['started']))
        if row['state'] == 'failed':
            if original:
                original['maintenance'] = {'label': '失败'}
            continue
        # These three fields have already passed the private card's short-text checks.
        # The evidence, message identifiers and T3 conversation never leave the controller.
        fields = json.loads(row['note'])
        result = dict(label='维护成功', original=row['job_uuid'], summary=dict(
            cause=fields['错误原因'], fix=fields['修改内容'],
            verification=row['verification'] or fields['处理结果'],
            elapsed=_elapsed(row['created'], row['finished'])))
        if original:
            original['maintenance'] = result
        verified = runs.get((row['verified_job'], row['verified_start']))
        if verified and verified['state'] == 'success':
            verified['maintenance'] = result


def check_manual(conn, owner, wid, job, started):
    row = conn.execute("""SELECT w.project,j.started,j.triggered FROM automation_watches w
        JOIN automation_jobs j ON j.watch_id=w.id WHERE w.owner=? AND w.id=? AND j.job_uuid=?""",
        (owner, wid, job)).fetchone()
    if not row or (row['started'] or row['triggered']) != started:
        raise HTTPException(409, '运行记录已更新，请重新查看')
    if row['project'] and local_cases.project_busy(conn, local_cases.project_asset(row['project'])):
        raise HTTPException(409, '这个项目正在维护，请查看原维护记录')
