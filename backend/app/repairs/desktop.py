"""Exclusive physical desktop reservations. A timeout alone never releases one."""
from __future__ import annotations

import threading
from uuid import uuid4

from .. import database as db


# Same controller process for the serial Python worker, repair admission and
# interactive ShadowBot starts. Never hold a SQLite transaction across I/O.
admission = threading.Lock()
# Held over one Python queue turn, including trials that have no executions row.
# Repair admission holds this only until the durable reservation has committed.
controller_round = threading.Lock()


def reserved():
    if not db.DB_PATH.exists():
        return False
    with db.connection() as conn:
        return db.table_exists(conn, 'repair_desktops') and bool(conn.execute(
            "SELECT 1 FROM repair_desktops WHERE machine='controller'").fetchone())


def init(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS repair_desktops (
        machine TEXT PRIMARY KEY, token TEXT UNIQUE NOT NULL,
        holder TEXT NOT NULL, operation TEXT NOT NULL, started TEXT NOT NULL,
        external_id TEXT, uncertain INTEGER NOT NULL DEFAULT 0
    )""")


def claim(conn, machine, holder, operation):
    if not machine or not operation or holder not in ('python', 'yingdao', 'repair'):
        raise ValueError('缺少有效的执行电脑或操作')
    if holder == 'repair' and machine == 'controller':
        if conn.execute("SELECT 1 FROM executions WHERE status IN ('pending','running') LIMIT 1").fetchone():
            return None
        if conn.execute("SELECT 1 FROM execution_settlements WHERE cleanup_confirmed=0 LIMIT 1").fetchone():
            return None
    if machine == 'controller' and conn.execute(
        "SELECT 1 FROM issue_recoveries WHERE state IN ('pending','running') LIMIT 1"
    ).fetchone():
        return None
    token = uuid4().hex
    changed = conn.execute("""INSERT OR IGNORE INTO repair_desktops
        (machine,token,holder,operation,started) VALUES(?,?,?,?,?)""",
        (machine, token, holder, operation, db.utc_now())).rowcount
    return token if changed else None


def received(conn, token, external_id):
    if not external_id or not conn.execute("""UPDATE repair_desktops SET external_id=?
            WHERE token=? AND external_id IS NULL""", (external_id, token)).rowcount:
        raise ValueError('运行回执与当前占用不匹配')


def uncertain(conn, token):
    conn.execute("UPDATE repair_desktops SET uncertain=1 WHERE token=?", (token,))


def finish(conn, token, external_id, *, terminal, cleaned):
    if terminal is not True or cleaned is not True or not external_id:
        return False
    return bool(conn.execute("DELETE FROM repair_desktops WHERE token=? AND external_id=?",
                             (token, external_id)).rowcount)



def release_cloud(conn, key):
    conn.execute("""DELETE FROM repair_desktops WHERE machine='controller' AND holder='repair'
        AND operation=? AND token=(SELECT c.lease FROM repair_cases c JOIN local_t3_runs r
        ON r.case_id=c.id WHERE c.id=? AND r.kind='cloud')""", (key, key))
