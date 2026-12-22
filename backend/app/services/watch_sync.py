"""Read-only pollers. Watches, credentials and downloaded records belong to one account."""
from datetime import datetime, timedelta, timezone
import json
import logging
import threading
import time
from uuid import uuid4

from .. import ai_settings, database as db
from . import failure_reason
from .yingdao_read import Client, CN, Unavailable, scheduled_plans

_clients = {}
_lock = threading.RLock()
_stop = threading.Event()
_wake = threading.Event()
_workers = []
_plans_wake = threading.Event()


def connect(owner, key, secret):
    client = Client(key, secret)
    client.token()
    encrypted = ai_settings._crypt(json.dumps([key, secret]).encode(), decrypt=False)
    revision = uuid4().hex
    with _lock, db.transaction() as conn:
        conn.execute('INSERT OR REPLACE INTO personal_yingdao VALUES(?,?,?)', (owner, encrypted, revision))
        _clear_jobs(conn, owner)
        _clients[owner] = (revision, client)
    _wake.set()
    _plans_wake.set()


def _clear_jobs(conn, owner):
    conn.execute("""DELETE FROM automation_jobs WHERE watch_id IN
                    (SELECT id FROM automation_watches WHERE owner=?)""", (owner,))
    conn.execute("""UPDATE automation_watches SET synced_at=NULL, sync_error='', plan_error='', plans_json='[]'
                    WHERE owner=?""", (owner,))


def disconnect(owner):
    with _lock, db.transaction() as conn:
        conn.execute('DELETE FROM personal_yingdao WHERE owner=?', (owner,))
        _clear_jobs(conn, owner)
        _clients.pop(owner, None)


def connection(owner):
    with _lock:
        row = db.fetch_one('SELECT * FROM personal_yingdao WHERE owner=?', (owner,))
        if not row:
            raise Unavailable('请先在设置中连接影刀')
        if owner not in _clients or _clients[owner][0] != row['revision']:
            try:
                keys = json.loads(ai_settings._crypt(row['credentials'], decrypt=True))
                _clients[owner] = (row['revision'], Client(*keys))
            except (OSError, ValueError, TypeError):
                raise Unavailable('请在设置中重新连接影刀') from None
        return _clients[owner]


def refresh(owner):
    # No waiting on the network in HTTP list requests.
    _wake.set()
    _plans_wake.set()


def _current(conn, row):
    return conn.execute("""SELECT 1 FROM automation_watches w JOIN personal_yingdao a ON w.owner=a.owner
                           WHERE w.id=? AND w.owner=? AND a.revision=?""",
                        (row['id'], row['owner'], row['key_revision'])).fetchone()


def _store(conn, row, jobs):
    conn.executemany("""INSERT INTO automation_jobs(watch_id, job_uuid, started, triggered, ended, state, reason, machine)
        VALUES (:watch_id,:job_uuid,:started,:triggered,:ended,:state,:reason,:machine)
        ON CONFLICT(watch_id,job_uuid) DO UPDATE SET started=excluded.started,triggered=excluded.triggered,
        ended=excluded.ended,state=excluded.state,reason=excluded.reason,machine=excluded.machine""",
        [dict(v, watch_id=row['id']) for v in jobs])
    name = next((v['name'] for v in jobs if v.get('name')), None)
    conn.execute("""UPDATE automation_watches SET synced_at=?,sync_error='',name=coalesce(?,name)
                    WHERE id=?""", (db.utc_now(), name, row['id']))
    conn.execute("""DELETE FROM automation_jobs WHERE watch_id=? AND job_uuid IN (
      SELECT job_uuid FROM automation_jobs WHERE watch_id=? ORDER BY coalesce(started,triggered) DESC LIMIT -1 OFFSET 3000
    )""", (row['id'], row['id']))


def sync_one(row):
    try:
        revision, client = connection(row['owner'])
        if revision != row['key_revision']:
            return
        jobs = client.jobs(row['app_uuid'])
        with db.transaction() as conn:
            if not _current(conn, row):
                return
            _store(conn, row, jobs)
    except Exception as exc:
        message = str(exc) if isinstance(exc, Unavailable) else '运行记录暂时无法同步'
        with db.transaction() as conn:
            if _current(conn, row):
                conn.execute('UPDATE automation_watches SET sync_error=? WHERE id=?', (message, row['id']))


