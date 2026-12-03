"""Read local Harness schedules; never write to a Harness database or schedule jobs."""
from __future__ import annotations

import json
import os
import platform
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from urllib.parse import urlencode

from . import local_codex_account, local_harness_installation, local_deepseek_results


class SourceError(ValueError):
    pass


def source_catalog() -> list[dict]:
    home = Path.home()
    codex = Path(os.environ.get("CODEX_HOME") or home / ".codex")
    deepseek = Path(os.environ.get("DSH_HOME") or home / ".dsh")
    roaming = Path(os.environ.get("APPDATA") or home / "AppData/Roaming")
    return [
        dict(id="codex", label="Codex", family="codex", root=codex, db=codex / "sqlite/codex.db", scheme="codex"),
        dict(id="deepseek-harness", label="DeepSeek Harness", family="deepseek", root=deepseek,
             db=deepseek / "storages/schedule.json", scheme=""),
        dict(id="qoder-cn", label="Qoder CN", family="qoder", root=roaming / "com.qodercn.app.stable",
             db=roaming / "com.qodercn.app.stable/main.sqlite", scheme="qoder-cn"),
    ]


def source_by_id(source_id: str) -> dict:
    for source in source_catalog():
        if source["id"] == source_id:
            return source
    raise SourceError("尚未接入这个软件来源")


@contextmanager
def readonly(path: Path):
    if not path.is_file():
        raise SourceError("未发现本机任务数据库；请先在此电脑的原软件中创建定时任务")
    conn = None
    try:
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        # One coherent snapshot across task, count and history reads, including WAL data.
        conn.execute("BEGIN")
        yield conn
    except sqlite3.Error:
        raise SourceError("任务数据暂时无法读取或软件数据格式已变化，请稍后刷新") from None
    finally:
        if conn is not None:
            conn.close()


def rows(conn, table: str, required: set[str], where="", params=(), limit=10001) -> list[dict]:
    # table/where are adapter constants, never supplied by the API caller.
    columns = {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}
    if not required <= columns:
        raise SourceError("当前软件数据格式尚不兼容，不能确认任务状态")
    return [dict(row) for row in conn.execute(f'SELECT * FROM "{table}" {where} LIMIT ?', (*params, limit))]


def parse_json(value, default=None):
    try:
        return json.loads(value) if isinstance(value, str) else (value if value is not None else default)
    except (ValueError, TypeError):
        return default


def timestamp(value):
    if value in (None, "", 0):
        return None
    try:
        if isinstance(value, (int, float)) or str(value).isdigit():
            number = float(value)
            return datetime.fromtimestamp(number / 1000 if number > 100_000_000_000 else number, timezone.utc).isoformat()
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        # Do not invent a timezone for a source that did not provide one.
        return parsed.isoformat() if parsed.tzinfo else str(value)
    except (ValueError, OverflowError, OSError):
        return None


def project(path: str) -> dict:
    path = str(path or "")
    windows = "\\" in path or bool(re.match(r"^[A-Za-z]:", path))
    name = PureWindowsPath(path).name if windows else Path(path).name
    identity = str(PureWindowsPath(path)).casefold() if windows else path
    return {"id": identity or "(unspecified)", "name": name or "未指定项目", "path": path}


def state(raw, family):
    raw = str(raw or "unknown")
    labels = {
        "in_progress": ("running", "原软件记录：运行中"), "running": ("running", "运行中"),
        "pending": ("pending", "等待执行"), "queued": ("pending", "排队中"),
        "pending_review": ("review", "待查看"), "in_review": ("review", "待查看"),
        "accepted": ("finished", "已查看"), "archived": ("finished", "已归档"),
        "failed": ("failed", "失败"), "error": ("failed", "失败"),
        "timed_out": ("failed", "超时"), "timeout": ("failed", "超时"),
        "canceled": ("stopped", "已取消"), "cancelled": ("stopped", "已取消"),
        "skipped": ("stopped", "已跳过"), "interrupted": ("stopped", "已中断"),
        "succeeded": ("success", "成功"), "completed": ("success", "成功"),
    }
    kind, label = labels.get(raw.lower(), ("unknown", "状态待核对"))
    if family == "codex" and kind == "success":
        kind, label = "finished", "已结束（结果待核对）"
    return {"kind": kind, "label": label, "raw": raw}


