"""Shared execution identities and read-only task history across the controller and Agents."""

import hashlib
from datetime import datetime, timedelta

from fastapi import HTTPException

from . import failure_reason
from ..database import connection, fetch_one, table_exists
from ..scheduling import shanghai_day_utc_bounds


def program_starts_sql() -> str:
    """Use the same identities, start times and normalized outcomes in dashboard and task details."""
    remote = ""
    if fetch_one("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'remote_runs'"):
        remote = """
            UNION ALL
            SELECT 'remote', r.id, r.task_id, t.app_id,
                COALESCE(NULLIF(a.name, ''), NULLIF(t.app_name, ''), t.name, r.task_name),
                r.task_name, r.started_at, r.finished_at,
                CASE r.status WHEN 'succeeded' THEN 'success'
                    WHEN 'timed_out' THEN 'timeout' ELSE r.status END,
                CASE WHEN r.finished_at IS NOT NULL THEN
                    MAX(0, ROUND((julianday(r.finished_at) - julianday(r.started_at)) * 86400000)) END,
                COALESCE(h.name, 'Agent'), r.error, r.trigger_source, r.created_at
            FROM remote_runs r LEFT JOIN tasks t ON t.id = r.task_id
            LEFT JOIN rpa_apps a ON a.id = t.app_id
            LEFT JOIN agent_hosts h ON h.id = r.host_id
        """
    return f"""
        WITH starts(kind, id, task_id, app_id, program_name, task_name,
                    started_at, ended_at, status, duration_ms, host_name, error, trigger_source, created_at) AS (
            SELECT 'local', e.id, t.id, t.app_id,
                COALESCE(NULLIF(a.name, ''), NULLIF(t.app_name, ''), t.name),
                t.name, e.started_at, e.ended_at, e.status, e.duration_ms, '主控本机', e.error_message, e.trigger_source, e.created_at
            FROM executions e JOIN tasks t ON t.id = e.task_id
            LEFT JOIN rpa_apps a ON a.id = t.app_id
            {remote}
        ), program_runs AS (
            SELECT *, CASE WHEN app_id IS NOT NULL THEN 'app:' || app_id
                           ELSE 'task:' || task_id END AS program_key FROM starts
        )
    """


def task_activity(task_id: int, now: str, *, admin: bool) -> dict:
    """Use Beijing calendar days for metrics, but keep the ten latest records across all dates."""
    start, _ = shanghai_day_utc_bounds(datetime.fromisoformat(now) - timedelta(days=6))
    # Agent administration is private. Members see the same started runs as on the dashboard.
    scope = program_starts_sql() + """
        , history AS (
            SELECT kind, id, status, started_at, ended_at, duration_ms, trigger_source, host_name,
                   COALESCE(started_at, created_at) AS recorded_at, error
            FROM program_runs
            WHERE task_id = :task_id
              AND (:admin OR kind = 'local' OR started_at IS NOT NULL)
              AND julianday(COALESCE(started_at, created_at)) <= julianday(:now)
        )
    """
    params = {"task_id": task_id, "admin": admin, "now": now, "start": start}
    order = " ORDER BY julianday(recorded_at) DESC, kind, id DESC"
    with connection() as conn:
        conn.execute("BEGIN")
        if not conn.execute("SELECT 1 FROM tasks WHERE id = ? AND archived = 0", (task_id,)).fetchone():
            raise HTTPException(404, "任务不存在")
        stats = conn.execute(scope + """
            SELECT COUNT(*) AS calls, COUNT(CASE WHEN status = 'success' THEN 1 END) AS successes,
                COUNT(CASE WHEN status IN ('success','failed','timeout','cancelled') THEN 1 END) AS completed,
                ROUND(AVG(CASE WHEN status IN ('success','failed','timeout','cancelled')
                                AND duration_ms >= 0 THEN duration_ms END)) AS average_ms
            FROM history WHERE julianday(started_at) >= julianday(:start)
        """, params).fetchone()
        rows = conn.execute(scope + """
            SELECT kind, id, status, started_at, ended_at, duration_ms, trigger_source, host_name, recorded_at
            FROM history
        """ + order + " LIMIT 10", params).fetchall()
        last = conn.execute(scope + """
            SELECT started_at FROM history WHERE started_at IS NOT NULL
        """ + order + " LIMIT 1", params).fetchone()
        failure = conn.execute(scope + """
            SELECT kind, id, status, recorded_at,
                   CASE WHEN :admin OR kind = 'local' THEN error END AS reason
            FROM history WHERE status IN ('failed', 'timeout') AND julianday(recorded_at) >= julianday(:start)
        """ + order + " LIMIT 1", params).fetchone()
        items = [dict(row) for row in rows]
        failure = dict(failure) if failure else None
        failure_reason.attach(conn, items + ([failure] if failure else []), restricted=not admin)
        if failure:
            from ..repairs import local_cases, triage
            repair = local_cases.status(conn, failure['kind'], failure['id'])
            if repair:
                if repair['label'] == '等待排错' and (failure.get('failure_pending') or triage.action_for(failure)):
                    repair['label'] = ''
                failure['local_repair'] = repair if admin else {'label': repair['label']}
    return {
        "stats": dict(stats), "last_started_at": last["started_at"] if last else None,
        "items": items, "failure": failure,
    }


