"""Read-only ShadowBot client. No dispatch, editing or business credentials in outputs."""
from datetime import datetime, timedelta, timezone
import re
import threading
import time
from uuid import UUID

import requests

CN = timezone(timedelta(hours=8))
BASE = 'https://api.yingdao.com/oapi/'
DISPATCH = 'dispatch/v2/'
PLAN_INTERVAL = 5 * 60
_rate_lock = threading.Lock()
_next = {}


class Unavailable(Exception):
    pass


def safe(value, limit=600):
    text = str(value or '')[:max(4096, limit)]
    text = re.sub(r'(?i)(?:bearer\s+|(?:authorization|cookie|password|passwd|access[_-]?key(?:secret|id)?|api[_-]?key|token|secret|密码|密钥)["\x27]*\s*[:=]\s*)[^\r\n]+', '[已隐藏]', text)
    text = re.sub(r'https?://[^\s]+', '[链接已隐藏]', text)
    return text.strip()[:limit]


def identifier(value):
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError):
        return ''


def timestamp(value):
    if not value:
        return None
    try:
        if str(value).isdecimal():
            n = int(value)
            return datetime.fromtimestamp(n / 1000 if n >= 10**11 else n, CN).isoformat()
        stamp = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return (stamp if stamp.tzinfo else stamp.replace(tzinfo=CN)).astimezone(CN).isoformat(timespec='seconds')
    except (ValueError, OSError, OverflowError):
        return None


def status(raw):
    state = str(raw or '').lower()
    if state in ('finished', 'finish', 'success', 'succeeded', 'completed', '完成', '成功', '运行成功'):
        return 'success'
    if state in ('error', 'failed', 'fail', 'timeout', 'timed_out', 'timedout', 'time_out', '失败', '运行失败', '异常', '运行超时', '等待超时'):
        return 'failed'
    if state in ('executing', 'running', '运行中'):
        return 'running'
    if state in ('waiting', 'pending', 'created', 'queued', 'dispatching', '等待中'):
        return 'pending'
    if state in ('stop', 'stopped', 'cancelled', 'canceled', '已停止'):
        return 'stopped'
    return 'unknown'


def cadence(rule):
    kind = str(rule.get('type') or '').lower()
    if kind == 'cron':
        parts = str(rule.get('cronExpress') or rule.get('cronExpression') or '').replace('?', '*').split()
        if len(parts) in (6, 7):
            parts = parts[1:6]
        if len(parts) != 5 or parts[3] != '*':
            return '不定时'
        day, weekday = parts[2], parts[4]
        if day != '*' and weekday == '*':
            return '每月'
        if day == '*':
            return '每日' if weekday == '*' else '每周'
    return {'day': '每日', 'daily': '每日', 'week': '每周', 'weekly': '每周', 'month': '每月',
            'monthly': '每月', 'hour': '每日', 'minute': '每日'}.get(kind, '不定时')


def _fixed_clock(rule):
    """Simple cloud schedules supply a local hour and minute without a Cron expression."""
    if str(rule.get('type') or '').lower() not in ('day', 'daily', 'week', 'weekly', 'month', 'monthly'):
        return ''
    hour, minute = (str(rule.get(key, '')).strip() for key in ('hour', 'minute'))
    if not all(re.fullmatch(r'[0-9]{1,2}', s) for s in (hour, minute)):
        return ''
    if int(hour) >= 24 or int(minute) >= 60:
        return ''
    return f'{int(hour):02d}:{int(minute):02d}'


def scheduled_plans(plans):
    """Expand explicitly listed clock times, leaving interval/event rules as one row."""
    for plan in plans:
        parts = (plan.get('rule') or '').split()
        if len(parts) in (6, 7):
            parts = parts[1:6]
        if len(parts) == 5 and all(re.fullmatch(r'[0-9]{1,2}(?:,[0-9]{1,2})*', s) for s in parts[:2]):
            minutes, hours = (sorted(set(map(int, s.split(',')))) for s in parts[:2])
            if hours[-1] < 24 and minutes[-1] < 60:
                for hour in hours:
                    for minute in minutes:
                        yield dict(plan, clock=f'{hour:02d}:{minute:02d}')
                continue
        yield dict(plan, clock=plan.get('clock') or '')


def rows(data, *names):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in (*names, 'dataList', 'list', 'records', 'items', 'rows', 'content', 'result'):
            if isinstance(data.get(key), list):
                return data[key]
    raise Unavailable('影刀返回的列表格式无法识别')


