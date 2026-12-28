"""Apply one completion-time window to controller and Agent history."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from .. import database
from .interval_schedules import completion_history


RETENTION_DAYS = 14
BEIJING = timezone(timedelta(hours=8))


def latest_cleanup_time(now):
    """The last 03:00 in Beijing, including days when the service was offline."""
    local = now.astimezone(BEIJING)
    slot = local.replace(hour=3, minute=0, second=0, microsecond=0)
    return slot if local >= slot else slot - timedelta(days=1)


# IDs are only unique within a source. Use actual end times, including for
# late-finishing older submissions. Legacy rows may have no end timestamp.
_FINISHED = """
    SELECT 'local' AS kind, id, task_id, COALESCE(ended_at,started_at,created_at) AS finished
    FROM executions WHERE status IN ('success','failed','timeout','cancelled')
    UNION ALL
    SELECT 'remote', id, task_id, COALESCE(finished_at,started_at,created_at)
    FROM remote_runs WHERE status IN ('succeeded','failed','timed_out','cancelled')
"""


def _select_expired(conn, deadline):
    conn.execute("""CREATE TEMP TABLE expired (
        kind TEXT, id INTEGER, task_id INTEGER, PRIMARY KEY(kind,id)) WITHOUT ROWID""")
    conn.execute(f"""
        INSERT INTO expired
        SELECT kind,id,task_id FROM ({_FINISHED})
        WHERE julianday(finished) < julianday(?)
    """, (deadline,))
    # A terminal result can precede the process cleanup receipt, Cron settlement
    # or repair decision. Reconsider these rows once their owners release them.
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='local_t3_runs'").fetchone():
        conn.execute("""DELETE FROM expired WHERE EXISTS (
            SELECT 1 FROM local_t3_runs r JOIN repair_cases c ON c.id=r.case_id
            WHERE r.kind=expired.kind AND r.run=expired.id
            AND (r.thread_pending=1 OR c.state IN ('queued','analyzing','review','uncertain','verifying')))""")
        conn.execute("""DELETE FROM local_t3_runs WHERE case_id IS NULL AND EXISTS (
            SELECT 1 FROM expired e WHERE e.kind=local_t3_runs.kind AND e.id=local_t3_runs.run)""")
    conn.execute("""DELETE FROM expired WHERE kind='local' AND (
        id IN (SELECT execution_id FROM execution_settlements WHERE cleanup_confirmed=0)
        OR id IN (SELECT execution_id FROM cron_rounds WHERE state IN ('pending','active'))
        OR id IN (SELECT rerun_execution_id FROM cron_rounds WHERE state IN ('pending','active'))
        OR id IN (SELECT execution_id FROM maintenance_jobs
                  WHERE status IN ('pending','generating','ready','testing')
                     OR (status='activated' AND rerun_execution_id IS NOT NULL AND ended_at IS NULL))
        OR id IN (SELECT rerun_execution_id FROM maintenance_jobs WHERE ended_at IS NULL)
    )""")
    conn.execute("""DELETE FROM expired WHERE kind='remote' AND (
        id IN (SELECT active_run_id FROM agent_hosts)
        OR id IN (SELECT remote_run_id FROM remote_maintenance_jobs
                  WHERE status IN ('pending','generating','running','candidate'))
    )""")


def _keep_accounting(conn, cutoff):
    # The job rows cascade with the runs. Keep no snapshots, scripts or logs.
    for kind, table, column, fingerprint in (
        ('local', 'maintenance_jobs', 'execution_id', 'fingerprint'),
        ('remote', 'remote_maintenance_jobs', 'remote_run_id', 'NULL'),
    ):
        conn.execute(f"""INSERT INTO maintenance_usage
            (task_id,fingerprint,created_at,charged_at,elapsed_seconds,reserved_seconds,
             input_tokens,output_tokens,reserved_tokens)
            SELECT task_id,{fingerprint},created_at,COALESCE(started_at,created_at),
                   elapsed_seconds,reserved_seconds,input_tokens,output_tokens,reserved_tokens
            FROM {table} WHERE COALESCE(started_at,created_at)>?
              AND {column} IN (SELECT id FROM expired WHERE kind=?)""", (cutoff, kind))


def prune_history(now=None) -> int:
    now = now or datetime.now(timezone.utc)
    slot = latest_cleanup_time(now)
    deadline = (slot - timedelta(days=RETENTION_DAYS)).isoformat(timespec='seconds')
    cutoff = (now.astimezone(timezone.utc) - timedelta(hours=24)).isoformat(timespec='seconds')
    with database.transaction() as conn:
        # One successful pass per scheduled day. A restart can catch up a missed
        # pass but must not shift the cutoff to the time of the restart.
        if conn.execute("""SELECT 1 FROM audit_logs WHERE action='prune_history_daily'
                AND julianday(created_at)>=julianday(?) LIMIT 1""", (slot.isoformat(),)).fetchone():
            return 0
        conn.execute("DELETE FROM maintenance_usage WHERE charged_at<=?", (cutoff,))
        _select_expired(conn, deadline)
        count = conn.execute("SELECT COUNT(*) FROM expired").fetchone()[0]
        conn.execute('''INSERT INTO audit_logs(username,action,target_type,summary,created_at)
            VALUES ('system','prune_history_daily','execution',?,?)''',
            (f'清理 {count} 条已结束的运行及日志，保留最近 {RETENTION_DAYS} 天',
             now.astimezone(timezone.utc).isoformat(timespec='seconds')))
        if not count:
            return 0
        # A disappearing completion must not rearm an already ticking interval.
        # Never acknowledge a new completion the scheduler hasn't processed yet.
        intervals = {
            row[0]: json.dumps(completion_history(conn, row[0]), sort_keys=True)
            for row in conn.execute("""SELECT object_id FROM interval_schedule_state
                WHERE object_type='task' AND waiting=0 AND object_id IN (SELECT task_id FROM expired)""")
        }
        _keep_accounting(conn, cutoff)
        local = "SELECT id FROM expired WHERE kind='local'"
        remote = "SELECT id FROM expired WHERE kind='remote'"
        conn.execute(f"DELETE FROM execution_settlements WHERE execution_id IN ({local}) AND cleanup_confirmed=1")
        conn.execute(f"DELETE FROM executions WHERE id IN ({local})")
        conn.execute(f"DELETE FROM remote_events WHERE run_id IN ({remote})")
        # Remove the FK-bound index only. Files stay in the run's artifacts directory.
        conn.execute(f"DELETE FROM remote_artifacts WHERE run_id IN ({remote})")
        conn.execute(f"DELETE FROM remote_runs WHERE id IN ({remote})")
        for task_id, old_key in intervals.items():
            key = json.dumps(completion_history(conn, task_id), sort_keys=True)
            conn.execute("""UPDATE interval_schedule_state SET completion_key=?
                WHERE object_type='task' AND object_id=? AND completion_key=?""", (key, task_id, old_key))
        return count
