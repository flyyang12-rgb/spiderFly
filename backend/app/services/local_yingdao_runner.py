"""Run only a selected application in the controller's signed-in ShadowBot client."""
import json
import subprocess

from . import local_triggers as cli
from .yingdao_read import Unavailable, identifier, safe, timestamp


def _uuid(value, label):
    key = identifier(value)
    if not key:
        raise Unavailable(f'{label}编号无效')
    return key


def resolve_app_type(scope: str, app_uuid: str) -> str:
    app = _uuid(app_uuid, '应用')
    with cli._reader_lock:
        for kind in ('developed', 'subscribed'):
            for page in range(1, 11):
                cli._identity(scope)
                data = cli._query('console', 'app', '--app-type', kind, '--page', str(page), '--page-size', '100')
                cli._identity(scope)
                items = cli._items(data)
                if any(identifier(item.get('appId')) == app for item in items):
                    return kind
                if len(items) < 100:
                    break
    raise Unavailable('当前电脑的影刀客户端未找到此应用，请确认已登录对应账号并已获取该应用')


def _task_info(data):
    for key in ('task', 'item'):
        if isinstance(data.get(key), dict):
            return data[key]
    return data


def _status(info):
    return {
        'state': cli._state(info),
        'started_at': timestamp(info.get('startTime') or info.get('createTime')),
        'ended_at': timestamp(info.get('endTime')),
        'reason': safe(info.get('error') or info.get('errorMessage') or info.get('remark')),
    }


def _run(app, kind):
    try:
        result = subprocess.run(
            [cli._executable(), '--timeout', '10s', 'console', 'task', 'run',
             '--app-id', app, '--app-type', kind, '--async'],
            timeout=13, capture_output=True, stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        value = json.loads(result.stdout)
        if (not result.returncode and isinstance(value, dict) and value.get('ok') is True
                and isinstance(value.get('data'), dict)):
            return value['data']
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    raise Unavailable('未能确认启动结果，请先在本机影刀客户端核对运行记录，避免重复执行')


def start_local_run(app_uuid: str) -> dict:
    app = _uuid(app_uuid, '应用')
    with cli._reader_lock:
        scope = cli._identity()
        kind = resolve_app_type(scope, app)
        data = _run(app, kind)
        cli._identity(scope)
        info = _task_info(data)
        task_id = next((key for field in ('taskId', 'id', 'taskUuid')
                        if (key := identifier(data.get(field) or info.get(field)))), None)
        if not task_id:
            raise Unavailable('影刀未返回有效的任务编号，请先在本机核对运行记录，避免重复执行')
        status = _status(info)
        if status['state'] == 'unknown':
            status['state'] = 'pending'
        return dict(status, local_scope=scope, task_id=task_id, app_type=kind)


def query_local_run_status(local_scope: str, task_id: str) -> dict:
    task = _uuid(task_id, '任务')
    with cli._reader_lock:
        cli._identity(local_scope)
        info = _task_info(cli._query('console', 'task', 'status', '--task-id', task))
        cli._identity(local_scope)
        if info.get('taskId') and identifier(info['taskId']) != task:
            raise Unavailable('影刀返回的任务编号与本次重跑不符')
        return _status(info)


def stop_local_run(local_scope: str, task_id: str) -> dict:
    task = _uuid(task_id, '任务')
    with cli._reader_lock:
        cli._identity(local_scope)
        cli._query('console', 'task', 'stop', '--task-id', task, '--reason', 'SpiderFly 停止重跑')
        cli._identity(local_scope)
        try:
            return query_local_run_status(local_scope, task)
        except Unavailable:
            # A successful stop can precede status availability. Never mask a changed account.
            cli._identity(local_scope)
            return {'state': 'stopped'}


def local_run_logs(local_scope: str, task_id: str, cursor: int = 0) -> dict:
    with cli._reader_lock:
        return cli.logs(local_scope, _uuid(task_id, '任务'), cursor)
