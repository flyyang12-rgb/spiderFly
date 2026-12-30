"""Manual single-application runs on the robot assigned to the confirmed plan."""
from datetime import datetime

import requests

from . import watch_sync
from .yingdao_read import BASE, CN, DISPATCH, Unavailable, assigned_client, identifier, status, timestamp

RUNNER = 'cloud_yingdao'


def _inputs(app):
    # Only copy the selected application's inputs. Never persist parameters in SpiderFly.
    settings = app.get('settings') or {}
    if isinstance(settings, list):
        if all(isinstance(item, dict) and 'direction' in item for item in settings):
            settings = {'inputs': [item for item in settings if str(item['direction']).lower() == 'in']}
        elif len(settings) == 1:
            settings = settings[0]
    if not isinstance(settings, dict):
        raise Unavailable('无法核对计划参数，请在影刀控制台运行')
    if (settings or app.get('supportParam')) and not any(key in settings for key in ('inputs','outputs')):
        raise Unavailable('请先核对应用参数')
    values = settings.get('inputs') or []
    if not isinstance(values, list):
        raise Unavailable('计划参数格式不支持')
    params = []
    for item in values:
        if (not isinstance(item, dict) or not item.get('name') or 'value' not in item
                or item.get('type') not in ('str', 'int', 'float', 'bool', 'file')):
            raise Unavailable('无法核对计划参数，请在影刀控制台运行')
        params.append({key: item[key] for key in ('name', 'type', 'value')})
    return params


def prepare(client, schedule, app_uuid, machine, client_uuid):
    """Both the plan and the live robot must agree with the confirmed target."""
    plan = client.query(DISPATCH + 'schedule/detail', {'scheduleUuid': schedule})['data']
    if (not isinstance(plan, dict) or plan.get('enabled') is not True
            or identifier(plan.get('scheduleUuid') or plan.get('uuid')) != schedule
            or not client_uuid or assigned_client(plan) != client_uuid):
        raise Unavailable('计划已变更或未指定单台调度机，请刷新')
    target = plan['robotClientList'][0]
    if not machine or target.get('robotClientName') != machine:
        raise Unavailable('调度机已变更，请刷新')
    apps = [a for a in plan.get('robotList') or [] if isinstance(a, dict)
            and identifier(a.get('robotUuid')) == app_uuid]
    if len(apps) != 1:
        raise Unavailable('计划中的应用已变更，请刷新')
    body = {'accountName': machine, 'robotUuid': app_uuid}
    params = _inputs(apps[0])
    if params:
        body['params'] = params
    robot = client.query(DISPATCH + 'client/query', {'accountName': machine})['data']
    if (not isinstance(robot, dict) or identifier(robot.get('robotClientUuid')) != client_uuid
            or robot.get('robotClientName') != machine):
        raise Unavailable('无法核对调度机，请刷新')
    state = str(robot.get('status') or '').lower()
    if state == 'offline':
        raise Unavailable('调度机离线，请稍后重试')
    if state not in ('idle', 'running', 'allocated'):
        raise Unavailable('调度机状态待确认，请稍后重试')
    return body


def _command(client, action, body):
    # The read-only pollers never invoke this transport. Do not retry a POST automatically.
    token = client.token()
    try:
        response = requests.post(BASE + DISPATCH + 'job/' + action, json=body,
                                 headers={'Authorization': 'Bearer ' + token},
                                 timeout=(4, 12), allow_redirects=False)
        if response.status_code in (401, 403):
            raise Unavailable('请检查影刀调度接口权限')
        response.raise_for_status()
        result = response.json()
    except (requests.RequestException, ValueError):
        raise Unavailable('调度结果未确认，请先核对影刀控制台') from None
    if (response.status_code != 200 or not isinstance(result, dict) or result.get('success') is not True
            or str(result.get('code')) != '200'):
        raise Unavailable('影刀未确认操作，请检查调度权限和控制台记录')
    return result.get('data')


def start(client, body, request_uuid):
    data = _command(client, 'start', dict(body, idempotentUuid=request_uuid))
    job = identifier(data.get('jobUuid')) if isinstance(data, dict) else ''
    if not job:
        raise Unavailable('未收到运行编号，请先核对影刀控制台')
    return job


def _client(row):
    revision, client = watch_sync.connection(row['owner'])
    if revision != row['local_scope']:
        raise Unavailable('影刀连接已变更，请在原账号核对运行记录')
    return client


def query(row):
    client = _client(row)
    job = row['recovery_task_id']
    data = client.query(DISPATCH + 'job/query', {'jobUuid': job})['data']
    if (not isinstance(data, dict) or identifier(data.get('jobUuid')) != job
            or identifier(data.get('robotUuid')) != row['app_uuid']
            or data.get('robotClientName') and data['robotClientName'] != row['machine']):
        raise Unavailable('调度记录与本次运行不匹配')
    raw = str(data.get('status') or '').lower()
    state = {'stopping': 'running', 'cancel': 'stopped', 'skipped': 'stopped'}.get(raw, status(raw))
    if state == 'unknown':
        raise Unavailable('调度状态待确认')
    result = dict(state=state, started_at=timestamp(data.get('startTime')),
                  ended_at=timestamp(data.get('endTime')), reason=client.clean(data.get('remark')))
    if state == 'success':
        attempt = {'started': result['started_at'], 'ended': result['ended_at']}
        try:
            reason = watch_sync.detect_log_error(client.logs(job, 1), datetime.now(CN).date().isoformat(), attempt)
        except Unavailable:
            reason = ''
        if reason:
            result.update(state='failed', reason=reason)
    return result


def stop(row):
    _command(_client(row), 'stop', {'jobUuid': row['recovery_task_id']})


def logs(row, cursor):
    # Cloud log pages are newest first. The drawer prepends older pages.
    page = _client(row).logs(row['recovery_task_id'], cursor + 1)
    return dict(logs=list(reversed(page)), cursor=cursor + 1, more=len(page) == 100, prepend=True)
