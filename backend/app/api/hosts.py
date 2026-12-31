"""Administrator host management and signed machine-only HTTP protocol."""
from __future__ import annotations

from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..security import admin_user, super_admin_user
from . import host_presence
from ..services import agent_updates
from ..services import local_automation_clients, local_automation_review
from ..services import host_dispatch as service
from ..repairs import remote_t3

router = APIRouter()
AGENT_ROOT = Path(__file__).resolve().parents[3] / "agent"


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Registration(Payload):
    enrollment_code: str = Field(min_length=10, max_length=200)
    machine_id: str = Field(min_length=8, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(min_length=1, max_length=100)
    public_key: str = Field(min_length=40, max_length=100)
    agent_version: str = Field(default="0.1.0", max_length=40)
    protocol_version: int = 1
    reenrollment_signature: str = Field(default='', max_length=200)


class DispatchChange(Payload):
    enabled: bool
    revision: int = Field(ge=0)


class Heartbeat(Payload):
    protocol_version: int
    agent_version: str = Field(max_length=40)
    computer_name: str | None = Field(default=None, max_length=63, pattern=r"^[^\x00-\x1f\x7f]+$")
    dispatch_enabled: bool
    dispatch_change: DispatchChange | None = None
    interactive_session: bool
    active_run_id: int | None = Field(default=None, gt=0)
    recovery_required: bool = False
    remote_upgrade_ready: bool = False
    ego_status: Literal["ready", "missing", "stopped", "unreachable"] | None = None


class Mode(Payload):
    dispatch_enabled: bool
    revision: int | None = Field(default=None, ge=0)


class Dispatch(Payload):
    task_id: int = Field(gt=0)
    request_id: str = Field(min_length=16, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")


class InstalledPackage(Payload):
    name: str = Field(min_length=1, max_length=128, pattern=r'^[A-Za-z0-9][A-Za-z0-9._-]*$')
    version: str = Field(min_length=1, max_length=128)


class EnvironmentReport(Payload):
    report_version: Literal[1]
    package_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    requirements_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    cache_reused: bool
    status: Literal['ready', 'failed']
    stage: Literal['create', 'install', 'interpreter', 'pip_check', 'requirements', 'ready']
    python: str | None = Field(default=None, max_length=40)
    bits: Literal[32, 64] | None = None
    packages: list[InstalledPackage] = Field(max_length=1000)
    pip_check: bool
    interpreter_verified: bool
    requirements_verified: bool
    verified_at: str = Field(min_length=1, max_length=64)
    error: str = Field(default='', max_length=1000)


class Event(Payload):
    seq: int = Field(gt=0)
    kind: Literal["started", "stdout", "stderr", "finished", "uncertain", "environment", "takeover"]
    text: str = Field(default="", max_length=16000)
    status: Literal["succeeded", "failed", "cancelled", "timed_out"] | None = None
    exit_code: int | None = None
    environment: EnvironmentReport | None = None


class Events(Payload):
    events: list[Event] = Field(min_length=1, max_length=100)


class UpgradeLease(Payload):
    token: str = Field(pattern=r'^[a-f0-9]{32}$')


class RemoteUpdateRequest(Payload):
    request_id: str = Field(pattern=r'^[a-f0-9]{32}$')


class RemoteUpdateReport(UpgradeLease):
    phase: Literal['installing', 'result']
    success: bool = False
    agent_version: str = Field(max_length=40)
    message: str = Field(default='', max_length=1000)


class T3RepairPoll(Payload):
    cli_available: bool = True
    ready: bool = False


class T3RepairReport(Payload):
    event: Literal['started', 'waiting', 'finished', 'error', 'busy']
    status: str = Field(default='', max_length=40)
    thread_id: str = Field(default='', max_length=520)
    run_id: str = Field(default='', max_length=520)
    thread_link: str = Field(default='', max_length=1000)
    assistant_text: str = Field(default='', max_length=16000)
    error: str = Field(default='', max_length=1000)
    request: str = Field(default='', max_length=128)


def write_admin(request: Request, user: dict = Depends(admin_user)) -> dict:
    origin = request.headers.get("origin") or request.headers.get("referer")
    expected = urlsplit(str(request.base_url))
    if not origin:
        raise HTTPException(403, "管理操作缺少同源信息，请从主控网页执行")
    supplied = urlsplit(origin)
    if supplied.scheme != expected.scheme or supplied.netloc.lower() != expected.netloc.lower():
        raise HTTPException(403, "请从主控网页执行此操作")
    # Requiring JSON for non-body actions also prevents form-based CSRF.
    if not request.headers.get("content-type", "").lower().startswith("application/json"):
        raise HTTPException(415, "管理操作需要 application/json 请求")
    return user


async def limited_body(request: Request, limit: int) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > limit:
            raise HTTPException(413, "请求内容超过大小限制")
    return bytes(body)


async def signed(request: Request, limit: int = 2 * 1024 * 1024, *, allow_inactive: bool = False) -> tuple[int, bytes]:
    body = await limited_body(request, limit)
    # Agent v1 signs the once-decoded path. Rebuilding a URL re-escapes some
    # filename characters, while ASGI's path is exactly what routing sees.
    host_id = service.authenticate(
        request.headers, request.method, request.scope["path"], body, allow_inactive=allow_inactive
    )
    return host_id, body


def parse(model, body: bytes) -> dict:
    try:
        return model.model_validate_json(body).model_dump()
    except ValidationError as exc:
        # Never echo submitted credentials or payloads in validation errors.
        raise HTTPException(422, "请求字段格式不符合 Agent 协议") from exc


@router.get("/api/hosts")
def hosts(request: Request, response: Response, with_viewer: bool = False, user: dict = Depends(admin_user)):
    rows = service.list_hosts()
    response.headers["Cache-Control"] = "private, no-store"
    for host in rows:
        host["ego_status"] = host_presence.ego_status(host)
    if with_viewer:
        return {"hosts": rows, "viewer": host_presence.viewer(request, rows)}
    return rows


@router.get('/api/agent/registration')
async def registration_status(request: Request):
    host_id, _ = await signed(request, 0, allow_inactive=True)
    return service.registration_status(host_id)


@router.get('/api/hosts/{host_id}/local-automations')
def host_local_automations(host_id: int, response: Response, user: dict = Depends(super_admin_user)):
    response.headers['Cache-Control'] = 'no-store'
    return local_automation_review.overview(data=local_automation_clients.snapshot(host_id))


@router.get("/api/hosts/agent-download")
def agent_download(user: dict = Depends(admin_user)):
    # Explicit source allowlist: never include local identity, environments or journals.
    data = agent_updates.build_package(AGENT_ROOT, service.CURRENT_AGENT_VERSION)
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="SpiderFlyAgent-{service.CURRENT_AGENT_VERSION}.zip"',
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
    })