def _local(row, family):
    if family == "codex":
        return not row.get("remote_host") and row.get("execution_environment") not in ("cloud", "remote")
    scope = parse_json(row.get("execution_scope_json"), {})
    return not isinstance(scope, dict) or (scope.get("kind", scope.get("type")) not in ("cloud", "peer", "remote")
        and not any(scope.get(key) for key in ("deviceId", "device_id", "remoteHost", "remote_host")))


def _task(row, source):
    codex = source["family"] == "codex"
    paths = parse_json(row.get("cwds"), []) if codex else [row.get("cwd") or ""]
    if not isinstance(paths, list):
        paths = []
    schedule = row.get("rrule", "") if codex else parse_json(row.get("schedule_json"), row.get("schedule_json"))
    if not schedule and not codex:
        schedule = parse_json(row.get("trigger_json"), {})
    return {
        "id": str(row["id" if codex else "task_id"]), "source_id": source["id"],
        "source_label": source["label"], "family": source["family"],
        "name": row.get("name") or "未命名任务", "prompt": row.get("prompt") or "",
        "projects": [project(path) for path in paths if isinstance(path, str)] or [project("")],
        "enabled": ({"ACTIVE": True, "PAUSED": False, "DISABLED": False, "ARCHIVED": False}.get(str(row.get("status", "")).upper())
                    if codex else (bool(row["enabled"]) if row.get("enabled") in (0, 1) else None)),
        "schedule": schedule, "next_run_at": timestamp(row.get("next_run_at")),
        "last_run_at": timestamp(row.get("last_run_at")), "latest_run": None,
        "raw_status": row.get("status", "") if codex else ("enabled" if row.get("enabled") else "paused"),
    }


def _run(row, source):
    codex = source["family"] == "codex"
    snapshot = parse_json(row.get("task_snapshot_json"), {})
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    scope = snapshot.get("executionScope") or snapshot.get("execution_scope") or {}
    scope = scope if isinstance(scope, dict) else {}
    instruction = snapshot.get("instruction")
    instruction = instruction if isinstance(instruction, dict) else {}
    frozen_prompt = instruction.get("text", snapshot.get("prompt"))
    run_directory = row.get("source_cwd") if codex else (snapshot.get("cwd") or scope.get("cwd"))
    return {
        "id": str(row["thread_id" if codex else "run_log_id"]),
        "task_id": str(row["automation_id" if codex else "task_id"]),
        "source_id": source["id"], "state": state(row.get("status"), source["family"]),
        "session_id": row.get("thread_id") if codex else (row.get("execution_session_id") or row.get("session_id")),
        "started_at": timestamp(row.get("created_at") if codex else row.get("started_at")),
        # Codex updated_at is inbox activity, not an execution completion timestamp.
        "finished_at": None if codex else timestamp(row.get("finished_at")),
        "updated_at": timestamp(row.get("updated_at")) if codex else timestamp(row.get("finished_at")),
        "summary": (row.get("inbox_summary") or row.get("archived_assistant_message") or "") if codex else (row.get("result_summary") or ""),
        "error": "" if codex else (row.get("error") or ""),
        "title": row.get("inbox_title") or row.get("thread_title") or "",
        "instruction": frozen_prompt if isinstance(frozen_prompt, str) else None,
        "instruction_incomplete": bool(instruction.get("attachments")),
        "project": project(run_directory) if isinstance(run_directory, str) and run_directory else None,
    }


def _tables(source):
    if source["family"] == "codex":
        return "automations", {"id", "name", "status", "rrule"}, "automation_runs", {"thread_id", "automation_id", "status", "created_at"}, "automation_id", "created_at", "thread_id"
    return "scheduled_tasks", {"task_id", "name", "enabled", "deleted_at"}, "scheduled_task_run_logs", {"run_log_id", "task_id", "status", "started_at"}, "task_id", "started_at", "run_log_id"


