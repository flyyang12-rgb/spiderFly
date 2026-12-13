"""Device-owned snapshots received over the existing signed Agent transport."""
from copy import deepcopy
import json
import time
from threading import Lock

from fastapi import HTTPException

from .. import database
from . import host_dispatch

MAX_AGE = 90
SOURCE_FAMILIES = {'codex': 'codex', 'deepseek-harness': 'deepseek', 'qoder-cn': 'qoder'}


_snapshots = {}
_lock = Lock()


def _host(host_id):
    row = database.fetch_one('SELECT * FROM agent_hosts WHERE id=? AND deleted_at IS NULL', (host_id,))
    if not row or row['approval_status'] != 'approved' or not host_dispatch._online(row):
        raise HTTPException(409, '当前电脑的本机任务读取器尚未连接，请保持这台电脑的 Agent 在线')
    return row


def accept(host_id, payload):
    host = _host(host_id)
    try:
        if payload.get('format') != 1 or not isinstance(payload.get('machine'), str) or not 1 <= len(payload['machine']) <= 128:
            raise ValueError()
        sources, tasks = payload['sources'], payload['tasks']
        if not isinstance(sources, list) or len(sources) not in (1, 3) or not isinstance(tasks, list) or len(tasks) > 1000:
            raise ValueError()
        if {source['id'] for source in sources} != ({'codex'} if len(sources) == 1 else set(SOURCE_FAMILIES)):
            raise ValueError()
        for source in sources:
            if source['family'] != SOURCE_FAMILIES[source['id']]:
                raise ValueError()
        # Older Agents send all three readers. Drop retired sources before storage/review.
        sources = [s for s in sources if s['id'] == 'codex']
        tasks = [t for t in tasks if t['source_id'] not in ('deepseek-harness', 'qoder-cn')]
        payload = {**payload, 'sources': sources, 'tasks': tasks}
        seen = set()
        for task in tasks:
            identity = (task['source_id'], task['id'])
            if (identity in seen or task['family'] != SOURCE_FAMILIES[task['source_id']]
                    or not isinstance(task['id'], str) or not 1 <= len(task['id']) <= 200
                    or not isinstance(task['name'], str) or len(task['name']) > 500):
                raise ValueError()
            seen.add(identity)
            run = task.get('latest_run')
            if run is not None and (not isinstance(run, dict) or not isinstance(run.get('id'), str)
                                    or not isinstance(run.get('state'), dict) or not isinstance(run['state'].get('kind'), str)):
                raise ValueError()
            evidence = task.get('_remote_evidence')
            if evidence is not None and (not isinstance(evidence, dict)
                    or set(evidence) != {'requirement', 'output'}
                    or any(not isinstance(value, str) or len(value) > 120000 for value in evidence.values())):
                raise ValueError()
            task['_remote_host_id'] = host_id
            task['_source_scope'] = f"agent:{host['machine_id']}:{task.get('_source_scope', '')}"
        content = json.dumps(payload, ensure_ascii=False)
        if len(content.encode('utf-8')) > 2 * 1024 * 1024:
            raise ValueError()
    except (KeyError, TypeError, ValueError):
        raise HTTPException(422, '本机任务快照格式无效，请更新这台电脑的 Agent') from None
    with _lock:
        _snapshots[host_id] = {'machine_id': host['machine_id'], 'received_at': time.time(),
                               'payload': deepcopy(payload)}
    return {'accepted': True}


def snapshot(host_id):
    host = _host(host_id)
    with _lock:
        row = deepcopy(_snapshots.get(host_id))
    if not row or row['machine_id'] != host['machine_id'] or time.time() - row['received_at'] > MAX_AGE:
        raise HTTPException(409, '尚未读到这台电脑的本机任务，请将这台电脑的 Agent 更新到 0.5.4 并保持在线')
    return row['payload']
