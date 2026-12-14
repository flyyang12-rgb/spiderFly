"""脚本上传与环境管理接口。"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from typing import Annotated
from .. import project_packages, security
from ..database import fetch_all, transaction
from ..environments import (
    MAX_SCRIPT_BYTES,
    MAX_TEMPLATE_BYTES,
    create_managed_task_bundle,
    delete_managed_app,
    request_rebuild,
)
from ..security import admin_user, ready_user
from ..services.task_queries import _create_task_schedule_values, _public_app, _task_or_404
from ..services import task_descriptions as descriptions


router = APIRouter()


def _local_project(request, user):
    from .my_automations import can_read_local
    origin = request.headers.get('origin')
    return origin == f'{request.url.scheme}://{request.url.netloc}' and can_read_local(request, user)


@router.post('/api/tasks/{task_id}/description-preview')
def preview_saved_description(task_id: int, version: int, request: Request,
                              project_hint: str = Body('', embed=True, max_length=500),
                              user: dict = Depends(admin_user)):
    """Manual retry. Load only this task's active managed file. Saving remains an explicit PATCH."""
    from .. import database, environments, maintenance
    try:
        with database.connection() as conn:
            task = maintenance.task_record(conn, task_id)
            if task['version'] != version:
                raise HTTPException(409, '版本已变化，请重新打开任务')
            project = project_packages.for_task(conn, task_id)
            app = conn.execute('SELECT script_filename FROM rpa_apps WHERE id=?',(task['app_id'],)).fetchone()
        if project:
            content = project_packages._verified_content(environments.RPA_APPS_DIR, project)
            entry = project['entry']
        else:
            content = maintenance.read_source(task).encode('utf-8')
            entry = app['script_filename']
        hint = project_hint if project_hint and _local_project(request, user) else ''
        data = descriptions.analyze(content, entry, bool(project), task['name'], project_hint=hint)
        current = fetch_all('SELECT version FROM tasks WHERE id=? AND archived=0', (task_id,))
        if not current or current[0]['version'] != version:
            raise HTTPException(409, '版本已变化，请重新打开任务')
        return dict(description=descriptions.for_task(data, task), notice=data['notice'],
                    candidates=data['candidates'])
    except (ValueError, OSError) as exc:
        raise HTTPException(400, '无法读取当前程序，请检查任务版本') from exc


@router.post('/api/apps/analyze-dependencies')
async def analyze_dependencies(
    script: UploadFile = File(...), requirements_text: str = Form(default=''),
    preview_tables: bool = Form(False),
    dependency_decisions: str = Form(default='[]', max_length=60000),
    target_host_id: int | None = Form(default=None), task_id: int | None = Form(default=None),
    user: dict = Depends(admin_user),
):
    import json
    from ..dependency_analysis import analyze, target_context
    from ..environments import validate_python_upload
    from ..services.task_queries import validate_target_host
    try:
        filename, source = validate_python_upload(script.filename or 'main.py', await script.read(MAX_SCRIPT_BYTES + 1))
        with transaction() as conn:
            if task_id is not None:
                task = conn.execute('SELECT target_host_id FROM tasks WHERE id=? AND archived=0', (task_id,)).fetchone()
                if not task: raise HTTPException(404, '任务不存在')
                target_host_id = task['target_host_id']
            validate_target_host(conn, target_host_id)
        context = await asyncio.to_thread(target_context, target_host_id)
        result = await asyncio.to_thread(analyze, source, filename, requirements_text,
                                         json.loads(dependency_decisions), context)
        if preview_tables:
            result['table_scan'] = await asyncio.to_thread(descriptions.table_preview, source.encode(), filename, False)
        return result
    except (ValueError, UnicodeError) as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post('/api/apps/analyze-project-dependencies')
async def analyze_project_dependencies(
    project_archive: UploadFile = File(...), project_entry: str = Form(..., max_length=200),
    preview_tables: bool = Form(False),
    requirements_text: str = Form(default=''), dependency_decisions: str = Form(default='[]', max_length=60000),
    target_host_id: int | None = Form(default=None), user: dict = Depends(admin_user),
):
    import json
    from ..dependency_analysis import target_context
    from ..services.task_queries import validate_target_host
    try:
        with transaction() as conn:
            validate_target_host(conn, target_host_id)
        content = await project_archive.read(project_packages.MAX_ARCHIVE_BYTES + 1)
        if len(content) > project_packages.MAX_ARCHIVE_BYTES:
            raise ValueError('项目 ZIP 超过 50 MB')
        context = await asyncio.to_thread(target_context, target_host_id)
        result = await asyncio.to_thread(project_packages.analyze_dependencies, content, project_entry,
                                         requirements_text, json.loads(dependency_decisions), context)
        if preview_tables:
            result['table_scan'] = await asyncio.to_thread(descriptions.table_preview, content, project_entry, True)
        return result
    except (ValueError, UnicodeError, project_packages.BadZipFile) as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get('/api/creation-requests/task/{request_id}')
