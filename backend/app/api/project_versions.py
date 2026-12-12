"""Super-admin project management. Multipart requests never enqueue a task."""
from contextlib import contextmanager
from threading import Lock
from zipfile import BadZipFile

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile

from .. import project_packages, project_release, security

router = APIRouter(prefix="/api/tasks/{task_id}/project-versions")
_lock = Lock()
_publishing = set()


@contextmanager
def _errors():
    try:
        yield
    except (BadZipFile, NotImplementedError) as exc:
        raise HTTPException(400, "项目 ZIP 损坏或压缩格式不支持") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)[:500]) from exc
    except (OSError, RuntimeError, TimeoutError) as exc:
        raise HTTPException(409, "无法读取归档或准备运行环境，请核对当前版本后重试") from exc


@router.get("")
def versions(task_id: int, user: dict = Depends(security.super_admin_user)):
    with _errors():
        return project_release.history(task_id, user)


def _inputs(version: int = Form(...), base: str = Form(..., min_length=64, max_length=64),
            project_archive: UploadFile | None = File(None), entry: str = Form("", max_length=200),
            restore: int | None = Form(None, ge=1)):
    content = None
    if project_archive is not None:
        if not (project_archive.filename or "").lower().endswith(".zip"):
            raise HTTPException(400, "请选择 ZIP 项目包")
        content = project_archive.file.read(project_packages.MAX_ARCHIVE_BYTES + 1)
    return dict(version=version, base=base, entry=entry, content=content, restore=restore)


@router.post("/preview")
def preview(task_id: int, request: Request, user: dict = Depends(security.super_admin_user),
            inputs: dict = Depends(_inputs)):
    with _errors():
        return project_release.web_change(request, user, task_id, **inputs)


@router.post("/publish")
def publish(task_id: int, request: Request, user: dict = Depends(security.super_admin_user),
            inputs: dict = Depends(_inputs), confirmation: str = Form(..., min_length=64, max_length=64)):
    with _lock:
        if task_id in _publishing:
            raise HTTPException(409, "该项目正在更新，请稍后查看当前版本")
        _publishing.add(task_id)
    try:
        with _errors():
            return project_release.web_change(request, user, task_id, **inputs, confirmation=confirmation)
    finally:
        with _lock:
            _publishing.discard(task_id)
