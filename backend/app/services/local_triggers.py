"""Read ShadowBot desktop triggers through the installed CLI, never start a task."""
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import re
import threading
import time
import subprocess

from .yingdao_read import Unavailable, cadence, identifier, safe, timestamp


def _executable():
    # Do not search the working directory (it may contain user scripts).
    paths = os.environ.get("PATH", "").split(os.pathsep)
    for directory in paths:
        root = Path(directory.strip('"'))
        if root.is_absolute() and root != Path.cwd() and not str(root).startswith('\\\\'):
            candidate = root / 'shadowbot.shell-cli.exe'
            if candidate.is_file():
                return str(candidate)
    raise Unavailable('本机未找到影刀 CLI，请确认影刀安装及 PATH 配置')


def _query(*args):
    try:
        result = subprocess.run([_executable(), '--timeout', '6s', *args], timeout=9, capture_output=True,
                                stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        value = json.loads(result.stdout)
        if (not result.returncode and isinstance(value, dict) and value.get('ok') is True
                and isinstance(value.get('data'), dict)):
            return value['data']
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    raise Unavailable('暂时无法读取个人触发器，请确认这台电脑的影刀客户端已打开并登录')


def _identity(expected=None):
    info = _query('auth', 'current')
    if not info.get('loggedIn') or not info.get('userId'):
        raise Unavailable('请先在这台电脑登录影刀客户端')
    key = sha256((platform.node() + '\0' + str(info['userId'])).encode()).hexdigest()
    if expected is not None and key != expected:
        raise Unavailable('本机影刀账号已变更，请切回原账号')
    return key


def _items(data, field='items'):
    items = data.get(field)
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise Unavailable('无法识别当前版本的影刀返回格式')
    return items


def _plans(items):
    result = {}
    for item in items:
        app = item.get('app') if isinstance(item.get('app'), dict) else {}
        key = identifier(item.get('appId') or item.get('appUuid') or app.get('id') or app.get('appId'))
        if not key:
            raise Unavailable('影刀触发器未返回应用编号，请检查客户端版本')
        title = safe(item.get('name') or item.get('triggerName'), 180)
        name = safe(item.get('appName') or app.get('name') or item.get('robotName') or title or key, 200)
        kind = str(item.get('type') or item.get('triggerType') or item.get('kind') or '').lower()
        details = item.get('details') if isinstance(item.get('details'), dict) else {}
        cron = str(details.get('cron') or item.get('cron') or item.get('cronExpression') or item.get('cronExpress') or '')
        freq = cadence({'type':'cron', 'cronExpress':cron}) if cron else '不定时'
        enabled = item.get('enabled', item.get('isEnabled', True)) not in (False, 0, 'false', '0')
        group = result.setdefault(key, {'id':key, 'name':name, 'plans':[]})
        group['plans'].append({
            'id': safe(item.get('id') or item.get('triggerId') or item.get('uuid'), 120),
            'name': title, 'enabled': enabled, 'frequency':freq,
            'created': timestamp(item.get('createTime')),
            'rule': safe(cron, 130) if cron else {'file':'文件', 'email':'邮件', 'hotkey':'热键'}.get(kind, '')
        })
    return result


_titles = {}
_reader_lock = threading.RLock()
_visible_jobs = {}  # Only authorizes log access for the last successful list response.


def _app_names(scope, missing, plans):
    # Desktop schedule rows can have a null appName. Only keep titles for active trigger apps.
    now_mono = time.monotonic()
    for app in list(missing):
        expires, title = _titles.get((scope, app), (0, ''))
        if expires > now_mono:
            plans[app]['name'] = title
            missing.discard(app)
    for kind in ('developed', 'subscribed'):
        for page in range(1, 11):
            if not missing:
                return
            try:
                items = _items(_query('console', 'app', '--app-type', kind, '--page', str(page), '--page-size', '100'))
            except Unavailable:
                break
            for item in items:
                app = identifier(item.get('appId'))
                if app in missing and item.get('appName'):
                    title = safe(item['appName'], 200)
                    _titles[(scope, app)] = (now_mono + 300, title)
                    plans[app]['name'] = title
                    missing.discard(app)
            if len(items) < 100:
                break


def directory(expected=None):
    with _reader_lock:
        return _directory(expected)


def _directory(expected):
    account = _identity(expected)
    items = _items(_query('console','trigger','list'))
    plans = _plans(items)
    missing = {identifier(item.get('appId')) for item in items if not item.get('appName')}
    missing &= plans.keys()
    if missing:
        _app_names(account, missing, plans)
    _identity(account)
    return account, plans


def _matching_plan(item, plans):
    source = str(item.get('sourceType') or item.get('source') or '').strip().casefold()
    name = str(item.get('sourceName') or '').strip().casefold()
    excluded = {'manual', 'debug', 'api', 'cli', 'studio', '手动', '手动运行', '调试', '手动执行'}
    if source in excluded or name in excluded:
        return None
    trigger = str(item.get('triggerId') or item.get('triggerUuid') or '').strip().casefold()
    if trigger:
        # Never fall back to a reused name when the event identifies another trigger.
        matches = [p for p in plans if p['id'].casefold() == trigger]
    else:
        # Desktop history can expose only sourceName, even when app and plan have the same name.
        name = re.sub(r'^(?:「计划」|【计划】|\[计划\])\s*', '', name)
        matches = [p for p in plans if name and p['name'].casefold() == name]
    if len(matches) != 1:
        return None
    plan = matches[0]
    if not plan['enabled'] and any(p['enabled'] for p in plans):
        return None
    return plan


def _state(item):
    name = str(item.get('statusName') or '').lower()
    if name:
        return {'completed':'success', 'succeeded':'success', 'success':'success',
                'faulted':'failed', 'failed':'failed', 'error':'failed', 'timeout':'failed',
                'canceled':'stopped', 'cancelled':'stopped', 'stopped':'stopped',
                'running':'running', 'executing':'running', 'queued':'pending',
                'waiting':'pending', 'pending':'pending'}.get(name, 'unknown')
    return {2:'success', 3:'failed', 4:'stopped'}.get(item.get('statusCode'), 'unknown')


def recent(scope, apps):
    # The CLI lists all tasks newest first, at most 100 per page. Resolve only
    # applications in the current directory, even on the very first refresh.
    latest = {}
    pending = set(apps)
    page = 1
    previous_tail = None
    while pending:
        data = _query('console', 'task', 'history', '--page', str(page), '--page-size', '100')
        _identity(scope)
        values = _items(data)
        if not values:
            break
        if str(data.get('page', page)) != str(page):
            raise Unavailable('个人运行记录分页已变更，请刷新')
        for item in values:
            app = identifier(item.get('appId'))
            if app not in pending:
                continue
            plan = _matching_plan(item, apps[app]['plans'])
            if not plan:
                continue
            created = timestamp(item.get('createTime'))
            started = timestamp(item.get('startTime')) or created
            job = identifier(item.get('taskId'))
            if not job or not started:
                continue
            # A deleted plan may have been re-created under its old name.
            if plan['created'] and (created or started) < plan['created']:
                continue
            if app in latest and started <= latest[app]['started']:
                continue
            latest[app] = dict(job_uuid=job, started=started, triggered=created,
                               ended=timestamp(item.get('endTime')), state=_state(item),
                               reason=safe(item.get('error')), machine='影刀客户端')
        pending.difference_update(latest)
        if not pending or len(values) < int(data.get('pageSize') or 100):
            break
        tail = values[-1].get('taskId')
        if tail and tail == previous_tail:
            raise Unavailable('个人运行记录分页未完成，请刷新')
        previous_tail = tail
        # No older page can contain a run of a plan created after this page.
        oldest = timestamp(values[-1].get('createTime'))
        if oldest:
            pending = {app for app in pending if any(
                not p['created'] or p['created'] <= oldest for p in apps[app]['plans'])}
        page += 1
    return latest


def logs(scope, job, cursor=0):
    _identity(scope)
    data = _query('console', 'task', 'logs', '--task-id', job, '--cursor', str(cursor), '--limit', '100')
    _identity(scope)
    if identifier(data.get('taskId')) != job or (cursor and data.get('cursorReset')):
        raise Unavailable('个人运行日志已变更，请重新打开')
    entries = [dict(time=safe(row.get('time'), 36), level=safe(row.get('level'), 16),
                    text=safe(row.get('message'), 2000)) for row in _items(data, 'lines')]
    nxt = data.get('nextCursor')
    more = bool(data.get('hasMore') and isinstance(nxt, int) and nxt > cursor)
    return {'logs':entries, 'more':more, 'cursor':nxt if more else None}


def _signature(app):
    return frozenset((p['id'], p['name'], p['enabled'], p['created']) for p in app['plans'])


def current():
    with _reader_lock:
        _visible_jobs.clear()
        try:
            scope, apps = directory()
            latest = recent(scope, apps)
            for app, info in apps.items():
                info['latest'] = latest.get(app)
                if info['latest']:
                    _visible_jobs[(scope, app)] = (info['latest']['job_uuid'], _signature(info))
            return scope, apps
        except Exception:
            _visible_jobs.clear()
            _titles.clear()
            raise


def current_logs(scope, app, job, cursor):
    with _reader_lock:
        visible = _visible_jobs.get((scope, app))
        if not visible or visible[0] != job:
            raise Unavailable('当前触发器记录已变更，请刷新')
        _, apps = directory(scope)
        if app not in apps or _signature(apps[app]) != visible[1]:
            raise Unavailable('当前触发器记录已变更，请刷新')
        return logs(scope, job, cursor)
