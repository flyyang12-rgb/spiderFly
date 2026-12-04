"""Controller-owned polling and opt-in failure/recovery notifications, independent of open pages."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone, timedelta

from ..config import DATA_DIR
from ..feishu import FeishuNotifier
from .. import feishu_settings
from . import local_automation_review as review, local_automation_sources as sources

INTERVAL = 30
_stop = threading.Event()
_thread = None
_scan_lock = threading.Lock()
_last_checked = None
_error = ""
_client_scope = ContextVar("local_automation_client", default=None)
_client_status = {}


@contextmanager
def for_host(host_id):
    token = _client_scope.set(host_id)
    try:
        yield
    finally:
        _client_scope.reset(token)


@contextmanager
def _db():
    directory = DATA_DIR
    host_id = _client_scope.get()
    if host_id is not None:
        directory = directory / 'local-automation-hosts' / str(host_id)
    directory.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(directory / "local-automation-monitor.sqlite", timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            conn.execute("CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL, since REAL NOT NULL)")
            conn.execute("INSERT OR IGNORE INTO settings VALUES (1, 0, 0)")
            conn.execute("""CREATE TABLE IF NOT EXISTS observations (
                task_key TEXT PRIMARY KEY, run_id TEXT, kind TEXT, incident INTEGER NOT NULL DEFAULT 0,
                seen_at REAL NOT NULL, notify_run INTEGER NOT NULL DEFAULT 0)""")
            if 'notify_run' not in {r[1] for r in conn.execute('PRAGMA table_info(observations)')}:
                conn.execute('ALTER TABLE observations ADD COLUMN notify_run INTEGER NOT NULL DEFAULT 0')
            conn.execute("""CREATE TABLE IF NOT EXISTS deliveries (
                event_key TEXT PRIMARY KEY, task_key TEXT NOT NULL, run_id TEXT NOT NULL,
                kind TEXT NOT NULL, status TEXT NOT NULL, attempted_at REAL NOT NULL)""")
        yield conn
    finally:
        conn.close()


def configured():
    try:
        return feishu_settings.public_settings()["configured"]
    except (OSError, ValueError):
        return False


def status():
    with _db() as conn:
        settings = dict(conn.execute("SELECT * FROM settings WHERE id=1").fetchone())
        last = conn.execute("SELECT status FROM deliveries ORDER BY attempted_at DESC LIMIT 1").fetchone()
    return {"notifications_enabled": bool(settings["enabled"]), "feishu_configured": configured(),
            "running": bool(_thread and _thread.is_alive()), "interval_seconds": INTERVAL,
            "checked_at": _client_status.get(_client_scope.get(), {}).get("checked_at", _last_checked),
            "error": _client_status.get(_client_scope.get(), {}).get("error", _error if _client_scope.get() is None else ""),
            "notification_hint": "上次飞书通知未确认送达，请检查配置" if last and last[0] != "sent" else ""}


def save_settings(enabled):
    if type(enabled) is not bool:
        raise ValueError("通知开关无效")
    if enabled and not configured():
        raise ValueError("请先在管理配置中设置飞书通知")
    with _db() as conn, conn:
        old = conn.execute("SELECT enabled FROM settings WHERE id=1").fetchone()[0]
        if old != enabled:
            conn.execute("UPDATE settings SET enabled=?, since=? WHERE id=1", (enabled, time.time()))
            # Enabling starts a new observation period; it never replays old alerts.
            conn.execute("DELETE FROM observations")
    return status()


def _key(task):
    fields = [task["source_id"], task["id"], task.get("_source_scope"), task.get("_account_scope")]
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest()


def _epoch(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.timestamp() if parsed.tzinfo else None
    except (ValueError, AttributeError, OverflowError):
        return None


def _current(task, config):
    # Re-read before sending; a slow verdict for an older run cannot produce an
    # alert after a later run or deletion has become visible in the source.
    if task.get('_remote_host_id') is not None:
        from . import local_automation_clients
        try:
            data = local_automation_clients.snapshot(task['_remote_host_id'])
        except Exception:
            return False
    else:
        data = sources.overview(force_refresh=True)
    unavailable = {s["id"] for s in data.get("sources", []) if s["status"] == "unavailable"}
    if task["source_id"] in unavailable:
        return False
    for latest in data["tasks"]:
        if (_key(latest) == _key(task) and not latest.get("sync_error") and latest.get("latest_run")
                and review._fingerprint(latest, config) == review._fingerprint(task, config)):
            # A manual retry may replace a judgment for this same run. Recheck
            # the cached result too, so a pending/new verdict supersedes it.
            return review.evaluate_task(latest, config) == task.get("evaluation")
    return False


def _observe(task, data):
    run = task.get("latest_run")
    if task.get("sync_error") or not run:
        return
    key = _key(task)
    result = task.get("evaluation") or run["state"]
    # Only a model-confirmed success or an explicit source failure is terminal.
    kind = result["kind"]
    if kind == "success" and not task.get("evaluation"):
        kind = "unknown"
    now = time.time()
    with _db() as conn, conn:
        settings = dict(conn.execute("SELECT * FROM settings WHERE id=1").fetchone())
        previous = conn.execute("SELECT * FROM observations WHERE task_key=?", (key,)).fetchone()
        incident = bool(previous and previous["incident"])
        event_time = _epoch(run.get("finished_at") or run.get("started_at"))
        recent = event_time is not None and settings["since"] <= event_time <= now + 60
        observed_active = bool(previous and previous["run_id"] == run["id"] and previous["notify_run"])
        track_run = recent or observed_active or kind in ("pending", "running")
        eligible = settings["enabled"] and track_run and kind in ("failed", "success")
        # Do not send an incomplete failure explanation while its judgment is queued.
        waiting = result.get("hint") in ("正在判断", "原软件记录运行失败，正在整理原因")
        send = eligible and not waiting and (kind == "failed" or incident)
        conn.execute("INSERT OR REPLACE INTO observations VALUES (?,?,?,?,?,?)", (key, run["id"], kind, incident, now, track_run))
    if not send or not configured() or not _current(task, data["judge"]):
        return
    event_key = hashlib.sha256(f"{key}:{run['id']}:{kind}".encode()).hexdigest()
    with _db() as conn, conn:
        # Recheck the user's switch after network/source reads.
        current_settings = dict(conn.execute("SELECT * FROM settings WHERE id=1").fetchone())
        if current_settings != settings:
            return
        accepted = conn.execute("INSERT OR IGNORE INTO deliveries VALUES (?,?,?,?,?,?)",
                                (event_key, key, run["id"], kind, "attempted", now)).rowcount
        if not accepted:
            return
        conn.execute("UPDATE observations SET incident=? WHERE task_key=?", (kind == "failed", key))
    # Durable reservation before network I/O: ambiguous failures/restarts do not
    # resend the same message. Notification errors never change task health.
    outcome = "failed"
    try:
        stamp = _epoch(run.get("started_at") or run.get("finished_at"))
        when = datetime.fromtimestamp(stamp, timezone(timedelta(hours=8))).strftime("%m-%d %H:%M") if stamp else "时间未提供"
        projects = "、".join(p["name"] for p in task.get("projects", []))
        note = review._redact(result.get("hint") or result.get("label") or "原因尚未确认")
        FeishuNotifier().send_local_automation_result(
            task_name=review._redact(task["name"]), source=task["source_label"], project=projects,
            machine=data.get("machine", "本机"), recovered=kind == "success", run_time=when, note=note)
        outcome = "sent"
    except Exception:
        pass  # Provider bodies and private evidence never enter logs or responses.
    with _db() as conn, conn:
        conn.execute("UPDATE deliveries SET status=? WHERE event_key=?", (outcome, event_key))


def _check_snapshot(data):
    unavailable = {s["id"] for s in data.get("sources", []) if s["status"] == "unavailable"}
    for task in data["tasks"]:
        if _stop.is_set():
            break
        if task["source_id"] not in unavailable:
            _observe(task, data)
    with _db() as conn, conn:
        if not unavailable:
            present = {_key(task) for task in data["tasks"]}
            absent = [row[0] for row in conn.execute("SELECT task_key FROM observations") if row[0] not in present]
            conn.executemany("DELETE FROM observations WHERE task_key=?", [(key,) for key in absent])
        conn.execute("DELETE FROM observations WHERE seen_at < ?", (time.time() - 90 * 86400,))
        conn.execute("DELETE FROM deliveries WHERE attempted_at < ?", (time.time() - 90 * 86400,))


    return {'checked_at': datetime.now(timezone.utc).isoformat(),
            'error': '部分来源暂时无法读取' if unavailable else ''}


def check_once():
    global _last_checked, _error
    with _scan_lock:
        result = _check_snapshot(review.assess())
        _last_checked, _error = result['checked_at'], result['error']


def check_client_once(host_id):
    from . import local_automation_clients
    with _scan_lock, for_host(host_id):
        data = review.assess(data=local_automation_clients.snapshot(host_id))
        _client_status[host_id] = _check_snapshot(data)


def _loop():
    global _error
    while not _stop.is_set():
        try:
            check_once()
        except Exception:
            _error = "后台检查暂时失败，稍后自动重试"
        _stop.wait(INTERVAL)


def start():
    global _thread
    if _thread and _thread.is_alive():
        return
    review.startup()
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="local-automation-monitor", daemon=True)
    _thread.start()


def stop():
    global _thread
    _stop.set()
    if _thread:
        _thread.join()
        _thread = None
    review.shutdown()
