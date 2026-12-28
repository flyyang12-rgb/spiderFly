"""Cloud switch acceptance. All T3, ShadowBot and Feishu calls are synthetic."""
import json
from threading import Event
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from app import database as db, config
from app.repairs import triage, local_admin, local_cases, local_dispatch, local_guard, local_notice, local_outcome
from app.services import failure_reason, watch_sync
from tests import test_repair_observation as fixtures


class CloudMaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ObservationTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        with db.transaction() as conn:
            watch_sync.failure_reason.init_tables(conn)
        self.api = self.f.client
        self.url = self.f.base + '/1/maintenance'
        self.path = db.DATA_DIR / 'Workspace' / '渠道部' / '项目'
        self.path.mkdir(parents=True)
        (self.path/'AGENTS.md').write_text('fixture')
        self.code = self.path/'run.py'
        self.code.write_text('v1')
        self.enterContext(patch.object(config, 'PROJECT_ROOT', self.path.parent.parent/'Platform'/'SpiderFly'))
        self.enterContext(patch.object(local_dispatch, 'transport', return_value=self.call))
        self.enterContext(patch.object(local_notice, 'cli', side_effect=self.lark))
        self.app = str(uuid4())
        db.execute('UPDATE automation_watches SET project=?,app_uuid=?', (str(self.path),self.app))
        self.f.watch['app_uuid'] = self.app
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.job = dict(job_uuid=str(uuid4()), started=self.at(80), triggered=self.at(85),
                        ended=self.at(40), state='failed', machine='A', reason='导出文件缺少数据')
        self.f.cloud.jobs.side_effect = lambda _: [dict(self.job)]
        self.f.cloud.logs.return_value = []
        self.starts, self.sent = [], []
        self.lost = False
        self.enterContext(patch.object(watch_sync,'_log_scan_cache',{}))
        self.enterContext(patch.object(watch_sync,'_stop',Event()))

    def at(self, seconds):
        return (self.now-timedelta(seconds=seconds)).isoformat()

    def lark(self, args):
        if args[0]=='auth':
            return dict(appId='cli_test', identities={'bot':{'available':True},
                        'user':{'available':True,'openId':'ou_self'}})
        self.sent.append(args)
        return dict(ok=True, data={'message_id':'om_private'})

    def call(self, args, stdin):
        meta = dict(projectId='dept', threadId='thread', latestRunId='turn', providerInstanceId='codex',
                    title=self.starts[0][0][-3] if self.starts else 'seed', runCount=1,
                    pendingRequestCount=0, model='gpt-6.3-astra', status='completed')
        if args[1]=='list':
            result = [meta] if self.starts else []  # an existing department without open conversations
        elif args[1]=='start':
            self.starts.append((args, stdin))
            if self.lost:
                raise TimeoutError()
            result = dict(projectId='dept',threadId='thread',runId='turn')
        else:
            result = dict(thread=meta)
        return SimpleNamespace(returncode=0,stdout=json.dumps(result))

    def toggle(self, enabled=True, **kwargs):
        return self.api.post(self.url, json=dict(enabled=enabled, revision=1, **kwargs))

    def enable(self):
        reply = self.toggle()
        self.assertEqual(reply.status_code,200,reply.text)
        db.execute("UPDATE cloud_t3_grants SET since=?", (self.at(100),))

    def sync(self):
        watch_sync.sync_one(self.f.watch)
        self.assertFalse(db.fetch_one('SELECT sync_error FROM automation_watches')['sync_error'])

    def watch(self):
        return self.api.get(self.f.base).json()['watches'][0]

    def history(self):
        reply = self.api.get(self.f.base + '/1/history')
        self.assertEqual(reply.status_code, 200, reply.text)
        return reply.json()['runs']

    def queued(self):
        self.enable()
        self.sync()
        self.assertEqual(self.case()['state'],'queued')
        db.execute("UPDATE cloud_t3_attempts SET first_seen=?", (self.at(32),))

    def case(self):
        return db.fetch_one('SELECT * FROM repair_cases ORDER BY rowid DESC LIMIT 1')

    def start(self):
        local_dispatch.start_one(factory=lambda path:self.call)

    def analysis(self, state='pending', reason=None, watch=1):
        db.execute("UPDATE failure_settings SET enabled=1")
        db.execute("""INSERT OR REPLACE INTO failure_reasons(source,run_id,state,reason)
                   VALUES('cloud',?,?,?)""", (f"{watch}:{self.job['job_uuid']}", state, reason))

    def finish_analysis(self, reason, manual):
        response = json.dumps(dict(reason=reason, manual=manual))
        with patch.object(failure_reason, '_config', return_value={'key_configured':True}), \
                patch.object(failure_reason.ai_settings, 'model_request', return_value={
                    'choices':[dict(finish_reason='stop', message=dict(content=response))]}) as request:
            self.assertTrue(failure_reason.process_next())
            self.assertFalse(failure_reason.process_next())
            request.assert_called_once()
            self.assertIn('manual', request.call_args.args[0][0]['content'])

    def test_wait_for_board_analysis_then_manual_without_t3_or_red_badge(self):
        self.queued()
        self.analysis()
        factory = self.enterContext(patch.object(local_dispatch, 'workspace'))
        self.start()
        latest = self.watch()['latest']
        self.assertTrue(latest['failure_pending'])
        self.assertFalse(latest['maintenance']['label'])
        self.assertEqual(self.case()['state'], 'queued')
        self.finish_analysis('需店主补齐资料', True)
        self.start()
        self.sync()
        self.start()
        factory.assert_not_called()
        watch = self.watch()
        self.assertTrue(watch['maintenance_enabled'])
        self.assertIn('需店主补齐资料', watch['latest']['failure_reason'])
        self.assertEqual(watch['latest']['maintenance']['label'], '需人工处理')
        self.assertFalse(watch['latest']['maintenance']['busy'])
        self.assertEqual(self.case()['state'], 'human')
        self.assertNotIn('maintenance', self.history()[0])
        self.assertEqual([r['event'] for r in db.fetch_all('SELECT event FROM repair_notices')], ['attention'])
        self.assertFalse(self.starts)

    def test_running_analysis_then_code_failure_uses_exact_summary_once(self):
        self.queued()
        self.analysis('running')
        self.start()
        self.assertFalse(self.starts)
        self.analysis()
        self.finish_analysis('页面元素定位失败', False)
        self.analysis('ai_manual', '需重新授权', watch=2)
        self.start()
        self.start()
        self.assertEqual(len(self.starts), 1)
        self.assertIn(self.watch()['latest']['failure_reason'], self.starts[0][1])
        self.assertIn('页面元素定位失败', self.starts[0][1])

    def test_manual_reason_without_flag_still_blocks_dispatch(self):
        self.queued()
        self.analysis('ai', '等待管理员批准')
        self.start()
        self.assertEqual(self.case()['state'], 'human')
        self.assertEqual(self.case()['note'], '请核对审批进度')
        self.assertFalse(self.starts)

    def test_manual_decision_survives_invalid_explanation(self):
        self.queued()
        self.analysis()
        self.finish_analysis('请点击 https://example.invalid', True)
        self.start()
        self.assertEqual(self.case()['state'], 'human')
        self.assertEqual(self.watch()['latest']['failure_reason'], self.job['reason'])
        self.assertNotIn('example.invalid', db.fetch_one('SELECT body FROM repair_notices')['body'])
        self.assertFalse(self.starts)

    def test_retry_does_not_inherit_manual_analysis_from_another_machine(self):
        self.queued()
        self.analysis('ai_manual', '需店主补齐资料')
        self.start()
        self.assertEqual(self.case()['state'], 'human')
        self.job.update(machine='B', triggered=self.at(35), started=self.at(30), ended=self.at(12),
                        reason='报表字段解析异常')
        self.sync()
        self.assertEqual(self.case()['state'], 'queued')
        self.assertFalse(self.watch()['latest']['failure_manual'])
        self.analysis('fallback')
        db.execute('UPDATE cloud_t3_attempts SET first_seen=?', (self.at(32),))
        self.start()
        self.assertEqual(len(self.starts), 1)
        self.assertIn('报表字段解析异常', self.starts[0][1])
        self.assertNotIn('店主', self.starts[0][1])

    def test_stalled_analysis_releases_project_and_late_result_stays_manual(self):
        self.queued()
        self.analysis('running')
        db.execute('UPDATE cloud_t3_attempts SET first_seen=?', (self.at(91),))
        self.start()
        self.assertEqual(self.case()['state'], 'human')
        self.assertIn('初步分析', self.case()['note'])
        self.analysis('ai', '网页字段解析异常')
        self.start()
        self.assertFalse(self.starts)
        self.assertFalse(self.watch()['latest']['maintenance']['busy'])

    def test_changed_analysis_during_controller_read_cannot_launch(self):
        self.queued()
        def refresh(_):
            self.analysis('ai_manual', '需店主补齐资料')
            return [dict(self.job)]
        self.f.cloud.jobs.side_effect = refresh
        self.start()
        self.assertEqual(self.case()['state'], 'human')
        self.assertFalse(self.starts)

    def test_local_facts_block_manual_steps_but_allow_code_errors(self):
        for fact in ('登录会话已过期','等待审批','待管理员授权','需要人工补录','账号已被封禁',
                     '请扫码验证','人工处理','请输入手机验证码','滑块验证','请求过于频繁','HTTP 403'):
            with self.subTest(fact=fact):
                self.assertTrue(triage.manual_action(fact))
        for fact in ('登录成功后定位失败','登录按钮定位失败','无需验证码，字段解析错误','审批已通过，计算逻辑错误',
                     '第【403】条指令出错，未找到按钮','无需人工处理，元素定位失败','回款统计逻辑错误'):
            with self.subTest(fact=fact):
                self.assertFalse(triage.manual_action(fact))
        self.job['reason'] = '登录成功后定位失败'
        self.queued()
        self.start()
        self.assertEqual(len(self.starts), 1)

    def test_manual_log_without_summary_is_checked_before_cleaning(self):
        self.job['reason'] = ''
        self.f.cloud.logs.return_value = [dict(time=self.at(55),level='error',text='请输入验证码：123456'),
                                         dict(time=self.at(50),level='error',text='字段加载失败')]
        self.queued()
        self.start()
        self.assertFalse(self.starts)
        self.assertEqual(self.case()['state'], 'human')
        self.assertNotIn('123456', self.case()['note'])
        self.assertNotIn('123456', db.fetch_one('SELECT body FROM repair_notices')['body'])

    def test_only_explicit_local_admin_opt_in_without_backfill(self):
        self.assertEqual(self.f.toggle(),200)
        self.sync()
        self.assertIsNone(self.case())
        self.assertFalse(self.watch()['maintenance_enabled'])
        self.assertEqual(self.toggle('true').status_code,422)
        self.assertEqual(self.toggle(project='untrusted').status_code,422)
        self.assertEqual(self.toggle(model='untrusted').status_code,422)
        self.f.local['can_open_local_apps']=False
        self.assertEqual(self.toggle().status_code,403)
        self.f.local['can_open_local_apps']=True
        self.f.user['role']='operator'
        self.assertEqual(self.toggle().status_code,403)
        self.f.user.update(role='super_admin',id=2)
        self.assertEqual(self.toggle().status_code,404)
        self.f.user['id']=1
        (self.path/'AGENTS.md').unlink()
        self.assertEqual(self.toggle().status_code,409)
        self.assertFalse(self.watch()['maintenance_enabled'])
        (self.path/'AGENTS.md').write_text('fixture')
        self.assertEqual(self.toggle().status_code,200)
        self.assertEqual(self.toggle().status_code,200)
        self.assertTrue(self.watch()['maintenance_enabled'])
        self.sync()
        self.assertIsNone(self.case())
        self.assertEqual(self.f.toggle(False),409)
        self.assertEqual(self.toggle(False).status_code,200)
        self.assertEqual(len(db.fetch_all("SELECT * FROM audit_logs WHERE action='cloud_maintenance'")),2)
        self.assertFalse(self.watch()['maintenance_enabled'])

    def test_repeat_sync_manual_check_and_lost_ack(self):
        self.queued()
        self.sync()
        self.assertEqual(len(db.fetch_all('SELECT * FROM repair_cases')),1)
        payload = dict(job=self.job['job_uuid'],started=self.job['started'])
        self.assertEqual(self.api.post(self.url+'/manual-check', json=payload).status_code,409)
        self.lost=True
        self.start()
        self.assertEqual(self.case()['state'],'uncertain')
        self.start()
        self.assertEqual(len(self.starts),1)
        self.assertIn('先读指定项目的 AGENTS.md',self.starts[0][1])
        self.assertIn('导出文件缺少数据',self.starts[0][1])
        self.assertEqual(self.starts[0][0][-2],str(self.path.parent))
        self.assertTrue(self.watch()['latest']['maintenance']['busy'])
        local_dispatch.check_threads(factory=lambda path:self.call)
        self.assertEqual(self.case()['state'],'review')
        self.assertEqual(self.case()['thread_id'],'thread')
        self.assertEqual(self.toggle(False).status_code,200)
        self.assertEqual(self.case()['state'],'stale')
        self.assertEqual(self.api.post(self.url+'/manual-check', json=payload).status_code,200)
        self.assertIsNone(local_notice.deliver(self.lark))

    def test_retry_recheck_and_recovery_on_other_machine(self):
        self.enable()
        self.sync()
        self.start()
        self.assertFalse(self.starts)
        db.execute('UPDATE cloud_t3_attempts SET first_seen=?',(self.at(32),))
        self.job.update(state='success',started=self.at(30),ended=self.at(10),machine='B')
        self.start()
        self.assertFalse(self.starts)
        self.sync()
        self.assertEqual(self.case()['state'],'stale')
        self.assertFalse(self.starts)

    def test_old_logs_are_excluded_from_fallback(self):
        self.job['reason']=''
        self.f.cloud.logs.return_value=[
            dict(time=self.at(55),level='error',text='本次解析错误'),
            dict(time=self.at(56),level='error',text='token=private'),
            dict(time=self.at(120),level='error',text='上次失败')]
        self.queued()
        self.start()
        text=self.starts[0][1]
        self.assertIn('本次解析错误',text)
        self.assertNotIn('上次失败',text)
        self.assertNotIn('private',text)

    def test_ambiguous_cloud_success_and_log_error_no_launch(self):
        self.job['state']='success'
        self.f.cloud.logs.return_value=[dict(time=self.at(45),level='error',text='日志报错')]
        self.enable()
        self.sync()
        self.start()
        self.assertEqual(self.case()['state'],'human')
        self.assertFalse(self.starts)

    def test_no_launch_if_already_handled_or_waiting_for_retry(self):
        self.job.update(reason='等待重试')
        self.queued()
        self.start()
        self.assertFalse(self.starts)
        db.execute("""INSERT INTO issue_resolutions(scope,source,run_key,day,note,resolved_by,resolved_by_name,resolved_at)
            VALUES('user:1','yingdao_cloud',?,'2026-12-28','',1,'qa',?)""",('1:'+self.job['job_uuid'],self.at(5)))
        self.start()
        self.assertFalse(self.starts)
        self.assertNotEqual(self.case()['state'],'queued')

    def test_manual_login_alert_only_once(self):
        self.job['reason']='请重新登录'
        self.enable()
        self.sync()
        self.start()
        self.assertFalse(self.starts)
        self.assertEqual(self.case()['state'],'human')
        self.assertEqual(local_notice.deliver(self.lark),'sent')
        self.assertIsNone(local_notice.deliver(self.lark))
        self.assertEqual(len(self.sent),1)
        self.assertIn('orange',str(self.sent))

    def test_python_task_number_does_not_own_cloud_watch(self):
        self.queued()
        local_admin.pause(1)
        with db.connection() as conn:
            self.assertFalse(local_cases.busy(conn,1))
        self.assertEqual(self.case()['state'],'queued')
        self.assertEqual(self.toggle(False).status_code,200)
        self.start()
        self.assertFalse(self.starts)
        self.assertFalse(self.watch()['maintenance_enabled'])
        self.assertEqual(self.case()['state'],'stale')

    def test_disconnect_cancels_queue(self):
        self.queued()
        self.api.post(self.f.base+'/disconnect',json={})
        self.assertFalse(db.fetch_all('SELECT * FROM cloud_t3_grants'))
        self.assertEqual(self.case()['state'],'stale')

    def test_source_drift_stops_before_codex(self):
        self.queued()
        self.code.write_text('v2')
        self.start()
        self.assertEqual(self.case()['state'],'human')
        self.assertFalse(self.starts)

    def test_timeout_releases_queue_and_late_return_cannot_reopen(self):
        self.queued()
        self.start()
        self.assertNotIn('maintenance', self.history()[0])
        db.execute('UPDATE repair_cases SET created=?',(self.at(901),))
        local_guard.sweep()
        self.assertEqual(self.case()['state'],'failed')
        original = self.history()[0]
        self.assertEqual(original['maintenance'], {'label': '失败'})
        self.assertEqual(original['reason'], self.job['reason'])
        self.assertTrue(self.watch()['latest']['maintenance']['busy'])
        local_dispatch.check_threads(overdue=True, factory=lambda path:self.call)
        self.assertEqual(self.case()['state'],'failed')
        self.assertFalse(self.watch()['latest']['maintenance']['busy'])
        self.assertEqual(local_notice.deliver(self.lark),'sent')
        self.assertIn('red',str(self.sent))
        self.job.update(started=self.at(22), ended=self.at(14), state='success', machine='B')
        self.sync()
        self.assertNotIn('maintenance', self.history()[0])

    def review_report(self):
        self.queued()
        self.start()
        local_dispatch.check_threads(factory=lambda path:self.call)
        self.assertEqual(self.case()['state'],'review')
        self.assertIsNone(local_notice.deliver(self.lark))
        self.code.write_text('v2')
        updated = local_admin.source_digest(self.path)
        case=self.case()
        return local_outcome.CloudReport(case=case['id'],original=case['job'],baseline=case['baseline'],
            batch='2026-12-28',host='B',successful_run=self.job['job_uuid'],started=self.at(30),
            version=2,tested_digest=updated,published_digest=updated,verified=True,approval='approved',
            business_receipt='checked',group_receipt='om_done',reason='导出缺行',change='修复导出')

    def test_verified_receipt_requires_release_cloud_success_and_group(self):
        report = self.review_report()
        self.assertFalse(local_outcome.accept_cloud(report))
        self.job.update(state='success',reason='',started=self.at(30),ended=self.at(10),machine='B')
        self.sync()
        self.assertFalse(local_outcome.accept_cloud(report.model_copy(update={'host':'A'})))
        folder=db.DATA_DIR/'maintenance-receipts'
        folder.mkdir(exist_ok=True)
        (folder/(report.case+'.json')).write_text(report.model_dump_json())
        self.assertNotIn('maintenance', self.history()[0])
        local_outcome.inspect_reports()
        self.assertEqual(self.case()['state'],'succeeded')
        self.assertEqual(self.watch()['latest']['maintenance']['label'],'维护成功')
        record = self.history()[0]
        self.assertEqual(record['machine'], 'B')
        self.assertEqual(record['maintenance']['summary']['verification'],
                         '2026-12-28 核验通过，V2 已发布，群通知已确认。')
        self.assertEqual(local_notice.deliver(self.lark),'sent')
        self.assertIsNone(local_notice.deliver(self.lark))
        self.assertIn('green',str(self.sent))

    def test_history_shares_only_verified_summary_with_matching_attempts(self):
        report = self.review_report()
        first = self.job['job_uuid']
        self.job.update(job_uuid=str(uuid4()), state='success', reason='', started=self.at(30),
                        ended=self.at(10), machine='B')
        self.sync()
        report = report.model_copy(update=dict(successful_run=self.job['job_uuid'], verification='4 家店铺全部通过'))
        with self.assertRaises(ValueError):
            local_outcome.accept_cloud(report.model_copy(update={'verification': 'token=private'}))
        self.assertTrue(all('maintenance' not in r for r in self.history()))
        with patch.object(db, 'utc_now', return_value=self.at(-212)):
            self.assertTrue(local_outcome.accept_cloud(report))
        success, failed = self.history()
        self.assertEqual([success['state'], failed['state']], ['success', 'failed'])
        expected = dict(label='维护成功', original=first, summary=dict(
            cause='导出缺行', fix='修复导出', verification='4 家店铺全部通过', elapsed='4 分 12 秒'))
        self.assertEqual(success['maintenance'], expected)
        self.assertEqual(failed['maintenance'], expected)
        self.assertEqual(self.sent, [])
        self.f.local['can_open_local_apps'] = False
        self.assertTrue(all('maintenance' not in r for r in self.history()))
        self.f.local['can_open_local_apps'] = True
        self.f.user['role'] = 'operator'
        self.assertTrue(all('maintenance' not in r for r in self.history()))
        self.f.user.update(role='super_admin', id=2)
        self.assertEqual(self.api.get(self.f.base + '/1/history').status_code, 404)
        self.f.user['id'] = 1
        self.job.update(started=self.at(8), ended=self.at(3), machine='C')
        self.sync()
        later, original = self.history()
        self.assertNotIn('maintenance', later)
        self.assertEqual(original['maintenance'], expected)
