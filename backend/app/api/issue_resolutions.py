"""Manual issue resolutions bound to specific failed runs (never mutates raw run history)."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from .. import database as db, security

CN = timezone(timedelta(hours=8))
SourceType = Literal["task", "yingdao_cloud", "yingdao_personal", "codex"]
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

router = APIRouter(prefix="/api/issue-resolutions")


def _today_cn() -> str:
    return datetime.now(CN).date().isoformat()


def _parse_day(value: str | None) -> str:
    if not value:
        return _today_cn()
    if not DAY_RE.match(value):
        raise HTTPException(422, "日期格式应为 YYYY-MM-DD")
    try:
        date.fromisoformat(value)
    except ValueError:
        raise HTTPException(422, "日期无效") from None
    return value


def _scope(source: SourceType, user: dict) -> str:
    return "shared" if source == "task" else f"user:{user['id']}"


def _validate_run_key(source: SourceType, run_key: str) -> None:
    if any(ord(ch) < 32 for ch in run_key):
        raise HTTPException(422, "运行编号格式无效")
    if source == "task":
        parts = run_key.split(":", 1)
        if len(parts) != 2 or parts[0] not in ("local", "remote") or not parts[1].isdecimal():
            raise HTTPException(422, "任务运行编号格式无效")
    elif source == "yingdao_cloud":
        parts = run_key.split(":", 1)
        if len(parts) != 2 or not parts[0].isdecimal() or not parts[1].strip():
            raise HTTPException(422, "云触发器运行编号格式无效")


def _verify_target(conn, source: SourceType, run_key: str, user: dict) -> int | None:
    if source == "task":
        kind, raw_id = run_key.split(":", 1)
        run_id = int(raw_id)
        if kind == "local":
            row = conn.execute("SELECT id FROM executions WHERE id = ?", (run_id,)).fetchone()
        else:
            if not db.table_exists(conn, "remote_runs"):
                row = None
            else:
                row = conn.execute("SELECT id FROM remote_runs WHERE id = ?", (run_id,)).fetchone()
        if not row:
            raise HTTPException(404, "未找到这条运行记录")
        return run_id
    if source == "yingdao_cloud":
        raw_watch, job_uuid = run_key.split(":", 1)
        row = conn.execute(
            """SELECT 1 FROM automation_jobs j
               JOIN automation_watches w ON w.id = j.watch_id
               WHERE w.id = ? AND w.owner = ? AND j.job_uuid = ?""",
            (int(raw_watch), user["id"], job_uuid),
        ).fetchone()
        if not row:
            raise HTTPException(404, "未找到这条运行记录")
    return None


def _public(row: dict) -> dict:
    return {
        "source": row["source"],
        "run_key": row["run_key"],
        "day": row["day"],
        "note": row["note"],
        "resolved_by_name": row["resolved_by_name"],
        "resolved_at": row["resolved_at"],
        "shared": row["scope"] == "shared",
    }


def _check_origin(request: Request, response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Vary"] = "Cookie"
    origin = request.headers.get("origin")
    if origin and origin != f"{request.url.scheme}://{request.url.netloc}":
        raise HTTPException(403, "请在 SpiderFly 页面中操作")


class ResolvePayload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    source: SourceType
    run_key: str = Field(min_length=1, max_length=200)
    day: str | None = Field(default=None, max_length=10)
    note: str = Field(default="", max_length=120)
    name: str = Field(default="", max_length=200)


class UndoPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    source: SourceType
    run_key: str = Field(min_length=1, max_length=200)
    name: str = Field(default="", max_length=200)


@router.get("")
def list_resolutions(
    request: Request,
    response: Response,
    day: str | None = Query(default=None),
    user: dict = Depends(security.ready_user),
) -> dict:
    _check_origin(request, response)
    target_day = _parse_day(day)
    user_scope = f"user:{user['id']}"
    rows = db.fetch_all(
        """SELECT scope, source, run_key, day, note, resolved_by_name, resolved_at
           FROM issue_resolutions
           WHERE day = ? AND scope IN ('shared', ?)
           ORDER BY resolved_at DESC""",
        (target_day, user_scope),
    )
    return {"day": target_day, "items": [_public(row) for row in rows]}


@router.post("")
def resolve_issue(
    payload: ResolvePayload,
    request: Request,
    response: Response,
    user: dict = Depends(security.ready_user),
) -> dict:
    _check_origin(request, response)
    target_day = _parse_day(payload.day)
    _validate_run_key(payload.source, payload.run_key)
    scope = _scope(payload.source, user)
    actor_name = (user.get("display_name") or user.get("username") or "").strip()[:80]
    now = db.utc_now()
    cutoff = (datetime.now(CN).date() - timedelta(days=30)).isoformat()
    with db.transaction() as conn:
        target_id = _verify_target(conn, payload.source, payload.run_key, user)
        conn.execute(
            """INSERT INTO issue_resolutions(scope, source, run_key, day, note, resolved_by, resolved_by_name, resolved_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(scope, source, run_key) DO UPDATE SET
                   day = excluded.day,
                   note = excluded.note,
                   resolved_by = excluded.resolved_by,
                   resolved_by_name = excluded.resolved_by_name,
                   resolved_at = excluded.resolved_at""",
            (scope, payload.source, payload.run_key, target_day, payload.note, user["id"], actor_name, now),
        )
        conn.execute("DELETE FROM issue_resolutions WHERE day < ?", (cutoff,))
        if payload.source == "task":
            summary = f"{payload.name or '任务'}（{payload.run_key}）"
            if payload.note:
                summary += f"：{payload.note}"
            security.write_audit(
                request, user, "resolve_issue",
                target_type="execution", target_id=target_id, summary=summary, conn=conn,
            )
    return _public({
        "scope": scope,
        "source": payload.source,
        "run_key": payload.run_key,
        "day": target_day,
        "note": payload.note,
        "resolved_by_name": actor_name,
        "resolved_at": now,
    })


@router.post("/undo")
def undo_resolve_issue(
    payload: UndoPayload,
    request: Request,
    response: Response,
    user: dict = Depends(security.ready_user),
) -> dict:
    _check_origin(request, response)
    _validate_run_key(payload.source, payload.run_key)
    scope = _scope(payload.source, user)
    with db.transaction() as conn:
        deleted = conn.execute(
            "DELETE FROM issue_resolutions WHERE scope = ? AND source = ? AND run_key = ?",
            (scope, payload.source, payload.run_key),
        ).rowcount
        if deleted and payload.source == "task":
            raw_id = payload.run_key.split(":", 1)[1]
            security.write_audit(
                request, user, "undo_resolve_issue",
                target_type="execution", target_id=int(raw_id),
                summary=f"{payload.name or '任务'}（{payload.run_key}）", conn=conn,
            )
    return {"removed": bool(deleted)}