def _get_task(conn, source, task_id):
    table, required, *_ = _tables(source)
    key = "id" if source["family"] == "codex" else "task_id"
    found = rows(conn, table, required, f'WHERE "{key}" = ?', (task_id,), 1)
    if not found or not _local(found[0], source["family"]) or found[0].get("deleted_at"):
        raise SourceError("此本机任务已不存在，请刷新列表")
    return _task(found[0], source)


def _deepseek_tasks(source):
    """Read the installed Harness v1/v2 JSON schedule domain without importing it."""
    def invalid():
        raise SourceError("DeepSeek 任务格式暂不支持，请在原软件核对")

    def instant(value):
        return isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z", value) and timestamp(value)

    try:
        with source["db"].open("rb") as stream:
            content = stream.read(16 * 1024 * 1024 + 1)
        if len(content) > 16 * 1024 * 1024:
            raise SourceError("DeepSeek 任务文件过大，请在原软件查看")
        document = json.loads(content)
    except (ValueError, UnicodeError):
        invalid()
    unit = document.get("unit") if isinstance(document, dict) else None
    if not isinstance(unit, dict) or unit.get("name") != "schedule" or type(unit.get("version")) is not int or unit["version"] not in (1, 2):
        invalid()
    tables = document.get("tables")
    entries = tables.get("tasks") if isinstance(tables, dict) else None
    if not isinstance(entries, dict) or len(entries) > 10000:
        invalid()
    result = []
    for identity, stored in entries.items():
        if not isinstance(stored, dict) or not isinstance(stored.get("record"), dict):
            invalid()
        record = stored["record"]
        if (not identity or record.get("id") != identity or
                not all(isinstance(record.get(key), str) and record[key].strip() for key in ("title", "prompt", "scheduledAt"))):
            invalid()
        kind = record.get("kind")
        if kind not in ("at", "after", "every", "daily", "weekly", "cron", "rrule"):
            invalid()
        if kind in ("daily", "weekly") and not all(isinstance(record.get(key), str) and record[key] for key in ("time", "timeZone")):
            invalid()
        if kind in ("cron", "rrule") and not isinstance(record.get("expression" if kind == "cron" else "rrule"), str):
            invalid()
        if kind in ("after", "every") and (type(record.get(kind + "Seconds")) is not int or record[kind + "Seconds"] <= 0):
            invalid()
        if kind == "weekly" and (not isinstance(record.get("weekdays"), list) or not record["weekdays"] or
                                 any(type(day) is not int or day not in range(1, 8) for day in record["weekdays"])):
            invalid()
        if not instant(record["scheduledAt"]):
            invalid()
        target = stored.get("target")
        if target is None:
            target = {"kind": "session", "sessionId": stored["sessionId"]} if stored.get("sessionId") else {"kind": "new_once"}
        if not isinstance(target, dict) or target.get("kind") not in ("session", "new_once", "new"):
            invalid()
        fixed_session = target.get("sessionId") if target["kind"] != "new" else None
        if fixed_session is not None and (not isinstance(fixed_session, str) or not fixed_session):
            invalid()
        create = target.get("create", {})
        if not isinstance(create, dict) or ("cwd" in create and not isinstance(create["cwd"], str)):
            invalid()
        status = stored.get("status", "active")
        if status not in ("active", "paused", "ended", "inactive"):
            invalid()
        saved_history = stored.get("deliveryHistory")
        last = stored.get("lastDelivery")
        if saved_history is None:
            receipts = [] if last is None else [last]
            incomplete = True
        elif isinstance(saved_history, dict) and isinstance(saved_history.get("records"), list):
            receipts = saved_history["records"]
            incomplete = bool(saved_history.get("earlierRecordsUnavailable") or saved_history.get("earlierRecordsPruned"))
        else:
            invalid()
        if len(receipts) > 10000:
            invalid()
        if receipts and (not isinstance(receipts[-1], dict) or {key: value for key, value in receipts[-1].items() if key != "prompt"} != last):
            invalid()
        if not receipts and last is not None:
            invalid()
        runs, seen = [], set()
        for receipt in receipts:
            if not isinstance(receipt, dict):
                invalid()
            message = receipt.get("messageId")
            session = receipt.get("targetSessionId", fixed_session)
            if (not isinstance(message, str) or not message or message in seen or not isinstance(session, str) or not session or
                    not instant(receipt.get("deliveredAt")) or not instant(receipt.get("scheduledAt")) or
                    ("prompt" in receipt and not isinstance(receipt["prompt"], str))):
                invalid()
            seen.add(message)
            runs.append({"id": message, "task_id": identity, "source_id": source["id"], "session_id": session,
                         "state": {"kind": "review", "label": "待确认", "raw": "delivered"},
                         "started_at": None, "delivered_at": timestamp(receipt["deliveredAt"]), "scheduled_at": timestamp(receipt["scheduledAt"]),
                         "finished_at": None, "updated_at": timestamp(receipt["deliveredAt"]),
                         "summary": "", "error": "", "title": "", "project": None,
                         "record_kind": "delivery", "instruction": receipt.get("prompt")})
        # The source preserves append order; clocks can move backwards between receipts.
        runs.reverse()
        if runs:
            runs[0] = local_deepseek_results.read_run(source["root"], runs[0])
            path = runs[0].pop("_project_path", None)
            if isinstance(path, str) and path:
                runs[0]["project"] = project(path)
        directory = project(create.get("cwd", ""))
        if not directory["path"]:
            directory["name"] = "未提供目录"
        task = {"id": identity, "source_id": source["id"], "source_label": source["label"], "family": source["family"],
                "name": record["title"], "prompt": record["prompt"], "projects": [directory],
                "enabled": status == "active", "raw_status": "ended" if status == "inactive" else status,
                "schedule": {key: value for key, value in record.items() if key not in ("prompt", "title", "id")},
                "next_run_at": timestamp(record["scheduledAt"]) if status == "active" else None,
                "last_run_at": runs[0]["started_at"] if runs else None, "latest_run": runs[0] if runs else None,
                "record_kind": runs[0]["record_kind"] if runs else "delivery", "history_incomplete": incomplete}
        if runs and runs[0].get("project"):
            task["projects"] = [runs[0]["project"]]
        result.append((task, runs))
    return result


