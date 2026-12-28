"""Synthetic cloud -> real API routes -> isolated candidate -> persisted metadata."""
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import database as db, security
from app.api import my_automations, repair_exchange
from app.repairs.candidate import snapshot
from app.repairs.verifier import Source, check_once
from app.repairs.worker import Settings, Worker
from app.services import watch_sync


class BrokerTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.multiple(db, DATA_DIR=root, DB_PATH=root/'test.db',
                                          RPA_APPS_DIR=root/'apps', RPA_ENVS_DIR=root/'envs'))
        db.init_db()
        with db.transaction() as conn:
            conn.execute("""INSERT INTO users(id,username,display_name,password_hash,role,active,
                must_change_password,created_at,updated_at) VALUES (1,'qa','test','-','super_admin',1,0,'-','-')""")
            conn.execute("INSERT INTO personal_yingdao VALUES(1,?,?)", (b'dummy', 'r1'))
            conn.execute("""INSERT INTO automation_watches(id,owner,app_uuid,name,project,tables_json)
                VALUES(1,1,'app','日报','D:/Workspace/渠道部/日报','[]')""")
        self.policy = root/'policy.json'
        self.keys = {role:uuid4().hex for role in ('worker','verifier')}
        self.route = dict(asset='daily', owner=1, app_uuid='app', project='D:/Workspace/渠道部/日报',
                          workspace='workspace-id', department='渠道部', provider='codex', model='test', daily_limit=2,
                          **{k+'_hash':sha256(v.encode()).hexdigest() for k,v in self.keys.items()})
        self.settings = dict(enabled=True, routes=[self.route])
        self.configure()
        stack.enter_context(patch.dict(os.environ, SPIDERFLY_T3_REPAIRS=str(self.policy)))
        self.now = datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc)
        stack.enter_context(patch.object(db, 'utc_now', side_effect=lambda: self.now.isoformat()))
        stack.enter_context(patch.object(my_automations, 'viewer', return_value={'can_open_local_apps':True}))
        app = FastAPI()
        app.include_router(my_automations.router)
        app.include_router(repair_exchange.router)
        app.dependency_overrides[security.ready_user] = lambda: dict(id=1,username='qa',role='super_admin')
        self.client = stack.enter_context(TestClient(app,base_url='https://testserver'))
        self.base = '/api/my-automations'
        self.src = root/'sanitized'
        self.src.mkdir()
        (self.src/'AGENTS.md').write_text('仅限合成日报。', encoding='utf-8')
        (self.src/'report.py').write_bytes(b'def amount():\n    return 1\n')
        self.cfg = Settings(controller='https://testserver', asset='daily', workspace='workspace-id',
                            provider='codex', model='test', root=str(self.src), state_dir=str(root/'receipts'),
                            cli='fake', t3_home='fake', context=['AGENTS.md'], editable=['report.py'])
        self.digest = snapshot(self.src, self.cfg.context, self.cfg.editable)[0]
        self.commands = []
        self.mode = 'normal'
        self.job = None
        self.toggle()

    def configure(self):
        self.policy.write_text(json.dumps(self.settings), encoding='utf-8')

    def toggle(self, enabled=True, diagnose=True, status=200):
        response = self.client.post(self.base + '/1/repair-observation',
            json=dict(enabled=enabled, diagnose=diagnose, revision=1), headers={'Origin':'https://testserver'})
        self.assertEqual(response.status_code, status, response.text)

    def send(self, action, body=None, role=None, status=200, headers=None):
        role = role or ('verifier' if action in ('pending','check') else 'worker')
        response = self.client.post('/api/repair-exchange/daily/'+action, json=body or {},
            headers={'Authorization':'Bearer '+self.keys[role], **(headers or {})})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def info(self):
        return self.client.get(self.base).json()['watches'][0]

    def sync(self, job='job1', raw='success', state='success'):
        self.now += timedelta(seconds=10)
        stamp = self.now.isoformat()
        data = dict(job_uuid=job, started=stamp, triggered=stamp, ended=stamp, state=state,
                    reason='private material must never be forwarded', machine='private-machine')
        record = dict(id=1, owner=1, key_revision='r1')
        with db.transaction() as conn:
            watch_sync._store(conn, record, [data])
            watch_sync.repair_observation.observe(conn, record, [data], {job: raw})
        self.job = job

    def evidence(self, **overrides):
        item = self.send('pending')['checks'][0]
        return dict(dict(job=item['job'], ended=item['ended'], generation=item['generation'], batch='2026-12-28',
                         baseline=self.digest, category='missing_rows', expected=4, actual=2, checked_at=self.now.isoformat(),
                         retry_finished=True, broken=True), **overrides)

    def request(self):
        return dict(attempt=uuid4().hex, workspace=self.cfg.workspace, provider='codex',
                    model=self.cfg.model, baseline=self.digest)

    def transport(self, args, stdin):
        if args[1] == 'list' and not self.commands:
            rows = [{'projectId':'other'}] if self.mode == 'wrong_project' else []
            if self.mode == 'different_empty_root' and args[3] == self.cfg.workspace:
                rows = [{'projectId': self.cfg.workspace}]
            return subprocess.CompletedProcess(args,0,json.dumps(rows))
        self.commands.append(args[:2])
        if args[1] == 'start':
            self.ticket = data = json.loads(stdin.splitlines()[-1])
            self.assertNotIn('private', stdin)
            self.assertEqual(args[-2:], [self.cfg.workspace, '-'])
            self.assertEqual(args[args.index('--provider')+1], 'codex')
            self.assertTrue(Path(args[args.index('--output-schema')+1]).is_file())
            if self.mode == 'timeout':
                raise subprocess.TimeoutExpired('stub', 1)
            output = dict(action='verify', request_id=data['id'], baseline=data['baseline'],
                          cause='合成日报缺行',change='修正数量',edits=[
                            dict(path='report.py', before='return 1', after='return 2')])
            if self.mode == 'outside':
                output['edits'][0]['path'] = '../report.py'
            if self.mode == 'tampered':
                (self.src/'AGENTS.md').write_text('changed')
            if self.mode == 'syntax':
                output['edits'][0]['after'] = 'return )'
            if self.mode == 'sensitive':
                output['cause'] = 'password=mock'
            # Real CLI shape: no provider, model or project on start --wait --json.
            response = dict(threadId='thread1',runId='run1',status='completed',reply='ignored',error=None,output=output)
        else:
            meta = dict(threadId='thread1', projectId='workspace-id', latestRunId='run1', activeRunId=None,
                        runCount=1, pendingRequestCount=0, title='自动修复 '+self.ticket['id'],
                        providerInstanceId='codex', model='test', status='completed')
            if self.mode == 'wrong_model':
                meta['model'] = 'substituted'
            if self.mode == 'busy':
                meta['pendingRequestCount'] = 1
            if self.mode == 'late':
                meta['runCount'] = 2
            if args[1] == 'list':
                response = [meta]
            else:
                self.assertEqual(args[1:], ['show','--json','--messages','0','thread1'])
                response = dict(thread=meta, messages=[])
        return subprocess.CompletedProcess(args, 0, json.dumps(response))

    def worker(self, post=None):
        return Worker(self.cfg, self.transport, post or self.send)

    def test_cloud_to_patch_only_no_live_io(self):
        self.assertEqual(self.info()['diagnosis'], 'active')
        self.sync()
        self.assertEqual(self.worker().step(),'idle')
        self.assertEqual(self.commands, [])
        source = Source(controller='https://testserver',asset='daily',reports=str(self.root))
        report = self.evidence()
        report.pop('generation')
        (self.root/'job1.json').write_text(json.dumps(dict(report,asset='daily')))
        self.assertEqual(check_once(source, self.send), 1)
        self.assertEqual(check_once(source, self.send), 0)
        self.assertEqual(self.worker().step(),'review')
        info = self.info()['latest']
        self.assertEqual(info['state'], 'success')
        result = info['observation']['diagnosis']
        self.assertEqual(result['state'], 'review')
        self.assertEqual(list(result['summary']), ['错误原因','修改内容','处理结果'])
        self.assertIn('未发布',result['summary']['处理结果'])
        self.assertNotIn('thread1', str(result))
        diff = (self.root/'receipts'/(result['case']+'.patch')).read_bytes()
        self.assertEqual(result['digest'], sha256(diff).hexdigest())
        self.assertIn(b'+    return 2', diff)
        self.assertIn(b'return 1', (self.src/'report.py').read_bytes())
        self.assertEqual(self.worker().step(),'idle')
        self.assertEqual(self.commands, [['thread','start'],['thread','show']])
        for table in ('repair_desktops','repair_effects','repair_notices'):
            self.assertFalse(db.fetch_all('SELECT * FROM '+table))

    def test_identity_gates_and_opt_in(self):
        self.toggle(diagnose=False)
        self.sync(raw='failed',state='failed')
        self.assertEqual(self.send('pending')['checks'], [])
        self.toggle()
        self.assertEqual(self.send('pending')['checks'], [])
        self.assertNotIn('diagnosis', self.info()['latest']['observation'])
        self.sync(job='new')
        proof = self.evidence()
        self.send('check', proof, role='worker',status=403)
        self.send('claim', self.request(), role='verifier',status=403)
        self.send('check', proof, headers={'Origin':'https://testserver'},status=403)
        self.send('check', dict(proof,actual=5),status=422)
        self.send('claim', dict(self.request(),model='other'),status=409)
        self.send('check', dict(proof,generation='old'),status=409)
        self.route['project'] += '-other'
        self.configure()
        self.assertEqual(self.info()['diagnosis'],'paused')
        self.send('check', proof,status=409)
        self.toggle(status=409)
        self.assertIsNone(self.send('claim',self.request())['ticket'])

    def test_remediation_or_retry_prevents_launch(self):
        self.sync(raw='success',state='failed')
        body = self.evidence()
        self.assertEqual(self.send('check', dict(body,retry_finished=False))['decision'],'waiting')
        self.assertEqual(self.worker().step(),'idle')
        self.send('check',body)
        self.send('check',body)
        self.assertEqual(len(db.fetch_all('SELECT * FROM repair_cases')), 1)
        self.send('check',dict(body,broken=False,actual=4))
        self.assertEqual(self.worker().step(),'idle')
        self.assertEqual(self.info()['latest']['observation']['diagnosis']['state'],'clear')
        self.assertEqual(self.commands, [])

    def test_stop_and_reconnect_do_not_replay(self):
        self.sync()
        self.send('check', self.evidence())
        self.toggle(enabled=False,diagnose=False)
        self.toggle()
        self.assertEqual(self.worker().step(),'idle')
        self.sync('new')
        self.send('check', self.evidence())
        watch_sync.disconnect(1)
        self.assertEqual(self.worker().step(),'idle')
        self.assertEqual(self.commands, [])

    def test_held_case_requires_fresh_evidence(self):
        self.sync()
        proof = self.evidence()
        self.send('check', proof)
        self.now += timedelta(minutes=11)
        self.assertEqual(self.worker().step(),'idle')
        self.send('check', proof, status=409)
        proof['checked_at'] = self.now.isoformat()
        self.send('check', proof)
        with db.transaction() as conn:
            conn.execute("""INSERT INTO issue_resolutions
                (scope,source,run_key,day,note,resolved_by,resolved_by_name,resolved_at)
                VALUES('user:1','yingdao_cloud','1:job1','2026-12-28','done',1,'qa',?)""", (db.utc_now(),))
        self.assertEqual(self.worker().step(),'idle')
        self.assertEqual(self.commands, [])

    def test_lost_start_reply_finds_original_without_resending(self):
        self.sync()
        self.send('check', self.evidence())
        self.mode = 'timeout'
        self.assertEqual(self.worker().step(), 'human')
        self.assertEqual(self.commands, [['thread','start'],['thread','list'],['thread','show']])
        self.assertEqual(self.worker().step(),'idle')

    def test_lost_result_receipt_replays_only_receipt(self):
        self.sync()
        self.send('check', self.evidence())
        def network(action, body):
            result = self.send(action,body)
            if action == 'finish':
                raise TimeoutError()
            return result
        with self.assertRaises(TimeoutError):
            self.worker(network).step()
        self.assertEqual(self.worker().step(), 'review')
        self.assertEqual(len(self.commands), 2)

    def test_unknown_or_interrupted_dialog_holds_slot(self):
        self.sync()
        self.send('check', self.evidence())
        for mode in ('busy','late','wrong_model'):
            self.mode = mode
            self.assertEqual(self.worker().step(),'uncertain')
            self.assertIsNone(self.send('claim',self.request())['ticket'])
        self.assertEqual(self.commands.count(['thread','start']),1)
        self.toggle(diagnose=False)
        self.mode = 'normal'
        self.assertEqual(self.worker().step(),'stale')

    def test_no_out_of_scope_path(self):
        self._invalid('outside')

    def test_no_changed_constraints(self):
        self._invalid('tampered')

    def test_no_bad_syntax(self):
        self._invalid('syntax')

    def test_lost_grant_response_reuses_attempt_before_launch(self):
        self.sync()
        self.send('check', self.evidence())
        def network(action, body):
            if action == 'claim':
                self.send(action,body)
                raise TimeoutError()
            return self.send(action,body)
        with self.assertRaises(TimeoutError):
            self.worker(network).step()
        self.assertEqual(self.worker().step(),'review')
        self.assertEqual(self.commands.count(['thread','start']),1)
        self.assertEqual(len(db.fetch_all('SELECT * FROM repair_claims')),1)

    def test_wrong_project_never_claims_or_starts(self):
        self.sync()
        self.send('check', self.evidence())
        self.mode = 'wrong_project'
        with self.assertRaises(RuntimeError):
            self.worker().step()
        self.assertFalse(db.fetch_all('SELECT * FROM repair_claims'))
        self.assertEqual(self.commands, [])

    def test_stop_after_lost_grant_frees_department_without_starting(self):
        self.sync()
        self.send('check', self.evidence())
        def network(action, body):
            result = self.send(action, body)
            if action == 'claim':
                self.toggle(diagnose=False)
                raise TimeoutError()
            return result
        with self.assertRaises(TimeoutError):
            self.worker(network).step()
        self.assertEqual(self.worker().step(), 'idle')
        self.assertEqual(db.fetch_one('SELECT state FROM repair_cases')['state'], 'stale')
        self.assertEqual(self.commands, [])

    def test_changed_snapshot_before_start_releases_grant(self):
        self.sync()
        self.send('check', self.evidence())
        def network(action, body):
            result = self.send(action, body)
            if action == 'claim':
                (self.src/'AGENTS.md').write_text('changed')
            return result
        self.assertEqual(self.worker(network).step(), 'stale')
        self.assertEqual(db.fetch_one('SELECT state FROM repair_cases')['state'], 'stale')
        self.assertEqual(self.commands, [])

    def test_empty_path_cannot_substitute_another_workspace(self):
        self.sync()
        self.send('check', self.evidence())
        self.mode = 'different_empty_root'
        with self.assertRaises(RuntimeError):
            self.worker().step()
        self.assertFalse(db.fetch_all('SELECT * FROM repair_claims'))
        self.assertEqual(self.commands, [])

    def test_new_job_verified_same_batch_recovered(self):
        self.sync()
        self.send('check', self.evidence())
        self.sync(job='job2')
        self.send('check', self.evidence(broken=False,actual=4))
        self.assertEqual(self.worker().step(),'idle')
        self.assertEqual(db.fetch_one('SELECT state FROM repair_cases')['state'],'stale')

    def test_shutdown_still_allows_one_late_receipt_and_no_adoption(self):
        self.sync()
        self.send('check', self.evidence())
        def network(action, body):
            if action == 'finish':
                self.settings['enabled'] = False
                self.configure()
            return self.send(action,body)
        self.assertEqual(self.worker(network).step(),'stale')
        self.assertEqual(self.info()['diagnosis'],'paused')
        self.send('available',status=409)
        self.assertFalse(db.fetch_one('SELECT note FROM repair_cases')['note'])

    def test_daily_limit_is_a_controller_decision(self):
        self.toggle(diagnose=False)
        self.route['daily_limit'] = 1
        self.configure()
        self.toggle()
        self.sync()
        self.send('check', self.evidence())
        self.assertEqual(self.worker().step(),'review')
        self.sync(job='job2')
        self.send('check', self.evidence(batch='2026-12-27'))
        self.assertIsNone(self.send('claim',self.request())['ticket'])

    def test_summary_excludes_sensitive_model_text(self):
        self.sync()
        self.send('check', self.evidence())
        self.mode = 'sensitive'
        self.assertEqual(self.worker().step(),'review')
        summary = self.info()['latest']['observation']['diagnosis']['summary']
        self.assertNotIn('password',str(summary))
        self.assertNotIn('report.py',str(summary))

    def _invalid(self, mode):
        self.mode = mode
        self.sync()
        self.send('check', self.evidence())
        self.assertEqual(self.worker().step(),'human')
        self.assertFalse(list((self.root/'receipts').glob('*.patch')))
