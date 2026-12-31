"""In-app failure summaries. Capture recipients at failure time, never copy run logs."""

from ..database import connection, table_exists, utc_now
from . import failure_reason


def init_tables(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS task_failure_notices (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        source TEXT NOT NULL, run_id INTEGER NOT NULL, status TEXT NOT NULL,
        occurred_at TEXT NOT NULL, read_at TEXT, UNIQUE(source,run_id))""")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_task_failure_owner
                    ON task_failure_notices(owner_id,read_at,id)""")
    # All completion paths (including recovery after a crash) settle in SQLite.
    # Do not backfill the existing run history into someone's inbox on upgrade.
    failure_reason.init_tables(conn)
    for table, source, end, timeout in (("executions", "local", "ended_at", "timeout"),
                                        ("remote_runs", "remote", "finished_at", "timed_out")):
        if not table_exists(conn, table):
            continue
        for event, action in (("insert", "INSERT"), ("update", "UPDATE OF status")):
            conn.execute(f"""CREATE TRIGGER IF NOT EXISTS notify_{source}_failure_{event}
                AFTER {action} ON {table} WHEN NEW.status IN ('failed','{timeout}')
                BEGIN
                  INSERT INTO task_failure_notices(task_id,owner_id,source,run_id,status,occurred_at)
                  SELECT t.id,u.id,'{source}',NEW.id,NEW.status,COALESCE(NEW.{end},NEW.created_at)
                  FROM tasks t JOIN users u ON u.id=COALESCE(t.owner_id,t.created_by)
                  WHERE t.id=NEW.task_id AND t.archived=0 AND u.active=1 AND u.deleted_at IS NULL
                  AND ('{source}'='local' OR u.role NOT IN ('admin','super_admin'))
                  ON CONFLICT(source,run_id) DO NOTHING;
                END""")
        conn.execute(f"""CREATE TRIGGER IF NOT EXISTS remove_{source}_failure AFTER DELETE ON {table}
                         BEGIN DELETE FROM task_failure_notices WHERE source='{source}' AND run_id=OLD.id; END""")


def for_owner(user):
    # A maintenance result replaces the original failure. Remote administrators
    # already have an independent inbox which includes the complete error summary.
    with connection() as conn:
        has_t3 = table_exists(conn, "local_t3_runs") and table_exists(conn, "repair_cases")
        t3_filter = (
            " AND NOT EXISTS (SELECT 1 FROM local_t3_runs lr JOIN repair_cases rc ON rc.id=lr.case_id "
            "WHERE lr.kind='local' AND lr.run=n.run_id AND (rc.machine='t3:local' OR rc.machine LIKE 't3:agent:%') "
            "AND rc.state IN ('succeeded','failed','human','banned'))"
            if has_t3 else ""
        )
        scope = f"""FROM task_failure_notices n JOIN tasks t ON t.id=n.task_id
                   WHERE n.owner_id=? AND (
                     (n.source='remote' AND ?=0) OR
                     (n.source='local' AND NOT EXISTS (
                       SELECT 1 FROM maintenance_jobs j WHERE j.execution_id=n.run_id OR j.rerun_execution_id=n.run_id
                     ){t3_filter}))"""
        args = (user["id"], int(user["role"] in {"admin", "super_admin"}))
        items = conn.execute("""SELECT n.id,n.task_id,t.name AS task_name,n.source,n.status,n.occurred_at,n.read_at,
                                 n.run_id """ + scope + " ORDER BY n.read_at IS NULL DESC,n.id DESC LIMIT 50", args)
        unread = conn.execute("SELECT COUNT(*) " + scope + " AND n.read_at IS NULL", args).fetchone()[0]
        result = [dict(row) for row in items]
        failure_reason.attach(conn, result, restricted=True)
        for item in result:
            run_id = item.pop("run_id")
            item["execution_id"] = run_id if item["source"] == "local" else None
        return result, unread


def mark_read(conn, notice_id, user):
    return conn.execute("""UPDATE task_failure_notices SET read_at=COALESCE(read_at,?)
                           WHERE id=? AND owner_id=?""", (utc_now(), notice_id, user["id"])).rowcount
