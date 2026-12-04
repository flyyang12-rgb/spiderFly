"""Device-local Harness data for signed-in workspace users."""
from ipaddress import ip_address
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from ..security import ready_user, write_audit
from ..services import local_automations as actions, local_automation_sources as sources
from ..services import local_automation_review as review
from ..services import local_automation_monitor as monitor
from ..services import local_automation_clients as clients, host_dispatch
from . import host_presence


def local_user(request: Request, response: Response, user=Depends(ready_user)):
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vary"] = "Cookie"
    try:
        allowed = True
        origin = request.headers.get("origin")
        if origin:
            parsed = urlsplit(origin)
            allowed = parsed.scheme == request.url.scheme and parsed.netloc == request.url.netloc
        if request.method == "POST":
            allowed = allowed and bool(origin) and request.headers.get("content-type", "").split(";")[0] == "application/json"
    except (ValueError, AttributeError):
        allowed = False
    if not allowed:
        raise HTTPException(403, "请从当前 SpiderFly 页面发起操作，不接受其他网站的跨站请求")
    host_id = None
    if not viewer(request)['can_open_local_apps']:
        device = host_presence.viewer(request, host_dispatch.list_hosts())
        if device['kind'] != 'agent':
            raise HTTPException(409, '尚未识别当前电脑的本机任务读取器，请在这台电脑连接 Agent 后刷新')
        host_id = device['host_id']
        path = request.url.path.removeprefix('/api/local-automations')
        if path not in ('', '/monitor') and not path.endswith('/rejudge'):
            raise HTTPException(409, '完整运行与回复请在这台电脑的原软件中查看')
    request.state.local_automation_host = host_id
    return user


def viewer(request: Request):
    # A desktop protocol opens on the browser's computer, not on the web server.
    # This hint controls links only; it never grants access to data or actions.
    local = False
    try:
        forwarded = any(k.lower().startswith("x-forwarded-") or k.lower() in ("forwarded", "via", "x-real-ip") for k in request.headers)
        peer = ip_address(request.client.host)
        peer = getattr(peer, "ipv4_mapped", None) or peer
        local = not forwarded and peer.is_loopback
        server = request.scope.get("server")
        if not forwarded and not local and server:
            server_address = ip_address(server[0])
            server_address = getattr(server_address, "ipv4_mapped", None) or server_address
            local = peer == server_address
    except (ValueError, AttributeError):
        pass
    return {"can_open_local_apps": local, "data_scope": "controller"}


router = APIRouter(prefix="/api/local-automations", dependencies=[Depends(local_user)])


def read(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except sources.SourceError as exc:
        raise HTTPException(409, str(exc)) from None
    except (OSError, ValueError):
        raise HTTPException(503, "本机任务数据暂时不可用，请刷新或打开原软件核对") from None


@router.get("")
def overview(request: Request, refresh: bool = False):
    host_id = request.state.local_automation_host
    if host_id is None:
        data = read(review.overview, refresh)
    else:
        data = read(review.overview, data=clients.snapshot(host_id))
    with monitor.for_host(host_id):
        return {**data, 'viewer': {'can_open_local_apps': True, 'data_scope': 'viewer-device', 'host_id': host_id},
                'monitor': read(monitor.status)}


class MonitorSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    notifications_enabled: StrictBool


@router.post("/monitor")
def save_monitor(body: MonitorSettings, request: Request, user=Depends(local_user)):
    try:
        with monitor.for_host(request.state.local_automation_host):
            result = monitor.save_settings(body.notifications_enabled)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    write_audit(request, user, "local_automation_notifications", target_type="local_automation",
                summary="开启本机任务异常与恢复通知" if body.notifications_enabled else "关闭本机任务通知")
    return result


@router.get("/{source_id}/tasks/{task_id}/runs")
def history(source_id: str, task_id: str, page: int = Query(1, ge=1, le=100000), page_size: int = Query(20, ge=1, le=50)):
    return read(sources.history, source_id, task_id, page, page_size)


@router.post("/{source_id}/tasks/{task_id}/rejudge", status_code=202)
def rejudge(source_id: str, task_id: str, request: Request, user=Depends(local_user)):
    host_id = request.state.local_automation_host
    if host_id is None:
        result = read(review.request_rejudge, source_id, task_id)
    else:
        result = read(review.request_rejudge, source_id, task_id, data=clients.snapshot(host_id))
    write_audit(request, user, "local_automation_rejudge", target_type="local_automation",
                summary=f"{source_id} 重新判断最新运行结果")
    return result


@router.get("/{source_id}/tasks/{task_id}/runs/{run_id}")
def detail(source_id: str, task_id: str, run_id: str, request: Request):
    result = read(actions.detail, source_id, task_id, run_id)
    if not viewer(request)["can_open_local_apps"]:
        result.update(open_url=None, draft_url=None)
    return result


class Reply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=4000)
    request_id: UUID

    @field_validator("message")
    @classmethod
    def text(cls, value):
        if not value.strip() or "\x00" in value:
            raise ValueError("回复不能为空或包含空字符")
        return value.strip()


@router.post("/{source_id}/tasks/{task_id}/runs/{run_id}/reply")
def reply(source_id: str, task_id: str, run_id: str, body: Reply, request: Request, user=Depends(local_user)):
    result = read(actions.queue_reply, source_id, task_id, run_id, body.message, str(body.request_id), user["id"])
    write_audit(request, user, "local_automation_reply", target_type="local_automation", summary=f"{source_id} 原会话回复：{result['status']}")
    return result


@router.post("/{source_id}/tasks/{task_id}/runs/{run_id}/explain")
def explain(source_id: str, task_id: str, run_id: str, request: Request, user=Depends(local_user)):
    try:
        result = actions.explain(source_id, task_id, run_id)
    except sources.SourceError as exc:
        raise HTTPException(409, str(exc)) from None
    except Exception:
        # Never return upstream response bodies, keys, prompts or local paths on failure.
        raise HTTPException(502, "DeepSeek 解读失败，请检查管理配置中的连接，稍后手动重试") from None
    write_audit(request, user, "local_automation_explain", target_type="local_automation", summary=f"DeepSeek 解读 {source_id} 本机运行记录")
    return result
