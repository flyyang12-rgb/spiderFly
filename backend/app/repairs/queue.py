"""Admission and receipts for Python task maintenance."""
import json


def init(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS repair_cases(
        id TEXT PRIMARY KEY, asset TEXT NOT NULL, department TEXT NOT NULL, job TEXT NOT NULL,
        batch TEXT NOT NULL, baseline TEXT NOT NULL, category TEXT NOT NULL,
        machine TEXT NOT NULL, owner INTEGER NOT NULL, state TEXT NOT NULL,
        thread_id TEXT, run_id TEXT, note TEXT NOT NULL DEFAULT '',
        digest TEXT, tested TEXT, published TEXT,
        created TEXT NOT NULL, UNIQUE(asset,job))""")
    for column in ('asset', 'department'):
        conn.execute(f"""CREATE UNIQUE INDEX IF NOT EXISTS repair_active_{column}
            ON repair_cases({column}) WHERE state IN ('analyzing','ready','verifying','uncertain')""")
    conn.execute("""CREATE TABLE IF NOT EXISTS repair_effects(
        asset TEXT NOT NULL, batch TEXT NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL,
        case_id TEXT NOT NULL REFERENCES repair_cases, receipt TEXT,
        PRIMARY KEY(asset,batch,action,target))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS repair_notices(
        case_id TEXT NOT NULL REFERENCES repair_cases, owner INTEGER NOT NULL,
        event TEXT NOT NULL, body TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending', receipt TEXT,
        PRIMARY KEY(case_id,owner,event))""")


def take(conn, *, case_id):
    """Claim this queued Python case only when both the asset and department are free."""
    return conn.execute("""UPDATE repair_cases AS q SET state='analyzing'
        WHERE id=? AND state='queued' AND NOT EXISTS (
            SELECT 1 FROM repair_cases x WHERE x.state IN ('analyzing','ready','verifying','uncertain')
            AND (x.asset=q.asset OR x.department=q.department))""", (case_id,)).rowcount == 1


def record_success(conn, row, reason, change, result):
    body = json.dumps({'错误原因': reason, '修改内容': change, '处理结果': result}, ensure_ascii=False)
    conn.execute("UPDATE repair_cases SET state='succeeded',note=? WHERE id=?", (body, row['id']))
    conn.execute("""INSERT OR IGNORE INTO repair_notices(case_id,owner,event,body)
        VALUES (?,?,'succeeded',?)""", (row['id'], row['owner'], body))
