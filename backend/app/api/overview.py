"""工作台统计接口。"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from ..database import connection, fetch_all, fetch_one, utc_now
from ..scheduling import CHINA_TZ, shanghai_day_utc_bounds
from ..security import ready_user
from ..services.run_history import program_starts_sql


router = APIRouter()


def program_usage(now: str) -> dict:
    """Count actual starts across the full local and Agent history for 30 days."""
    today = datetime.fromisoformat(now).astimezone(CHINA_TZ).date()
    dates = [(today - timedelta(days=offset)).isoformat() for offset in range(29, -1, -1)]
    start, _ = shanghai_day_utc_bounds(dates[0] + "T00:00:00+08:00")
    rows = fetch_all(
        program_starts_sql() + """
        , ranked AS (
            SELECT program_key, program_name, started_at, status,
                ROW_NUMBER() OVER (PARTITION BY program_key
                    ORDER BY julianday(started_at) DESC, kind, id DESC) AS recent
            FROM program_runs
            WHERE julianday(started_at) >= julianday(?) AND julianday(started_at) <= julianday(?)
        )
        SELECT program_key, program_name, date(started_at, '+8 hours') AS day,
            COUNT(*) AS calls,
            SUM(status = 'success') AS successes,
            SUM(status = 'failed') AS failures,
            SUM(status = 'timeout') AS timeouts,
            MAX(CASE WHEN recent = 1 THEN started_at END) AS last_started_at,
            MAX(CASE WHEN recent = 1 THEN status END) AS last_status,
            SUM(status IN ('success', 'failed', 'timeout', 'cancelled')) AS completed
        FROM ranked
        GROUP BY program_key, program_name, day
        ORDER BY program_key, day
        """,
        (start, now),
    )
    programs = {}
    date_index = {day: index for index, day in enumerate(dates)}
    for row in rows:
        key = row["program_key"]
        if key not in programs:
            programs[key] = {"key": key, "name": row["program_name"],
                "counts": [0] * 30, "successes": [0] * 30, "completed": [0] * 30,
                "failures": [0] * 30, "timeouts": [0] * 30}
        if row["last_started_at"]:
            programs[key].update(last_started_at=row["last_started_at"], last_status=row["last_status"])
        index = date_index[row["day"]]
        programs[key]["counts"][index] += row["calls"]
        for field in ("successes", "completed", "failures", "timeouts"):
            programs[key][field][index] += row[field]
    return {"dates": dates, "programs": list(programs.values()), "as_of": now}


@router.get("/api/overview/program-history")
def program_history(
    date_from: date,
    date_to: date,
    program_key: str = Query(pattern=r"^(all|(app|task):[1-9][0-9]*)$", max_length=40),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=50),
    user: dict = Depends(ready_user),
) -> dict:
    del user
    if not 0 <= (date_to - date_from).days < 30:
        raise HTTPException(400, "请选择最多 30 天的有效日期范围")
    start, _ = shanghai_day_utc_bounds(date_from.isoformat() + "T00:00:00+08:00")
    _, end = shanghai_day_utc_bounds(date_to.isoformat() + "T00:00:00+08:00")
    scope = program_starts_sql() + """
        SELECT * FROM program_runs WHERE (? = 'all' OR program_key = ?)
            AND julianday(started_at) >= julianday(?) AND julianday(started_at) < julianday(?)
            AND julianday(started_at) <= julianday(?)
    """
    params = (program_key, program_key, start, end, utc_now())
    with connection() as conn:
        conn.execute("BEGIN")
        total, successes = conn.execute(
            "SELECT COUNT(*), COUNT(CASE WHEN status = 'success' THEN 1 END) FROM (" + scope + ")", params
        ).fetchone()
        total_pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, total_pages)
        rows = conn.execute(scope + " ORDER BY julianday(started_at) DESC, kind, id DESC LIMIT ? OFFSET ?",
            (*params, page_size, (page - 1) * page_size)).fetchall()
    items = [{key: row[key] for key in ("kind", "id", "task_name", "started_at", "ended_at",
              "status", "duration_ms", "host_name", "error", "trigger_source")} for row in rows]
    return {"items": items, "total": total, "successes": successes, "page": page, "total_pages": total_pages}


@router.get("/api/overview")
def overview(user: dict = Depends(ready_user)) -> dict:
    del user
    now = utc_now()
    today_start, tomorrow_start = shanghai_day_utc_bounds(now)
    counts = fetch_one(
        """
        SELECT
            COUNT(*) AS total_tasks,
            SUM(CASE WHEN enabled = 1 THEN 1 ELSE 0 END) AS enabled_tasks,
            SUM(CASE WHEN last_status = 'running' THEN 1 ELSE 0 END) AS running_tasks
        FROM tasks
        WHERE archived = 0
        """
    ) or {}
    today = fetch_one(
        """
        SELECT
            COUNT(*) AS total_runs,
            SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) AS success_runs,
            SUM(CASE WHEN status IN ('failed', 'timeout') THEN 1 ELSE 0 END) AS failed_runs,
            SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) AS queued_runs
        FROM executions
        WHERE created_at >= ? AND created_at < ?
        """,
        (today_start, tomorrow_start),
    ) or {}
    return {**counts, **today, "program_usage": program_usage(now)}
