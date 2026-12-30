"""Read-only pollers. Watches, credentials and downloaded records belong to one account."""
from datetime import datetime, timedelta, timezone
import json
import logging
import re
import threading
import time
from uuid import uuid4

from .. import ai_settings, database as db
from . import failure_reason, repair_observation
from .yingdao_read import Client, CN, Unavailable, safe, scheduled_plans, timestamp

_clients = {}
_log_scan_cache = {}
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
        _log_scan_cache.clear()
        _clients[owner] = (revision, client)
    _wake.set()
    _plans_wake.set()


def _clear_jobs(conn, owner):
    conn.execute('DELETE FROM repair_observers WHERE watch_id IN (SELECT id FROM automation_watches WHERE owner=?)',
                 (owner,))
    conn.execute("""DELETE FROM automation_jobs WHERE watch_id IN
                    (SELECT id FROM automation_watches WHERE owner=?)""", (owner,))
    conn.execute("""UPDATE automation_watches SET synced_at=NULL, sync_error='', plan_error='', plans_json='[]'
                    WHERE owner=?""", (owner,))


def disconnect(owner):
    with _lock, db.transaction() as conn:
        conn.execute('DELETE FROM personal_yingdao WHERE owner=?', (owner,))
        _clear_jobs(conn, owner)
        _log_scan_cache.clear()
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
        ended=excluded.ended,state=excluded.state,reason=excluded.reason,machine=excluded.machine
        WHERE coalesce(excluded.started,excluded.triggered,'') >= coalesce(automation_jobs.started,automation_jobs.triggered,'')""",
        [dict(v, watch_id=row['id']) for v in jobs])
    conn.execute("UPDATE automation_watches SET synced_at=?,sync_error='' WHERE id=?",
                 (db.utc_now(), row['id']))
    conn.execute("""DELETE FROM automation_jobs WHERE watch_id=? AND job_uuid IN (
      SELECT job_uuid FROM automation_jobs WHERE watch_id=? ORDER BY coalesce(started,triggered) DESC LIMIT -1 OFFSET 3000
    )""", (row['id'], row['id']))


# 仅匹配整句无害提示，避免掩盖同一行后面的真实故障。
_IGNORABLE_ERROR_PATTERNS = (
    re.compile(r'(?:未发现异常|无异常|0\s*个异常)[。！!]?'),
)


def _log_time(value, target_day):
    value = str(value or '').strip()
    if re.fullmatch(r'\d{2}:\d{2}:\d{2}(?:\.\d+)?', value):
        value = f'{target_day}T{value}'
    elif '/' in value:
        for fmt in ('%Y/%m/%d', '%m/%d/%Y'):
            try:
                date, _, clock = value.partition(' ')
                value = datetime.strptime(date, fmt).date().isoformat() + ('T' + clock if clock else '')
                break
            except ValueError:
                continue
    if value.isdecimal():
        value = timestamp(value)
    try:
        stamp = datetime.fromisoformat(value or '')
        return stamp.astimezone(CN) if stamp.tzinfo else stamp.replace(tzinfo=CN)
    except (ValueError, OverflowError):
        return None


def _error(line):
    if str(line.get('level')).strip().lower() not in {'error', 'fatal', '错误', '严重错误'}:
        return False
    text = str(line.get('text') or '').strip()
    return bool(text) and not any(pattern.fullmatch(text) for pattern in _IGNORABLE_ERROR_PATTERNS)


def attempt_logs(logs, job):
    """The cloud history contains multiple attempts under one job UUID, newest first."""
    start = _log_time(job.get('started') or job.get('triggered'), '')
    end = _log_time(job.get('ended'), '')
    day = start.date().isoformat() if start else ''
    selected = []
    older = False
    for line in logs:
        raw = str(line.get('time') or '').strip()
        when = _log_time(raw, day)
        if when and start and end and when < start and end.date() > start.date() and re.fullmatch(
                r'\d{2}:\d{2}:\d{2}(?:\.\d+)?', raw):
            when += timedelta(days=1)
        if when and start and when < start:
            older = True
            continue
        # The API can truncate endTime to seconds but retain milliseconds on a log.
        if when and end and when > end and (end.microsecond or when.replace(microsecond=0) > end):
            continue
        # Keep untimed diagnostics visible but never let them invalidate a successful run.
        selected.append(dict(line, is_error=bool(start and when and _error(line))))
    return selected, len(logs) == 100 and not older


def detect_log_error(logs, target_day, job=None):
    if job is not None:
        logs, _ = attempt_logs(logs, job)
    best = None
    reason = ''
    for line in logs:
        if not (line['is_error'] if job is not None else _error(line)):
            continue
        text = str(line.get('text') or '').strip()
        when = _log_time(line.get('time'), target_day)
        if not when or (job is None and when.date().isoformat() != target_day):
            continue
        # 同秒的记录保持接口返回的倒序。
        rank = (bool(re.search(r'中第【\d+】条指令出错', text)), when)
        if best is None or rank > best:
            best, reason = rank, text
    return safe(reason, 600)


def _scan_successes(client, watch_id, jobs):
    today = datetime.now(CN).date().isoformat()
    for job in jobs:
        if job['state'] != 'success' or (job.get('ended') or job.get('started') or job.get('triggered') or '')[:10] != today:
            continue
        key = (watch_id, job['job_uuid'], job.get('started') or job.get('triggered') or '', job.get('ended') or '')
        with _lock:
            reason = _log_scan_cache.get(key)
        if reason is None:
            if _stop.is_set():
                return
            try:
                reason = detect_log_error(client.logs(job['job_uuid'], 1), today, job)
            except Exception:
                # 日志接口独立重试，不影响运行列表同步。
                continue
            with _lock:
                _log_scan_cache[key] = reason
                if len(_log_scan_cache) > 500:
                    _log_scan_cache.pop(next(iter(_log_scan_cache)))
        if reason:
            original = (job.get('reason') or '').strip()
            job['state'] = 'failed'
            job['reason'] = reason
            if original and original not in reason:
                job['reason'] = original if reason in original else f'{reason}\n影刀备注：{original}'


def sync_one(row):
    try:
        revision, client = connection(row['owner'])
        if revision != row['key_revision']:
            return
        jobs = client.jobs(row['app_uuid'])
        original = {job['job_uuid']: job['state'] for job in jobs}
        _scan_successes(client, row['id'], jobs)
        with db.transaction() as conn:
            if not _current(conn, row):
                return
            _store(conn, row, jobs)
            repair_observation.observe(conn, row, jobs, original)
            # Do not lose a good dashboard snapshot if admission fails.
            conn.execute('SAVEPOINT cloud_maintenance')
            try:
                from ..repairs import cloud_maintenance
                cloud_maintenance.observe(conn, row, jobs, original)
            except Exception as exc:
                conn.execute('ROLLBACK TO cloud_maintenance')
                logging.getLogger(__name__).warning('影刀维护登记失败 #%s (%s)', row['id'], type(exc).__name__)
            finally:
                conn.execute('RELEASE cloud_maintenance')
    except Exception as exc:
        message = str(exc) if isinstance(exc, Unavailable) else '运行记录暂时无法同步'
        with db.transaction() as conn:
            if _current(conn, row):
                conn.execute('UPDATE automation_watches SET sync_error=? WHERE id=?', (message, row['id']))


def _sync_app_names(client, watches):
    # 运行记录保留当时的应用名，当前名称只从该账号的应用目录读取。
    names = client.apps(stop=_stop)
    changes = []
    for watch in watches:
        name = names.get(watch['app_uuid'])
        if name and name != watch['name']:
            changes.append((watch, name))
    if not changes or _stop.is_set():
        return
    with db.transaction() as conn:
        for watch, name in changes:
            if _current(conn, watch):
                conn.execute('UPDATE automation_watches SET name=? WHERE id=?', (name, watch['id']))


def sync_plans(owner, watches):
    try:
        revision, client = connection(owner)
        if revision != watches[0]['key_revision']:
            return
        try:
            _sync_app_names(client, watches)
        except Exception:
            if not _stop.is_set():
                logging.getLogger(__name__).warning('影刀应用名称同步失败，保留原名称')
        if _stop.is_set() or client._cache.get('plan_retry', 0) > time.monotonic():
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
              row_number() OVER (PARTITION BY watch_id ORDER BY coalesce(started,triggered) DESC,triggered DESC,ended DESC,job_uuid DESC) AS pos,
              row_number() OVER (PARTITION BY watch_id,substr(triggered,12,5)
                                 ORDER BY coalesce(started,triggered) DESC,triggered DESC,ended DESC,job_uuid DESC) AS slot
            FROM automation_jobs j JOIN automation_watches w ON j.watch_id=w.id WHERE w.owner=?
        ) SELECT * FROM ranked WHERE pos=1 OR slot=1 OR (state='failed' AND substr(coalesce(ended,started,triggered),1,10)=?)""",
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
            if job["state"] == "failed" and (job["ended"] or job["started"] or job["triggered"] or "")[:10] == today:
                row["failures"] += 1
                if plan:
                    plan["failures"] += 1
        failure_reason.attach(conn, latest, "cloud")
        # Keep the console's failed state and raw logs. Only this exact attempt is resolved.
        for job in latest:
            if job['state'] == 'failed' and conn.execute("""SELECT 1 FROM cloud_t3_attempts a
                JOIN repair_cases c ON c.id=a.case_id JOIN local_t3_runs r ON r.case_id=c.id
                WHERE a.app_uuid=? AND a.job_uuid=? AND a.started=? AND r.task_id=?
                AND c.owner=? AND c.state='succeeded' AND r.finished IS NOT NULL AND r.evidence IS NOT NULL""",
                (watches[job['watch_id']]['app_uuid'], job['job_uuid'], job['started'], job['watch_id'], owner)).fetchone():
                job['maintenance_succeeded'] = True
        repair_observation.attach(conn, owner, watches, latest)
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
        _log_scan_cache.clear()