def _history_hosts(conn, *, admin: bool) -> list[dict]:
    """Only show registrations with visible runs. Revocation alone keeps the history."""
    return [dict(row) for row in conn.execute("""
        SELECT h.id, COALESCE(NULLIF(h.name, ''), '电脑 #' || h.id) AS name
        FROM agent_hosts h
        WHERE h.deleted_at IS NULL AND EXISTS (
            SELECT 1 FROM remote_runs r WHERE r.host_id=h.id AND (? OR r.started_at IS NOT NULL)
        )
        ORDER BY name, h.id
    """, (admin,))]


def remote_history_revision(*, admin: bool) -> str:
    """Let the history view detect Agent updates without fetching logs or all runs."""
    with connection() as conn:
        conn.execute("BEGIN")
        revision = conn.execute("SELECT revision FROM failure_settings").fetchone()[0] if table_exists(conn, "failure_settings") else 0
        if not table_exists(conn, "remote_runs"):
            return str(revision) if revision else ""
        # Deleting a host must invalidate its filter even if all its runs predate the latest 100.
        hosts = _history_hosts(conn, admin=admin)
        rows = conn.execute("""
            SELECT r.id, r.status, r.started_at, r.finished_at, r.host_id
            FROM remote_runs r JOIN agent_hosts h ON h.id=r.host_id AND h.deleted_at IS NULL
            WHERE ? OR r.started_at IS NOT NULL
            ORDER BY r.id DESC LIMIT 100
        """, (admin,))
        # Purging older pages changes counts even when the most recent 100
        # runs haven't changed. Include the cleanup revision in the same snapshot.
        pruned = conn.execute("SELECT MAX(id) FROM audit_logs WHERE action='prune_history_daily'").fetchone()[0]
        return hashlib.sha256(repr((hosts, [tuple(row) for row in rows], pruned, revision)).encode()).hexdigest()


# The same numeric id can exist on both sides. The host belongs to the run,
# not to the current task binding. Never project script contents or Agent credentials.
_LOCAL_HISTORY = """
    SELECT 'local' AS kind, e.id, e.task_id, t.name AS task_name, t.app_name,
           NULL AS host_id, '主控部署机' AS host_name, e.status, e.trigger_source,
           e.requested_by, COALESCE(u.display_name, u.username, '系统调度') AS requested_by_name,
           e.created_at, e.started_at, e.ended_at, e.duration_ms, e.exit_code
    FROM executions e JOIN tasks t ON t.id=e.task_id
    LEFT JOIN users u ON u.id=e.requested_by
"""
_REMOTE_HISTORY = """
    SELECT 'remote', r.id, r.task_id, r.task_name, NULL,
           r.host_id, COALESCE(NULLIF(h.name, ''), '电脑 #' || r.host_id),
           CASE r.status WHEN 'queued' THEN 'pending' WHEN 'succeeded' THEN 'success'
                         WHEN 'timed_out' THEN 'timeout' ELSE r.status END,
           r.trigger_source, CASE WHEN :admin THEN r.requested_by END,
           CASE WHEN r.trigger_source='schedule' THEN '系统调度'
                WHEN :admin THEN COALESCE(u.display_name, u.username, '—') ELSE '—' END,
           r.created_at, r.started_at, r.finished_at,
           CASE WHEN r.finished_at IS NOT NULL AND r.started_at IS NOT NULL THEN
               MAX(0, CAST(ROUND((julianday(r.finished_at)-julianday(r.started_at))*86400000) AS INTEGER)) END,
           CASE WHEN :admin THEN r.exit_code END
    FROM remote_runs r JOIN agent_hosts h ON h.id=r.host_id AND h.deleted_at IS NULL
    LEFT JOIN users u ON u.id=r.requested_by
    WHERE (:admin OR r.started_at IS NOT NULL)
"""


