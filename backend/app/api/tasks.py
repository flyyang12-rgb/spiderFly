"""任务设置、计划与手动运行接口。"""

from __future__ import annotations

import asyncio
import sqlite3
import uuid
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from .. import security
from ..services import host_dispatch
from ..database import TASK_EXECUTION_STATUS_SQL, connection, fetch_one, table_exists, transaction, utc_now
from ..ego_profiles import encode_ego_profiles
from ..environments import app_runtime, delete_task_bundle
from ..scheduling import decode_trigger_config
from ..schemas import TaskPatch, TaskPayload
from ..security import admin_user, ready_user
from ..services.execution_queue import _enqueue_task
from ..services.run_history import task_activity
from ..services.task_queries import (
    TASK_SELECT,
    _public_task,
    _schedule_values,
    _task_or_404,
    validate_owner,
    validate_target_host,
    validate_cron_runtime,
)


router = APIRouter()


class ManualRunPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str | None = Field(default=None, min_length=16, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")


_ACTIVE_REMOTE = """
    SELECT r.task_id, r.id FROM remote_runs r
    JOIN agent_hosts h ON h.id=r.host_id AND h.deleted_at IS NULL
    WHERE r.status IN ('queued','preparing','running','stopping','uncertain')
"""


@router.get("/api/tasks")
def list_tasks(user: dict = Depends(ready_user)) -> list[dict]:
    admin = user["role"] in {"admin", "super_admin"}
    with connection() as conn:
        tasks = [dict(row) for row in conn.execute(f"{TASK_SELECT} WHERE t.archived = 0 ORDER BY t.id DESC")]
        # One lookup for all tasks. A busy host may be running a different task.
        # Match history permissions and prefer the current execution over a queued one.
        if tasks and table_exists(conn, "remote_runs"):
            runs = conn.execute(_ACTIVE_REMOTE + """
                AND (? OR r.started_at IS NOT NULL)
                ORDER BY r.status='queued', r.id
            """, (admin,))
            active = {}
            for run in runs:
                active.setdefault(run["task_id"], run["id"])
            for task in tasks:
                if task["id"] in active:
                    task["active_remote_run_id"] = active[task["id"]]
    hosts = {}
    if any(task.get("target_host_id") for task in tasks):
        hosts = host_dispatch.task_host_summaries(admin=admin)
    return [_public_task(task, hosts=hosts) for task in tasks]


@router.get("/api/tasks/{task_id}/activity")
def get_task_activity(task_id: int, request: Request, user: dict = Depends(ready_user)) -> dict:
    from .local_automations import viewer
    from ..repairs import local_admin
    result = task_activity(task_id, utc_now(), admin=user["role"] in {"admin", "super_admin"})
    if user["role"] == "super_admin" and viewer(request)["can_open_local_apps"]:
        with connection() as conn:
            try:
                result["maintenance"] = local_admin.setting(conn, task_id)
            except ValueError:
                raise HTTPException(404, '任务不存在') from None
    return result


@router.post("/api/tasks", status_code=201)
def create_task(
    payload: TaskPayload,
    request: Request,
    user: dict = Depends(ready_user),
) -> dict:
    try:
        app_item, script, python_path = app_runtime(payload.app_id)
        trigger_config, next_run_at = _schedule_values(
            payload.trigger_type, payload.trigger_config, payload.enabled
        )
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    now = utc_now()
    try:
        with transaction() as conn:
            if payload.target_host_id is not None and user["role"] not in {"admin", "super_admin"}:
                raise HTTPException(status_code=403, detail="只有管理员可以指定默认运行电脑")
            if payload.owner_id and payload.owner_id != user["id"] and user["role"] not in {"admin", "super_admin"}:
                raise HTTPException(403, "只有管理员可以指定其他负责人")
            owner_id = payload.owner_id or user["id"]
            owner_name = validate_owner(conn, owner_id)
            validate_target_host(conn, payload.target_host_id)
            if payload.trigger_type == "cron" and payload.target_host_id is not None:
                raise HTTPException(status_code=400, detail="Cron 首版仅支持主控本机，请选择主控本机")
            if payload.trigger_type == 'cron':
                try:
                    validate_cron_runtime(conn, source=Path(script).read_text('utf-8-sig'))
                except ValueError as exc:
                    raise HTTPException(400, str(exc)) from exc
            current_app = conn.execute(
                "SELECT id FROM rpa_apps WHERE id = ? AND archived = 0",
                (payload.app_id,),
            ).fetchone()
            if not current_app:
                raise HTTPException(
                    status_code=409,
                    detail="这个自动化程序已经被移除，请刷新后重新选择",
                )
            bound_task = conn.execute(
                "SELECT name FROM tasks WHERE app_id = ? AND archived = 0 LIMIT 1",
                (payload.app_id,),
            ).fetchone()
            if bound_task:
                raise HTTPException(
                    status_code=409,
                    detail="这个程序已经绑定任务，请上传一个新的程序",
                )
            cursor = conn.execute(
                """
                INSERT INTO tasks (
                    name, description, app_id, app_name, script_path, python_path,
                    enabled, trigger_type, trigger_config, target_host_id, ego_profiles, next_run_at,
                    timeout_seconds, notify_on_success, notify_on_failure, failure_screenshot,
                    owner_id, created_by, updated_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    payload.name,
                    payload.description,
                    payload.app_id,
                    app_item["name"],
                    str(script),
                    str(python_path),
                    int(payload.enabled),
                    payload.trigger_type,
                    trigger_config,
                    payload.target_host_id,
                    encode_ego_profiles(payload.ego_profiles),
                    next_run_at,
                    payload.timeout_seconds,
                    0, 0, 0,  # Compatibility columns in existing task databases.
                    owner_id,
                    user["id"],
                    user["id"],
                    now,
                    now,
                ),
            )
            task_id = int(cursor.lastrowid)
            security.write_audit(request, user, 'create_task', target_type='task', target_id=task_id,
                                 summary=f'创建任务 {payload.name}，负责人 {owner_name}', conn=conn)
    except sqlite3.IntegrityError as exc:
        detail = (
            "这个程序已经绑定任务，请上传一个新的程序"
            if "tasks.app_id" in str(exc)
            else "任务名称已存在"
        )
        raise HTTPException(status_code=409, detail=detail) from exc
    return _task_or_404(task_id, public=True)


class TaskTransferPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    owner_id: int = Field(gt=0)
    owner_revision: int = Field(ge=0)


@router.post("/api/tasks/{task_id}/transfer")
def transfer_task(task_id: int, payload: TaskTransferPayload, request: Request,
                  user: dict = Depends(admin_user)) -> dict:
    # Ownership changes must not invalidate a scheduled run or a code version.
    with transaction() as conn:
        task = conn.execute(f"{TASK_SELECT} WHERE t.id=? AND t.archived=0", (task_id,)).fetchone()
        if not task:
            raise HTTPException(404, "任务不存在")
        if task["owner_revision"] != payload.owner_revision:
            raise HTTPException(409, "负责人已变更，请刷新后重新选择")
        owner_name = validate_owner(conn, payload.owner_id)
        previous = task["owner_id"] or task["created_by"]
        if previous == payload.owner_id:
            raise HTTPException(400, "请选择其他负责人")
        conn.execute("UPDATE tasks SET owner_id=?, owner_revision=owner_revision+1 WHERE id=?",
                     (payload.owner_id, task_id))
        if table_exists(conn, "maintenance_policies"):
            conn.execute("UPDATE maintenance_policies SET owner_id=? WHERE task_id=?", (payload.owner_id, task_id))
        if table_exists(conn, "maintenance_jobs"):
            # Completed notices stay with their original recipient, including unread ones.
            conn.execute("""UPDATE maintenance_jobs SET notice_owner_id=?
                            WHERE task_id=? AND ended_at IS NOT NULL AND notice_owner_id IS NULL""",
                         (previous or 0, task_id))
        before = task["owner_name"] or "待分配"
        security.write_audit(request, user, "transfer_task", target_type="task", target_id=task_id,
                             summary=f"任务 {task['name']} 由 {before}（{previous or 0}）转交给 {owner_name}（{payload.owner_id}）",
                             conn=conn)
    return _task_or_404(task_id, public=True)


@router.patch("/api/tasks/{task_id}")
def update_task(
    task_id: int,
    payload: TaskPatch,
    request: Request,
    user: dict = Depends(ready_user),
) -> dict:
    current = _task_or_404(task_id)
    values = payload.model_dump(exclude_unset=True)
    expected_version = int(values.pop("version", current["version"]))
    config_edit = any(key != 'enabled' for key in values)
    if not values:
        return _public_task(current)
    if "target_host_id" in values and user["role"] not in {"admin", "super_admin"}:
        raise HTTPException(status_code=403, detail="只有管理员可以指定默认运行电脑")

    active = fetch_one(
        "SELECT id, status FROM executions WHERE task_id = ? AND status IN ('pending', 'running')",
        (task_id,),
    )
    if active and any(key != "enabled" for key in values):
        raise HTTPException(status_code=409, detail="排队或运行中的任务只能停用，不能修改配置")

    final_app_id = int(values.get("app_id", current["app_id"]))
    if final_app_id != int(current["app_id"] or 0):
        raise HTTPException(
            status_code=409,
            detail="任务不能更换程序；请删除后上传新程序并重新创建",
        )
    try:
        if values == {"enabled": False} or not current.get('first_environment_ready', 1):
            # Stopping a schedule must remain possible when its environment is broken.
            app_item = {"name": current["app_name"]}
            script, python_path = current["script_path"], current["python_path"]
            app_item = {"name": current["app_name"]}
        else:
            app_item, script, python_path = app_runtime(final_app_id)
        final_enabled = bool(values.get("enabled", current["enabled"]))
        final_trigger_type = values.get("trigger_type", current["trigger_type"])
        final_trigger_config = values.get(
            "trigger_config", decode_trigger_config(current.get("trigger_config"))
        )
        encoded_config, next_run_at = _schedule_values(
            final_trigger_type, final_trigger_config, final_enabled
        )
        if not current.get('first_environment_ready', 1) and values.get('target_host_id', current.get('target_host_id')) is None:
            next_run_at = None
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if "ego_profiles" in values:
        values["ego_profiles"] = encode_ego_profiles(values["ego_profiles"])
    values.update(
        {
            "app_id": final_app_id,
            "app_name": app_item["name"],
            "script_path": str(script),
            "python_path": str(python_path),
            "trigger_config": encoded_config,
            "next_run_at": next_run_at,
            "updated_by": user["id"],
        }
    )
    columns: list[str] = []
    params: list[object] = []
    for key, value in values.items():
        columns.append(f"{key} = ?")
        params.append(int(value) if isinstance(value, bool) else value)
    columns.extend(["version = version + 1", "updated_at = ?"])
    params.extend([utc_now(), task_id, expected_version])
    try:
        with transaction() as conn:
            fresh = conn.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
            if not fresh or fresh['version'] != expected_version:
                raise HTTPException(status_code=409, detail="任务已被其他伙伴修改，请刷新后重试")
            if fresh['trigger_type'] == 'interval' or final_trigger_type == 'interval':
                from ..services import interval_schedules
                schedule_changed = (fresh['trigger_type'] != final_trigger_type
                    or decode_trigger_config(fresh['trigger_config']) != decode_trigger_config(encoded_config)
                    or bool(fresh['enabled']) != final_enabled
                    or fresh['target_host_id'] != values.get('target_host_id', fresh['target_host_id']))
                if schedule_changed:
                    interval_schedules.reset(conn, task_id)
                else:
                    params[columns.index('next_run_at = ?')] = fresh['next_run_at']
            from ..services import cron_runs
            round_item = cron_runs.active_round(conn, task_id)
            if config_edit and round_item and round_item['state'] == 'pending':
                raise HTTPException(status_code=409, detail="Cron 已登记且待入队，完成入队后才能修改配置")
            if config_edit and (fresh['trigger_type'] == 'cron' or round_item) and conn.execute("SELECT 1 FROM executions WHERE task_id=? AND status IN ('pending','running')", (task_id,)).fetchone():
                raise HTTPException(status_code=409, detail="排队或运行中的任务只能停用，不能修改配置")
            if final_trigger_type == "cron" and values.get("target_host_id", fresh["target_host_id"]) is not None:
                raise HTTPException(status_code=400, detail="Cron 首版仅支持主控本机，请选择主控本机")
            if final_trigger_type == 'cron' and not (not config_edit and values.get('enabled') == 0):
                try:
                    validate_cron_runtime(conn, task_id=task_id)
                except ValueError as exc:
                    raise HTTPException(400, str(exc)) from exc
            if "target_host_id" in values:
                validate_target_host(conn, values["target_host_id"])
            current_app = conn.execute(
                "SELECT id FROM rpa_apps WHERE id = ? AND archived = 0",
                (final_app_id,),
            ).fetchone()
            if not current_app:
                raise HTTPException(
                    status_code=409,
                    detail="这个自动化程序已经被移除，请刷新后重新选择",
                )
            cursor = conn.execute(
                f"UPDATE tasks SET {', '.join(columns)} WHERE id = ? AND version = ? AND archived = 0",
                tuple(params),
            )
            if cursor.rowcount != 1:
                raise HTTPException(status_code=409, detail="任务已被其他伙伴修改，请刷新后重试")
            if final_trigger_type == 'interval' and final_enabled and (fresh['first_environment_ready'] or values.get('target_host_id', fresh['target_host_id']) is not None):
                interval_schedules.refresh(conn, conn.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone(), utc_now())
            if values.get("enabled") == 0:
                now = utc_now()
                pending_ids = [row['id'] for row in conn.execute("SELECT id FROM executions WHERE task_id=? AND status='pending'", (task_id,))]
                cancelled = conn.execute(
                    """
                    UPDATE executions
                    SET status = 'cancelled', ended_at = ?, error_message = '任务停用，已取消排队'
                    WHERE task_id = ? AND status = 'pending'
                    """,
                    (now, task_id),
                )
                if cancelled.rowcount:
                    from ..native_process import confirm_unstarted
                    for execution_id in pending_ids:
                        confirm_unstarted(conn, execution_id)
                    conn.execute(
                        f"UPDATE tasks SET last_status = {TASK_EXECUTION_STATUS_SQL} WHERE id = ?",
                        ("cancelled", task_id),
                    )
                if conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='remote_runs'"
                ).fetchone():
                    conn.execute(
                        """UPDATE remote_runs
                           SET status='cancelled',stop_requested=1,finished_at=?,error='任务停用，已取消排队'
                           WHERE task_id=? AND status='queued'""",
                        (now, task_id),
                    )
            security.write_audit(request, user, 'update_task', target_type='task', target_id=task_id,
                                 summary=f"更新任务 {values.get('name', current['name'])}", conn=conn)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=409, detail="任务名称已存在") from exc
    return _task_or_404(task_id, public=True)


@router.delete("/api/tasks/{task_id}", status_code=204)
async def delete_task_endpoint(
    task_id: int, request: Request, user: dict = Depends(admin_user),
) -> None:
    await asyncio.to_thread(delete_task, task_id, request, user)


def delete_task(
    task_id: int,
    request: Request,
    user: dict = Depends(admin_user),
) -> None:
    try:
        result = delete_task_bundle(task_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    security.write_audit(
        request,
        user,
        "delete_task",
        target_type="task",
        target_id=task_id,
        summary=f"彻底删除任务 {result['name']}、程序 {result['app_name']} 和运行历史",
    )


@router.post("/api/tasks/{task_id}/run")
async def run_task(
    task_id: int,
    request: Request,
    payload: ManualRunPayload | None = None,
    user: dict = Depends(ready_user),
) -> dict:
    request_id = payload.request_id if payload and payload.request_id else f"task-manual-{uuid.uuid4().hex}"
    with transaction() as conn:
        from ..services import cron_runs
        original = cron_runs.find_manual(conn, task_id, int(user['id']), request_id)
        if original:
            execution = conn.execute('SELECT id,status FROM executions WHERE id=?', (original['execution_id'],)).fetchone()
            return {'run_type': 'local', 'execution_id': original['execution_id'] if execution else None,
                    'cron_round_id': original['id'], 'target_host_id': None, 'target_host_name': '主控本机',
                    'status': execution['status'] if execution else (original.get('execution_status') or original.get('final_status') or original['state']),
                    'message': '已返回原本机运行' if execution else (original.get('result_summary') or '原运行资料已删除，保留触发摘要')}
        has_remote_runs = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='remote_runs'"
        ).fetchone()
        previous = (conn.execute("SELECT * FROM remote_runs WHERE request_id=?", (request_id,)).fetchone()
                    if has_remote_runs else None)
        if previous:
            if previous["task_id"] != task_id or previous["requested_by"] != user["id"]:
                raise HTTPException(status_code=409, detail="该请求 ID 已用于其他任务或用户")
            if user["role"] not in {"admin", "super_admin"}:
                raise HTTPException(status_code=403, detail="只有管理员可以运行远程电脑上的任务")
            run = host_dispatch.public_run(conn, dict(previous))
            return {"run_type": "remote", "remote_run_id": run["id"], "target_host_id": run["host_id"],
                    "target_host_name": run["host_name"], "status": run["status"],
                    "waiting_reason": run["waiting_reason"], "message": "已返回原远程运行"}
        task_row = conn.execute(
            "SELECT id,name,enabled,target_host_id,trigger_type FROM tasks WHERE id=? AND archived=0", (task_id,),
        ).fetchone()
        if not task_row:
            raise HTTPException(status_code=404, detail="任务不存在")
        if not task_row["enabled"]:
            raise HTTPException(status_code=409, detail="任务已停用")
        if task_row["target_host_id"] is not None:
            if user["role"] not in {"admin", "super_admin"}:
                raise HTTPException(status_code=403, detail="只有管理员可以运行远程电脑上的任务")
            # Check inside the write transaction, after replaying the same request ID.
            if has_remote_runs and conn.execute(_ACTIVE_REMOTE + " AND r.task_id=? LIMIT 1", (task_id,)).fetchone():
                raise HTTPException(409, "此任务已有未结束的远程运行，请查看运行记录")
            run = host_dispatch.create_run_in_transaction(
                conn, int(task_row["target_host_id"]), task_id, request_id, user,
                controller_url=str(request.base_url).rstrip("/"), trigger_source="manual_task",
            )
            result = {"run_type": "remote", "remote_run_id": run["id"],
                      "target_host_id": run["host_id"], "target_host_name": run["host_name"],
                      "status": run["status"], "waiting_reason": run["waiting_reason"],
                      "message": "任务已提交到指定电脑"}
    if task_row["target_host_id"] is not None:
        security.write_audit(
            request, user, "run_task", target_type="task", target_id=task_id,
            summary=f"手动运行 {task_row['name']}，远程电脑 {result['target_host_name']}，运行记录 #{result['remote_run_id']}",
        )
        return result
    if task_row['trigger_type'] == 'cron':
        execution_id = await _enqueue_task(task_id, "manual", int(user["id"]), request_id)
    else:
        execution_id = await _enqueue_task(task_id, "manual", int(user["id"]))
    task = _task_or_404(task_id)
    security.write_audit(
        request,
        user,
        "run_task",
        target_type="task",
        target_id=task_id,
        summary=f"手动运行 {task['name']}，执行记录 #{execution_id}",
    )
    return {"run_type": "local", "execution_id": execution_id, "target_host_id": None,
            "target_host_name": "主控本机", "status": "pending", "message": "任务已进入主控本机队列"}
