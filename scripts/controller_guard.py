"""Windows login supervisor. The launcher still owns the single Uvicorn worker."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
import http.client
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
INTERVAL = 30
MAX_FAILURES = 3
MAX_RESTARTS = 3
STABLE_SECONDS = 300
LOG = logging.getLogger("spiderfly.guard")

# Keep the manual stop and the automatic restart checks in sync.
BUSY = {
    "executions": "status IN ('pending','running','stopping')",
    "remote_runs": "status IN ('queued','preparing','running','stopping','uncertain')",
    "cron_rounds": "state='active'",
    "maintenance_jobs": "status IN ('generating','testing')",
    "remote_maintenance_jobs": "status IN ('generating','running')",
    "task_version_updates": "status IN ('testing','repairing')",
    "ai_turns": "status IN ('pending','running','waiting_user')",
    "ai_dp_probes": "status IN ('pending','running')",
    "ai_collection_trials": "status IN ('pending','running')",
    "rpa_apps": "environment_status='building'",
}


def busy_tables(db):
    names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"executions", "remote_runs"} <= names:
        raise sqlite3.DatabaseError("无法确认主控数据表")
    return [table for table, condition in BUSY.items()
            if table in names and db.execute(f"SELECT 1 FROM {table} WHERE {condition} LIMIT 1").fetchone()]


def health(host, port):
    """Only connection refused means the port is free. Never follow redirects."""
    client = http.client.HTTPConnection(host, port, timeout=3)
    try:
        client.connect()
    except ConnectionRefusedError:
        return "absent"
    except OSError:
        return "unknown"
    try:
        client.request("GET", "/health")
        response = client.getresponse()
        body = json.loads(response.read(8192))
        if not isinstance(body, dict) or body.get("mode") != "shared-central-python":
            return "foreign"
        workers = ("scheduler", "queue_worker", "environment_worker", "ai_worker")
        if response.status == 200 and body.get("status") == "ok" and all(
            body.get(key) == "running" for key in workers
        ):
            return "ready"
        return "unhealthy"
    except (ValueError, OSError, http.client.HTTPException):
        return "unknown"
    finally:
        client.close()


def launch():
    return subprocess.Popen([str(ROOT / "SpiderFly.exe"), "--startup"], cwd=ROOT,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)


def retire_if_idle(process, database):
    # Reserve the writer slot across the idle check and termination. No DB changes.
    # Only use our own Popen handle, never a PID found by name or port.
    try:
        with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True, timeout=1)) as db:
            db.execute("BEGIN IMMEDIATE")
            if busy_tables(db):
                return False
            process.terminate()
            process.wait(timeout=5)
            return True
    except (sqlite3.Error, OSError, subprocess.TimeoutExpired):
        return False


def notify(message):
    LOG.info(message)
    if os.getenv("SPIDERFLY_GUARD_NOTIFY", "").lower() not in {"1", "true", "yes"}:
        return
    try:
        from app.feishu import FeishuNotifier
        notifier = FeishuNotifier()
        if not notifier.configured:
            LOG.warning("主控通知未配置飞书接收方")
            return
        stamp = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
        notifier.send_maintenance_result("SpiderFly 主控", f"{message}\n{stamp}（北京时间）")
    except Exception as exc:
        LOG.warning("主控通知未确认，不重复投递 (%s)", type(exc).__name__)


class Guard:
    def __init__(self, probe, database):
        self.probe = probe
        self.database = database
        self.child = None
        self.failures = self.restarts = 0
        self.stable_since = None
        self.incident = self.warned = False

    def start(self):
        try:
            self.child = launch()
            LOG.info("已启动后台主控，启动器 PID %s", self.child.pid)
        except OSError as exc:
            LOG.error("启动主控失败 (%s)", type(exc).__name__)

    def warn(self, message):
        if not self.warned:
            self.warned = True
            notify(message)

    def tick(self, initial=False):
        if self.child is not None and self.child.poll() is not None:
            LOG.warning("启动器退出，退出码 %s", self.child.returncode)
            self.child = None
        state = self.probe()
        if state == "ready":
            if self.incident:
                notify("主控已恢复，健康检查通过")
            self.failures = 0
            self.incident = self.warned = False
            now = time.monotonic()
            if self.stable_since is None:
                self.stable_since = now
                LOG.info("主控健康检查通过")
            if now - self.stable_since >= STABLE_SECONDS:
                self.restarts = 0
            return
        self.stable_since = None
        if initial and state == "absent":
            self.start()
            return
        self.failures += 1
        if self.failures == 1:
            LOG.warning("健康检查异常 (%s)，等待复核", state)
        if self.failures < MAX_FAILURES:
            return
        self.incident = True
        if self.restarts >= MAX_RESTARTS:
            self.warn("主控连续恢复失败，已停止自动重试，请检查主控日志")
            return
        if state == "foreign" or (not self.child and state != "absent"):
            self.warn("主控不可用，无法确认监听进程归属，未结束其他进程")
            return
        if self.child:
            if not retire_if_idle(self.child, self.database):
                self.warn("主控无响应，仍有任务或无法确认空闲，暂不重启")
                return
            self.child = None
            # The launcher's own Windows job normally releases the port immediately.
            if self.probe() != "absent":
                LOG.warning("等待原主控释放端口")
                return
        self.restarts += 1
        self.failures = 0
        LOG.warning("自动恢复主控，第 %s 次", self.restarts)
        self.start()


def main():
    sys.path.insert(0, str(ROOT / "backend"))
    from app.config import DATA_DIR
    folder = DATA_DIR / "logs"
    folder.mkdir(exist_ok=True, parents=True)
    handler = RotatingFileHandler(folder / "controller-guard.log", maxBytes=512 * 1024,
                                  backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    LOG.addHandler(handler)
    LOG.setLevel(logging.INFO)
    host = os.getenv("SPIDERFLY_HOST", "0.0.0.0")
    if host in ("0.0.0.0", ""):
        host = "127.0.0.1"
    elif host == "::":
        host = "::1"
    port = int(os.getenv("SPIDERFLY_PORT", "8000"))
    guard = Guard(lambda: health(host, port), DATA_DIR / "spiderfly.db")
    LOG.info("主控守护已启动，端口 %s", port)
    guard.tick(initial=True)
    while True:
        time.sleep(INTERVAL)
        guard.tick()


if __name__ == "__main__":
    main()
