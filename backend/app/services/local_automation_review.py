"""Evaluate completed local runs once; publish only a small health verdict."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from ..config import DATA_DIR
from . import local_automation_sources as sources, local_automations as actions, local_codex_account, local_automation_judge as judge
from .local_automation_schedule import frequency_label

_lock = threading.Lock()
_pending = set()
_pool = None
_failures = {}
_stopping = False


def unknown(hint="尚未取得完整结果"):
    return {"kind": "unknown", "label": "待确认", "hint": hint}


def _db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DATA_DIR / "local-automation-verdicts.sqlite", timeout=3)
    conn.execute("CREATE TABLE IF NOT EXISTS verdicts (fingerprint TEXT PRIMARY KEY, result TEXT NOT NULL, created_at REAL NOT NULL)")
    return conn


def _redact(text):
    if not isinstance(text, str):
        raise judge.JudgeError("本次结果格式无效")
    text = re.sub(r"(?i)Bearer\s+[A-Za-z0-9._~+/-]+=*", "Bearer [已隐藏]", text)
    text = re.sub(r"\b(?:sk-|ts_)[A-Za-z0-9_-]{12,}", "[密钥已隐藏]", text)
    return text


def _evidence(task):
    run = task["latest_run"]
    if run.get("instruction_incomplete"):
        raise judge.JudgeError("本次要求包含尚未读取的附件")
    if task.get("origin") == "account":
        return local_codex_account.run_evidence(sources.source_by_id("codex")["root"], task)
    if task["family"] == "codex":
        source = sources.source_by_id(task["source_id"])
        session = actions._codex_session(source, run.get("session_id"))
        if not session:
            raise judge.JudgeError("暂未读到本次运行的结果")
        messages, hint = actions._messages(source, session)
        if hint:
            raise judge.JudgeError("本次记录不完整，请打开原对话核对")
        # A resumed chat can contain later, unrelated work. Never grade that as
        # the automation's result. Only a single user turn is unambiguous here.
        if sum(message["role"] == "user" for message in messages) > 1:
            raise judge.JudgeError("会话包含多轮任务，暂不能确定本次结果")
        requirement = next((message["text"] for message in messages if message["role"] == "user"), "")
        output = "\n".join(message["text"] for message in messages if message["role"] == "assistant")
        return requirement, output
    # A later edit must not change the criteria applied to an older Qoder run.
    return run.get("instruction") or "", run.get("summary", "")


def _fingerprint(task, config):
    # A new run, changed evidence, account or rule never inherits an old verdict.
    payload = [judge.RULE_VERSION, judge.PROVIDER, config["model"], task["source_id"], task["id"], task.get("_account_scope"), task.get("_source_scope"),
               task.get("prompt"), task["latest_run"]]
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _perform(fingerprint, task, config):
    try:
        requirement, output = _evidence(task)
        source_failed = task['latest_run']['state']['kind'] == 'failed'
        if source_failed:
            output = json.dumps({'result': output, 'execution_error': task['latest_run'].get('error', '')}, ensure_ascii=False)
        result = judge.evaluate(_redact(requirement), _redact(output), config, source_failed=source_failed)
        result['hint'] = _redact(result['hint'])
        with closing(_db()) as conn, conn:
            conn.execute("INSERT OR REPLACE INTO verdicts VALUES(?,?,?)", (fingerprint, json.dumps(result, ensure_ascii=False), time.time()))
            conn.execute("DELETE FROM verdicts WHERE created_at < ?", (time.time() - 90 * 86400,))
    except (ValueError, OSError, sqlite3.Error) as exc:
        # No tracebacks or upstream bodies: they may contain private evidence.
        with _lock:
            hint = str(exc) if isinstance(exc, judge.JudgeError) else "本次结果暂时无法读取，请稍后刷新"
            _failures[fingerprint] = (time.monotonic() + 300, hint)
    finally:
        with _lock:
            _pending.discard(fingerprint)


def evaluate_task(task, config):
    global _pool
    run = task.get("latest_run")
    if not run or task.get("sync_error"):
        return None
    kind = run["state"]["kind"]
    source_failure = {"kind": "failed", "label": "异常", "hint": "原软件记录运行失败，具体原因尚未确认"} if kind == 'failed' else None
    if kind in ("running", "pending", "stopped"):
        return None
    if run.get("evidence_hint"):
        return source_failure or unknown(run["evidence_hint"])
    if task.get("record_kind") == "delivery":
        return unknown("仅有投递记录，尚无执行结果")
    if not config["configured"]:
        return source_failure or unknown("请先在管理配置中设置 DeepSeek")
    if kind not in ("success", "finished", "review", "failed"):
        return unknown()
    fingerprint = _fingerprint(task, config)
    try:
        with closing(_db()) as conn, conn:
            row = conn.execute("SELECT result FROM verdicts WHERE fingerprint=?", (fingerprint,)).fetchone()
        if row:
            return json.loads(row[0])
    except (OSError, ValueError, sqlite3.Error):
        return source_failure or unknown("判断记录暂不可用")
    with _lock:
        now = time.monotonic()
        for key in list(_failures):
            if _failures[key][0] <= now:
                del _failures[key]
        if fingerprint in _failures:
            return source_failure or unknown(_failures[fingerprint][1])
        if not _stopping and fingerprint not in _pending and len(_pending) < 8:
            if _pool is None:
                _pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="local-task-review")
            _pending.add(fingerprint)
            _pool.submit(_perform, fingerprint, deepcopy(task), dict(config))
    return {**source_failure, 'hint': '原软件记录运行失败，正在整理原因'} if source_failure else unknown("正在判断")


def assess(force_refresh=False):
    data = sources.overview(force_refresh)
    config = judge.settings()
    for task in data["tasks"]:
        task.pop("evaluation", None)
        evaluation = evaluate_task(task, config)
        if evaluation:
            task["evaluation"] = evaluation
    return {**data, "judge": config}


def overview(force_refresh=False):
    data = assess(force_refresh)
    # The page needs neither prompts, reports nor full logs. Keep those server-side.
    public = []
    for task in data["tasks"]:
        item = {key: value for key, value in task.items() if key not in ("prompt", "schedule") and not key.startswith("_")}
        item["frequency"] = frequency_label(task.get("schedule"))
        if item.get("latest_run"):
            item["latest_run"] = {key: value for key, value in item["latest_run"].items()
                                  if key not in ("summary", "error", "instruction", "instruction_incomplete", "title") and not key.startswith("_")}
        public.append(item)
    return {**data, "tasks": public}


def startup():
    global _stopping
    with _lock:
        _stopping = False


def shutdown():
    global _stopping, _pool
    with _lock:
        _stopping = True
        pool, _pool = _pool, None
    if pool:
        pool.shutdown(wait=True, cancel_futures=True)
    with _lock:
        _pending.clear()
