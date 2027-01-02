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
from app.repairs import project_finish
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

    def local(self, single=False, *, dispatch=True, structured=True):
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
                VALUES(1,28,'failed',1,?,?,?,?,?,?,0,'解析异常',?)""",
                         (self.c.now,self.c.now,self.c.now, 'result_json' if structured else 'legacy',
                          'failure' if structured else '', 'PARSE' if structured else '', snapshot))
            if not single:
                conn.execute("INSERT INTO project_executions VALUES(1,7,'demo.py',?)", (self.digest,))
            local_cases.capture(conn,'local',1,28)
        maintenance.record_failure(1)
        if dispatch:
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
        self.assertEqual(len(visible.split('\n\n---\n\n')[1].splitlines()), 2)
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

    def local_success(self, run=2):
        db.execute("""UPDATE executions SET started_at=?,ended_at=?,status='success',exit_code=0,
                   business_outcome='success',result_source='result_json',result_code='VERIFIED' WHERE id=?""",
                   (db.utc_now(),db.utc_now(),run))
        trials.advance()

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
        rule, details = prompt.split('\n\n---\n\n', 1)
        self.assertEqual(len(details.splitlines()), 2)
        scratch = f"测试临时文件只能写入 work/.spiderfly-{case['id']}/，不要清空 work 或创建链接。"
        self.assertTrue(rule.endswith(scratch))
        rule = rule.removesuffix(scratch)
        if json.loads(case['binding']).get('manual_resume'):
            self.assertEqual(rule, '按 AGENTS.md 核对 V1 能否补跑 #1，不要自行执行。末行写「可安全重跑」或「需人工」。')
        else:
            self.assertEqual(rule, '按 AGENTS.md 修复异常，只做离线验证。重跑、发版和通知交给 SpiderFly。')
        title = json.loads(case['binding'])['title']
        self.assertTrue(title.startswith('维护 ') and '｜评价采集' in title, title)
        self.assertFalse((self.c.path / '.spiderfly-repairs').exists())
        self.assertFalse((self.c.path / 'work' / ('.spiderfly-' + case['id'])).exists())
        if source is not None:
            (self.c.path / 'demo.py').write_bytes(source.encode())
        local_dispatch.check_threads(factory=self.factory)
        trials.advance()

    def test_refresh_department_checks_current_project_before_rebinding(self):
        self.direct()
        original = dict(db.fetch_one('SELECT * FROM local_t3_grants WHERE task_id=28'))
        self.c.target = 'new-market'
        with self.assertRaises(ValueError):
            local_admin.refresh_department([28], 'other', self.factory)
        self.assertEqual(dict(db.fetch_one('SELECT * FROM local_t3_grants WHERE task_id=28')), original)
        local_admin.refresh_department([28], 'new-market', self.factory)
        updated = db.fetch_one('SELECT * FROM local_t3_grants WHERE task_id=28')
        self.assertEqual(updated['generation'], original['generation'])
        self.assertEqual(json.loads(updated['binding']), dict(json.loads(original['binding']), workspace='new-market'))
        self.remote()
        self.direct_finish()
        self.verify('remote')

    def test_shared_department_keeps_original_remote_ego_host(self):
        self.direct()
        self.enterContext(patch.dict('os.environ', SPIDERFLY_T3_ENVIRONMENT_ID='agent:4'))
        self.c.remote(digest=self.digest)
        local_dispatch.start_one(self.factory)
        self.direct_finish()
        self.verify('remote')
        self.assertEqual(db.fetch_one('SELECT host_id FROM remote_runs WHERE id=2')['host_id'], 4)
        self.assertFalse(db.fetch_one('SELECT * FROM remote_t3_jobs'))
        self.remote_success()
        self.assertEqual(self.case()['state'], 'succeeded')

    def stopped_before_dispatch(self, reply='已核对当前版。\n可安全重跑'):
        self.direct(assistant_text=reply)
        self.local(dispatch=False)
        with db.transaction() as conn:
            conn.execute("UPDATE repair_cases SET state='human' WHERE job='local:1'")
            conn.execute("UPDATE project_executions SET digest=? WHERE execution_id=1", ('a'*64,))
            conn.execute("UPDATE tasks SET version=version+1 WHERE id=28")
            conn.execute("""INSERT INTO executions(id,task_id,status,created_at,ended_at)
                            VALUES(2,28,'cancelled',?,?)""", (self.c.now, self.c.now))
            conn.execute("""INSERT INTO execution_settlements(execution_id,job_name,cleanup_confirmed,created_at,updated_at)
                            VALUES(2,'cancelled',1,?,?)""", (self.c.now, self.c.now))

    def test_resume_current_version_after_cancel_preserves_history(self):
        self.stopped_before_dispatch()
        local_admin.resume_local(1, 2, 1)
        with self.assertRaises(ValueError):
            local_admin.resume_local(1, 2, 1)
        local_dispatch.start_one(self.factory)
        self.direct_finish(source=None)
        self.assertEqual(self.case()['state'], 'verifying', self.case()['note'])
        self.assertEqual(execution_queue._claim_next_execution(), 3)
        self.local_success(3)
        self.assertEqual(self.case()['state'], 'succeeded', self.case()['note'])
        self.assertEqual(db.fetch_one('SELECT status FROM executions WHERE id=1')['status'], 'failed')
        self.assertEqual(db.fetch_one('SELECT status FROM executions WHERE id=2')['status'], 'cancelled')
        self.assertEqual(db.fetch_one('SELECT digest FROM project_executions WHERE execution_id=3')['digest'], self.digest)
        self.assertEqual(local_notice.deliver(self.c.lark), 'sent')
        self.assertIsNone(local_notice.deliver(self.c.lark))

    def test_resume_guards_latest_success_version_and_cleanup(self):
        self.stopped_before_dispatch()
        for latest, version in ((1, 1), (2, 2)):
            with self.assertRaises(ValueError):
                local_admin.resume_local(1, latest, version)
        db.execute('UPDATE execution_settlements SET cleanup_confirmed=0')
        with self.assertRaises(ValueError):
            local_admin.resume_local(1, 2, 1)
        db.execute('UPDATE execution_settlements SET cleanup_confirmed=1')
        db.execute("UPDATE executions SET status='success' WHERE id=2")
        with self.assertRaises(ValueError):
            local_admin.resume_local(1, 2, 1)
        self.assertEqual(self.case()['state'], 'human')

    def test_resume_requires_clear_conclusion(self):
        self.stopped_before_dispatch(reply='需人工')
        local_admin.resume_local(1, 2, 1)
        local_dispatch.start_one(self.factory)
        local_dispatch.check_threads(factory=self.factory)
        trials.advance()
        self.assertEqual(self.case()['state'], 'human')
        self.assertFalse(db.fetch_one('SELECT * FROM executions WHERE id=3'))

    def enable_from_drawer(self):
        self.direct()
        client = self.c.drawer()
        current = client.get(self.c.activity_url).json()['maintenance']
        reply = client.post(self.c.setting_url, json=dict(enabled=True, revision=current['revision']))
        self.assertEqual(reply.status_code, 200, reply.text)
        self.c.thread_provider, self.c.thread_model = 'claudeAgent', 'department-model'
        return client

    def test_direct_without_cli_keeps_inbox_and_can_reenable_without_pending_cards(self):
        self.direct()
        client = self.c.drawer(mock_lark=False)

        def toggle(enabled):
            current = client.get(self.c.activity_url).json()['maintenance']
            reply = client.post(self.c.setting_url, json=dict(enabled=enabled, revision=current['revision']))
            self.assertEqual(reply.status_code, 200, reply.text)
            self.assertEqual(reply.json()['enabled'], enabled)
            return reply.json()

        with (patch.dict('os.environ', APPDATA=str(db.DATA_DIR)),
              patch.object(local_notice.shutil, 'which', return_value=None),
              patch.object(local_notice.subprocess, 'run') as spawn):
            self.assertIn('仅站内提醒', toggle(True)['hint'])
            self.remote()
            self.assertEqual(json.loads(self.case()['binding'])['account'], '')
            self.c.reply = 'waiting'
            local_dispatch.check_threads(factory=self.factory)
            self.assertEqual(self.case()['state'], 'uncertain')
            self.assertFalse(db.fetch_all('SELECT * FROM repair_notices'))
            self.c.reply = 'completed'
            local_dispatch.check_threads(factory=self.factory)
            trials.advance()
            self.verify('remote')
            self.remote_success()
            self.assertEqual(self.case()['state'], 'succeeded', self.case()['note'])
            self.assertIsNone(local_notice.deliver())
            self.assertFalse(db.fetch_all('SELECT * FROM repair_notices'))
            items, unread = local_cases.inbox(self.c.actor)
            self.assertEqual((unread, items[0]['status'], items[0]['trial_run_id']), (1, 'succeeded', 2))
            toggle(False)
            toggle(True)
            spawn.assert_not_called()

        # Logging in alone cannot redirect old cards or silently bind a shared computer.
        with patch.object(local_notice, 'cli', side_effect=self.c.lark) as cli:
            self.c.account = 'ou_later'
            self.assertIsNone(local_notice.deliver())
            cli.assert_not_called()
            toggle(False)
            toggle(True)
        grant = json.loads(db.fetch_one('SELECT binding FROM local_t3_grants')['binding'])
        self.assertEqual(grant['account'], local_notice.account(self.c.lark)[0])
        self.assertEqual(json.loads(self.case()['binding'])['account'], '')
        self.assertFalse(self.c.sent)

    def test_direct_unbound_failure_stays_in_inbox_after_cli_login(self):
        self.direct()
        with patch.object(local_notice, 'cli_binary', return_value=None):
            binding = local_admin.prepare(28, factory=self.factory, from_drawer=True)
        self.assertEqual(binding['account'], '')
        local_admin.enable(28, binding)
        self.remote()
        self.c.reply = 'failed'
        local_dispatch.check_threads(factory=self.factory)
        self.assertEqual(self.case()['state'], 'failed')
        self.assertFalse(db.fetch_all('SELECT * FROM repair_notices'))
        self.assertIsNone(local_notice.deliver(self.c.lark))
        items, unread = local_cases.inbox(dict(role='user', id=8))
        self.assertEqual((unread, items[0]['status']), (1, 'failed'))
        self.assertFalse(self.c.sent)

    def test_direct_stage_times_are_measured_and_only_visible_to_admins(self):
        client = self.enable_from_drawer()
        self.c.remote(digest=self.digest)
        self.c.result()
        url = '/api/local-t3/maintenance/remote/1'
        self.assertNotIn('timings', client.get(url).json()['repair'])
        with self.c.elapsed(4):
            local_dispatch.start_one(self.factory)
        with self.c.elapsed(31):
            self.direct_finish(source=None)
        with self.c.elapsed(48):
            self.remote_success()
        timings = [{'label':'排队', 'seconds':4}, {'label':'排错', 'seconds':27}, {'label':'重跑', 'seconds':17}]
        self.assertEqual(client.get(url).json()['repair']['timings'], timings)
        self.assertEqual(client.get(self.c.activity_url).json()['failure']['local_repair']['timings'], timings)
        self.c.actor['role'] = 'user'
        self.assertEqual(client.get(url).json()['repair'], {'label':'维护成功'})
        self.assertEqual(client.get(self.c.activity_url).json()['failure']['local_repair'], {'label':'维护成功'})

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

    def test_direct_legacy_exit_code_and_only_own_scratch_is_cleaned(self):
        self.direct()
        work = self.c.path / 'work'
        work.mkdir()
        (work / 'preexisting.txt').write_bytes(b'keep-me')
        self.local(structured=False)
        case = self.case()
        # Another process creates a top-level directory during maintenance.
        (work / 'tmp_build').mkdir()
        (work / 'tmp_build' / 'pkg.zip').write_bytes(b'zip')
        free_fix = 'import os\ndef load():\n    try:\n        return int(os.environ.get("X", "12"))\n    except ValueError:\n        return 12\nprint(load())\n'
        self.direct_finish(free_fix)
        self.verify('local')
        scratch = work / ('.spiderfly-' + case['id'])
        (scratch/'build').mkdir(parents=True)
        (scratch/'build'/'test.py').write_bytes(b'temporary')
        self.assertEqual(execution_queue._claim_next_execution(), 2)
        # Succeed with exit_code=0 and NO result.json at all!
        db.execute("UPDATE executions SET started_at=?,ended_at=?,status='success',exit_code=0 WHERE id=2",
                   (db.utc_now(), db.utc_now()))
        trials.advance()
        self.assertEqual(self.case()['state'], 'succeeded', self.case()['note'])
        self.assertEqual(db.fetch_one('SELECT active_version_id FROM maintenance_policies')['active_version_id'], 2)
        self.assertTrue((work / 'preexisting.txt').exists())
        self.assertEqual((work / 'tmp_build' / 'pkg.zip').read_bytes(), b'zip')
        self.assertFalse(scratch.exists())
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
        self.remote_success()
        self.assertEqual(self.case()['state'], 'succeeded', self.case()['note'])
        self.assertEqual(db.fetch_one('SELECT active_version_id FROM maintenance_policies')['active_version_id'], 2)

    def test_direct_transient_retry_and_manual_stop(self):
        self.direct(assistant_text='并非无法修复。已确认无需人工处理，可原版重跑。')
        self.remote()
        self.direct_finish(source=None)
        self.verify('remote')
        self.remote_success()
        self.assertEqual(self.case()['state'], 'succeeded', self.case()['note'])
        self.assertEqual(len(db.fetch_all('SELECT * FROM task_code_versions')), 1)

    def test_direct_manual_reply_without_edits_stops_cleanly(self):
        self.direct(assistant_text='当前需要人工扫码重新登录，已停止等待。')
        self.remote()
        self.direct_finish(source=None)
        self.assertEqual(self.case()['state'], 'human')
        self.assertFalse(db.fetch_all('SELECT * FROM t3_trials'))

    def test_direct_real_manual_request_after_negation_and_edits_still_stops(self):
        self.direct(assistant_text='无需人工审批，但请先扫码，当前无法修复。')
        self.remote()
        self.direct_finish()
        self.assertEqual(self.case()['state'], 'human')
        self.assertFalse(db.fetch_all('SELECT * FROM t3_trials'))

    def test_direct_source_addition_removal_and_new_requirements_block_build(self):
        self.direct()
        self.local()
        case = self.case()
        binding = json.loads(case['binding'])
        folder = self.c.path/'code'
        folder.mkdir()
        for name in ('helper.py', 'other.JS', 'new.mjs', 'config.cjs', 'requirements.txt'):
            with self.subTest(name=name):
                path = folder/name
                path.write_bytes(b'')
                with self.assertRaisesRegex(linked_t3.Manual, '源码文件清单|requirements.txt'):
                    repair_sources.build(binding, case)
                path.unlink()
        (self.c.path/'demo.py').unlink()
        self.direct_finish(source=None)
        self.assertEqual(self.case()['state'], 'human')
        self.assertIn('删除', self.case()['note'])
        self.assertFalse(db.fetch_all('SELECT * FROM t3_trials'))

    def test_linked_modified_or_removed_requirements_need_review(self):
        requirements = self.c.path/'requirements.txt'
        requirements.write_bytes(b'example==1')
        self.remote()
        case = self.case()
        requirements.unlink()
        with self.assertRaisesRegex(linked_t3.Manual, 'requirements.txt'):
            repair_sources.check_layout(json.loads(case['binding']))
        requirements.write_bytes(b'example==2')
        self.prepare()
        self.assertEqual(self.case()['state'], 'human')
        self.assertIn('requirements.txt', self.case()['note'])
        self.assertFalse(db.fetch_all('SELECT * FROM t3_trials'))

    def test_direct_overlap_never_publishes_development_source(self):
        (self.c.path/'demo.py').write_bytes(SOURCE.replace('11', '10').encode())
        self.direct()
        self.local()
        self.direct_finish()
        self.assertEqual(self.case()['state'], 'human')
        self.assertIn('重叠', self.case()['note'])
        self.assertFalse(db.fetch_all('SELECT * FROM t3_trials'))
        self.assertEqual(len(db.fetch_all('SELECT * FROM task_code_versions')), 1)

    def test_direct_local_requires_original_structured_receipt(self):
        self.direct()
        self.local(single=True)
        self.direct_finish()
        self.verify('local')
        self.assertEqual(execution_queue._claim_next_execution(), 2)
        db.execute("UPDATE executions SET started_at=?,ended_at=?,status='success',exit_code=0 WHERE id=2",
                   (db.utc_now(), db.utc_now()))
        trials.advance()
        self.assertEqual(self.case()['state'], 'human')
        self.assertIn('result.json', self.case()['note'])
        self.assertEqual(db.fetch_one('SELECT active_version_id FROM maintenance_policies')['active_version_id'], 1)
        self.assertFalse(db.fetch_one("SELECT 1 FROM repair_notices WHERE event='succeeded'"))

    def test_direct_remote_requires_original_structured_receipt(self):
        self.direct()
        self.remote()
        self.direct_finish()
        self.verify('remote')
        db.execute("UPDATE remote_runs SET started_at=?,finished_at=?,status='succeeded',exit_code=0 WHERE id=2",
                   (db.utc_now(), db.utc_now()))
        trials.advance()
        self.assertEqual(self.case()['state'], 'human')
        self.assertIn('result.json', self.case()['note'])
        self.assertEqual(db.fetch_one('SELECT digest FROM project_packages')['digest'], self.digest)

    def test_direct_remote_legacy_exit_code_still_works(self):
        self.direct()
        self.c.remote(digest=self.digest)
        local_dispatch.start_one(self.factory)
        self.direct_finish(source=None)
        self.verify('remote')
        db.execute("UPDATE remote_runs SET started_at=?,finished_at=?,status='succeeded',exit_code=0 WHERE id=2",
                   (db.utc_now(), db.utc_now()))
        trials.advance()
        self.assertEqual(self.case()['state'], 'succeeded', self.case()['note'])

    def test_direct_retryable_receipt_cannot_promote(self):
        self.direct()
        self.remote()
        self.direct_finish()
        self.verify('remote')
        db.execute("UPDATE remote_runs SET started_at=?,finished_at=?,status='succeeded',exit_code=0 WHERE id=2",
                   (db.utc_now(), db.utc_now()))
        self.c.result(run=2, outcome_name='success', code='VERIFIED', retry=True)
        trials.advance()
        self.assertEqual(self.case()['state'], 'failed')
        self.assertEqual(db.fetch_one('SELECT digest FROM project_packages')['digest'], self.digest)

    def test_direct_recognizes_already_completed_newer_run(self):
        self.direct()
        work = self.c.path / 'work'
        work.mkdir()
        self.local()
        (work / 'temp.log').write_bytes(b'tmp')
        scratch = work / ('.spiderfly-' + self.case()['id'])
        scratch.mkdir()
        (scratch/'temp.log').write_bytes(b'tmp')
        self.newer_local()
        local_dispatch.check_threads(factory=self.factory)
        self.assertEqual(self.case()['state'], 'succeeded', self.case()['note'])
        self.assertFalse(db.fetch_all('SELECT * FROM t3_trials'))
        self.assertTrue((work / 'temp.log').exists())
        self.assertFalse(scratch.exists())
        evidence = json.loads(db.fetch_one('SELECT evidence FROM local_t3_runs WHERE run=1')['evidence'])
        self.assertEqual((evidence['run'], evidence['digest'], evidence['version']), (2, self.digest, 'V1'))

    def newer_local(self):
        now = db.utc_now()
        with db.transaction() as conn:
            conn.execute("""INSERT INTO executions(id,task_id,status,exit_code,started_at,ended_at,created_at,
                result_source,business_outcome,result_code) VALUES(2,28,'success',0,?,?,?,'result_json','success','OK')""",
                         (now, now, now))
            conn.execute("INSERT INTO project_executions VALUES(2,7,'demo.py',?)", (self.digest,))
            local_cases.capture(conn, 'local', 2, 28)

    def test_newer_local_success_requires_matching_release_task_and_receipt(self):
        self.direct()
        self.local()
        self.newer_local()
        case = self.case()
        with db.transaction() as conn:
            self.assertTrue(local_dispatch._newer_success(conn, case))
            for sql in (
                "UPDATE executions SET retryable=1 WHERE id=2",
                "UPDATE executions SET business_outcome='failure' WHERE id=2",
                "UPDATE executions SET manual_code='ACTION' WHERE id=2",
                "UPDATE executions SET result_source='legacy' WHERE id=2",
                "UPDATE executions SET started_at='2000-01-01T00:00:00+00:00' WHERE id=2",
                "UPDATE executions SET ended_at=NULL WHERE id=2",
                "UPDATE project_executions SET entry='other.py' WHERE execution_id=2",
                "DELETE FROM project_executions WHERE execution_id=2",
                "UPDATE tasks SET enabled=0",
                "UPDATE tasks SET name='Changed'",
                "DELETE FROM local_t3_grants",
                "UPDATE task_code_versions SET approved=0",
            ):
                with self.subTest(sql=sql):
                    conn.execute('SAVEPOINT evidence')
                    conn.execute(sql)
                    self.assertIsNone(local_dispatch._newer_success(conn, case))
                    conn.execute('ROLLBACK TO evidence')
                    conn.execute('RELEASE evidence')
            conn.execute("UPDATE project_executions SET digest=? WHERE execution_id=2", ('a'*64,))
        local_dispatch.check_threads(factory=self.factory)
        trials.advance()
        self.assertEqual(self.case()['state'], 'human')
        self.assertFalse(db.fetch_all('SELECT * FROM t3_trials'))
        self.assertFalse(db.fetch_all("SELECT * FROM repair_notices WHERE event='succeeded'"))

    def test_newer_remote_success_requires_original_machine_and_structured_receipt(self):
        self.direct()
        self.remote()
        self.c.remote(run=2, status='succeeded', digest=self.digest)
        case = self.case()
        with db.connection() as conn:
            self.assertIsNone(local_dispatch._newer_success(conn, case))
        self.c.result(run=2, outcome_name='success', code='VERIFIED', message=fixtures.DAY+' 核验通过')
        with db.transaction() as conn:
            self.assertTrue(local_dispatch._newer_success(conn, case))
            self.assertIsNone(local_dispatch._newer_success(conn, dict(case, batch='2024-03-29')))
            conn.execute("""INSERT INTO agent_hosts(id,machine_id,name,public_key,approval_status,created_at,updated_at)
                VALUES(5,'other','Other','test','approved',?,?)""", (self.c.now,self.c.now))
            conn.execute('UPDATE remote_runs SET host_id=5 WHERE id=2')
        local_dispatch.check_threads(factory=self.factory)
        self.assertEqual(self.case()['state'], 'human')
        self.assertFalse(db.fetch_all('SELECT * FROM t3_trials'))
        self.assertFalse(db.fetch_all("SELECT * FROM repair_notices WHERE event='succeeded'"))

    def test_newer_script_success_checks_snapshot_and_rejects_task_only_changes(self):
        self.direct()
        self.local(single=True)
        now = db.utc_now()
        case = self.case()
        with db.transaction() as conn:
            snapshot = maintenance.capture_snapshot(conn, 28)
            conn.execute("""INSERT INTO executions(id,task_id,status,exit_code,started_at,ended_at,created_at,
                result_source,business_outcome,result_code,maintenance_snapshot,script_path_snapshot)
                VALUES(2,28,'success',0,?,?,?,'result_json','success','OK',?,?)""",
                         (now, now, now, snapshot, str(self.script)))
            local_cases.capture(conn, 'local', 2, 28)
            self.assertTrue(local_dispatch._newer_success(conn, case))
            conn.execute("UPDATE executions SET script_path_snapshot='wrong' WHERE id=2")
            self.assertIsNone(local_dispatch._newer_success(conn, case))
            conn.execute("UPDATE executions SET script_path_snapshot=? WHERE id=2", (str(self.script),))
            conn.execute("UPDATE tasks SET version=version+1 WHERE id=28")
        local_dispatch.check_threads(factory=self.factory)
        self.assertEqual(self.case()['state'], 'human')
        self.assertFalse(db.fetch_all('SELECT * FROM t3_trials'))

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
        self.local_success()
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
            self.assertEqual([item['label'] for item in setting['timings']], ['排队', '排错', '重跑'])
        self.assertEqual(len(self.c.sent),1)
        self.assertIn('V2',str(self.c.sent))
        self.c.remote(run=3,digest=run['project_digest'])
        self.assertEqual(json.loads(self.c.case('remote:3')['binding'])['baseline'], run['project_digest'])

    def test_visible_debug_format_follows_manual_button(self):
        for mode in ({}, {'t3_environment': 'local'},
                     {'t3_environment': 'local', 'manual_resume': {'sequence': 11}}):
            binding = {'task': {'path': 'D:/project'}, **mode}
            def body(info):
                message = linked_t3.prompt(binding, {'run': 1, 'id': 'a'*32}, info)
                rule, body_text = message.split('\n\n---\n\n', 1)
                self.assertEqual(len(rule.splitlines()), 1)
                return body_text
            with self.subTest(mode=mode):
                self.assertEqual(body({'异常':'第一行\n第二行','日志摘录':'omit'}),
                                 '目录：D:/project\n异常：第一行 第二行')
                for summary in ('', '原因待确认，请查看日志'):
                    self.assertEqual(body({'异常':summary, '日志摘录':'第一行\n第二行'}),
                                     '目录：D:/project\n日志：\n第一行\n第二行')
                self.assertEqual(body({}), '目录：D:/project\n异常：原因待确认，请查看日志')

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
        self.local_success()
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
        self.local_success()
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
