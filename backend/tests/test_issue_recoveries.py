"""Synthetic ShadowBot CLI, accounts and job history only."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import requests
from uuid import uuid4

from fastapi.testclient import TestClient

from app import database as db, main, security
from app.api.issue_resolutions import CN
from app.api import issue_recoveries as api
from app.services import local_triggers as cli, local_yingdao_runner as runner
from app.services.yingdao_read import Unavailable

BASE = '/api/issue-recoveries'
START = BASE + '/local-yingdao'


class FakeCLI:
    def __init__(self, app):
        self.app = app
        self.account = 'desktop-a'
        self.kind = 'developed'
        self.commands = []
        self.tasks = {}
        self.initial = 'running'
        self.status_error = False
        self.task_field = 'taskId'

    def run(self, command, **kwargs):
        assert not kwargs.get('shell') and command[0] == 'mock-cli'
        args = command[3:]
        self.commands.append(args)
        if args == ['auth', 'current']:
            data = {'loggedIn': True, 'userId': self.account}
        elif args[:2] == ['console', 'app']:
            data = {'items': [{'appId': self.app}] if args[3] == self.kind else []}
        elif args[:3] == ['console', 'task', 'run']:
            assert command[1:3] == ['--timeout', '10s'] and kwargs['timeout'] == 13
            assert args[3:] == ['--app-id', self.app, '--app-type', self.kind, '--async']
            key = str(uuid4())
            self.tasks[key] = {'taskId': key, 'statusName': self.initial, 'createTime': '2026-12-17 09:20:00'}
            data = {self.task_field: key, 'statusName': self.initial}
        elif args[:2] == ['console', 'task']:
            task = self.tasks[args[4]]
            if args[2] == 'status':
                if self.status_error is True or self.status_error == args[4]:
                    raise OSError('offline')
                data = {'item': task}
            elif args[2] == 'stop':
                assert args[5:] == ['--reason', 'SpiderFly 停止重跑']
                task['statusName'] = 'canceled'
                data = {}
            else:
                assert args[2] == 'logs' and args[5] == '--cursor' and args[-2:] == ['--limit', '100']
                data = {'taskId': args[4], 'lines': [{'message': '重跑日志 ' + args[6]}],
                        'nextCursor': 100, 'hasMore': args[6] == '0'}
        else:
            raise AssertionError(args)
        return SimpleNamespace(returncode=0, stdout=json.dumps({'ok': True, 'data': data}).encode())


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.multiple(db, DATA_DIR=root, DB_PATH=root / 'test.db',
                                           RPA_APPS_DIR=root / 'apps', RPA_ENVS_DIR=root / 'envs'))
        db.init_db()
        for uid in (1, 2):
            db.execute("INSERT INTO users(id,username,display_name,password_hash,created_at,updated_at) VALUES(?,?,'测试','-','-','-')",
                       (uid, f'user{uid}'))
        self.me = {'id': 1, 'username': 'user1'}
        self.day = datetime.now(CN).date()
        app, job = str(uuid4()), str(uuid4())
        self.fake = FakeCLI(app)
        stack.enter_context(patch.object(cli, '_executable', return_value='mock-cli'))
        stack.enter_context(patch.object(cli.subprocess, 'run', self.fake.run))
        stack.enter_context(patch.dict(main.app.dependency_overrides, {security.ready_user: lambda: self.me}))
        self.local = stack.enter_context(patch.object(api, 'viewer', return_value={'can_open_local_apps': True}))
        self.client = TestClient(main.app, headers={'Origin': 'http://testserver'})
        self.addCleanup(self.client.close)
        db.execute("INSERT INTO automation_watches(id,owner,app_uuid,name,project,tables_json) VALUES(1,1,?,'日报','','[]')", (app,))
        db.execute("INSERT INTO automation_jobs(watch_id,job_uuid,state,reason,machine) VALUES(1,?,'failed','超时','bot')", (job,))
        self.cloud = dict(source='yingdao_cloud', app_uuid=app, run_key='1:' + job)
        self.payload = dict(source='yingdao_personal', app_uuid=app, run_key=f'{app}:{uuid4()}')
        self.personal = dict(source='yingdao_personal', app_uuid=app, run_key=f'{app}:{uuid4()}')

    def start(self, payload=None):
        response = self.client.post(START, json=payload or self.payload)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def reserve_legacy_desktop(self):
        db.execute("CREATE TABLE repair_desktops(machine TEXT PRIMARY KEY)")
        db.execute("INSERT INTO repair_desktops VALUES ('controller')")

    def test_previous_desktop_reservation_still_blocks_local_rerun(self):
        self.reserve_legacy_desktop()
        self.assertEqual(self.client.post(START, json=self.payload).status_code, 409)
        self.assertFalse(self.fake.commands)
        db.execute("DELETE FROM repair_desktops WHERE machine='controller'")
        self.start()

    def test_access_and_validation(self):
        with patch.dict(main.app.dependency_overrides, {}, clear=True):
            self.assertEqual(self.client.get(BASE).status_code, 401)
        for method, url in [('GET', BASE), ('POST', START), ('POST', BASE+'/1/stop'), ('GET', BASE+'/1/logs')]:
            self.assertEqual(self.client.request(method, url, json=self.payload,
                             headers={'Origin': 'https://example.invalid'}).status_code, 403)
        self.local.return_value = {'can_open_local_apps': False}
        self.assertFalse(self.client.get(BASE).json()['can_local_rerun'])
        response = self.client.post(START, json=self.payload)
        self.assertEqual(response.status_code, 403)
        self.assertIn('标记已处理', response.json()['detail'])
        self.assertEqual(self.client.post(BASE+'/1/stop').status_code, 403)
        self.assertEqual(self.client.get(BASE+'/1/logs').status_code, 403)
        self.local.return_value = {'can_open_local_apps': True}
        for change in (dict(run_key='bad'), dict(app_uuid='bad'), dict(source='task'), dict(extra='x'), dict(day='2026-02-30')):
            self.assertEqual(self.client.post(START, json=self.payload | change).status_code, 422)
        self.assertEqual(self.client.post(START, json=self.cloud).status_code, 409)
        self.assertEqual(self.client.post(START, json=self.personal | dict(app_uuid=str(uuid4()))).status_code, 422)
        self.assertEqual(self.fake.commands, [])

    def test_parallel_start_and_status_isolation(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            codes = list(pool.map(lambda _: self.client.post(START, json=self.payload).status_code, range(2)))
        self.assertEqual(sorted(codes), [200, 409])
        self.assertEqual(len(self.fake.tasks), 1)
        self.fake.kind = 'subscribed'
        self.fake.initial = ''
        self.fake.task_field = 'taskUuid'
        self.assertEqual(self.start(self.personal)['state'], 'pending')
        task1, task2 = self.fake.tasks.values()
        task1.update(statusName='completed', endTime='2026-12-17 09:25:00')
        task2.update(statusName='faulted', errorMessage='网络超时 password=redact')
        self.local.return_value = {'can_open_local_apps': False}
        self.assertEqual([i['state'] for i in self.client.get(BASE).json()['items']], ['pending','running'])
        self.local.return_value = {'can_open_local_apps': True}
        self.fake.status_error = True
        self.assertTrue(all(i['sync_error'] for i in self.client.get(BASE).json()['items']))
        self.assertEqual(self.client.post(START, json=self.payload).status_code, 409)
        self.fake.status_error = task1['taskId']
        first, second = self.client.get(BASE).json()['items']
        self.assertEqual(first['state'], 'failed')
        self.assertTrue(second['sync_error'])
        self.assertEqual(second['state'], 'running')
        self.fake.status_error = False
        response = self.client.get(BASE)
        self.assertIn('no-store', response.headers['cache-control'])
        self.assertIn('Cookie', response.headers['vary'])
        failed, ok = response.json()['items']
        self.assertEqual(ok['state'], 'success')
        self.assertTrue(ok['ended_at'].endswith('+08:00'))
        self.assertFalse({'local_scope', 'recovery_task_id', 'owner'}.intersection(ok))
        self.assertEqual(failed['state'], 'failed')
        self.assertIn('网络超时', failed['reason'])
        self.assertNotIn('redact', failed['reason'])
        self.assertEqual(db.fetch_all('SELECT state FROM issue_recoveries ORDER BY id'),
                         [{'state': 'success'}, {'state': 'failed'}])
        self.assertEqual(db.fetch_one('SELECT state FROM automation_jobs')['state'], 'failed')
        self.assertEqual(db.fetch_all('SELECT * FROM issue_resolutions'), [])

    def test_logs_stop_ownership_audit_retention(self):
        row = self.start()
        path = BASE + '/' + str(row['id'])
        self.me['id'] = 2
        self.assertEqual(self.client.get(BASE).json()['items'], [])
        self.assertEqual(self.client.get(path+'/logs').status_code, 404)
        self.assertEqual(self.client.post(path+'/stop').status_code, 404)
        self.me['id'] = 1
        self.fake.account = 'desktop-b'
        self.assertEqual(self.client.get(path+'/logs').status_code, 503)
        self.assertEqual(self.client.post(path+'/stop').status_code, 503)
        self.assertIn('账号已变更', self.client.get(BASE).json()['items'][0]['sync_error'])
        self.assertFalse(any(c[:2] == ['console','task'] and c[2] in ('logs','stop') for c in self.fake.commands))
        self.fake.account = 'desktop-a'
        self.assertEqual(self.client.get(path+'/logs?cursor=-1').status_code, 422)
        page = self.client.get(path+'/logs').json()
        self.assertTrue(page['more'])
        self.assertEqual(self.client.get(path+'/logs?cursor='+str(page['cursor'])).json()['logs'][0]['text'], '重跑日志 100')
        self.fake.status_error = True
        for _ in range(2):
            self.assertEqual(self.client.post(path+'/stop').json()['state'], 'stopped')
        self.assertEqual([x['action'] for x in db.fetch_all('SELECT action FROM audit_logs ORDER BY id')],
                         ['rerun_local_yingdao', 'stop_local_yingdao'])
        self.assertEqual(self.client.get(BASE, params={'day': str(self.day+timedelta(days=1))}).json()['items'], [])
        db.execute('UPDATE issue_recoveries SET day=?', (str(self.day-timedelta(days=31)),))
        self.start()
        self.assertIsNone(db.fetch_one('SELECT * FROM issue_recoveries WHERE id=?', (row['id'],)))
        self.fake.status_error = False
        list(self.fake.tasks.values())[-1]['statusName'] = 'failed'
        latest = self.start()
        self.assertEqual(self.client.get(BASE).json()['items'][0]['id'], latest['id'])
        self.assertEqual(len(self.client.get(BASE).json()['items']), 1)

    def test_immediate_result_nested_task_and_account_change_during_lookup(self):
        self.fake.initial = 'completed'
        self.fake.task_field = 'id'
        row = self.start()
        self.assertEqual(row['state'], 'success')
        self.assertEqual(self.client.post(f"{BASE}/{row['id']}/stop").json(), row)
        key = next(iter(self.fake.tasks))
        scope = cli._identity()
        with patch.object(cli, '_identity', return_value=scope), patch.object(cli, '_query') as query:
            for body in ({'task': self.fake.tasks[key]}, self.fake.tasks[key]):
                query.return_value = body
                self.assertEqual(runner.query_local_run_status(scope, key)['state'], 'success')
            query.return_value = {'taskId': str(uuid4()), 'statusName': 'completed'}
            with self.assertRaises(Unavailable):
                runner.query_local_run_status(scope, key)
        with patch.object(cli, '_identity', side_effect=[scope, scope, Unavailable('账号已变更')]):
            self.assertEqual(self.client.post(START, json=self.personal).status_code, 503)
        self.assertEqual(len(self.fake.tasks), 1)

    def test_cli_invalid_ids_missing_app_and_paging(self):
        for fn, args in [(runner.start_local_run, ('bad',)), (runner.stop_local_run, ('me','bad')),
                         (runner.query_local_run_status, ('me','bad')), (runner.local_run_logs, ('me','bad'))]:
            with self.assertRaises(Unavailable):
                fn(*args)
        self.assertFalse(self.fake.commands)
        self.fake.kind = 'missing'
        response = self.client.post(START, json=self.payload)
        self.assertEqual(response.status_code, 503)
        self.assertIn('未找到此应用', response.json()['detail'])
        self.assertFalse(self.fake.tasks)
        with patch.object(cli, '_query', return_value={'items': [{}]*100}) as query, patch.object(cli, '_identity') as identity:
            with self.assertRaises(Unavailable):
                runner.resolve_app_type('original', self.fake.app)
            self.assertEqual(query.call_count, 20)
            self.assertEqual(identity.call_count, 40)
        self.fake.kind = 'developed'
        with patch.object(runner, '_run', return_value={'taskId': 'invalid'}):
            self.assertEqual(self.client.post(START, json=self.payload).status_code, 503)
        self.assertEqual(db.fetch_all('SELECT * FROM issue_recoveries'), [])

    def setup_cloud(self, state='success'):
        schedule, robot, job = (str(uuid4()) for _ in range(3))
        self.scheduled = dict(self.cloud, schedule_id=schedule, machine='bot-B', client_id=robot,
                              attempt=f'{self.day}T00:00:00+08:00', previous_id=0)
        db.execute("INSERT INTO personal_yingdao VALUES(1,?,'rev')", (b'synthetic',))
        plan = dict(machine='bot-B', schedule_id=schedule, client_id=robot, clock='00:00')
        db.execute('UPDATE automation_watches SET plans_json=?', (json.dumps([plan]),))
        db.execute('UPDATE automation_jobs SET state=?, started=?,triggered=?',
                   (state, self.scheduled['attempt'], self.scheduled['attempt']))
        self.schedule = dict(enabled=True, scheduleUuid=schedule, clientScope='assign',
                             robotClientList=[dict(uuid=robot, robotClientName='bot-B')],
                             robotList=[dict(robotUuid=str(uuid4())), dict(robotUuid=self.fake.app,
                                            settings=dict(inputs=[dict(name='scope', type='str', value='today')]))])
        self.robot = dict(robotClientUuid=robot, robotClientName='bot-B', status='idle')
        self.result = dict(jobUuid=job, robotClientName='bot-B', robotUuid=self.fake.app, status='running',
                           startTime=f'{self.day} 00:01:00')
        self.reader = Mock()
        self.reader.token.return_value = 'synthetic'
        self.reader.clean = lambda value: value or ''
        self.reader.logs.return_value = []
        self.reader.query.side_effect = lambda path, data: dict(data={
            'dispatch/v2/schedule/detail':self.schedule, 'dispatch/v2/client/query':self.robot,
            'dispatch/v2/job/query':self.result}[path])
        self.connection = self.enterContext(patch.object(api.watch_sync, 'connection', return_value=('rev', self.reader)))
        self.send = self.enterContext(patch.object(api.cloud.requests, 'post'))
        self.response = Mock(status_code=200)
        self.response.json.return_value = dict(code=200, success=True, data=dict(jobUuid=job))
        self.send.return_value = self.response
        self.endpoint = BASE + '/cloud-yingdao'

    def test_cloud_success_can_restart_on_assigned_robot_and_follow_result(self):
        self.setup_cloud()
        self.reserve_legacy_desktop()
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: self.client.post(self.endpoint, json=self.scheduled), range(2)))
        self.assertEqual(sorted(r.status_code for r in responses), [200,409], [r.text for r in responses])
        saved = next(r.json() for r in responses if r.status_code == 200)
        self.assertEqual((saved['state'],saved['machine'],saved['runner']), ('pending','bot-B','cloud_yingdao'))
        self.assertEqual(self.send.call_count, 1)
        self.assertTrue(self.send.call_args.args[0].endswith('/job/start'))
        self.assertEqual(self.send.call_args.kwargs['json'], dict(robotUuid=self.fake.app, accountName='bot-B',
            params=[dict(name='scope', type='str', value='today')], idempotentUuid=self.send.call_args.kwargs['json']['idempotentUuid']))
        with db.transaction() as conn:
            api.watch_sync._store(conn, dict(id=1, owner=1, app_uuid=self.fake.app, key_revision='rev'),
                                  [dict(job_uuid=self.result['jobUuid'])])
        self.assertEqual(len(db.fetch_all('SELECT * FROM automation_jobs')),1)
        self.assertEqual(self.client.get(BASE).json()['items'][0]['state'],'pending')
        db.execute("UPDATE issue_recoveries SET updated_at='2026-01-01T00:00:00+00:00'")
        self.assertEqual(self.client.get(BASE).json()['items'][0]['state'],'running')
        self.reader.logs.return_value = [{'text':'newer'},{'text':'older'}]
        path = BASE + '/' + str(saved['id'])
        self.assertEqual(self.client.get(path+'/logs').json()['logs'][0]['text'],'older')
        self.result.update(status='stopped')
        self.response.json.return_value = dict(code=200,success=True)
        self.assertEqual(self.client.post(path+'/stop').json()['state'],'stopped')
        self.assertTrue(self.send.call_args.args[0].endswith('/job/stop'))
        self.assertEqual(self.send.call_args.kwargs['json'],{'jobUuid':self.result['jobUuid']})
        self.assertEqual(self.client.post(self.endpoint,json=self.scheduled).status_code,409)
        self.assertFalse(self.fake.commands)

    def test_cloud_failed_attempt_ambiguous_submission_reuses_idempotency_key(self):
        self.setup_cloud('failed')
        self.send.side_effect = [requests.Timeout('timeout'),self.response]
        self.assertEqual(self.client.post(self.endpoint,json=self.scheduled).status_code,503)
        self.assertEqual(self.send.call_count,1)
        self.assertEqual(self.client.post(self.endpoint,json=self.scheduled).status_code,200)
        first, second = [c.kwargs['json']['idempotentUuid'] for c in self.send.call_args_list]
        self.assertEqual(first,second)
        self.assertTrue(first)
        self.result.update(status='finish', endTime=f'{self.day} 00:03:00')
        db.execute("UPDATE issue_recoveries SET updated_at='2026-01-01T00:00:00+00:00'")
        self.assertEqual(self.client.get(BASE).json()['items'][0]['state'],'success')
        self.assertEqual(db.fetch_one('SELECT state FROM automation_jobs')['state'],'failed')
        self.assertFalse(self.fake.commands)

    def test_cloud_refuses_wrong_plan_robot_offline_connection_and_other_accounts(self):
        self.setup_cloud()
        for changes in (dict(machine='bot-A'),dict(schedule_id=str(uuid4())),dict(client_id=str(uuid4())),
                        dict(run_key='1:'+str(uuid4())),dict(app_uuid=str(uuid4())),dict(attempt='stale')):
            self.assertIn(self.client.post(self.endpoint,json=self.scheduled|changes).status_code,(404,409))
        self.me['id']=2
        self.assertEqual(self.client.post(self.endpoint,json=self.scheduled).status_code,404)
        self.me['id']=1
        self.local.return_value={'can_open_local_apps':False}
        self.assertEqual(self.client.post(self.endpoint,json=self.scheduled).status_code,403)
        self.local.return_value={'can_open_local_apps':True}
        self.robot['status']='offline'
        self.assertIn('离线',self.client.post(self.endpoint,json=self.scheduled).json()['detail'])
        self.robot['status']='idle'
        for changes in (dict(clientScope='group'),dict(enabled=False),dict(robotList=[]),
                        dict(robotClientList=self.schedule['robotClientList']*2)):
            with patch.dict(self.schedule,changes):
                self.assertEqual(self.client.post(self.endpoint,json=self.scheduled).status_code,503)
        self.connection.return_value=('other',self.reader)
        self.assertEqual(self.client.post(self.endpoint,json=self.scheduled).status_code,409)
        self.send.assert_not_called()
        self.assertFalse(self.fake.commands)
