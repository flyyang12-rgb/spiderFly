"""Only read receipts are persisted. Delivery follows the current visible trigger rows."""
from datetime import datetime
from hashlib import sha256

from .. import database as db
from .yingdao_read import CN


def attach(owner, watches):
    day = datetime.now(CN).date().isoformat()
    notices = {}
    for watch in watches:
        for part in (watch, *watch['plans']):
            run = part.get('latest')
            if not run or run['state'] != 'failed' or run.get('maintenance_succeeded'):
                continue
            start = run.get('started') or run.get('triggered')
            if not start or not run.get('job_uuid') or (run.get('ended') or start)[:10] != day:
                continue
            # Personal watch ids include device + current ShadowBot account. Never join by app name.
            parts = (owner, watch['origin'], watch['id'], watch['app_uuid'], run['job_uuid'], start)
            key = sha256('\0'.join(map(str, parts)).encode()).hexdigest()
            run['notice_id'] = key
            notices.setdefault(key, []).append(run)
    if notices:
        reads = db.fetch_all("""SELECT notice_id,read_at FROM yingdao_notice_reads
                             WHERE owner=? AND day=?""", (owner, day))
        for receipt in reads:
            for run in notices.get(receipt['notice_id'], ()):
                run['notice_read_at'] = receipt['read_at']
    return notices


def mark_read(owner, key):
    day = datetime.now(CN).date().isoformat()
    with db.transaction() as conn:
        conn.execute('DELETE FROM yingdao_notice_reads WHERE day<?', (day,))
        conn.execute("""INSERT OR IGNORE INTO yingdao_notice_reads(owner,notice_id,day,read_at)
                        VALUES(?,?,?,?)""", (owner, key, day, db.utc_now()))
        return conn.execute('SELECT read_at FROM yingdao_notice_reads WHERE owner=? AND notice_id=?',
                            (owner, key)).fetchone()[0]