@router.post('/api/hosts/{host_id}/upgrade')
def remote_upgrade(host_id: int, payload: RemoteUpdateRequest, request: Request,
                   user: dict = Depends(super_admin_user)):
    write_admin(request, user)
    return agent_updates.create(host_id, payload.request_id, user, AGENT_ROOT)


@router.get('/api/agent/updates/{job_id}/package')
async def update_package(job_id: str, request: Request):
    host_id, _ = await signed(request, 0)
    return Response(agent_updates.download(host_id, job_id), media_type='application/zip',
                    headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})


@router.post('/api/agent/updates/{job_id}/report')
async def update_report(job_id: str, request: Request):
    host_id, body = await signed(request, 4096)
    return agent_updates.report(host_id, job_id, parse(RemoteUpdateReport, body))


@router.post("/api/hosts/enrollment-codes", status_code=201)
def enrollment_code(request: Request, user: dict = Depends(write_admin)):
    return {**service.create_code(user), "server_url": str(request.base_url).rstrip("/")}


@router.post("/api/hosts/{host_id}/approve")
def approve(host_id: int, user: dict = Depends(write_admin)):
    return service.change_approval(host_id, "approve", user)


@router.post("/api/hosts/{host_id}/reject")
def reject(host_id: int, user: dict = Depends(write_admin)):
    return service.change_approval(host_id, "reject", user)


@router.post("/api/hosts/{host_id}/revoke")
def revoke(host_id: int, user: dict = Depends(write_admin)):
    return service.change_approval(host_id, "revoke", user)


@router.patch("/api/hosts/{host_id}/mode")
def mode(host_id: int, payload: Mode, user: dict = Depends(write_admin)):
    return service.set_mode(host_id, payload.dispatch_enabled, user, payload.revision)


@router.delete('/api/hosts/{host_id}')
def delete_host(host_id: int, user: dict = Depends(write_admin)):
    return service.delete_host(host_id, user)


@router.post("/api/hosts/{host_id}/runs", status_code=201)
def dispatch(request: Request, host_id: int, payload: Dispatch, user: dict = Depends(write_admin)):
    return service.create_run(
        host_id, payload.task_id, payload.request_id, user,
        controller_url=str(request.base_url).rstrip("/"),
    )