def _deepseek_task(source, task_id):
    for task, runs in _deepseek_tasks(source):
        if task["id"] == task_id:
            return task, runs
    raise SourceError("此本机任务已不存在，请刷新列表")


def overview(force_refresh=False):
    sources, tasks = [], []
    installations = local_harness_installation.snapshot()
    for source in source_catalog():
        info = {"id": source["id"], "label": source["label"], "family": source["family"],
                "status": "ready", "message": "", "count": None, "installation": installations[source['id']]}
        if info['installation'] == 'not_installed':
            info.update(status='not_installed', count=0)
            sources.append(info)
            continue
        items = []
        if not source["db"].is_file():
            info.update(status="not_found", message="未发现本机计划文件" if source["family"] == "deepseek" else "未发现本机任务数据")
        else:
            try:
                if source["family"] == "deepseek":
                    items = [task for task, _ in _deepseek_tasks(source)]
                else:
                    with readonly(source["db"]) as conn:
                        items = _database_tasks(conn, source)
                info["count"] = len(items)
            except (SourceError, OSError) as exc:
                info.update(status="unavailable", message=str(exc) if isinstance(exc, SourceError) else "无法访问本机任务数据")
        if source["family"] == "codex":
            account = local_codex_account.snapshot(source["root"], force_refresh=force_refresh)
            local_error = info["message"] if info["status"] == "unavailable" else ""
            items.extend(account["tasks"])
            info.update(coverage="local_and_chat" if account["status"] == "ready" else "local_only",
                        coverage_message=account["message"], account_status=account["status"])
            if account["status"] in ("ready", "partial") or items:
                info.update(status="ready" if not local_error else "unavailable", count=len(items))
            if account["status"] == "unavailable":
                info.update(status="unavailable", message=account["message"])
        for item in items:
            item["_source_scope"] = str(source["root"].resolve())
        tasks.extend(items)
        sources.append(info)
    return {"machine": platform.node(), "checked_at": datetime.now(timezone.utc).isoformat(),
            "sources": sources, "tasks": tasks, "not_integrated": []}


