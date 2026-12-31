"""Synthetic T3 account, projects, signed-host run records, Feishu and local queue."""
import asyncio
import io
import json
import shutil
import sys
from hashlib import sha256
from pathlib import Path
from subprocess import CompletedProcess
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from app import config, database as db, execution_results, maintenance, project_packages, remote_maintenance, runner
from app.repairs import local_admin, local_cases, local_dispatch, local_notice, linked_t3, trials, repair_sources
from app.repairs import project_finish, remote_t3
from app.services import execution_queue
from tests import test_local_maintenance as fixtures


SOURCE = 'def load():\n    n = 11\n    return n\n\nprint(load())\n'
FIX = SOURCE.replace('11', '12')


class LinkedTrial(TestCase):
    def setUp(self):
        self.c = fixtures.Controller()
        self.addCleanup(self.c.doCleanups)
        self.c.setUp()
        self.enterContext(patch.dict('os.environ', SPIDERFLY_T3_ENVIRONMENT_ID='test-B', SPIDERFLY_T3_REMOTE_HOST='QA'))
        self.enterContext(patch.object(config, 'PROJECT_ROOT', self.c.path.parents[3]/'controller'))
        self.enterContext(patch.object(maintenance, 'RPA_APPS_DIR', db.RPA_APPS_DIR))
        self.enterContext(patch.object(linked_t3, 'dispatcher', return_value=self.c.path))
        (self.c.path/'demo.py').write_bytes(SOURCE.encode())
        self.app = db.RPA_APPS_DIR / '7'
        self.app.mkdir(parents=True)
        self.script = self.app/'demo.py'
        self.script.write_bytes(SOURCE.encode())
        self.enterContext(patch.object(execution_queue, 'managed_runtime_paths', return_value=(self.script, 'python')))
        data = io.BytesIO()
        with ZipFile(data, 'w') as f:
            f.writestr('demo.py', SOURCE)
            f.writestr('settings.json', b'private fixture')
        self.digest = sha256(data.getvalue()).hexdigest()
        project_packages.archive_path(self.app, self.digest).write_bytes(data.getvalue())
        with db.transaction() as conn:
            conn.execute("UPDATE rpa_apps SET script_path=?,script_filename='demo.py',environment_status='ready' WHERE id=7", (str(self.script),))
            conn.execute("UPDATE tasks SET script_path=?,first_environment_ready=1", (str(self.script),))
            conn.execute("UPDATE project_packages SET digest=?", (self.digest,))
            conn.execute("UPDATE task_code_versions SET source=?,path=? WHERE id=1", (SOURCE,str(self.script)))
            conn.execute("UPDATE agent_hosts SET agent_version='0.5.6'")
        self.link = 'reachable'
        self.job = 'remote:1'

    def factory(self, path):
        orig = self.c.factory(path)
        def call(args, message):
            if args[0] == 'environment':
                return CompletedProcess(args, 0, json.dumps([dict(environmentId='test-B', access='full-access',
                                                                   status=self.link)]))
            return orig(args, message)
        return call

    def remote(self):
        self.c.remote(digest=self.digest)
        self.c.result()
        local_dispatch.start_one(self.factory)

    def local(self, single=False):
        self.job = 'local:1'
        with db.transaction() as conn:
            conn.execute('UPDATE tasks SET target_host_id=NULL')
            if single:
                conn.execute('DELETE FROM project_packages')
                conn.execute("UPDATE maintenance_policies SET mode='auto'")
        self.c.enable()
        with db.transaction() as conn:
            snapshot = maintenance.capture_snapshot(conn,28) if single else ''
            conn.execute("""INSERT INTO executions(id,task_id,status,exit_code,started_at,ended_at,created_at,
                result_source,business_outcome,result_code,retryable,error_message,maintenance_snapshot)
                VALUES(1,28,'failed',1,?,?,?,'result_json','failure','PARSE',0,'解析异常',?)""",
                         (self.c.now,self.c.now,self.c.now,snapshot))
            if not single:
                conn.execute("INSERT INTO project_executions VALUES(1,7,'demo.py',?)", (self.digest,))
            local_cases.capture(conn,'local',1,28)
        maintenance.record_failure(1)
        local_dispatch.start_one(self.factory)

    def case(self):
        return self.c.case(self.job)

    def prepare(self, source=FIX, target='test-B', files=None, **extra):
        case = self.case()
        self.assertEqual(case['state'],'analyzing', case['note'])
        self.assertEqual(case['machine'],'t3:test-B')
        binding = json.loads(case['binding'])
        path = linked_t3.folder(binding,case['id'])
        self.assertFalse((path/'settings.json').exists())
        self.assertNotIn('private fixture', self.c.starts[0][1])
        visible = self.c.starts[0][1]
        self.assertNotIn('t3_thread_launch', visible)
        self.assertEqual(len(visible.splitlines()), 3)
        self.assertIn('目录：' + str(self.c.path), visible)
        self.assertNotIn('environmentId', visible)
        route = json.loads((path.parent/'route.json').read_text(encoding='utf8'))
        self.assertEqual(route['environmentId'],'test-B')
        self.assertIn('反向委派',route['message'])
        self.assertFalse((path/'demo.py').exists())
        (self.c.path/'demo.py').write_bytes(source.encode())
        receipt = dict(case=case['id'], baseline=case['baseline'], environmentId=target, department='市场部',
                       projectId='project',threadId='mcp:launch:remote-thread',runId='run:mcp%3Alaunch%3Aremote-run',
                       verified=True,files=['demo.py'] if files is None else files, **extra)
        (path/'decision.json').write_text(json.dumps(receipt), encoding='utf-8')
        local_dispatch.check_threads(factory=self.factory)
        self.assertEqual(self.case()['state'], 'review', self.case()['note'])
        trials.advance()

    def verify(self, kind):
        self.assertEqual(self.case()['state'],'verifying',self.case()['note'])
        self.assertEqual(db.fetch_one('SELECT active_version_id FROM maintenance_policies')['active_version_id'],1)
        self.assertIsNone(local_notice.deliver(self.c.lark))
        with db.connection() as conn:
            self.assertTrue(trials.valid_before_start(conn,kind,2))

    def remote_success(self, day=fixtures.DAY):
        db.execute("""UPDATE remote_runs SET started_at=?,finished_at=?,status='succeeded',exit_code=0 WHERE id=2""",
                   (db.utc_now(),db.utc_now()))
        self.c.result(run=2, outcome_name='success', code='VERIFIED', message=day+' 核验通过')
        trials.advance()

    def use_agent(self):
        self.enterContext(patch.dict('os.environ', SPIDERFLY_T3_ENVIRONMENT_ID='agent:4'))
        self.enterContext(patch.object(linked_t3, 'dispatcher', side_effect=AssertionError('unexpected relay')))
        db.execute("""UPDATE agent_hosts SET agent_version='2.0.1',dispatch_enabled=1,agent_dispatch_enabled=1,
                      interactive_session=1,last_seen_at=? WHERE id=4""", (db.utc_now(),))

    def agent_finish(self, reply, source=None, *, host=4):
        case = self.case()
        self.assertEqual(case['state'], 'analyzing', case['note'])
        self.assertEqual(case['machine'], f't3:agent:{host}')
        self.assertFalse(self.c.starts)
        self.assertIsNone(remote_t3.poll(5 if host == 4 else 4)['dispatch'])
        job = remote_t3.poll(host)['dispatch']
        self.assertEqual(job['case_id'], case['id'])
        self.assertIn('｜评价采集', job['title'])
        self.assertIn('Obsidian', job['prompt'])
        self.assertIn(str(self.c.path), job['prompt'])
        self.assertIn('反向委派', job['prompt'])
        self.assertNotIn('private fixture', job['prompt'])
        ids = dict(request=case['id'], thread_id='thread-B', run_id='run-B')
        remote_t3.report(host, case['id'], dict(ids, event='started', status='running'))
        local_dispatch.check_threads(factory=self.factory)
        self.assertEqual(self.case()['state'], 'analyzing')
        if source:
            (self.c.path / 'demo.py').write_bytes(source.encode())
        event = dict(ids, event='finished', status='completed', assistant_text=reply)
        remote_t3.report(host, case['id'], event)
        remote_t3.report(host, case['id'], event)
        trials.advance()

    def test_agent_uses_existing_grant_and_releases_on_original_host(self):
        self.use_agent()
        self.remote()
        self.agent_finish('已在 A 修改 demo.py。\n已修复', FIX)
        self.verify('remote')
        self.assertEqual(db.fetch_one('SELECT host_id FROM remote_runs WHERE id=2')['host_id'], 4)
        self.remote_success()
        self.assertEqual(self.case()['state'], 'succeeded', self.case()['note'])
        self.assertEqual(db.fetch_one('SELECT active_version_id FROM maintenance_policies')['active_version_id'], 2)
        user = dict(id=self.case()['owner'], role='admin')
        items, unread = local_cases.inbox(user, today_only=False)
        self.assertEqual(unread, 1)
        self.assertEqual(items[0]['trial_run_id'], 2)
        with db.transaction() as conn:
            self.assertEqual(local_cases.mark_notice_read(conn, self.case()['id'], user), 1)
        self.assertEqual(local_notice.deliver(self.c.lark), 'sent')
        self.assertIsNone(local_notice.deliver(self.c.lark))

    def test_agent_and_execution_host_can_differ_without_result_json(self):
        self.use_agent()
        self.enterContext(patch.dict('os.environ', SPIDERFLY_T3_ENVIRONMENT_ID='agent:5'))
        db.execute("""INSERT INTO agent_hosts(id,machine_id,name,public_key,approval_status,created_at,updated_at,
                        agent_version,dispatch_enabled,agent_dispatch_enabled,interactive_session,last_seen_at)
                      VALUES(5,'other','maintenance','test2','approved',?,?,'2.0.1',1,1,1,?)""",
                   (self.c.now, self.c.now, db.utc_now()))
        self.c.remote(digest=self.digest)
        local_dispatch.start_one(self.factory)
        self.agent_finish('已修复', FIX, host=5)
        self.verify('remote')
        self.assertEqual(db.fetch_one('SELECT host_id FROM remote_runs WHERE id=2')['host_id'], 4)

    def test_agent_retry_stays_on_controller_for_local_task(self):
        self.use_agent()
        self.local()
        self.agent_finish('原版可安全重跑')
        self.verify('local')
        self.assertEqual(execution_queue._claim_next_execution(), 2)
        db.execute("UPDATE executions SET started_at=?,ended_at=?,status='success',exit_code=0 WHERE id=2",
                   (db.utc_now(), db.utc_now()))
        trials.advance()
        self.assertEqual(self.case()['state'], 'succeeded', self.case()['note'])
        self.assertEqual(db.fetch_one('SELECT active_version_id FROM maintenance_policies')['active_version_id'], 1)

    def test_agent_offline_waits_without_local_fallback(self):
        self.use_agent()
        db.execute('UPDATE agent_hosts SET last_seen_at=NULL WHERE id=4')
        self.remote()
        self.assertEqual(self.case()['state'], 'queued', self.case()['note'])
        self.assertFalse(self.c.starts)
        db.execute('UPDATE agent_hosts SET last_seen_at=? WHERE id=4', (db.utc_now(),))
        local_dispatch.start_one(self.factory)
        self.agent_finish('无法连接 A\n需人工')
        self.assertEqual(self.case()['state'], 'human')
        self.assertIsNone(db.fetch_one('SELECT id FROM remote_runs WHERE id=2'))

    def test_agent_drawer_and_ambiguous_result_do_not_start_local_t3_or_retry(self):
        self.use_agent()
        client = self.c.drawer()
        current = client.get(self.c.activity_url).json()['maintenance']
        reply = client.post(self.c.setting_url, json=dict(enabled=True, revision=current['revision']))
        self.assertEqual(reply.status_code, 200, reply.text)
        self.remote()
        self.agent_finish('未取得主控项目，无法修复')
        self.assertEqual(self.case()['state'], 'failed')
        self.assertIsNone(db.fetch_one('SELECT id FROM remote_runs WHERE id=2'))

    def test_agent_id_never_resolves_to_another_hosts_name(self):
        self.use_agent()
        db.execute("UPDATE agent_hosts SET name='5' WHERE id=4")
        with patch.dict('os.environ', SPIDERFLY_T3_ENVIRONMENT_ID='agent:5'):
            self.assertFalse(remote_t3.is_target_host_id(4))

    def test_agent_requires_controller_edit_for_repair(self):
        self.use_agent()
        self.remote()
        self.agent_finish('已修复')
        self.assertEqual(self.case()['state'], 'human')
        self.assertIsNone(db.fetch_one('SELECT id FROM remote_runs WHERE id=2'))

    def direct(self, assistant_text=None):
        self.enterContext(patch.dict('os.environ', SPIDERFLY_T3_ENVIRONMENT_ID='local'))
        self.enterContext(patch.object(linked_t3, 'dispatcher', side_effect=AssertionError('unexpected relay')))
        self.enterContext(patch.object(linked_t3, 'require_link', side_effect=AssertionError('unexpected link')))
        def direct_factory(path):
            orig = self.c.factory(path)
            def call(args, stdin):
                res = orig(args, stdin)
                if args[1] == 'show' and assistant_text is not None:
                    doc = json.loads(res.stdout)
                    doc['messages'] = [{'role': 'assistant', 'text': assistant_text}]
                    return CompletedProcess(args, 0, json.dumps(doc), '')
                return res
            return call
        self.factory = direct_factory

    def direct_finish(self, source=FIX):
        case = self.case()
        self.assertEqual(case['state'], 'analyzing', case['note'])
        self.assertEqual(case['machine'], 't3:local')
        self.assertEqual(len(self.c.starts), 1)
        args, prompt = self.c.starts[0]
        self.assertEqual(args[-2], self.c.target)
        self.assertIn('目录：' + str(self.c.path), prompt)
        self.assertNotIn('instructions.md', prompt)
        self.assertNotIn('decision.json', prompt)
        self.assertEqual(len(prompt.splitlines()), 3)
        title = json.loads(case['binding'])['title']
        self.assertTrue(title.startswith('维护 ') and '｜评价采集' in title, title)
        self.assertFalse((self.c.path / '.spiderfly-repairs').exists())
        self.assertFalse((self.c.path / 'work' / ('.spiderfly-' + case['id'])).exists())
        if source is not None:
            (self.c.path / 'demo.py').write_bytes(source.encode())
        local_dispatch.check_threads(factory=self.factory)
        trials.advance()

    def enable_from_drawer(self):
        self.direct()
        client = self.c.drawer()
        current = client.get(self.c.activity_url).json()['maintenance']
        reply = client.post(self.c.setting_url, json=dict(enabled=True, revision=current['revision']))
        self.assertEqual(reply.status_code, 200, reply.text)
        self.c.thread_provider, self.c.thread_model = 'claudeAgent', 'department-model'

    def test_drawer_uses_t3_department_default_for_original_remote_host(self):
        self.enable_from_drawer()
        self.remote()
        args, _ = self.c.starts[0]
        self.assertNotIn('--provider', args)
        self.assertNotIn('--model', args)
        self.direct_finish()
        self.verify('remote')
        actual = json.loads(self.case()['binding'])
        self.assertEqual((actual['provider'], actual['model']), ('claudeAgent', 'department-model'))
        self.assertEqual(db.fetch_one('SELECT host_id FROM remote_runs WHERE id=2')['host_id'], 4)
        saved = json.loads(db.fetch_one('SELECT binding FROM local_t3_grants WHERE task_id=28')['binding'])
        self.assertNotIn('model', saved)

    def test_default_pins_first_thread_model_and_rejects_mid_run_change(self):
        self.enable_from_drawer()
        self.remote()
        self.c.reply = 'waiting'
        local_dispatch.check_threads(factory=self.factory)
        self.assertEqual(json.loads(self.case()['binding'])['model'], 'department-model')
        self.c.reply, self.c.thread_model = 'completed', 'different'
        local_dispatch.check_threads(factory=self.factory)
        self.assertEqual(self.case()['state'], 'uncertain')
        self.assertFalse(db.fetch_all('SELECT * FROM t3_trials'))
        self.assertEqual(len(self.c.starts), 1)

    def test_default_rejects_missing_model_identity(self):
        self.enable_from_drawer()
        self.c.thread_model = ''
        self.remote()
        local_dispatch.check_threads(factory=self.factory)
        self.assertEqual(self.case()['state'], 'uncertain')
        self.assertFalse(db.fetch_all('SELECT * FROM t3_trials'))

    def test_old_grants_keep_their_selection_until_reenabled(self):
        self.direct()
        old = dict(self.c.binding)
        old.pop('model_source', None)
        with db.connection() as conn:
            frozen = linked_t3.freeze(conn, 28, old)
        self.assertFalse(local_dispatch._use_project_default(frozen))
        self.assertEqual((frozen['provider'], frozen['model']), ('codex', 'demo'))

    def test_linked_environment_still_uses_an_explicit_model(self):
        client = self.c.drawer()
        current = client.get(self.c.activity_url).json()['maintenance']
        reply = client.post(self.c.setting_url, json=dict(enabled=True, revision=current['revision']))
        self.assertEqual(reply.status_code, 200, reply.text)
        self.remote()
        self.assertEqual(self.c.starts[0][0][3:7],
                         ['--provider', 'codex', '--model', 'gpt-6.3-astra'])

    def test_source_pc_opens_one_department_thread_for_existing_remote_grant(self):
        self.direct()
        self.remote()
        self.assertEqual(self.c.starts[0][0][3:7], ['--provider', 'codex', '--model', 'demo'])
        self.direct_finish()
        self.verify('remote')
        trial = json.loads(db.fetch_one('SELECT changes FROM t3_trials')['changes'])
        self.assertEqual((trial['projectId'], trial['threadId'], trial['runId']), ('market','one','turn'))
        self.assertEqual(db.fetch_one('SELECT host_id FROM remote_runs WHERE id=2')['host_id'], 4)
        self.assertFalse(db.fetch_all('SELECT * FROM remote_t3_jobs'))
        self.remote_success()
        local_dispatch.start_one(self.factory)
        self.assertEqual(self.case()['state'], 'succeeded')
        self.assertEqual(len(self.c.starts), 1)
        self.assertFalse((db.DATA_DIR / 't3-sources' / self.case()['id']).exists())
        user = {'id': 8, 'role': 'super_admin'}
        items, unread = local_cases.inbox(user)
        self.assertEqual(unread, 1)
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0]['message'].startswith('「维护 ') and items[0]['message'].endswith('｜评价采集」重跑成功了，请查收'), items[0]['message'])
        self.assertEqual((items[0]['trial_kind'], items[0]['trial_run_id']), ('remote', 2))
        with db.transaction() as conn:
            self.assertEqual(local_cases.mark_notice_read(conn, items[0]['id'], user), 1)
        items_after, unread_after = local_cases.inbox(user)
        self.assertEqual(unread_after, 0)
        self.assertIsNotNone(items_after[0]['read_at'])
        # Yesterday's finished maintenance is excluded from today-only inbox.
        db.execute("UPDATE local_t3_runs SET finished='2020-01-01T00:00:00+00:00' WHERE case_id=?", (items[0]['id'],))
        self.assertEqual(local_cases.inbox(user), ([], 0))

    def test_source_pc_resolves_other_department_and_nested_project(self):
        self.direct()
        project = self.c.path.parents[2]/'运营部'/'平台'/'站点'/'月报'
        project.parent.mkdir(parents=True)
        self.c.path.rename(project)
        self.c.path = project
        self.c.target = 'operations'
        db.execute("UPDATE tasks SET description=? WHERE id=28", ('项目目录：' + str(project),))
        self.local()
        self.assertEqual(json.loads(self.case()['binding'])['department'], '运营部')
        self.direct_finish()
        self.verify('local')

    def test_source_pc_refuses_replaced_department(self):
        self.direct()
        self.c.target = 'unrelated'
        self.remote()
        self.assertFalse(self.c.starts)
        self.assertEqual(self.case()['state'], 'human')
        self.assertFalse((self.c.path/'.spiderfly-repairs').exists())

    def test_direct_allows_free_edits_no_result_json_and_cleans_work_temp(self):
        self.direct()
        work = self.c.path / 'work'
        work.mkdir()
        (work / 'preexisting.txt').write_bytes(b'keep-me')
        self.local()
        case = self.case()
        # Simulate AI writing temp files in work/ and adding imports + try/except in Python
        (work / 'tmp_build').mkdir()
        (work / 'tmp_build' / 'pkg.zip').write_bytes(b'zip')
        free_fix = 'import os\ndef load():\n    try:\n        return int(os.environ.get("X", "12"))\n    except ValueError:\n        return 12\nprint(load())\n'
        self.direct_finish(free_fix)
        self.verify('local')
        self.assertEqual(execution_queue._claim_next_execution(), 2)
        # Succeed with exit_code=0 and NO result.json at all!
        db.execute("UPDATE executions SET started_at=?,ended_at=?,status='success',exit_code=0 WHERE id=2",
                   (db.utc_now(), db.utc_now()))
        trials.advance()
        self.assertEqual(self.case()['state'], 'succeeded', self.case()['note'])
        self.assertEqual(db.fetch_one('SELECT active_version_id FROM maintenance_policies')['active_version_id'], 2)
        self.assertTrue((work / 'preexisting.txt').exists())
        self.assertFalse((work / 'tmp_build').exists())
        self.assertFalse((db.DATA_DIR / 't3-sources' / case['id']).exists())

    def test_direct_js_allows_catch_and_imports(self):
        if not shutil.which('node'):
            self.skipTest('Node.js required for JavaScript syntax validation')
        module = self._js_project()
        self.direct()
        self.remote()
        module.write_bytes(b'import fs from "node:fs";\nexport function load(){try{return 12;}catch(e){return 0;}}\n')
        self.direct_finish(source=None)
        self.verify('remote')
        db.execute("UPDATE remote_runs SET started_at=?,finished_at=?,status='succeeded',exit_code=0 WHERE id=2",
                   (db.utc_now(), db.utc_now()))
        trials.advance()
        self.assertEqual(self.case()['state'], 'succeeded', self.case()['note'])
        self.assertEqual(db.fetch_one('SELECT active_version_id FROM maintenance_policies')['active_version_id'], 2)

    def test_direct_transient_retry_and_manual_stop(self):
        self.direct(assistant_text='已排查为临时网络抖动，无需改代码，可直接重跑。')
        self.remote()
        self.direct_finish(source=None)
        self.verify('remote')
        db.execute("UPDATE remote_runs SET started_at=?,finished_at=?,status='succeeded',exit_code=0 WHERE id=2",
                   (db.utc_now(), db.utc_now()))
        trials.advance()
        self.assertEqual(self.case()['state'], 'succeeded', self.case()['note'])
        self.assertEqual(len(db.fetch_all('SELECT * FROM task_code_versions')), 1)

    def test_direct_manual_reply_without_edits_stops_cleanly(self):
        self.direct(assistant_text='当前需要人工扫码重新登录，已停止等待。')
        self.remote()
        self.direct_finish(source=None)
        self.assertEqual(self.case()['state'], 'human')
        self.assertFalse(db.fetch_all('SELECT * FROM t3_trials'))

    def test_direct_recognizes_already_completed_newer_run(self):
        self.direct()
        work = self.c.path / 'work'
        work.mkdir()
        self.local()
        (work / 'temp.log').write_bytes(b'tmp')
        db.execute("""INSERT INTO executions(id,task_id,status,exit_code,started_at,ended_at,created_at)
                      VALUES(2,28,'success',0,?,?,?)""", (db.utc_now(), db.utc_now(), db.utc_now()))
        local_dispatch.check_threads(factory=self.factory)
        self.assertEqual(self.case()['state'], 'succeeded', self.case()['note'])
        self.assertFalse(db.fetch_all('SELECT * FROM t3_trials'))
        self.assertFalse((work / 'temp.log').exists())

    def test_direct_allows_already_published_version_then_runs_once(self):
        self.direct()
        self.local()
        data = io.BytesIO()
        with ZipFile(data, 'w') as z:
            z.writestr('demo.py', FIX)
        new_digest = sha256(data.getvalue()).hexdigest()
        project_packages.archive_path(self.app, new_digest).write_bytes(data.getvalue())
        new_script = self.app / 'demo_v2.py'
        new_script.write_bytes(FIX.encode())
        with db.transaction() as conn:
            conn.execute("""INSERT INTO task_code_versions VALUES(2,28,2,?,'',?,?,1,'project_upload',?)""",
                         (FIX, new_digest, str(new_script), db.utc_now()))
            conn.execute("UPDATE project_packages SET digest=?", (new_digest,))
            conn.execute("UPDATE rpa_apps SET script_path=? WHERE id=7", (str(new_script),))
            conn.execute("UPDATE tasks SET script_path=?,version=version+1 WHERE id=28", (str(new_script),))
            conn.execute("UPDATE maintenance_policies SET active_version_id=2 WHERE task_id=28")
        local_dispatch.check_threads(factory=self.factory)
        trials.advance()
        self.assertEqual(self.case()['state'], 'verifying', self.case()['note'])
        self.assertEqual(execution_queue._claim_next_execution(), 2)
        db.execute("UPDATE executions SET started_at=?,ended_at=?,status='success',exit_code=0 WHERE id=2",
                   (db.utc_now(), db.utc_now()))
        trials.advance()
        self.assertEqual(self.case()['state'], 'succeeded', self.case()['note'])
        self.assertEqual(len(db.fetch_all('SELECT * FROM task_code_versions')), 2)

    def test_changelog_uses_one_business_day_and_preserves_existing_line_endings(self):
        self.direct()
        self.remote()
        case = dict(self.case(), task_id=28, batch='2026-12-30')
        history = self.c.path/'docs'/'CHANGELOG.md'
        history.parent.mkdir()
        previous = b'# History\r\n\r\n'
        history.write_bytes(previous)
        trial = dict(changes=json.dumps(dict(files=['demo.py'])), kind='remote', run=2, digest=self.digest)
        project_finish.complete(case, trial, '2026-12-30 六店核验 370 条，新增 2 条', '已启用 V2')
        content = history.read_bytes()
        self.assertTrue(content.startswith(previous + b'## '))
        self.assertNotIn(b'\n', content.replace(b'\r\n', b''))
        line, = (s for s in content.decode().splitlines() if '六店核验' in s)
        self.assertEqual(line, '- 业务日期 2026-12-30，六店核验 370 条，新增 2 条。')

    def test_remote_uses_approved_package_not_grant_or_other_host_and_notifies_once(self):
        (self.c.path/'other.py').write_bytes(b'new unrelated code')
        self.remote()
        self.prepare()
        self.verify('remote')
        run = db.fetch_one('SELECT * FROM remote_runs WHERE id=2')
        self.assertEqual(run['host_id'],4)
        self.assertNotEqual(run['project_digest'],self.digest)
        self.assertFalse(db.fetch_all('SELECT * FROM remote_t3_jobs'))
        self.assertFalse(db.fetch_all('SELECT * FROM executions'))
        with ZipFile(project_packages.archive_path(self.app,run['project_digest'])) as z:
            self.assertEqual(z.read('settings.json'),b'private fixture')
            self.assertEqual(z.read('demo.py'),FIX.encode())
        trials.advance()
        self.remote_success()
        trials.advance()
        self.assertEqual(self.case()['state'],'succeeded',self.case()['note'])
        self.assertEqual(db.fetch_one('SELECT digest FROM project_packages')['digest'],run['project_digest'])
        self.assertEqual(db.fetch_one('SELECT active_version_id FROM maintenance_policies')['active_version_id'],2)
        self.assertEqual(db.fetch_one('SELECT status FROM remote_runs WHERE id=1')['status'], 'failed')
        self.assertEqual(local_notice.deliver(self.c.lark), 'sent')
        self.assertIsNone(local_notice.deliver(self.c.lark))
        with db.connection() as conn:
            setting = local_admin.setting(conn, 28)
            self.assertEqual(setting['trial_label'],'维护成功')
            self.assertIn('已启用 V2',setting['hint'])
            self.assertIn('飞书已送达',setting['hint'])
        self.assertEqual(len(self.c.sent),1)
        self.assertIn('V2',str(self.c.sent))
        self.c.remote(run=3,digest=run['project_digest'])
        self.assertEqual(json.loads(self.c.case('remote:3')['binding'])['baseline'], run['project_digest'])

    def test_visible_debug_format_follows_manual_button(self):
        binding = {'task': {'path':'D:/project'}}
        prefix = '按 AGENTS.md 修复异常，验证前不发业务通知，通过后发布并补发通知。\n目录：D:/project\n'
        self.assertEqual(linked_t3.prompt(binding, {}, {'异常':'第一行\n第二行','日志摘录':'omit'}),
                         prefix + '异常：第一行 第二行')
        self.assertEqual(linked_t3.prompt(binding, {}, {'日志摘录':'第一行\n第二行'}),
                         prefix + '日志：\n第一行\n第二行')

    def test_drift_elsewhere_in_same_file_not_bundled(self):
        other = '# A 上尚未发布的修改\n'
        (self.c.path/'demo.py').write_bytes((SOURCE+other).encode())
        self.remote()
        self.prepare(FIX+other)
        self.verify('remote')
        self.assertEqual((self.c.path/'demo.py').read_bytes(), (FIX+other).encode())
        candidate = db.fetch_one('SELECT source FROM task_code_versions WHERE id=2')
        self.assertEqual(candidate['source'], FIX)

    def test_edit_during_trial_blocks_publication(self):
        self.remote()
        self.prepare()
        self.verify('remote')
        (self.c.path/'demo.py').write_bytes((FIX+'# newer').encode())
        self.remote_success()
        self.assertEqual(self.case()['state'], 'human')
        self.assertFalse(db.fetch_all("SELECT * FROM repair_notices WHERE event='succeeded'"))

    def local_verified(self, single=False):
        self.local(single)
        self.prepare()
        self.verify('local')
        self.assertEqual(execution_queue._claim_next_execution(),2)
        db.execute("""UPDATE executions SET started_at=?,ended_at=?,status='success',exit_code=0,
                   business_outcome='success',result_source='result_json',result_code='VERIFIED' WHERE id=2""",
                   (db.utc_now(),db.utc_now()))
        trials.advance()
        self.assertEqual(self.case()['state'],'succeeded',self.case()['note'])
        self.assertEqual(db.fetch_one('SELECT active_version_id FROM maintenance_policies')['active_version_id'],2)
        self.assertEqual(self.script.read_bytes(),SOURCE.encode())
        self.assertFalse(db.fetch_all('SELECT * FROM remote_runs'))

    def test_local_package(self):
        self.local_verified()

    def test_local_script(self):
        self.local_verified(True)

    def test_pause_cancels_queued_local_candidate(self):
        self.local()
        self.prepare()
        self.verify('local')
        local_admin.pause(28)
        self.assertIsNone(execution_queue._claim_next_execution())
        trials.advance()
        self.assertEqual(db.fetch_one('SELECT status FROM executions WHERE id=2')['status'],'cancelled')
        self.assertEqual(self.case()['state'],'human')

    def test_overlap_preserves_pending_user_edit(self):
        (self.c.path/'demo.py').write_text(SOURCE.replace('11','10'),encoding='utf8')
        self.remote()
        self.prepare()
        self.assertEqual(self.case()['state'],'human')
        self.assertIn('重叠',self.case()['note'])
        self.assertFalse(db.fetch_all('SELECT * FROM t3_trials'))

    def test_offline_does_not_fallback_to_host(self):
        self.link='unreachable'
        self.remote()
        self.assertFalse(self.c.starts)
        self.assertEqual(self.case()['state'],'human')
        self.assertIn('离线',self.case()['note'])

    def test_wrong_environment_no_trial(self):
        self.remote()
        self.prepare(target='other')
        self.assertEqual(self.case()['state'],'human')
        self.assertFalse(db.fetch_all('SELECT * FROM t3_trials'))

    def test_deleted_validation_refused(self):
        self.remote()
        self.prepare('print(12)')
        self.assertEqual(self.case()['state'],'human')
        self.assertFalse(db.fetch_all('SELECT * FROM t3_trials'))

    def test_different_day_does_not_promote(self):
        self.remote()
        self.prepare()
        self.verify('remote')
        self.remote_success('2026-12-29')
        self.assertEqual(self.case()['state'],'human')
        self.assertEqual(db.fetch_one('SELECT digest FROM project_packages')['digest'],self.digest)

    def test_version_change_blocks_late_success(self):
        self.remote()
        self.prepare()
        self.verify('remote')
        db.execute('UPDATE tasks SET version=version+1')
        self.remote_success()
        self.assertEqual(self.case()['state'],'human')
        self.assertFalse(db.fetch_all("SELECT * FROM repair_notices WHERE event='succeeded'"))

    def test_disabled_task_never_stages_or_dispatches(self):
        local_admin.pause(28)
        self.c.remote(digest=self.digest)
        local_dispatch.start_one(self.factory)
        trials.advance()
        self.assertFalse(self.c.starts)
        self.assertFalse(db.fetch_all('SELECT * FROM local_t3_runs'))
        self.assertFalse(db.fetch_all('SELECT * FROM t3_trials'))
        self.assertFalse(db.fetch_all('SELECT * FROM repair_notices'))
        self.assertFalse((self.c.path/'.spiderfly-repairs').exists())
        self.assertFalse((self.c.path/'work').exists())

    def test_real_local_trial_runs_the_exact_zip_and_enabled_version(self):
        root = db.DATA_DIR
        self.enterContext(patch.object(config, 'RPA_APPS_DIR', db.RPA_APPS_DIR))
        self.enterContext(patch.object(execution_results, 'EXECUTIONS_DIR', root/'executions'))
        self.enterContext(patch.multiple(runner, RPA_APPS_DIR=db.RPA_APPS_DIR,
            RPA_ENVS_DIR=Path(sys.executable).resolve().parent, WORK_DIR=root/'work'))
        self.enterContext(patch.object(execution_queue, 'managed_runtime_paths',
                                      return_value=(self.script,sys.executable)))
        entry = ('import json,os\nfrom pathlib import Path\nfrom helper import load\n'
                 'n = load()\nassert n == 12\n'
                 'Path(os.environ["SPIDERFLY_RESULT_FILE"]).write_text(json.dumps(dict('
                 'schema_version=1,outcome="success",code="VERIFIED",message=str(n),retryable=False)))\n')
        self.script.write_bytes(entry.encode())
        data = io.BytesIO()
        with ZipFile(data, 'w') as project:
            project.writestr('demo.py',entry)
            project.writestr('helper.py',SOURCE)
        self.digest = sha256(data.getvalue()).hexdigest()
        project_packages.archive_path(self.app,self.digest).write_bytes(data.getvalue())
        db.execute("UPDATE task_code_versions SET source=?", (entry,))
        db.execute("UPDATE project_packages SET digest=?", (self.digest,))
        (self.c.path/'demo.py').write_bytes(entry.encode())
        (self.c.path/'helper.py').write_bytes(SOURCE.encode())
        self.local()
        (self.c.path/'helper.py').write_bytes(FIX.encode())
        self.prepare(entry, files=['helper.py'])
        self.verify('local')
        self.assertEqual(execution_queue._claim_next_execution(),2)
        asyncio.run(runner.run_execution(2))
        row = db.fetch_one('SELECT status,result_message,error_message FROM executions WHERE id=2')
        self.assertEqual((row['status'],row['result_message']),('success','12'),row)
        trials.advance()
        self.assertEqual(self.case()['state'],'succeeded',self.case()['note'])
        actual = db.fetch_one('SELECT digest FROM project_executions WHERE execution_id=2')['digest']
        self.assertEqual(actual,db.fetch_one('SELECT digest FROM project_packages')['digest'])
        self.assertNotEqual(actual,self.digest)

    def test_no_code_remote_runs_approved_once_without_publishing(self):
        self.remote()
        self.prepare(SOURCE, files=[], action='retry')
        self.verify('remote')
        trial = db.fetch_one('SELECT * FROM t3_trials')
        self.assertEqual(trial['digest'], self.digest)
        self.assertEqual(trial['version_id'], 1)
        self.remote_success()
        self.assertEqual(self.case()['state'], 'succeeded', self.case()['note'])
        self.assertIsNone(self.case()['published'])
        self.assertEqual(len(db.fetch_all('SELECT * FROM task_code_versions')), 1)
        self.assertFalse(db.fetch_all("SELECT * FROM audit_logs WHERE action='t3_activate'"))
        with db.connection() as conn:
            self.assertIn('沿用 V1',local_admin.setting(conn,28)['hint'])
        self.assertEqual(local_notice.deliver(self.c.lark), 'sent')
        self.assertIn('原版补跑', str(self.c.sent))

    def test_no_code_local_script_keeps_active_version(self):
        self.local(single=True)
        self.prepare(SOURCE, files=[], action='retry')
        self.verify('local')
        self.assertEqual(execution_queue._claim_next_execution(), 2)
        db.execute("""UPDATE executions SET started_at=?,ended_at=?,status='success',exit_code=0,
                   business_outcome='success',result_source='result_json',result_code='VERIFIED' WHERE id=2""",
                   (db.utc_now(),db.utc_now()))
        trials.advance()
        self.assertEqual(self.case()['state'],'succeeded',self.case()['note'])
        self.assertEqual(len(db.fetch_all('SELECT * FROM task_code_versions')),1)

    def test_no_silent_replay_for_empty_change(self):
        self.remote()
        self.prepare(SOURCE, files=[])
        self.assertEqual(self.case()['state'],'human')
        self.assertFalse(db.fetch_all('SELECT * FROM t3_trials'))

    def test_retry_may_not_include_edits(self):
        self.remote()
        self.prepare(FIX, files=[], action='retry')
        self.assertEqual(self.case()['state'],'human')
        self.assertFalse(db.fetch_all('SELECT * FROM t3_trials'))

    @staticmethod
    def js(old='11'):
        return ('export function load(){return ' + old + ';}\n').encode()

    def _js_project(self):
        data = io.BytesIO()
        with ZipFile(data, 'w') as z:
            z.writestr('demo.py', SOURCE)
            z.writestr('module.mjs', self.js())
            z.writestr('other.txt', b'preserved')
        self.digest = sha256(data.getvalue()).hexdigest()
        project_packages.archive_path(self.app, self.digest).write_bytes(data.getvalue())
        db.execute('UPDATE project_packages SET digest=?', (self.digest,))
        code = self.c.path/'code'
        code.mkdir()
        (code/'module.mjs').write_bytes(self.js())
        return code/'module.mjs'

    def test_js_only_preserves_bundle_writes_changelog_and_keeps_work(self):
        if not shutil.which('node'):
            self.skipTest('Node.js required for JavaScript syntax validation')
        module = self._js_project()
        self.remote()
        work = self.c.path/'work'
        (work/'keep').write_bytes(b'untouched')
        scratch = work/('.spiderfly-' + self.case()['id'])
        (scratch/'nested').mkdir()
        (scratch/'nested'/'mine').write_bytes(b'temporary')
        module.write_bytes(self.js('12'))
        self.prepare(SOURCE, files=['code/module.mjs'])
        self.verify('remote')
        self.assertTrue(scratch.exists())
        self.assertFalse((self.c.path/'docs').exists())
        self.remote_success()
        self.assertEqual(self.case()['state'], 'succeeded', self.case()['note'])
        self.assertEqual((scratch/'nested'/'mine').read_bytes(), b'temporary')
        self.assertEqual((work/'keep').read_bytes(), b'untouched')
        self.assertFalse((self.c.path/'.spiderfly-repairs'/'route.json').exists())
        docs = self.c.path/'docs'/'CHANGELOG.md'
        self.assertIn('code/module.mjs', docs.read_text(encoding='utf-8'))
        self.assertIn('已启用 V2', docs.read_text(encoding='utf-8'))
        with ZipFile(project_packages.archive_path(self.app,self.case()['tested'])) as z:
            self.assertEqual(z.read('demo.py'),SOURCE.encode())
            self.assertEqual(z.read('module.mjs'),self.js('12'))
            self.assertEqual(z.read('other.txt'),b'preserved')

    def test_js_validation_does_not_execute_changed_code(self):
        with self.assertRaises(linked_t3.Manual):
            repair_sources._validate(self.js(),self.js('('),'module.mjs')
        with self.assertRaises(linked_t3.Manual):
            repair_sources._validate(self.js(),b'import "newmodule";\n'+self.js(),'module.mjs')
        with self.assertRaises(linked_t3.Manual):
            repair_sources._validate(b'throw Error("oops");\n'+self.js(),self.js(),'module.mjs')

    def test_post_publish_failure_reports_real_version_no_false_green(self):
        self.remote()
        self.prepare()
        self.verify('remote')
        (self.c.path/'docs').write_bytes(b'do not replace')
        self.remote_success()
        self.assertEqual(self.case()['state'],'human')
        self.assertIn('已启用 V2',self.case()['note'])
        self.assertEqual(db.fetch_one('SELECT active_version_id FROM maintenance_policies')['active_version_id'],2)
        self.assertFalse(db.fetch_all("SELECT * FROM repair_notices WHERE event='succeeded'"))
        self.assertEqual((self.c.path/'docs').read_bytes(),b'do not replace')

    def test_failed_trial_never_loops(self):
        self.remote()
        self.prepare()
        self.verify('remote')
        with db.transaction() as conn:
            conn.execute("UPDATE remote_runs SET status='failed',exit_code=1,started_at=?,finished_at=? WHERE id=2",
                         (db.utc_now(),db.utc_now()))
            remote_maintenance.enqueue_failure(conn,dict(conn.execute('SELECT * FROM remote_runs WHERE id=2').fetchone()))
        trials.advance()
        self.assertEqual(self.case()['state'],'failed')
        self.assertFalse(db.fetch_all('SELECT * FROM remote_maintenance_jobs'))
        self.assertEqual(len(db.fetch_all("SELECT * FROM repair_cases")),1)
        self.assertEqual(db.fetch_one('SELECT digest FROM project_packages')['digest'],self.digest)
