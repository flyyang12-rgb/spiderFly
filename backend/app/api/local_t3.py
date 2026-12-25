"""只允许已登录的主控本机用户启动桌面 T3。"""
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from .. import security
from ..services import local_t3
from .issue_resolutions import _check_origin
from .local_automations import viewer

router = APIRouter(prefix="/api/local-t3", dependencies=[Depends(security.ready_user)])


class Project(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_path: str = Field(min_length=1, max_length=500)


class Debug(Project):
    task_name: str = Field(min_length=1, max_length=500)
    context_text: str = Field(max_length=12000)
    title: str | None = None


def _local(request: Request):
    if not viewer(request)["can_open_local_apps"]:
        raise HTTPException(403, "仅支持在主控电脑上启动 T3")


@router.get("/capabilities")
def capabilities(request: Request, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    available = bool(local_t3.find_cli())
    return {"can_launch": viewer(request)["can_open_local_apps"] and available, "cli_available": available}


_actions = [Depends(_check_origin), Depends(_local)]


@router.post("/open", dependencies=_actions)
def open_project(body: Project):
    return local_t3.launch(body.project_path)


@router.post("/debug", dependencies=_actions)
def debug(body: Debug):
    return local_t3.launch(**body.model_dump())
