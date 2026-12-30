"""Owner-scoped recovery attempts. The original trigger histories stay read-only."""
from datetime import datetime, timedelta
from typing import Literal
from threading import Lock
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from .. import database as db, security
from ..repairs import desktop, local_cases
from ..services import cloud_yingdao_runner as cloud, local_yingdao_runner as runner, watch_sync
from ..services.yingdao_read import Unavailable, identifier
from .issue_resolutions import CN, _check_origin, _parse_day, _validate_run_key
from .local_automations import viewer

router = APIRouter(prefix='/api/issue-recoveries', dependencies=[Depends(security.ready_user), Depends(_check_origin)])
# One controller worker. Serialize check/dispatch/save without holding SQLite during a CLI call.
_dispatch_lock = desktop.admission
_cloud_lock = Lock()
_ACTIVE = ('pending', 'running')
_FIELDS = ('id', 'source', 'run_key', 'day', 'app_uuid', 'app_name', 'runner', 'machine', 'state',
           'reason', 'started_at', 'ended_at', 'created_at', 'updated_at')


class RerunPayload(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    source: Literal['yingdao_cloud', 'yingdao_personal']
    run_key: str = Field(min_length=1, max_length=200)
    app_uuid: UUID
    day: str | None = Field(default=None, max_length=10)
    name: str = Field(default='', max_length=200)


class CloudRerunPayload(RerunPayload):
    source: Literal['yingdao_cloud']
    schedule_id: UUID
    client_id: UUID
    machine: str = Field(min_length=1, max_length=100)
    attempt: str = Field(min_length=1, max_length=48)
    previous_id: int = Field(ge=0)


def _local_user(request: Request, user=Depends(security.ready_user)):
    if not viewer(request)['can_open_local_apps']:
        raise HTTPException(403, '仅主控电脑支持影刀重跑。其他电脑请在本地确认结果后点击“标记已处理”')
    return user


def _target(payload, owner):
    _validate_run_key(payload.source, payload.run_key)
    prefix, _, job = payload.run_key.partition(':')
    app = str(payload.app_uuid)
    if payload.source == 'yingdao_personal':
        if prefix != app or not job or identifier(job) != job:
            raise HTTPException(422, '个人触发器运行编号与应用不匹配')
        return payload.name
    watch = db.fetch_one(
        """SELECT w.name,w.project FROM automation_watches w JOIN automation_jobs j ON w.id=j.watch_id
           WHERE w.id=? AND w.owner=? AND w.app_uuid=? AND j.job_uuid=?""",
        (prefix, owner, app, job),
    )
    if not watch or str(int(prefix)) != prefix:
        raise HTTPException(404, '未找到这条运行记录')
    if watch['project']:
        with db.connection() as conn:
            if local_cases.project_busy(conn, local_cases.project_asset(watch['project'])):
                raise HTTPException(409, '该目录有 Python 任务正在维护，请等维护结束后再重跑')
    return watch['name']


def _owned(recovery_id, owner):
    if not 0 < recovery_id < 2**63:
        raise HTTPException(404, '未找到这条重跑记录')
    row = db.fetch_one('SELECT * FROM issue_recoveries WHERE id=? AND owner=?', (recovery_id, owner))
    if not row:
        raise HTTPException(404, '未找到这条重跑记录')
    return row


def _public(row, sync_error=''):
    return {**{field: row[field] for field in _FIELDS}, 'sync_error': sync_error}


def _audit(conn, request, user, action, row):
    security.write_audit(
        request, user, action, target_type='local_automation', target_id=row['id'],
        summary=f"{row['app_name'] or row['app_uuid']}（{row['source']} {row['run_key']}）"
                + (f" · {row['machine']}" if row['machine'] else ''), conn=conn,
    )


def _update(conn, row, status):
    conn.execute(
        """UPDATE issue_recoveries SET state=?, reason=?, started_at=coalesce(?,started_at),
           ended_at=?, updated_at=? WHERE id=? AND owner=?""",
        (status['state'], status.get('reason') or '', status.get('started_at'), status.get('ended_at'),
         db.utc_now(), row['id'], row['owner']),
    )
    return conn.execute('SELECT * FROM issue_recoveries WHERE id=?', (row['id'],)).fetchone()


def _lock_for(row):
    return _cloud_lock if row['runner'] == cloud.RUNNER else _dispatch_lock


def _sync(row, *, force=False):
    if row['state'] not in _ACTIVE:
        return _public(row)
    try:
        if row['runner'] == cloud.RUNNER:
            if not force and datetime.fromisoformat(db.utc_now()) - datetime.fromisoformat(row['updated_at']) < timedelta(seconds=30):
                return _public(row)
            status = cloud.query(row)
        else:
            status = runner.query_local_run_status(row['local_scope'], row['recovery_task_id'])
    except Unavailable as err:
        return _public(row, str(err))
    with db.transaction() as conn:
        return _public(_update(conn, row, status))


@router.get('')
def list_recoveries(request: Request, day: str | None = None, user=Depends(security.ready_user)):
    day = _parse_day(day)
    local = viewer(request)['can_open_local_apps']
    rows = db.fetch_all(
        """SELECT * FROM issue_recoveries WHERE id IN (
               SELECT max(id) FROM issue_recoveries WHERE owner=? AND day=? GROUP BY source, run_key
           ) ORDER BY id DESC""", (user['id'], day),
    )
    items = []
    for row in rows:
        if local and row['state'] in _ACTIVE:
            with _lock_for(row):
                # Another request may have stopped or finished this attempt while we waited.
                items.append(_sync(_owned(row['id'], user['id'])))
        else:
            items.append(_public(row))
    return {'day': day, 'can_local_rerun': local, 'can_cloud_rerun': local, 'items': items}


@router.post('/local-yingdao')
def start_recovery(payload: RerunPayload, request: Request, user=Depends(_local_user)):
    day = _parse_day(payload.day)
    owner = user['id']
    cutoff = (datetime.now(CN).date() - timedelta(days=30)).isoformat()
    if day < cutoff:
        raise HTTPException(422, '重跑日期已超出记录保留范围')
    with _dispatch_lock:
        if payload.source != 'yingdao_personal':
            raise HTTPException(409, '云触发器请刷新后在调度机运行')
        name = _target(payload, owner)
        if desktop.reserved():
            raise HTTPException(409, '自动修复正在占用本机，待收尾确认后再重跑')
        active = db.fetch_one(
            """SELECT * FROM issue_recoveries WHERE owner=? AND source=? AND run_key=?
               AND state IN ('pending','running') ORDER BY id DESC LIMIT 1""",
            (owner, payload.source, payload.run_key),
        )
        if active and _sync(active)['state'] in _ACTIVE:
            raise HTTPException(409, '该应用正在重跑中，请等待本次运行结束')
        try:
            run = runner.start_local_run(str(payload.app_uuid))
        except Unavailable as err:
            raise HTTPException(503, str(err)) from None
        now = db.utc_now()
        with db.transaction() as conn:
            conn.execute('DELETE FROM issue_recoveries WHERE day < ?', (cutoff,))
            new_id = conn.execute(
                """INSERT INTO issue_recoveries(owner,source,run_key,day,app_uuid,app_name,
                   local_scope,recovery_task_id,state,reason,started_at,ended_at,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (owner, payload.source, payload.run_key, day, str(payload.app_uuid), name,
                 run['local_scope'], run['task_id'], run['state'], run.get('reason') or '',
                 run.get('started_at'), run.get('ended_at'), now, now),
            ).lastrowid
            row = conn.execute('SELECT * FROM issue_recoveries WHERE id=?', (new_id,)).fetchone()
            _audit(conn, request, user, 'rerun_local_yingdao', row)
            return _public(row)


def _cloud_choice(payload, owner, day):
    name = _target(payload, owner)
    prefix, _, job = payload.run_key.partition(':')
    watch = next((w for w in watch_sync.watch_rows(owner) if str(w['id']) == prefix), None)
    if not watch or watch['sync_error'] or watch['plan_error'] or watch['app_uuid'] != str(payload.app_uuid):
        raise HTTPException(409, '请刷新影刀计划')
    plans = watch['plans']
    # Bind to the same row the dashboard used. Never infer a target from a previous run.
    matches = []
    for plan in plans:
        run = watch['latest'] if len(plans) == 1 else plan.get('latest')
        if (run and run['job_uuid'] == job and run['state'] in ('success', 'failed')
                and (run['started'] or run['triggered']) == payload.attempt
                and (run['ended'] or payload.attempt)[:10] == day):
            matches.append(plan)
    if len(matches) != 1:
        raise HTTPException(409, '运行记录或计划已变化，请刷新')
    plan = matches[0]
    if (plan.get('schedule_id'), plan.get('client_id'), plan.get('machine')) != (
            str(payload.schedule_id), str(payload.client_id), payload.machine):
        raise HTTPException(409, '调度机已变化，请刷新')
    return name


def _reserve_cloud(owner, payload, revision, day):
    # Persist the idempotency key BEFORE the one outbound request. If its response is
    # lost, an explicit retry for this run and robot uses the same key, even after restart.
    with db.transaction() as conn:
        prefix, _, job = payload.run_key.partition(':')
        current = conn.execute("""SELECT 1 FROM automation_watches w
            JOIN personal_yingdao a ON a.owner=w.owner JOIN automation_jobs j ON j.watch_id=w.id
            WHERE w.owner=? AND w.id=? AND a.revision=? AND w.app_uuid=? AND j.job_uuid=?
            AND coalesce(j.started,j.triggered)=? AND j.state IN ('success','failed')""",
            (owner, prefix, revision, str(payload.app_uuid), job, payload.attempt)).fetchone()
        if not current:
            raise HTTPException(409, '影刀连接或记录已更新，请刷新')
        latest = conn.execute("""SELECT id,created_at,state FROM issue_recoveries
            WHERE owner=? AND source=? AND run_key=? AND day=? ORDER BY id DESC LIMIT 1""",
            (owner, payload.source, payload.run_key, day)).fetchone()
        if latest and latest['state'] in _ACTIVE:
            raise HTTPException(409, '该应用正在重跑')
        previous = 0
        if latest and datetime.fromisoformat(latest['created_at']) >= datetime.fromisoformat(payload.attempt).astimezone(CN):
            previous = latest['id']
        if previous != payload.previous_id:
            raise HTTPException(409, '重跑记录已更新，请刷新')
        conn.execute("""INSERT OR IGNORE INTO cloud_rerun_intents
            (owner,run_key,connection_revision,app_uuid,client_uuid,request_uuid,created_at)
            VALUES(?,?,?,?,?,?,?)""", (owner, payload.run_key, revision, str(payload.app_uuid),
                                        str(payload.client_id), str(uuid4()), db.utc_now()))
        intent = conn.execute('SELECT * FROM cloud_rerun_intents WHERE owner=? AND run_key=?',
                              (owner, payload.run_key)).fetchone()
        if (intent['connection_revision'], intent['app_uuid'], intent['client_uuid']) != (
                revision, str(payload.app_uuid), str(payload.client_id)):
            raise HTTPException(409, '上次调度结果未确认，请先核对影刀控制台')
        return intent['request_uuid']


@router.post('/cloud-yingdao')
def start_cloud(payload: CloudRerunPayload, request: Request, user=Depends(_local_user)):
    owner = user['id']
    day = _parse_day(payload.day)
    if day != datetime.now(CN).date().isoformat():
        raise HTTPException(409, '日期已变化，请刷新')
    with _cloud_lock:
        name = _cloud_choice(payload, owner, day)
        active = db.fetch_one("""SELECT * FROM issue_recoveries WHERE owner=? AND source=? AND run_key=?
            AND state IN ('pending','running')""", (owner, payload.source, payload.run_key))
        if active:
            # An older local attempt or yesterday's running dispatch also owns this key.
            if active['runner'] != cloud.RUNNER:
                with _dispatch_lock:
                    live = _sync(_owned(active['id'], owner))
            else:
                live = _sync(active)
            if live['state'] in _ACTIVE:
                raise HTTPException(409, '该应用正在重跑，请稍后刷新')
        try:
            revision, client = watch_sync.connection(owner)
            body = cloud.prepare(client, str(payload.schedule_id), str(payload.app_uuid),
                                 payload.machine, str(payload.client_id))
            intent = _reserve_cloud(owner, payload, revision, day)
            job = cloud.start(client, body, intent)
        except Unavailable as err:
            raise HTTPException(503, str(err)) from None
        now = db.utc_now()
        with db.transaction() as conn:
            cutoff = (datetime.now(CN).date() - timedelta(days=30)).isoformat()
            conn.execute("DELETE FROM issue_recoveries WHERE day < ?", (cutoff,))
            conn.execute("DELETE FROM cloud_rerun_intents WHERE request_uuid=? OR created_at<?", (intent, cutoff))
            new_id = conn.execute("""INSERT INTO issue_recoveries(owner,source,run_key,day,app_uuid,app_name,
                runner,machine,local_scope,recovery_task_id,state,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,'pending',?,?)""",
                (owner, payload.source, payload.run_key, day, str(payload.app_uuid), name,
                 cloud.RUNNER, payload.machine, revision, job, now, now)).lastrowid
            row = conn.execute('SELECT * FROM issue_recoveries WHERE id=?', (new_id,)).fetchone()
            _audit(conn, request, user, 'rerun_cloud_yingdao', row)
            return _public(row)


@router.post('/{recovery_id}/stop')
def stop_recovery(recovery_id: int, request: Request, user=Depends(_local_user)):
    with _lock_for(_owned(recovery_id, user['id'])):
        row = _owned(recovery_id, user['id'])
        if row['state'] in ('success', 'failed', 'stopped'):
            return _public(row)
        try:
            if row['runner'] == cloud.RUNNER:
                cloud.stop(row)
                with db.transaction() as conn:
                    _audit(conn, request, user, 'stop_cloud_yingdao', row)
                return _sync(row, force=True)
            status = runner.stop_local_run(row['local_scope'], row['recovery_task_id'])
        except Unavailable as err:
            raise HTTPException(503, str(err)) from None
        with db.transaction() as conn:
            updated = _update(conn, row, status)
            _audit(conn, request, user, 'stop_local_yingdao', row)
            return _public(updated)


@router.get('/{recovery_id}/logs')
def recovery_logs(recovery_id: int, cursor: int = Query(0, ge=0, le=2**31-1), user=Depends(_local_user)):
    row = _owned(recovery_id, user['id'])
    try:
        if row['runner'] == cloud.RUNNER:
            return cloud.logs(row, cursor)
        return runner.local_run_logs(row['local_scope'], row['recovery_task_id'], cursor)
    except Unavailable as err:
        raise HTTPException(503, str(err)) from None