def creation_result(request_id: str, user: dict = Depends(admin_user)):
    from ..services import creation_requests
    with transaction() as conn:
        receipt = creation_requests.find(conn, user['id'], 'task', request_id)
        if not receipt:
            raise HTTPException(404, '尚未查到创建结果，可使用原请求重试')
        try:
            item = _task_or_404(receipt['object_id'], public=True)
        except HTTPException as exc:
            if exc.status_code == 404:
                raise HTTPException(409, '该请求对应的任务已删除，不能重复创建') from exc
            raise
    return {'kind': 'task', 'id': receipt['object_id'], 'object': item}


@router.get("/api/apps")
def list_apps(user: dict = Depends(ready_user)) -> list[dict]:
    rows = fetch_all(
        """
        SELECT
            a.*,
            creator.display_name AS created_by_name,
            (
                SELECT COUNT(*) FROM tasks active_task
                WHERE active_task.app_id = a.id AND active_task.archived = 0
            ) AS active_task_count,
            (
                SELECT COUNT(*) FROM tasks old_task
                WHERE old_task.app_id = a.id AND old_task.archived = 1
            ) AS archived_task_count
        FROM rpa_apps a
        LEFT JOIN users creator ON creator.id = a.created_by
        WHERE a.archived = 0
        ORDER BY a.id DESC
        """
    )
    return [
        _public_app(item, include_private=user["role"] in {"super_admin", "admin"}) for item in rows
    ]