@router.get("/api/remote-runs")
def runs(user: dict = Depends(admin_user)):
    return service.list_runs()


@router.get("/api/remote-runs/{run_id}")
def details(run_id: int, user: dict = Depends(admin_user)):
    return service.run_detail(run_id)


@router.post("/api/remote-runs/{run_id}/stop")
def stop(run_id: int, user: dict = Depends(write_admin)):
    return service.stop_run(run_id, user)


@router.get("/api/remote-runs/{run_id}/artifacts/{name}")
def artifact_download(run_id: int, name: str, user: dict = Depends(admin_user)):
    return FileResponse(service.download_artifact(run_id, name), filename=name, media_type="application/octet-stream",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


@router.post("/api/agent/register", status_code=201)
async def register(request: Request):
    return service.register(parse(Registration, await limited_body(request, 4096)))


@router.post("/api/agent/heartbeat")
async def heartbeat(request: Request):
    host_id, body = await signed(request, 4096)
    payload = parse(Heartbeat, body)
    result = service.heartbeat(host_id, payload)
    result["report_computer_name"] = True
    result["ego_probe_enabled"] = host_presence.ego_enabled(result["host"])
    host_presence.heartbeat(request, host_id, payload["ego_status"] if result["ego_probe_enabled"] else None)
    result['local_automation_reader'] = result['host'].get('approval_status') == 'approved'
    result['t3_repair_enabled'] = (
        result['host'].get('approval_status') == 'approved' and remote_t3.is_target_host_id(host_id)
    )
    return result


@router.post('/api/agent/t3-repairs/poll')
async def t3_repair_poll(request: Request):
    host_id, body = await signed(request, 4096)
    options = parse(T3RepairPoll, body) if body else {}
    return remote_t3.poll(host_id, ready=bool(options.get('ready') and options['cli_available']))


@router.post('/api/agent/t3-repairs/{case_id}/report')
async def t3_repair_report(case_id: str, request: Request):
    host_id, body = await signed(request, 65536)
    return remote_t3.report(host_id, case_id, parse(T3RepairReport, body))


@router.post('/api/agent/local-automations')
async def local_automation_snapshot(request: Request):
    import asyncio
    import json
    host_id, body = await signed(request)
    try:
        payload = json.loads(body)
        if not isinstance(payload, dict):
            raise ValueError()
    except (ValueError, UnicodeError):
        raise HTTPException(422, '本机任务快照格式无效') from None
    return await asyncio.to_thread(local_automation_clients.accept, host_id, payload)


@router.post('/api/agent/upgrade-pause')
async def upgrade_pause(request: Request):
    host_id, body = await signed(request, 4096)
    return service.upgrade_pause(host_id, parse(UpgradeLease, body)['token'])


@router.post('/api/agent/upgrade-resume')
async def upgrade_resume(request: Request):
    host_id, body = await signed(request, 4096)
    return service.upgrade_resume(host_id, parse(UpgradeLease, body)['token'])


@router.get("/api/agent/runs/{run_id}/package")
async def package(run_id: int, request: Request):
    host_id, _ = await signed(request, 0)
    return service.package(host_id, run_id)


@router.get("/api/agent/runs/{run_id}/project.zip")
async def project_download(run_id: int, request: Request):
    host_id, _ = await signed(request, 0)
    from starlette.concurrency import run_in_threadpool
    content = await run_in_threadpool(service.project_content, host_id, run_id)
    return Response(content, media_type="application/zip", headers={"Cache-Control": "no-store"})


@router.post("/api/agent/runs/{run_id}/claim")
async def claim(run_id: int, request: Request):
    host_id, _ = await signed(request, 0)
    return service.claim_run(host_id, run_id)


@router.post("/api/agent/runs/{run_id}/events")
async def events(run_id: int, request: Request):
    host_id, body = await signed(request)
    items = parse(Events, body)['events']
    for item in items:
        # Preserve the exact normalized v1 shape for replay of pre-upgrade journals.
        if item['environment'] is None:
            item.pop('environment')
    return service.accept_events(host_id, run_id, items)


@router.post("/api/agent/runs/{run_id}/artifacts/{name}")
async def artifact_upload(run_id: int, name: str, request: Request):
    host_id, body = await signed(request, service.MAX_ARTIFACT_BYTES)
    return service.save_artifact(host_id, run_id, name, body)
