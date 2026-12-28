"""只允许已登录的主控本机用户启动桌面 T3。"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from .. import database as db, security
from ..repairs import local_admin, local_cases
from ..services import local_t3
from .issue_resolutions import _check_origin
from .local_automations import viewer

router = APIRouter(prefix="/api/local-t3", dependencies=[Depends(security.ready_user)])


class Project(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_path: str = Field(min_length=1, max_length=500)


def _local(request: Request):
    if not viewer(request)["can_open_local_apps"]:
        raise HTTPException(403, "仅支持在主控电脑上启动 T3")


@router.get("/capabilities")
def capabilities(request: Request, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    available = bool(local_t3.find_cli())
    return {"can_launch": viewer(request)["can_open_local_apps"] and available, "cli_available": available}


_actions = [Depends(_check_origin), Depends(_local)]


class MaintenanceSetting(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = Field(strict=True)
    revision: str = Field(pattern=r'^[a-f0-9]{64}$')


@router.post("/tasks/{task_id}/maintenance", dependencies=_actions)
def set_maintenance(task_id: int, body: MaintenanceSetting, request: Request,
                    user: dict = Depends(security.ready_user)):
    if user.get('role') != 'super_admin':
        raise HTTPException(403, '仅主控超级管理员可以设置自动维护')

    def audit(conn):
        security.write_audit(request, user, 'python_maintenance', target_type='task', target_id=task_id,
                             summary='开启 Python 自动维护' if body.enabled else '关闭 Python 自动维护', conn=conn)

    try:
        return local_admin.configure(task_id, body.enabled, body.revision, user['id'], audit)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    except OSError:
        raise HTTPException(409, '请核对主控项目目录和源码读取权限') from None


@router.get("/maintenance/{kind}/{run}")
def maintenance_status(kind: Literal["local", "remote"], run: int, response: Response,
                       user: dict = Depends(security.ready_user)):
    """Read only. A click cannot supply a project, a model or a prompt to the background worker."""
    response.headers["Cache-Control"] = "private, no-store"
    with db.connection() as conn:
        repair = local_cases.status(conn, kind, run)
    if repair and user["role"] not in ("admin", "super_admin"):
        repair = {"label": repair["label"]}
    return {"repair": repair}


@router.post("/open", dependencies=_actions)
def open_project(body: Project):
    return local_t3.launch(body.project_path)