# Filter the normalized history rows without replacing their individual states.
HISTORY_STATUS_GROUPS = {
    "in_progress": ("pending", "preparing", "running", "stopping"),
    "abnormal": ("failed", "timeout", "uncertain"),
}


def execution_history_page(*, admin, host, task_name, status, requester, start, end, page, page_size,
                           date_basis="submitted"):
    """Read available computers, count and page from a single database snapshot."""
    filters = []
    args = {"admin": admin, "limit": page_size, "offset": (page - 1) * page_size}
    if host == "local":
        filters.append("kind='local'")
    elif host != "all":
        if not host.isascii() or not host.isdecimal() or len(host) > 19 or not 0 < int(host) < 2**63:
            raise HTTPException(400, "执行电脑筛选值无效")
        filters.append("host_id=:host_id")
        args["host_id"] = int(host)
    if status:
        statuses = HISTORY_STATUS_GROUPS.get(status, (status,))
        bindings = {f"status_{i}": value for i, value in enumerate(statuses)}
        filters.append("status IN (" + ", ".join(f":{key}" for key in bindings) + ")")
        args.update(bindings)
    for key, text in (("task_name", task_name), ("requested_by_name", requester)):
        if text:
            filters.append(f"{key} LIKE :{key} ESCAPE '\\'")
            args[key] = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    # Match task_activity for the daily dashboard, before counting and paging.
    # The history screen still filters by the original submission date.
    stamp = "COALESCE(started_at, created_at)" if date_basis == "activity" else "created_at"
    if start:
        filters.append(f"julianday({stamp})>=julianday(:start)")
        args["start"] = start
    if end:
        filters.append(f"julianday({stamp})<julianday(:end)")
        args["end"] = end
    where = " WHERE " + " AND ".join(filters) if filters else ""
    with connection() as conn:
        conn.execute("BEGIN")
        hosts = _history_hosts(conn, admin=admin) if table_exists(conn, "remote_runs") else []
        mixed = bool(hosts) and host != "local"
        union = _LOCAL_HISTORY + (" UNION ALL " + _REMOTE_HISTORY if mixed else "")
        source = f"WITH history AS ({union})"
        total = conn.execute(source + " SELECT COUNT(*) FROM history" + where, args).fetchone()[0]
        # Preserve local id ordering for the original controller-only view.
        order = """CASE WHEN status IN ('running','preparing','stopping','uncertain') THEN 0
                         WHEN status='pending' THEN 1 ELSE 2 END, """
        if mixed:
            order += "CASE WHEN status='pending' THEN julianday(created_at) END, julianday(created_at) DESC, kind, "
        order += "CASE WHEN status='pending' THEN id END, id DESC"
        rows = conn.execute(f"""{source}
            SELECT * FROM history {where} ORDER BY {order} LIMIT :limit OFFSET :offset
        """, args)
        items = [dict(row) for row in rows]
        # Fetch local-only diagnostics after pagination, never for a same-numbered Agent row.
        ids = [row["id"] for row in items if row["kind"] == "local"]
        details = {}
        if ids:
            details = {row["id"]: dict(row) for row in conn.execute(f"""
                SELECT e.id,e.error_message,
                       CASE WHEN e.status='pending' THEN
                           (SELECT COUNT(*) FROM executions q WHERE q.status='pending' AND q.id<=e.id)
                       END AS queue_position
                FROM executions e WHERE e.id IN ({','.join('?' for _ in ids)})
            """, ids)}
        for item in items:
            if item["kind"] == "local":
                item.update(details[item["id"]])
        failure_reason.attach(conn, items, restricted=not admin)
    return {"items": items, "hosts": hosts, "total": total, "page": page, "page_size": page_size,
            "total_pages": max(1, (total + page_size - 1) // page_size)}