def assigned_client(plan):
    targets = plan.get('robotClientList')
    if (plan.get('clientScope') not in (None, 'assign') or not isinstance(targets, list)
            or len(targets) != 1 or not isinstance(targets[0], dict)):
        return ''
    return identifier(targets[0].get('uuid') or targets[0].get('robotClientUuid'))


def app_pair(item):
    key = next((identifier(item.get(k)) for k in ('robotUuid', 'appUuid', 'uuid', 'appId')
                if identifier(item.get(k))), '')
    return key, safe(item.get('robotName') or item.get('appName') or item.get('name'), 200)


def _pace(path):
    with _rate_lock:
        now = time.monotonic()
        slot = max(now, _next.get(path, 0))
        _next[path] = slot + .26
    if slot > now:
        time.sleep(slot - now)


class Client:
    def __init__(self, key, secret):
        self._keys = {'accessKeyId': key, 'accessKeySecret': secret}
        self._token, self._expires = '', 0
        self._lock = threading.Lock()
        # Serialize schedule reads and publication per connection, independently of jobs.
        self.plan_lock = threading.Lock()
        self._cache = {}

    def clean(self, text, limit=600):
        for token in (self._token, *self._keys.values()):
            if token:
                text = str(text or '').replace(token, '[已隐藏]')
        return safe(text, limit)

    def _request(self, path, body=None, token=''):
        _pace(path)
        try:
            if body is None:
                response = requests.get(BASE + path, params=self._keys, timeout=(4, 10), allow_redirects=False)
            else:
                response = requests.post(BASE + path, json=body, headers={'Authorization': 'Bearer ' + token},
                                         timeout=(4, 12), allow_redirects=False)
            if response.status_code in (401, 403):
                raise Unavailable('影刀授权失败，请检查个人连接和接口权限')
            if response.status_code != 200:
                raise Unavailable('影刀服务暂不可用，请稍后重试')
            value = response.json()
        except (requests.RequestException, ValueError):
            raise Unavailable('影刀连接失败，请检查网络或稍后重试') from None
        if (not isinstance(value, dict) or value.get('success') is False or 'data' not in value
                or str(value.get('code', 200)) not in ('200', '0')):
            raise Unavailable('影刀未返回有效数据，请检查授权及接口权限')
        return value

    def token(self):
        with self._lock:
            if self._expires <= time.monotonic():
                data = self._request('token/v2/token/create')['data']
                if not isinstance(data, dict) or not data.get('accessToken'):
                    raise Unavailable('影刀授权失败，请检查密钥')
                self._token = data['accessToken']
                self._expires = time.monotonic() + max(0, int(data.get('expiresIn') or 3600) - 60)
            return self._token

    def query(self, path, body):
        try:
            return self._request(path, body, self.token())
        except Unavailable:
            self._expires = 0
            raise

    def _pages(self, path, extra=None, stop=None):
        for page in range(1, 101):
            if stop and stop.is_set():
                raise Unavailable('同步暂停')
            result = self.query(path, {**(extra or {}), 'page': page, 'size': 100})
            data = result['data']
            values = rows(data, 'appList', 'scheduleList')
            yield from values
            info = result.get('page') or ((data.get('pageDTO') or data.get('page')) if isinstance(data, dict) else {}) or {}
            if not values or (isinstance(info, dict) and info.get('pages') and page >= int(info['pages'])):
                return
            if len(values) < 100 and not (isinstance(info, dict) and info.get('pages')):
                return
        raise Unavailable('影刀目录过大，请缩小授权范围')

    def apps(self, stop=None):
        if self._cache.get('apps_until', 0) < time.monotonic():
            result = {}
            count = 0
            for item in self._pages('app/open/query/list', stop=stop):
                count += 1
                key, name = app_pair(item)
                if key and name:
                    result[key] = name
            if count and not result:
                raise Unavailable('应用目录缺少可用的 UUID，请手动填写')
            self._cache.update(apps=result, apps_until=time.monotonic() + 300)
        return self._cache['apps']

    def plans(self, stop, *, force=False):
        started = time.monotonic()
        if force or self._cache.get('plans_until', 0) <= started:
            result = {}
            for item in self._pages(DISPATCH + 'schedule/list', {'enabled': True}, stop):
                if stop.is_set():
                    raise Unavailable('同步暂停')
                uid = item.get('scheduleUuid') or item.get('uuid')
                if not uid or item.get('enabled') is False:
                    continue
                plan = item
                targets = item.get('robotClientList')
                incomplete = not item.get('robotList') or not item.get('cronInterface') or targets is None
                # A name alone is sufficient for read-only display. If the caller cannot
                # read extra robot details, keep showing the plan without enabling reruns.
                needs_client = (identifier(uid) and item.get('clientScope') in (None, 'assign')
                                and isinstance(targets, list) and len(targets) == 1 and not assigned_client(item))
                if incomplete or needs_client:
                    try:
                        detail = self.query(DISPATCH + 'schedule/detail', {'scheduleUuid': uid})['data']
                        plan = {**item, **detail}
                    except Unavailable:
                        if incomplete:
                            raise
                    if plan.get('enabled') is False:
                        continue  # Disabled after the list was read.
                # robotList identifies applications. robotClientList is the schedule's dispatch target.
                targets = (self.clean(target.get('robotClientName'), 100)
                           for target in plan.get('robotClientList') or [] if isinstance(target, dict))
                machine = '、'.join(dict.fromkeys(name for name in targets if name))
                rule = plan.get('cronInterface') or {}
                for app in plan.get('robotList') or [plan]:
                    key, _ = app_pair(app)
                    if key:
                        result.setdefault(key, {})[uid] = {
                            'name': safe(plan.get('scheduleName') or item.get('scheduleName'), 180),
                            'frequency': cadence(rule), 'rule': safe(rule.get('cronExpress') or rule.get('cronExpression'), 128),
                            'clock': _fixed_clock(rule), 'machine': machine,
                            'schedule_id': identifier(uid),
                            'client_id': assigned_client(plan),
                        }
            self._cache.update(plans=result, plans_until=started + PLAN_INTERVAL)
        return self._cache['plans']

    def jobs(self, app):
        # First page covers the latest execution even for infrequent plans.
        cursor = None
        output = {}
        today = datetime.now(CN).date().isoformat()
        for _ in range(30):
            payload = {'robotUuid': app, 'size': 100, 'cursorDirection': 'next', 'queryApi': False}
            if cursor is not None:
                payload['cursorId'] = cursor
            data = self.query(DISPATCH + 'job/list', payload)['data']
            values = rows(data, 'jobList')
            if values and not any(identifier(v.get('robotUuid')) == app for v in values):
                raise Unavailable('应用与运行记录不匹配')
            for v in values:
                job = identifier(v.get('jobUuid'))
                if identifier(v.get('robotUuid')) != app:
                    continue
                if not job:
                    raise Unavailable('影刀运行编号无法识别')
                current = dict(job_uuid=job, started=timestamp(v.get('startTime')),
                                   triggered=timestamp(v.get('triggerTime')), ended=timestamp(v.get('endTime')),
                                   state=status(v.get('status')), reason=self.clean(v.get('remark') or v.get('errorRemark')),
                                   machine=self.clean(v.get('robotClientName'), 100), name=self.clean(v.get('robotName'), 200))
                # Overlapping pages can return an older attempt with the same UUID.
                previous = output.get(job)
                if not previous or (current['started'] or current['triggered'] or '', current['ended'] or '') > (
                        previous['started'] or previous['triggered'] or '', previous['ended'] or ''):
                    output[job] = current
            if not isinstance(data, dict) or not data.get('hasData') or not values:
                break
            if any((j['started'] or j['triggered'] or today)[:10] < today for j in output.values()):
                break
            next_id = data.get('nextId')
            if not next_id or next_id == cursor:
                raise Unavailable('运行记录分页未完成')
            cursor = next_id
        else:
            raise Unavailable('当日运行记录过多，暂时无法完整同步')
        return list(output.values())

    def logs(self, job, page):
        payload = {'jobUuid': job, 'page': page, 'size': 100,
                   'queryFilter': {'sort': {'sortKey': 'time', 'sortOrder': 'desc'}}}
        data = self.query(DISPATCH + 'job/log/search', payload)['data']
        items = rows(data, 'logs')
        return [dict(time=safe(v.get('time') or v.get('logTime') or v.get('timestamp'), 32),
                     level=safe(v.get('level') or v.get('logLevel'), 16),
                     text=self.clean(v.get('text') or v.get('content') or v.get('logContent') or v.get('message') or v.get('log'), 2000))
                for v in items if isinstance(v, dict)]
