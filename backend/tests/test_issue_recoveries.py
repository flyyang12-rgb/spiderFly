"""Synthetic ShadowBot CLI, accounts and job history only."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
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
        self.payload = dict(source='yingdao_cloud', app_uuid=app, run_key='1:' + job)
        self.personal = dict(source='yingdao_personal', app_uuid=app, run_key=f'{app}:{uuid4()}')

    def start(self, payload=None):
        response = self.client.post(START, json=payload or self.payload)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_repair_occupancy_blocks_controller_rerun_both_ways(self):
        with db.transaction() as conn:
            token = api.desktop.claim(conn, 'controller', 'repair', 'case')
            api.desktop.received(conn, token, 'ticket')
        self.assertEqual(self.client.post(START, json=self.payload).status_code, 409)
        self.assertFalse(self.fake.commands)
        with db.transaction() as conn:
            self.assertTrue(api.desktop.finish(conn, token, 'ticket', terminal=True, cleaned=True))
        self.start()
        with db.transaction() as conn:
            self.assertIsNone(api.desktop.claim(conn, 'controller', 'repair', 'case2'))

    def test_access_and_validation(self):
        with patch.dict(main.app.dependency_overrides, {}, clear=True):
            self.assertEqual(self.client.get(BASE).status_code, 401)
        for method, url in [('GET', BASE), ('POST', START), ('POST', BASE+'/1/stop'), ('GET', BASE+'/1/logs')]:
            self.assertEqual(self.client.request(method, url, json=self.payload,
                             headers={'Origin': 'https://example.invalid'}).status_code, 403)
        self.local.return_value = {'can_open_local_apps': False}
        self.assertFalse(self.client.get(BASE).json()['can_local_rerun'])
        self.assertEqual(self.client.post(START, json=self.payload).status_code, 403)
        self.assertEqual(self.client.post(BASE+'/1/stop').status_code, 403)
        self.assertEqual(self.client.get(BASE+'/1/logs').status_code, 403)
        self.local.return_value = {'can_open_local_apps': True}
        for change in (dict(run_key='bad'), dict(app_uuid='bad'), dict(source='task'), dict(extra='x'), dict(day='2026-02-30')):
            self.assertEqual(self.client.post(START, json=self.payload | change).status_code, 422)
        for change in (dict(run_key='1:'+str(uuid4())), dict(app_uuid=str(uuid4()))):
            self.assertEqual(self.client.post(START, json=self.payload | change).status_code, 404)
        self.assertEqual(self.client.post(START, json=self.personal | dict(app_uuid=str(uuid4()))).status_code, 422)
        self.me['id'] = 2
        self.assertEqual(self.client.post(START, json=self.payload).status_code, 404)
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