def _database_tasks(conn, source):
    table, required, run_table, run_required, foreign_key, order, run_key = _tables(source)
    raw = rows(conn, table, required)
    if len(raw) > 10000:
        raise SourceError("任务数量超过当前读取上限，请在原软件中查看")
    items = [_task(row, source) for row in raw if not row.get("deleted_at") and _local(row, source["family"])]
    for item in items:
        last = rows(conn, run_table, run_required,
                    f'WHERE "{foreign_key}"=? ORDER BY "{order}" DESC, "{run_key}" DESC', (item["id"],), 1)
        if last:
            item["latest_run"] = _run(last[0], source)
    return items

def history(source_id, task_id, page=1, page_size=20):
    source = source_by_id(source_id)
    if source_id == "codex" and task_id.startswith("account:"):
        raise SourceError("聊天定时任务请打开原对话查看")
    if source["family"] == "deepseek":
        task, runs = _deepseek_task(source, task_id)
        return {"task": task, "total": len(runs), "page": page, "page_size": page_size,
                "runs": runs[(page - 1) * page_size:page * page_size], "history_incomplete": task["history_incomplete"]}
    with readonly(source["db"]) as conn:
        task = _get_task(conn, source, task_id)
        _, _, table, required, foreign_key, order, run_key = _tables(source)
        # Validate schema even for an empty history.
        rows(conn, table, required, limit=0)
        total = conn.execute(f'SELECT COUNT(*) FROM "{table}" WHERE "{foreign_key}"=?', (task_id,)).fetchone()[0]
        found = conn.execute(f'SELECT * FROM "{table}" WHERE "{foreign_key}"=? ORDER BY "{order}" DESC, "{run_key}" DESC LIMIT ? OFFSET ?',
                             (task_id, page_size, (page - 1) * page_size))
        return {"task": task, "total": total, "page": page, "page_size": page_size,
                "runs": [_run(dict(row), source) for row in found]}


def run_detail(source_id, task_id, run_id):
    source = source_by_id(source_id)
    if source_id == "codex" and task_id.startswith("account:"):
        raise SourceError("聊天定时任务请打开原对话查看")
    if source["family"] == "deepseek":
        task, runs = _deepseek_task(source, task_id)
        run = next((item for item in runs if item["id"] == run_id), None)
        if run is None:
            raise SourceError("此投递记录已不存在或不属于所选任务")
        if run is not runs[0]:
            run = local_deepseek_results.read_run(source["root"], run)
            path = run.pop("_project_path", None)
            if isinstance(path, str) and path:
                run["project"] = project(path)
        return {"task": task, "run": run, "open_url": None, "draft_url": None}
    with readonly(source["db"]) as conn:
        task = _get_task(conn, source, task_id)
        _, _, table, required, foreign_key, _, run_key = _tables(source)
        found = rows(conn, table, required, f'WHERE "{foreign_key}"=? AND "{run_key}"=?', (task_id, run_id), 1)
        if not found:
            raise SourceError("此运行记录已不存在或不属于所选任务")
        run = _run(found[0], source)
    session = str(run.get("session_id") or "")
    valid = re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", session)
    link = None
    if valid:
        link = f"codex://threads/{session}" if source["family"] == "codex" else f'{source["scheme"]}://chat/open?{urlencode({"sessionId": session})}'
    return {"task": task, "run": run, "open_url": link,
            "draft_url": f'{source["scheme"]}://chat/insert?{urlencode({"sessionId": session})}' if valid and source["family"] == "qoder" else None}
