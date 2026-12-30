"""Controller-only ShadowBot maintenance. A watch is not a Python task or an editor session."""
from datetime import datetime, timedelta
import json
import re
from threading import Lock
from uuid import uuid4

from fastapi import HTTPException

from ..services import yingdao_read
from .. import database as db
from . import cloud_workflow, local_cases, local_dispatch, local_guard, local_notice, remote_t3, triage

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
    remote_t3.init(conn)


def prepare(row, *, manual=False):
    from .local_admin import source_digest
    try:
        path, root = local_cases.project(row['project'])
        if root.parent != local_cases.controller_workspace():
            raise ValueError()
        source = source_digest(path)
    except (ValueError, OSError, HTTPException):
        raise HTTPException(409, '请核对主控部门目录、项目源码和 AGENTS.md') from None
    remote_host = None
    if remote_t3.configured_host():
        with db.connection() as conn:
            remote_host = remote_t3.require_host(conn)
        target = root.name
    else:
        try:
            target = local_dispatch.workspace(local_dispatch.transport(path), root, allow_empty=True)
        except Exception:
            raise HTTPException(409, '请在主控打开 T3，确认已添加该部门工作台') from None
    account = None
    if not manual:
        try:
            account, _ = local_notice.account(local_notice.cli)
        except Exception:
            raise HTTPException(409, '请检查主控飞书 CLI 本人账号和机器人登录状态') from None
    binding = dict(task=dict(path=str(path), name=row['name'], owner=row['owner'], app=row['app_uuid']),
                   account=account, workspace=target, department=root.name, baseline=source, source=source,
                   provider='codex', model='gpt-6.3-astra')
    if remote_host:
        binding['remote_host_id'] = remote_host['id']
    return binding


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


