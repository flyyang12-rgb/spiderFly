"""Controller locks and read-only compatibility with existing desktop reservations."""
from __future__ import annotations

import threading

from .. import database as db


# Serialize Python maintenance admission and interactive ShadowBot starts.
admission = threading.Lock()
# Held over one Python queue turn, including trials that have no executions row.
controller_round = threading.Lock()


def reserved():
    if not db.DB_PATH.exists():
        return False
    with db.connection() as conn:
        return db.table_exists(conn, 'repair_desktops') and bool(conn.execute(
            "SELECT 1 FROM repair_desktops WHERE machine='controller'").fetchone())