def sync_plans(owner, watches):
    try:
        revision, client = connection(owner)
        if revision != watches[0]['key_revision']:
            return
        if client._cache.get('plan_retry', 0) > time.monotonic():
            return
        try:
            plans = client.plans(_stop)
        except Exception:
            client._cache['plan_retry'] = time.monotonic() + 300
            raise
        with db.transaction() as conn:
            for watch in watches:
                if _current(conn, watch):
                    values = list(plans.get(watch['app_uuid'], {}).values())
                    encoded = json.dumps(values, ensure_ascii=False)
                    if watch['plans_json'] != encoded or watch['plan_error']:
                        conn.execute("UPDATE automation_watches SET plans_json=?,plan_error='' WHERE id=?",
                                     (encoded, watch['id']))
    except Exception:
        with db.transaction() as conn:
            for watch in watches:
                if _current(conn, watch):
                    conn.execute("UPDATE automation_watches SET plan_error='计划暂未同步' WHERE id=?", (watch['id'],))


def watch_rows(owner):
    today = datetime.now(CN).date().isoformat()
    with db.connection() as conn:
        conn.execute("BEGIN")
        rows = [dict(r) for r in conn.execute("SELECT * FROM automation_watches WHERE owner=? ORDER BY id DESC", (owner,))]
        watches = {}
        clocks = {}
        for row in rows:
            row.pop("owner")
            row.update(origin="cloud", latest=None, failures=0, tables=json.loads(row.pop("tables_json")),
                       plans=list(scheduled_plans(json.loads(row.pop("plans_json")))))
            watches[row["id"]] = row
            if len(row["plans"]) > 1:
                for plan in row["plans"]:
                    plan.update(latest=None, failures=0)
                    key = (row["id"], plan["clock"])
                    if plan["clock"]:
                        clocks[key] = None if key in clocks else plan
        # Only the latest job per watch/trigger and today's failure counts are needed.
        jobs = conn.execute("""WITH ranked AS (
            SELECT j.*, substr(j.triggered,12,5) AS clock,
              row_number() OVER (PARTITION BY watch_id ORDER BY coalesce(started,triggered) DESC,triggered DESC) AS pos,
              row_number() OVER (PARTITION BY watch_id,substr(triggered,12,5)
                                 ORDER BY coalesce(started,triggered) DESC,triggered DESC) AS slot
            FROM automation_jobs j JOIN automation_watches w ON j.watch_id=w.id WHERE w.owner=?
        ) SELECT * FROM ranked WHERE pos=1 OR slot=1 OR (state='failed' AND substr(coalesce(started,triggered),1,10)=?)""",
                            (owner,today))
        latest = []
        for record in jobs:
            job = dict(record)
            row = watches[job["watch_id"]]
            plan = clocks.get((row["id"],job.pop("clock")))
            first, slot = job.pop("pos") == 1, job.pop("slot") == 1
            if first:
                row["latest"] = job
            if plan and slot:
                plan["latest"] = job
            if first or (plan and slot):
                latest.append(job)
            if job["state"] == "failed" and (job["started"] or job["triggered"] or "")[:10] == today:
                row["failures"] += 1
                if plan:
                    plan["failures"] += 1
        failure_reason.attach(conn, latest, "cloud")
    return rows


def _loop(plans):
    # A large schedule directory can take several minutes. Do not delay status updates.
    signal = _plans_wake if plans else _wake
    while not _stop.is_set():
        signal.clear()
        try:
            items = db.fetch_all("""SELECT w.*, a.revision AS key_revision FROM automation_watches w
                         JOIN personal_yingdao a ON w.owner=a.owner JOIN users u ON u.id=w.owner
                         WHERE u.active=1 AND u.deleted_at IS NULL ORDER BY w.synced_at, w.id""")
            groups = {}
            cutoff = (datetime.now(timezone.utc) - timedelta(seconds=55)).isoformat(timespec='seconds')
            for row in items:
                if _stop.is_set():
                    return
                if plans:
                    groups.setdefault(row['owner'], []).append(row)
                elif not row['synced_at'] or row['synced_at'] < cutoff:
                    sync_one(row)
            for owner, watches in groups.items():
                if _stop.is_set():
                    return
                sync_plans(owner, watches)
        except Exception:
            logging.getLogger(__name__).warning('个人任务同步暂不可用，稍后重试')
        signal.wait(300 if plans else 60)


def start():
    if _workers:
        return
    _stop.clear()
    for name in ('jobs', 'plans'):
        worker = threading.Thread(target=_loop, args=(name == 'plans',),
                                  name='personal-watch-' + name, daemon=True)
        _workers.append(worker)
        worker.start()


def stop():
    _stop.set()
    _wake.set()
    _plans_wake.set()
    for worker in _workers:
        worker.join()
    _workers.clear()
    with _lock:
        _clients.clear()
