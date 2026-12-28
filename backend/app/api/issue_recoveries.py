"""Owner-scoped recovery attempts. The original trigger histories stay read-only."""
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from .. import database as db, security
from ..repairs import desktop, local_cases
from ..services import local_yingdao_runner as runner
from ..services.yingdao_read import Unavailable, identifier
from .issue_resolutions import CN, _check_origin, _parse_day, _validate_run_key
from .local_automations import viewer

router = APIRouter(prefix='/api/issue-recoveries', dependencies=[Depends(security.ready_user), Depends(_check_origin)])
# One controller worker. Serialize check/dispatch/save without holding SQLite during a CLI call.
_dispatch_lock = desktop.admission
_ACTIVE = ('pending', 'running')
_FIELDS = ('id', 'source', 'run_key', 'day', 'app_uuid', 'app_name', 'runner', 'state',
           'reason', 'started_at', 'ended_at', 'created_at', 'updated_at')


class RerunPayload(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    source: Literal['yingdao_cloud', 'yingdao_personal']
    run_key: str = Field(min_length=1, max_length=200)
    app_uuid: UUID
    day: str | None = Field(default=None, max_length=10)
    name: str = Field(default='', max_length=200)


def _local_user(request: Request, user=Depends(security.ready_user)):
    if not viewer(request)['can_open_local_apps']:
        raise HTTPException(403, '本机影刀一键重跑仅支持在主控电脑操作，其他电脑请在本地运行后使用“标记已处理”')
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
                raise HTTPException(409, '请先关闭自动维护并确认原对话已结束，再重跑')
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
        summary=f"{row['app_name'] or row['app_uuid']}（{row['source']} {row['run_key']}）", conn=conn,
    )


def _update(conn, row, status):
    conn.execute(
        """UPDATE issue_recoveries SET state=?, reason=?, started_at=coalesce(?,started_at),
           ended_at=?, updated_at=? WHERE id=? AND owner=?""",
        (status['state'], status.get('reason') or '', status.get('started_at'), status.get('ended_at'),
         db.utc_now(), row['id'], row['owner']),
    )
    return conn.execute('SELECT * FROM issue_recoveries WHERE id=?', (row['id'],)).fetchone()


def _sync(row):
    if row['state'] not in _ACTIVE:
        return _public(row)
    try:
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
            with _dispatch_lock:
                # Another request may have stopped or finished this attempt while we waited.
                items.append(_sync(_owned(row['id'], user['id'])))
        else:
            items.append(_public(row))
    return {'day': day, 'can_local_rerun': local, 'items': items}


@router.post('/local-yingdao')
def start_recovery(payload: RerunPayload, request: Request, user=Depends(_local_user)):
    day = _parse_day(payload.day)
    owner = user['id']
    cutoff = (datetime.now(CN).date() - timedelta(days=30)).isoformat()
    if day < cutoff:
        raise HTTPException(422, '重跑日期已超出记录保留范围')
    with _dispatch_lock:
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


@router.post('/{recovery_id}/stop')
def stop_recovery(recovery_id: int, request: Request, user=Depends(_local_user)):
    with _dispatch_lock:
        row = _owned(recovery_id, user['id'])
        if row['state'] in ('success', 'failed', 'stopped'):
            return _public(row)
        try:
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
        return runner.local_run_logs(row['local_scope'], row['recovery_task_id'], cursor)
    except Unavailable as err:
        raise HTTPException(503, str(err)) from None
