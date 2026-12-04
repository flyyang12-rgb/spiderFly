"""Read chat schedules for the Codex account signed in on the controller.

The desktop app's local automation database does not include these schedules.
This adapter only performs authenticated GETs; it never refreshes credentials,
creates runs, marks messages read, or copies account credentials into platform data.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

BASE_URL = "https://chatgpt.com/backend-api"
USER_AGENT = "SpiderFly/0.1 (+https://github.com/flyyang12-rgb/spiderFly)"
MAX_BYTES = 2 * 1024 * 1024
MAX_TASKS = 100
CACHE_SECONDS = 30
_lock = threading.Lock()
_cache = None


class AccountError(ValueError):
    """Only fixed, non-sensitive messages may cross this boundary."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        # Never forward an account bearer token to a redirected destination.
        return None


def _credentials(root):
    try:
        with (root / "auth.json").open("rb") as stream:
            data = stream.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise ValueError()
        value = json.loads(data)
        tokens = value.get("tokens") if isinstance(value, dict) else None
        if not isinstance(tokens, dict) or value.get("auth_mode") != "chatgpt":
            raise ValueError()
        token, account = tokens.get("access_token"), tokens.get("account_id")
        if (not isinstance(token, str) or not re.fullmatch(r"[!-~]{20,32768}", token)
                or not isinstance(account, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,256}", account)):
            raise ValueError()
        return token, account
    except FileNotFoundError:
        raise AccountError("请在来源电脑登录 Codex，以读取聊天定时任务") from None
    except (OSError, ValueError, UnicodeError):
        raise AccountError("Codex 登录信息暂不可用，请在原软件重新登录") from None


def _get(path, headers, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise AccountError("Codex 状态读取超时，请稍后刷新")
    request = urllib.request.Request(BASE_URL + path, headers=headers, method="GET")
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=min(8, remaining)) as response:
            data = response.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise AccountError("Codex 返回的数据过大，请在原软件查看")
        result = json.loads(data)
        if not isinstance(result, dict):
            raise ValueError()
        return result
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        if code == 401:
            raise AccountError("Codex 登录已失效，请打开原软件登录后刷新") from None
        if code == 403:
            raise AccountError("Codex 拒绝了读取请求（403），请在原软件核对") from None
        raise AccountError("Codex 任务暂时无法读取，请稍后刷新") from None
    except (OSError, ValueError, urllib.error.URLError):
        raise AccountError("Codex 任务暂时无法读取，请稍后刷新") from None


def _instant(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.isoformat() if stamp.tzinfo else None
    except ValueError:
        return None


def _chat(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", value):
        return {"type": "chatgpt", "id": value}
    return None


def _run(value, task):
    if value is None:
        return None
    if not isinstance(value, dict) or not isinstance(value.get("id"), str) or not isinstance(value.get("status"), str):
        raise AccountError("Codex 运行记录格式已变化，请在原软件核对")
    raw = value["status"]
    kind, label = {
        "in_progress": ("running", "运行中"), "failed": ("failed", "失败"),
        "completed": ("success", "已完成"), "succeeded": ("success", "已完成"),
        "no_update": ("review", "本次无更新"), "queued": ("pending", "等待执行"),
        "cancelled": ("stopped", "已取消"), "canceled": ("stopped", "已取消"),
    }.get(raw, ("unknown", "待确认"))
    ref = value.get("chat_ref")
    chat = _chat(ref.get("id")) if isinstance(ref, dict) and ref.get("type") == "chatgpt" else None
    return {"id": value["id"], "task_id": task["id"], "source_id": "codex",
            "state": {"kind": kind, "label": label, "raw": raw}, "session_id": None,
            "conversation": chat,
            "started_at": _instant(value.get("started_at")) or _instant(value.get("created_at")) or task["last_run_at"],
            "finished_at": _instant(value.get("finished_at")),
            "updated_at": _instant(value.get("updated_at")), "summary": str(value.get("summary") or ""), "error": ""}


def _task(value):
    if not isinstance(value, dict):
        raise AccountError("Codex 任务格式已变化，请在原软件核对")
    # Other computers' executors and team schedules are not controller-local data.
    if value.get("executor") != "cloud" or value.get("team_id"):
        return None
    identity = value.get("id")
    if not isinstance(identity, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,160}", identity):
        raise AccountError("Codex 任务格式已变化，请在原软件核对")
    next_times = value.get("next_run_times")
    if not isinstance(next_times, list) or type(value.get("is_enabled")) is not bool:
        raise AccountError("Codex 任务格式已变化，请在原软件核对")
    components = value.get("schedule_components")
    components = components if isinstance(components, dict) else {}
    schedule = {"rrule": value.get("schedule"), "frequency": components.get("frequency")}
    if value.get("timing_mode") == "condition_watch":
        schedule = {"kind": "condition_watch"}
    return {"id": "account:" + identity, "source_id": "codex", "source_label": "Codex", "family": "codex",
            "origin": "account", "name": str(value.get("title") or "未命名任务")[:500],
            "prompt": value.get("prompt") if isinstance(value.get("prompt"), str) else "",
            "_last_edited_at": _instant(value.get("last_edited_at")),
            "schedule": schedule,
            "projects": [{"id": "(account-chat)", "name": "账号任务", "path": ""}],
            "enabled": value["is_enabled"], "raw_status": "active" if value["is_enabled"] else "paused",
            "next_run_at": _instant(next_times[0]) if next_times else None,
            "last_run_at": _instant(value.get("last_run_time")), "latest_run": None,
            "conversation": _chat(value.get("conversation_id")), "thread_mode": value.get("thread_mode")}


def _fetch(headers):
    deadline = time.monotonic() + 18
    tasks, seen, cursors = [], set(), set()
    cursor = None
    total = 0
    pages = 0
    while True:
        pages += 1
        if pages > 4:
            raise AccountError("Codex 任务超过读取上限，请在原软件查看")
        query = {"limit": 25}
        if cursor:
            query["cursor"] = cursor
        result = _get("/automations?" + urllib.parse.urlencode(query), headers, deadline)
        entries = result.get("items")
        if not isinstance(entries, list):
            raise AccountError("Codex 任务格式已变化，请在原软件核对")
        total += len(entries)
        if total > MAX_TASKS:
            raise AccountError("Codex 任务超过读取上限，请在原软件查看")
        for value in entries:
            task = _task(value)
            if task and task["id"] not in seen:
                seen.add(task["id"])
                tasks.append(task)
        cursor = result.get("cursor")
        if cursor is None:
            break
        if not isinstance(cursor, str) or not cursor or len(cursor) > 4096 or cursor in cursors:
            raise AccountError("Codex 任务分页格式已变化，请在原软件核对")
        cursors.add(cursor)
        if total >= MAX_TASKS:
            raise AccountError("Codex 任务超过读取上限，请在原软件查看")

    def latest(task):
        try:
            identity = task["id"].removeprefix("account:")
            result = _get(f"/automation/{identity}/runs/latest", headers, deadline)
            if "last_run" not in result:
                raise AccountError("Codex 运行记录格式已变化，请在原软件核对")
            task["latest_run"] = _run(result["last_run"], task)
        except AccountError:
            task["sync_error"] = True
        return task

    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="codex-schedules") as pool:
        tasks = list(pool.map(latest, tasks))
    partial = any(task.get("sync_error") for task in tasks)
    return {"status": "partial" if partial else "ready", "tasks": tasks,
            "message": "部分 Codex 运行状态暂时无法读取" if partial else ""}


def snapshot(root, *, force_refresh=False):
    global _cache
    # Read identity on every call, even while cached. Logging out or switching
    # accounts must never display the previous account's tasks.
    with _lock:
        try:
            token, account = _credentials(root)
        except AccountError as exc:
            _cache = None
            return {"status": "not_signed_in", "tasks": [], "message": str(exc)}
        key = (str(root.resolve()), hashlib.sha256((account + "\0" + token).encode()).digest())
        now = time.monotonic()
        previous = _cache if _cache and _cache["key"] == key else None
        if previous and not force_refresh and now < previous["until"]:
            return copy.deepcopy(previous["value"])
        _cache = None
        headers = {"Authorization": "Bearer " + token, "ChatGPT-Account-Id": account,
                   "Accept": "application/json", "User-Agent": USER_AGENT}
        try:
            result = _fetch(headers)
        except AccountError as exc:
            tasks = copy.deepcopy(previous["value"]["tasks"]) if previous else []
            for task in tasks:
                task["sync_error"] = True
            result = {"status": "unavailable", "tasks": tasks, "message": str(exc)}
        for task in result["tasks"]:
            task["_account_scope"] = key[1].hex()
        _cache = {"key": key, "until": time.monotonic() + CACHE_SECONDS, "value": result}
        return copy.deepcopy(result)


def run_evidence(root, task):
    """Read only the linked run's final answer, never arbitrary account history."""
    token, account = _credentials(root)
    scope = hashlib.sha256((account + "\0" + token).encode()).hexdigest()
    if scope != task.get("_account_scope"):
        raise AccountError("Codex 账号已变化，请重新读取")
    run = task["latest_run"]
    ref = run.get("conversation") or (task.get("conversation") if task.get("thread_mode") == "existing_chat" else None)
    start, end = _instant(run.get("started_at")), _instant(run.get("finished_at"))
    if not ref or not _chat(ref.get("id")) or not start:
        raise AccountError("尚无法定位本次运行的完整结果")
    headers = {"Authorization": "Bearer " + token, "ChatGPT-Account-Id": account,
               "Accept": "application/json", "User-Agent": USER_AGENT}
    result = _get("/conversation/" + ref["id"], headers, time.monotonic() + 8)
    mapping, current = result.get("mapping"), result.get("current_node")
    if not isinstance(mapping, dict) or not isinstance(current, str) or len(mapping) > 10000:
        raise AccountError("Codex 对话格式暂不支持")
    begin = datetime.fromisoformat(start).timestamp()
    finish = datetime.fromisoformat(end).timestamp() if end else None
    messages, seen = [], set()
    instruction = None
    while current:
        if not isinstance(current, str) or current in seen or current not in mapping:
            raise AccountError("Codex 对话记录不完整")
        seen.add(current)
        node = mapping[current]
        if not isinstance(node, dict):
            raise AccountError("Codex 对话格式暂不支持")
        message = node.get("message")
        if isinstance(message, dict):
            author = message.get("author")
            role = author.get("role") if isinstance(author, dict) else None
            when = message.get("create_time")
            if role in ("user", "assistant") and type(when) in (int, float) and when >= begin:
                if finish and when > finish:
                    pass
                elif role == "user":
                    # Without an end boundary, a follow-up could be mistaken for
                    # this run's answer. Abstain instead of grading another turn.
                    if not finish and when > begin + 5:
                        raise AccountError("运行后的对话混入本次记录，请在原对话核对")
                    content = message.get("content")
                    parts = content.get("parts") if isinstance(content, dict) else None
                    if instruction is not None:
                        raise AccountError("本次记录包含多个请求，暂不能确认任务要求")
                    if isinstance(parts, list) and all(isinstance(part, str) for part in parts):
                        instruction = "\n".join(parts)
                elif message.get("status") == "finished_successfully" and message.get("channel") not in ("analysis", "commentary"):
                    content, metadata = message.get("content"), message.get("metadata") or {}
                    if isinstance(content, dict) and isinstance(metadata, dict) and content.get("content_type") == "text" and not metadata.get("is_visually_hidden_from_conversation"):
                        parts = content.get("parts")
                        if isinstance(parts, list) and all(isinstance(part, str) for part in parts):
                            messages.append("\n".join(parts))
        current = node.get("parent")
    if not messages:
        raise AccountError("尚未读到本次运行的完整结果")
    if not instruction:
        edited = task.get("_last_edited_at")
        if not edited or datetime.fromisoformat(edited).timestamp() > begin:
            raise AccountError("无法确认本次运行时的任务要求")
        instruction = task.get("prompt", "")
    return instruction, "\n\n".join(reversed(messages))