def _grant(conn, wid, case=None):
    # A manual click authorizes just this attempt. It never creates a subscription.
    if case is not None and (revision := json.loads(case['binding']).get('manual_account')):
        return conn.execute("""SELECT w.id AS watch_id,w.owner,w.app_uuid,w.project,w.revision,w.sync_error,
            a.revision AS account,? AS generation FROM automation_watches w
            JOIN personal_yingdao a ON a.owner=w.owner JOIN users u ON u.id=w.owner
            WHERE w.id=? AND w.revision=? AND a.revision=? AND u.active=1
            AND u.role='super_admin' AND u.deleted_at IS NULL""",
            (case['generation'], wid, case['version'], revision)).fetchone()
    return conn.execute("""SELECT g.*,w.owner,w.app_uuid,w.name,w.project,w.revision,w.sync_error,a.revision AS account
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
    if (local_guard.expired(job['ended'], now, 'cloud') or handled(conn, grant, job)
            or conn.execute("SELECT 1 FROM cloud_t3_attempts WHERE app_uuid=? AND job_uuid=? AND started=?",
                            (app, uid, job['started'])).fetchone()):
        return
    binding = json.loads(grant['binding'])
    binding['task']['name'] = grant['name']
    if original[uid] != 'failed':
        reason = '控制台返回成功但日志有异常，请核对业务结果'
    else:
        reason = triage.assess(conn, latest).action
    _register(conn, grant, job, binding, reason)


def _register(conn, grant, job, binding, reason=''):
    app, uid = grant['app_uuid'], job['job_uuid']
    asset = local_cases.project_asset(binding['task']['path'])
    now = db.utc_now()
    if not reason and local_cases.project_busy(conn, asset):
        reason = '项目已有维护记录，请核对原对话'
    key = uuid4().hex
    is_remote = bool(binding.get('remote_host_id'))
    binding['title'] = cloud_workflow.title(conn, app, binding['task']['name'], job['ended'])
    if not is_remote:
        binding['workflow'] = cloud_workflow.initial(key)
    binding['timing'] = {label: datetime.fromisoformat(job[field]).astimezone(yingdao_read.CN).isoformat()
                         for label, field in (('异常开始北京时间', 'started'), ('异常结束北京时间', 'ended'))}
    binding['timing']['业务日期提示'] = (binding['timing']['异常开始北京时间'][:10] +
                                   ' 为原运行开始日，按原批次和项目规则核对实际业务日，禁止直接使用今天')
    machine = f"host:{binding['remote_host_id']}" if is_remote else 'controller'
    conn.execute("""INSERT INTO repair_cases(id,asset,department,job,batch,baseline,category,machine,owner,state,note,created)
        VALUES (?,?,?,?,'',?,'cloud',?,?,?,?,?)""",
        (key, asset, binding['department'], f"cloud:{app}:{uid}:{job['started']}", binding['source'],
         machine, grant['owner'], 'human' if reason else 'queued', reason, now))
    run = conn.execute("""INSERT INTO cloud_t3_attempts(app_uuid,job_uuid,started,ended,first_seen,case_id)
        VALUES (?,?,?,?,?,?)""", (app, uid, job['started'], job['ended'], now, key)).lastrowid
    conn.execute("""INSERT INTO local_t3_runs(kind,run,task_id,generation,binding,version,case_id)
        VALUES ('cloud',?,?,?,?,?,?)""",
        (run, grant['watch_id'], grant['generation'], json.dumps(binding, ensure_ascii=False), grant['revision'], key))
    if reason:
        local_notice.alert(conn, key, reason, '本次未自动派单', '请查看影刀运行记录')
    return key


def _manual_target(conn, owner, wid, revision, job_id, started, *, open_only=False):
    row = conn.execute("""SELECT w.*,w.id AS watch_id,a.revision AS account
        FROM automation_watches w JOIN personal_yingdao a ON a.owner=w.owner
        JOIN users u ON u.id=w.owner AND u.active=1 AND u.role='super_admin' AND u.deleted_at IS NULL
        WHERE w.id=? AND w.owner=? AND w.revision=?""", (wid, owner, revision)).fetchone()
    if not row:
        raise HTTPException(409, '关注或连接已变更，请刷新')
    existing = conn.execute("""SELECT c.id,c.thread_id,c.state,r.binding,r.task_id,c.owner,r.version,a.id AS attempt_id
        FROM cloud_t3_attempts a JOIN repair_cases c ON c.id=a.case_id
        JOIN local_t3_runs r ON r.case_id=c.id WHERE a.app_uuid=? AND a.job_uuid=? AND a.started=?""",
        (row['app_uuid'], job_id, started)).fetchone()
    if existing:
        if (existing['owner'] != owner or existing['task_id'] != wid or existing['version'] != revision
                or json.loads(existing['binding'])['task']['path'] != row['project']):
            raise HTTPException(409, '该次运行已关联其他维护记录')
        if open_only or not remote_t3.configured_host() or existing['state'] not in ('failed', 'stale'):
            return row, None, existing['id'], None
        retry_case = existing['id']
    else:
        retry_case = None
    job = _latest(conn, wid)
    if (row['sync_error'] or not job or job['job_uuid'] != job_id or job['started'] != started
            or job['state'] != 'failed' or not job['ended'] or handled(conn, row, job)):
        raise HTTPException(409, '运行记录已更新或已处理，请查看最新状态')
    if not row['project'] or local_cases.project_busy(conn, local_cases.project_asset(row['project'])):
        raise HTTPException(409, '请核对项目目录或正在进行的维护')
    if conn.execute('SELECT 1 FROM repair_approvals WHERE watch_id=?', (wid,)).fetchone():
        raise HTTPException(409, '请先关闭原自动排查')
    return row, job, None, retry_case


def debug(owner, wid, revision, job_id, started, audit, *, open_only=False):
    """Reuse a bound thread, or register a one-off case without changing the switch."""
    args = owner, wid, revision, job_id, started
    with db.connection() as conn:
        conn.execute('BEGIN')
        before, _, key, _ = _manual_target(conn, *args, open_only=open_only)
    if not key:
        if open_only:
            raise HTTPException(409, '未找到本次维护，请刷新')
        binding = prepare(before, manual=True)
        with db.transaction() as conn:
            row, job, key, retry_case = _manual_target(conn, *args, open_only=open_only)
            if row['account'] != before['account'] or row['project'] != before['project']:
                raise HTTPException(409, '账号或目录已变更，请刷新')
            if not key:
                if retry_case is not None:
                    conn.execute("DELETE FROM repair_notices WHERE case_id=?", (retry_case,))
                    conn.execute("DELETE FROM cloud_t3_attempts WHERE case_id=?", (retry_case,))
                    conn.execute("DELETE FROM local_t3_runs WHERE case_id=?", (retry_case,))
                    if db.table_exists(conn, 'remote_t3_jobs'):
                        conn.execute("DELETE FROM remote_t3_jobs WHERE case_id=?", (retry_case,))
                    conn.execute("DELETE FROM repair_cases WHERE id=?", (retry_case,))
                binding['manual_account'] = row['account']
                key = _register(conn, dict(row, generation=uuid4().hex), job, binding)
                audit(conn)
    if not open_only:
        local_dispatch.start_one(case_id=key)
    case = db.fetch_one("""SELECT c.thread_id,c.state,c.note,r.binding FROM repair_cases c
        JOIN local_t3_runs r ON r.case_id=c.id WHERE c.id=? AND c.owner=? AND r.task_id=?""", (key, owner, wid))
    if not case:
        raise HTTPException(409, '维护记录已更新，请刷新')
    binding = json.loads(case['binding'])
    title = binding.get('title') or '自动修复 ' + key
    if case['thread_id']:
        try:
            if binding.get('remote_host_id'):
                remote_t3.open_thread(key, case['thread_id'])
            else:
                cloud_workflow.open_thread(binding, case['thread_id'])
        except Exception:
            raise HTTPException(502, f'无法打开原对话，请在 T3 搜索「{title}」') from None
        return dict(opened=True, title=title)
    if case['state'] in ('queued', 'analyzing'):
        return dict(opened=False, title=title)
    raise HTTPException(409, case['note'] or '未取得对话，请核对维护记录')


def check(conn, case, facts=None):
    grant = _grant(conn, case['task_id'], case)
    if not grant or grant['generation'] != case['generation']:
        return '已关闭自动维护或绑定已变更'
    job = _latest(conn, case['task_id'])
    attempt = conn.execute("SELECT * FROM cloud_t3_attempts WHERE id=?", (case['run'],)).fetchone()
    task = json.loads(case['binding'])['task']
    if task['app'] != grant['app_uuid'] or task['path'] != grant['project'] or task['owner'] != grant['owner']:
        return '账号或项目已变化'
    if (not grant['sync_error'] and attempt and job and job['state'] == 'success'
            and case['state'] in ('analyzing', 'uncertain') and facts and facts.get('cloud_machine')
            and (job['job_uuid'], job['started'], job['ended'], job['machine']) ==
                (facts['successful_run'], facts['started'], facts['ended'], facts['cloud_machine'])
            and not handled(conn, grant, attempt)):
        return ''
    if (grant['sync_error'] or not job or job['state'] != 'failed' or not attempt
            or any(job[k] != attempt[k] for k in ('job_uuid','started','ended')) or handled(conn, grant, job)):
        return '原运行已变化、已处理或正在重跑'
    return ''


def _assessment(conn, case):
    job = _latest(conn, case['task_id'])
    analysis = triage.assess(conn, job)
    seen = conn.execute('SELECT first_seen FROM cloud_t3_attempts WHERE id=?', (case['run'],)).fetchone()
    age = datetime.fromisoformat(db.utc_now()) - datetime.fromisoformat(seen[0])
    if analysis.pending and age >= triage.ANALYSIS_WAIT and triage.cloud_route(job['reason']).login_unconfirmed:
        # The original log is sufficient. Admission still checks the current attempt and its logs.
        analysis = analysis._replace(pending=False)
    return analysis, age


def screen(case):
    with db.connection() as conn:
        conn.execute('BEGIN')
        reason = check(conn, case)
        if not reason:
            analysis, age = _assessment(conn, case)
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
    if age >= timedelta(seconds=30) or json.loads(case['binding']).get('manual_account'):
        return '', analysis.summary


def evidence(case, summary):
    """Confirm the same final error from the control plane immediately before admission."""
    from ..services import watch_sync
    with db.connection() as conn:
        if check(conn, case):
            return None
        grant = _grant(conn, case['task_id'], case)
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
    from ..services.yingdao_read import Unavailable
    try:
        lines, _ = watch_sync.attempt_logs(client.logs(job['job_uuid'], 1), job)
    except (Unavailable, OSError, HTTPException):
        lines = []
    timed = [l for l in lines if watch_sync._log_time(l.get('time'), job['started'][:10])]
    selected = [l for l in timed if l['is_error']] or timed
    phase = triage.cloud_phase((job['reason'], current['reason'], summary), timed)
    excerpt = '\n'.join(triage.clean(f"{watch_sync._log_time(l['time'], job['started'][:10]):%H:%M:%S} "
                                     f"{l.get('level') or ''} {text}") for l in reversed(selected[:6])
                        if (text := triage.clean(l['text']))).strip()
    if not excerpt:
        phase = 'diagnose'
    return {'初步分析': summary, '原始日志': excerpt[-1500:] or triage.clean(current['reason'] or '')}, phase


def confirmed(conn, case, expected):
    """Recheck after external reads, in the same transaction that takes the case."""
    analysis, _ = _assessment(conn, case)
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
        watch['can_debug_cloud'] = bool(watch['project'])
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
                        job.get('failure_pending') or triage.cloud_action(job)):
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
        SELECT a.job_uuid,a.started,c.state,c.created,c.note,r.finished,c.thread_id IS NOT NULL AS has_thread,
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
                original['maintenance'] = dict(label='失败', note=row['note'], has_thread=bool(row['has_thread']))
            continue
        # Only the checked short fields are visible in the drawer.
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