@router.get('/api/apps/{app_id}/dependency-details')
def dependency_details(app_id: int, user: dict = Depends(admin_user)):
    import json
    from ..database import fetch_one
    if not fetch_one('SELECT id FROM rpa_apps WHERE id=? AND archived=0', (app_id,)):
        raise HTTPException(404, '任务程序不存在')
    versions = fetch_all('''SELECT v.id,v.sequence,d.analysis FROM tasks t JOIN task_code_versions v ON v.task_id=t.id
        LEFT JOIN dependency_analyses d ON d.version_id=v.id WHERE t.app_id=? ORDER BY v.sequence DESC''', (app_id,))
    records = fetch_all('''SELECT e.revision,e.version_id,v.sequence AS version_sequence,e.requirements_hash,e.target,e.status,e.evidence,e.completed_at
        FROM environment_records e LEFT JOIN task_code_versions v ON v.id=e.version_id
        WHERE e.app_id=? ORDER BY e.id DESC LIMIT 10''', (app_id,))
    for record in records:
        facts = json.loads(record.pop('evidence'))
        for key in ('executable','prefix'): facts.pop(key, None)
        record['evidence'] = facts
    remote_records = fetch_all('''SELECT r.id AS run_id,r.host_id,h.name AS host_name,r.code_version_id AS version_id,
        r.version_sequence,r.package_hash,e.report_json,e.received_at FROM remote_environment_records e
        JOIN remote_runs r ON r.id=e.run_id JOIN agent_hosts h ON h.id=r.host_id
        JOIN tasks t ON t.id=r.task_id WHERE t.app_id=? ORDER BY r.id DESC LIMIT 10''', (app_id,)) if fetch_one(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='remote_environment_records'") else []
    for record in remote_records:
        record['environment'] = json.loads(record.pop('report_json'))
    return {'versions':[{'id':v['id'],'sequence':v['sequence'],
                          'analysis':json.loads(v['analysis']) if v['analysis'] else None} for v in versions],
            'environments':records, 'remote_environments':remote_records}


@router.post("/api/apps/project-entries")
async def project_entries(project_archive: UploadFile = File(...), user: dict = Depends(admin_user)):
    content = await project_archive.read(project_packages.MAX_ARCHIVE_BYTES + 1)
    try:
        return await asyncio.to_thread(project_packages.inspect, content, "")
    except (ValueError, OSError) as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/api/apps", status_code=201)
async def create_app(
    request: Request,
    name: str = Form(...),
    requirements_text: str = Form(default=""),
    script: Annotated[UploadFile | None, File()] = None,
    project_archive: Annotated[UploadFile | None, File()] = None,
    project_entry: Annotated[str, Form(max_length=200)] = "",
    template: UploadFile | None = File(default=None),
    description: Annotated[str, Form()] = "",
    fill_description: Annotated[bool, Form()] = False,
    trigger_type: Annotated[str, Form()] = "manual",
    trigger_config: Annotated[str, Form()] = "{}",
    target_host_id: Annotated[int | None, Form()] = None,
    enabled: Annotated[bool, Form()] = True,
    warn_duplicates: Annotated[bool, Form()] = False,
    request_id: Annotated[str | None, Form(min_length=16, max_length=100, pattern=r'^[a-zA-Z0-9_-]+$')] = None,
    dependency_decisions: Annotated[str, Form(max_length=60000)] = '[]',
    user: dict = Depends(admin_user),
) -> dict:
    try:
        clean_description, clean_trigger_type, encoded_config, next_run_at = (
            _create_task_schedule_values(
                description, trigger_type, trigger_config, enabled
            )
        )
        if clean_trigger_type == "cron" and target_host_id is not None:
            raise ValueError("Cron 首版仅支持主控本机，请选择主控本机")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if bool(script) == bool(project_archive):
        raise HTTPException(400, "请选择一个 Python 脚本或项目 ZIP")
    try:
        project = None
        project_content = None
        if project_archive is not None:
            if not project_entry or template is not None:
                raise ValueError("请选择项目入口，模板随项目上传")
            project_content = await project_archive.read(project_packages.MAX_ARCHIVE_BYTES + 1)
            try:
                if len(project_content) > project_packages.MAX_ARCHIVE_BYTES:
                    raise ValueError('项目 ZIP 超过 50 MB')
                project_content = await asyncio.to_thread(project_packages.normalize, project_content)
                project = await asyncio.to_thread(project_packages.inspect, project_content, project_entry)
                from .. import dependency_analysis as deps
                analysis = await asyncio.to_thread(project_packages.analyze_dependencies, project_content, project['entry'],
                                                   requirements_text, json.loads(dependency_decisions),
                                                   await asyncio.to_thread(deps.target_context, target_host_id))
                deps.require_resolved(analysis)
                project['analysis'] = analysis
            except OSError as exc:
                raise ValueError('无法读取项目 ZIP') from exc
            filename = project["entry"].rsplit("/", 1)[-1]
            content = project["source"]
            requirements_text = project["analysis"]["requirements"]
        else:
            filename = script.filename or "main.py"
            content = await script.read(MAX_SCRIPT_BYTES + 1)
        template_content = await template.read(MAX_TEMPLATE_BYTES + 1) if template is not None else None
        decisions = json.loads(dependency_decisions)
        if warn_duplicates:
            from ..services.task_duplicates import find_matches
            matches = await asyncio.to_thread(
                find_matches, actor_id=user['id'], request_id=request_id, name=name,
                host_id=target_host_id, kind=clean_trigger_type, config=encoded_config,
                filename=filename, content=content, project=project, project_content=project_content,
            )
            if matches:
                return JSONResponse({'duplicate_tasks': matches})
        summary = None
        if not clean_description or fill_description:
            summary = await asyncio.to_thread(descriptions.for_creation,
                project_content if project else content, project["entry"] if project else filename, bool(project),
                name, clean_description, fill_description and _local_project(request, user))

        def created_callback(conn, task_id):
            # Keep idempotency based on the user's original form, not a model response.
            if summary:
                descriptions.created(conn, task_id, summary)
            security.write_audit(request, user, 'create_task', target_type='task', target_id=task_id,
                summary=f'创建任务 {name} 并准备独立 Python 环境', conn=conn)

        created = await asyncio.to_thread(
            create_managed_task_bundle,
            name,
            filename,
            content,
            requirements_text,
            int(user["id"]),
            template.filename or "" if template is not None else "",
            template_content,
            description=clean_description,
            trigger_type=clean_trigger_type,
            trigger_config=encoded_config,
            next_run_at=next_run_at,
            target_host_id=target_host_id,
            enabled=enabled,
            request_id=request_id,
            dependency_decisions=decisions,
            project=project, project_content=project_content,
            on_created=created_callback,
        )
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=409, detail="这个任务名称已经存在") from exc
    except (ValueError, project_packages.BadZipFile) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    task_id = int(created["task_id"])
    result = _public_app(created, include_private=True)
    if created.get("version_sequence") is not None:
        result["version_sequence"] = int(created["version_sequence"])
    result["task"] = _task_or_404(task_id, public=True)
    if summary:
        result['description_notice'] = summary['notice']
    return result


@router.post("/api/apps/{app_id}/rebuild")
def rebuild_app(
    app_id: int,
    request: Request,
    user: dict = Depends(admin_user),
) -> dict:
    try:
        updated = request_rebuild(app_id, int(user["id"]))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    security.write_audit(
        request,
        user,
        "rebuild_environment",
        target_type="app",
        target_id=app_id,
        summary=f"重建 {updated['name']} 的 Python 环境",
    )
    return _public_app(updated, include_private=True)


@router.delete("/api/apps/{app_id}")
def delete_app(
    app_id: int,
    request: Request,
    user: dict = Depends(admin_user),
) -> dict:
    try:
        result = delete_managed_app(app_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    security.write_audit(
        request,
        user,
        "delete_app",
        target_type="app",
        target_id=app_id,
        summary=f"彻底删除未绑定程序 {result['name']}",
    )
    return result
