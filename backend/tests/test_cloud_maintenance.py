"""Cloud switch acceptance. All T3, ShadowBot and Feishu calls are synthetic."""
import json
from threading import Event
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from app import database as db, config
from app.repairs import cloud_proof, desktop, cloud_workflow, triage, local_admin, local_cases, local_dispatch, local_guard, local_notice, local_outcome
from app.services import failure_reason, watch_sync
from tests import test_repair_observation as fixtures


class CloudMaintenanceTests(unittest.TestCase):
    login_check = '未确认demo自营店京准通登录态及原生请求客户端，请先执行Chrome登录'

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
        self.f.cloud.logs.return_value = [dict(time=self.at(55), level='info', text='导出文件缺少数据')]
        self.robot = db.DATA_DIR / 'xbot_robot' / self.app
        self.robot.mkdir(parents=True)
        (self.robot/'flow').write_bytes(b'original')
        mapping = db.DATA_DIR/'maintenance-packages'
        mapping.mkdir()
        (mapping/(self.app+'.json')).write_text(json.dumps(dict(
            app=self.app, project=str(self.path), package=str(self.robot), desktop_identity='a'*64)))
        (db.DATA_DIR/'maintenance-receipts').mkdir(exist_ok=True)
        self.identity = self.enterContext(patch.object(cloud_proof.local_triggers, '_identity', return_value='a'*64))
        self.changed = True
        self.produce = True
        self.proof_overrides = {}
        self.enterContext(patch.object(cloud_workflow, 'time'))
        self.starts, self.sent, self.turns = [], [], []
        self.thread, self.environment = str(uuid4()), str(uuid4())
        self.interjection = False
        self.pending = False
        self.reply = {}
        self.lost_send = False
        self.open = self.enterContext(patch.object(cloud_workflow.os, 'startfile', create=True))
        self.versions = self.enterContext(patch.object(cloud_workflow.local_triggers, '_query',
                                                     side_effect=AssertionError('unexpected release lookup')))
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
        run = f'turn-{len(self.turns)}'
        meta = dict(projectId='dept', threadId=self.thread, latestRunId=run, providerInstanceId='codex',
                    title=self.starts[-1][0][-3] if self.starts else 'seed', runCount=len(self.turns),
                    link=f'https://app.t3.codes/threads/{self.environment}/{self.thread}',
                    pendingRequestCount=int(self.pending), model='gpt-6.3-astra', status='completed')
        if args[1]=='list':
            result = [meta] if self.starts else []  # an existing department without open conversations
        elif args[1]=='start':
            self.starts.append((args, stdin))
            self.turns = [stdin]
            if self.lost:
                raise TimeoutError()
            result = dict(projectId='dept',threadId=self.thread,runId='turn-1')
        elif args[1]=='send':
            self.assertEqual(args[-2:], [self.thread, '-'])
            self.turns.append(stdin)
            if self.lost_send:
                raise TimeoutError()
            result = dict(threadId=self.thread, runId=f'turn-{len(self.turns)}', delivery='sent')
        else:
            messages = []
            if args[3] != '0':
                messages = [dict(role='user',runId=run,text=self.turns[-1]),
                            dict(role='assistant',runId=run,text='SPIDERFLY_RESULT ' + json.dumps(self.reply))]
            if self.interjection:
                meta.update(runCount=len(self.turns)+1, latestRunId='human')
                messages.append(dict(role='assistant',runId='human',text='已收到补充说明'))
            result = dict(thread=meta, messages=messages)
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

    def proof(self):
        row = db.fetch_one('SELECT * FROM local_t3_runs ORDER BY rowid DESC LIMIT 1')
        binding = json.loads(row['binding'])
        step = binding['workflow']
        if 'before' not in step:
            return
        phase = step['phase']
        if phase == 'repair' and self.changed:
            (self.robot/'flow').write_bytes(b'repaired')
        digest = cloud_proof.package(binding['task'])['digest']
        if phase == 'repair':
            db.execute("UPDATE local_t3_runs SET binding=json_set(binding,'$.workflow.dispatched',?)",
                       (self.at(5),))
        proof = dict(case=row['case_id'], original=self.case()['job'], app=self.app, request=step['request'],
                     phase=phase, thread=self.thread, run=f'turn-{len(self.turns)}', latest=f'turn-{len(self.turns)}',
                     batch=self.now.date().isoformat(), host='controller', successful_run='synthetic',
                     started=self.at(3), ended=self.at(1), verified=True, business_receipt='independent',
                     source=local_admin.source_digest(self.path), tested_digest=digest,
                     online_digest=digest if phase == 'publish' else step['before']['digest'],
                     notification='missing' if phase == 'repair' else 'confirmed',
                     group_receipt=step.get('receipt', self.reply.get('receipt','')),
                     versionId=self.reply.get('versionId')) | self.proof_overrides
        (db.DATA_DIR/'maintenance-receipts'/(step['request']+'.json')).write_text(json.dumps(proof))

    def finish(self, **response):
        line = next(s for s in self.turns[-1].splitlines() if s.startswith('SPIDERFLY_RESULT '))
        self.reply = json.loads(line.removeprefix('SPIDERFLY_RESULT ')) | response
        if self.produce and self.reply['status'] == 'ok':
            self.proof()
        local_dispatch.check_threads(factory=lambda path:self.call)

    def debug(self, **kwargs):
        return self.api.post(self.url+'/debug',json=dict(job=self.job['job_uuid'],started=self.job['started'],
                                                         revision=1) | kwargs)

    def verify_and_notify(self):
        self.finish(cause='日期重置', fix='先选商品再选日期', verification='783 条一致')
        self.assertIn('补发一次', self.turns[-1])
        self.finish(receipt='om_syn_test')
        self.assertIn('仅按项目 AGENTS.md 发布', self.turns[-1])
        self.assertEqual(self.case()['state'], 'analyzing')

    def release(self, **changes):
        version = str(uuid4())
        item = dict(versionId=version,version=9,versionStatus='Publish',isOnlineVersion=True,
                    appId=self.app,updateTime=db.utc_now()) | changes
        self.versions.side_effect = None
        self.versions.return_value = dict(items=[item])
        self.finish(versionId=version,version=9)
        self.assertEqual(self.versions.call_count, 3 if changes else 1)
        self.versions.assert_called_with('console','app','versions','--app-id',self.app,'--page-size','10')

    def test_manual_reuses_thread_and_returns_summary_without_cloud_rerun(self):
        self.sync()
        self.assertEqual(self.debug(open_only=True).status_code, 409)
        response = self.debug()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()['opened'])
        self.assertEqual(self.debug().json(), response.json())
        self.assertFalse(self.watch()['maintenance_enabled'])
        self.assertEqual(len(self.starts), 1)
        self.assertEqual(self.open.call_count, 2)
        self.open.assert_called_with(f't3code://threads/{self.environment}/{self.thread}')
        self.verify_and_notify()
        self.release()
        self.assertEqual(self.case()['state'], 'succeeded')
        job = self.watch()['latest']
        self.assertEqual(job['state'], 'failed')
        self.assertNotIn('notice_id',job)
        self.assertTrue(job['maintenance_succeeded'])
        self.assertEqual(job['maintenance']['label'], '维护成功')
        summary = self.history()[0]['maintenance']['summary']
        self.assertEqual(summary['verification'], '783 条一致，已补发通知，v9 已发布')
        self.assertEqual(summary['fix'], '先选商品再选日期')
        self.assertEqual(self.history()[0]['reason'], self.job['reason'])
        self.assertFalse(db.fetch_all('SELECT * FROM cloud_t3_grants'))
        self.assertEqual(len(db.fetch_all("SELECT * FROM audit_logs WHERE action='cloud_debug'")), 1)

    def test_controller_beside_workspace_only_accepts_its_own_departments(self):
        with patch.object(config, 'PROJECT_ROOT', self.path.parents[2] / 'other' / 'spider fly'):
            self.assertEqual(self.toggle().status_code, 409)
        with patch.object(config, 'PROJECT_ROOT', self.path.parents[2] / 'spider fly'):
            self.enable()

    def test_manual_rejects_stale_mismatched_or_untrusted_input(self):
        self.sync()
        for payload in [dict(revision=2),dict(started=self.at(12)),dict(job=str(uuid4()))]:
            self.assertEqual(self.debug(**payload).status_code,409)
        for payload in [dict(project='bad'),dict(prompt='bad'),dict(thread='test')]:
            self.assertEqual(self.debug(**payload).status_code,422)
        self.f.local['can_open_local_apps']=False
        self.assertEqual(self.debug().status_code,403)
        self.f.local['can_open_local_apps']=True
        self.f.user['role']='operator'
        self.assertEqual(self.debug().status_code,403)
        self.assertFalse(self.starts)

    def test_actual_attempt_logs_and_board_summary_reach_one_named_department_thread(self):
        self.job['reason']='商智登录已提交，等待目标自营店超时'
        self.f.cloud.logs.return_value=[
            dict(time=self.at(50),level='错误',text='等待店铺超时'),
            dict(time=self.at(51),level='错误',text='token=private'),
            dict(time=self.at(150),level='错误',text='已过期的日志')]
        name='每日_示例自营店_商品报表同步至数仓'
        db.execute('UPDATE automation_watches SET name=?',(name,))
        self.queued()
        self.analysis('ai','目标店铺等待超时')
        self.start()
        args, message = self.starts[0]
        self.assertIn('商智登录已提交', message)
        self.assertIn('目标店铺等待超时', message)
        self.assertIn('等待店铺超时', message)
        self.assertNotIn('private', message)
        self.assertNotIn('已过期的日志', message)
        self.assertIn('严禁发业务通知和发版', message)
        self.assertEqual(args[-2],str(self.path.parent))
        self.assertRegex(args[-3], r'^维护 \d\d-\d\d｜'+name+'$')
        self.assertTrue(self.debug().json()['opened'])
        self.assertEqual(len(self.starts),1)
        self.code.write_text('v2')
        self.verify_and_notify()
        self.release()
        self.assertEqual(self.case()['state'],'succeeded')
        self.assertEqual(local_notice.deliver(self.lark),'sent')
        self.assertIsNone(local_notice.deliver(self.lark))
        self.job.update(started=self.at(30),ended=self.at(8))
        self.sync()
        self.assertTrue(self.watch()['latest']['failure_pending'])
        self.analysis('ai','目标店铺等待超时')
        db.execute("UPDATE cloud_t3_attempts SET first_seen=?", (self.at(32),))
        self.start()
        self.assertEqual(len(self.starts),2)
        self.assertRegex(self.starts[1][0][-3], r'^维护 \d\d-\d\d \d\d:\d\d｜'+name+'$')
        self.assertNotIn('maintenance_succeeded',self.watch()['latest'])

    def test_three_repair_rounds_stop_and_reopen_original_thread(self):
        self.queued()
        self.start()
        for _ in range(3):
            self.finish(status='retry',error='报表仍为空')
        self.assertEqual(len(self.starts),1)
        self.assertEqual(len(self.turns),3)
        self.assertTrue(all('静默验证' in text for text in self.turns))
        self.assertEqual(self.case()['state'],'failed')
        self.assertEqual(self.watch()['latest']['maintenance']['note'],'报表仍为空')
        self.assertTrue(self.debug().json()['opened'])
        self.assertEqual(len(self.starts),1)
        self.assertFalse(self.versions.called)

    def test_wrong_request_cannot_notify(self):
        self.queued()
        self.start()
        self.finish(request='other',cause='异常',fix='修复',verification='已通过')
        self.assertEqual(self.case()['state'],'failed')
        self.assertEqual(len(self.turns),1)

    def test_no_approval_answer_and_no_followup_after_revocation(self):
        self.queued()
        self.start()
        self.pending=True
        self.finish(cause='日期错误',fix='调整',verification='通过')
        self.assertEqual(self.case()['state'],'uncertain')
        self.assertEqual(len(self.turns),1)
        self.toggle(False)
        self.pending=False
        self.finish(cause='日期错误',fix='调整',verification='通过')
        self.assertEqual(len(self.turns),1)
        self.assertEqual(self.case()['state'],'failed')

    def test_ambiguous_notify_never_repeated_or_published(self):
        self.queued()
        self.start()
        self.lost_send=True
        self.finish(cause='日期错误',fix='调整',verification='通过')
        self.assertEqual(self.case()['state'],'uncertain')
        self.lost_send=False
        self.finish(status='retry',error='发送结果未知')
        self.assertEqual(self.case()['state'],'failed')
        self.assertEqual(len(self.turns),2)

    def test_old_online_version_cannot_clear_reminder(self):
        self.queued()
        self.start()
        self.verify_and_notify()
        self.release(updateTime=self.at(1000))
        self.assertEqual(self.case()['state'],'failed')
        self.assertNotIn('maintenance_succeeded',self.watch()['latest'])
        self.assertEqual(len(self.turns),3)
        self.assertIn('通知已补发', self.case()['note'])

    def test_malformed_notification_ack_cannot_publish(self):
        self.sync()
        self.debug()
        self.finish(cause='日期重置', fix='日期选择放到最后', verification='核对一致')
        self.finish(receipt='发送失败')
        self.assertEqual(self.case()['state'],'failed')
        self.assertEqual(len(self.turns),2)
        self.assertFalse(self.versions.called)

    def test_replaying_completed_step_does_not_send_twice(self):
        self.queued()
        self.start()
        stale = db.fetch_one("""SELECT r.*,c.id,c.thread_id,c.run_id,c.state,c.job FROM local_t3_runs r
                                 JOIN repair_cases c ON c.id=r.case_id""")
        self.finish(cause='日期重置',fix='调整顺序',verification='783 条一致')
        messages = [dict(role='assistant', runId=stale['run_id'], text='SPIDERFLY_RESULT '+json.dumps(self.reply))]
        cloud_workflow.finish(stale,json.loads(stale['binding']),self.call,self.thread,
                              stale['run_id'],'completed',messages)
        self.assertEqual(len(self.turns),2)
        self.finish(receipt='om_test')
        self.assertEqual(len(self.turns),3)
        self.release()
        self.assertEqual(self.case()['state'],'succeeded')

    def test_manual_account_change_stops_at_silent_verification(self):
        self.sync()
        self.assertTrue(self.debug().json()['opened'])
        db.execute("UPDATE personal_yingdao SET revision='changed'")
        self.finish(cause='日期重置', fix='调整顺序', verification='783 条一致')
        self.assertEqual(self.case()['state'],'failed')
        self.assertEqual(len(self.turns),1)

    def test_missing_step_id_never_recovers_a_similarly_titled_thread(self):
        self.queued()
        self.lost=True
        self.start()
        self.turns[0] = '同名对话'
        local_dispatch.check_threads(factory=lambda path:self.call)
        self.assertIsNone(self.case()['thread_id'])
        self.assertEqual(self.case()['state'],'uncertain')
        self.assertEqual(len(self.starts),1)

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
        self.assertFalse(desktop.reserved())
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

    def test_unconfirmed_shop_login_overrides_model_flag_and_starts_one_repair(self):
        self.job['reason'] = self.login_check
        self.f.cloud.logs.return_value = [dict(time=self.at(50), level='错误', text=self.login_check)]
        self.queued()
        self.analysis()
        self.finish_analysis('没能确认店铺登录状态', True)
        latest = self.watch()['latest']
        self.assertFalse(latest['failure_manual'])
        self.assertEqual(latest['failure_reason'], self.login_check + '（没能确认店铺登录状态）')
        self.start()
        self.start()
        self.assertEqual(len(self.starts), 1)
        self.assertIn('"phase": "repair"', self.turns[0])
        self.assertIn(latest['failure_reason'], self.turns[0])
        self.assertIn('检查页面跳转和店铺识别', self.turns[0])
        self.assertTrue(self.debug(open_only=True).json()['opened'])
        self.assertFalse(db.fetch_all('SELECT * FROM repair_notices'))

    def test_unconfirmed_shop_login_ignores_cached_manual_guess_on_single_debug(self):
        self.job['reason'] = self.login_check
        self.sync()
        self.analysis('ai_manual', '需先登录确认身份')
        self.assertTrue(self.debug().json()['opened'])
        self.assertIn('"phase": "repair"', self.turns[0])
        self.assertNotIn('需先登录确认身份', self.turns[0])
        self.assertEqual(self.watch()['latest']['failure_reason'], self.login_check)
        self.assertFalse(self.watch()['maintenance_enabled'])

    def test_unconfirmed_login_after_analysis_deadline_still_checks_live_evidence(self):
        self.job['reason'] = self.login_check
        self.queued()
        self.analysis('running')
        self.start()
        self.assertFalse(self.starts)
        db.execute('UPDATE cloud_t3_attempts SET first_seen=?', (self.at(91),))
        self.start()
        self.assertIn('"phase": "repair"', self.turns[0])
        self.assertIn(self.login_check, self.turns[0])
        self.analysis('ai_manual', '需先登录确认身份')
        self.start()
        self.assertEqual(len(self.starts), 1)

    def test_unconfirmed_login_does_not_override_real_personal_steps(self):
        self.job['reason'] = self.login_check
        self.queued()
        self.analysis('ai', '没能确认店铺登录状态')
        self.f.cloud.logs.return_value = [dict(time=self.at(50), level='信息', text='请本人扫码登录')]
        self.start()
        self.assertEqual(self.case()['state'], 'human')
        self.assertFalse(self.starts)

    def test_login_checks_do_not_mask_explicit_login_or_account_failures(self):
        for text in (self.login_check, '未能确认店铺登录状态，请先登录', '无法判断是否已登录',
                     '登录态未确认，请先执行 Chrome 登录', '登录状态检测失败', '没能确认店铺登录状态',
                     '登录态获取失败', '未确认用户登录状态', '登录状态未确认，请登录后重试'):
            with self.subTest(text=text):
                self.assertTrue(triage.cloud_route(text).login_unconfirmed)
                self.assertEqual(triage.cloud_phase([text], []), 'repair')
                self.assertEqual(triage.cloud_advice(text, '需先登录确认身份', True), (None, False))
                self.assertEqual(triage.cloud_advice(text, '需本人输入验证码', False), (None, False))
                self.assertFalse(triage.cloud_action(dict(reason=text, failure_manual=True)))
        for instruction in ('请本人登录', '请先手动登录', '请本人在 Chrome 中登录', '请先完成身份验证',
                            '请手动完成登录', '需要本人输入验证码', '请本人扫码',
                            '需要人脸验证', '等待审批', '权限不足', '账号被冻结', '登录态已失效', 'HTTP 403'):
            with self.subTest(text=instruction), self.assertRaises(triage.ManualRequired):
                triage.cloud_phase([self.login_check + '，' + instruction], [])
        self.assertEqual(triage.cloud_phase([self.login_check + '，等待短信验证码超时'], []), 'diagnose')
        self.assertTrue(triage.cloud_route('请重新登录').action)
        self.assertTrue(triage.action_for(dict(reason=self.login_check, failure_manual=True)))

    def test_timeout_routes_use_the_actual_wait_and_preserve_personal_steps(self):
        for text in ('商智登录已提交，等待目标自营店超时', '等待页面跳转超时', '等待超时', '接口响应超时',
                     '等待报表超过120秒', '短信验证已通过，等待店铺超时', '扫码登录成功，下载超时',
                     '验证码验证已通过，等待目标自营店超时', '登录失败：等待页面跳转超时',
                     '短信验证码登录成功，等待报表超时'):
            with self.subTest(text=text):
                self.assertEqual(triage.cloud_phase([text], []), 'repair')
        for text in ('手机验证码接收超时', '等待手机验证码超过120秒', '未找到验证码输入框',
                     '验证码输入框未找到', '短信接收超时', '找不到短信验证码控件', '未收到短信验证码',
                     '等待短信验证通过超时', '登录失败：验证码输入框定位失败'):
            with self.subTest(text=text):
                self.assertEqual(triage.cloud_phase([text], []), 'diagnose')
        for text in ('请本人输入短信验证码', '等待本人扫码超时', '请扫描二维码完成登录', '等待滑块验证超时',
                     '刷脸验证超时', '等待审批超时', '等待短信验证码超时，需本人输入验证码',
                     '等待手机验证码超时，HTTP 429', '等待店铺超时，账号已冻结', '登录已过期，等待店铺超时'):
            with self.subTest(text=text), self.assertRaises(triage.ManualRequired):
                triage.cloud_phase([text], [])
        self.assertTrue(triage.manual_action('等待手机验证码超过120秒'))  # Python unchanged

    def test_timeout_overrides_invented_login_requirement_in_cache_and_model(self):
        self.assertEqual(triage.cloud_advice('等待超时', '没等到报表生成', False), (None, False))
        self.assertEqual(triage.cloud_advice('登录成功后页面跳转异常', '需要重新登录', True), (None, False))
        for raw in ('短信未验证通过', '未验证通过', '尚未验证通过', '手机验证未通过', '未登录成功',
                    '等待登录成功超时', '用户未扫码登录成功'):
            with self.subTest(raw=raw):
                self.assertFalse(triage.cloud_route(raw).verified)
        self.job['reason'] = '商智登录已提交，等待目标自营店超时'
        self.queued()
        self.analysis('ai_manual', '需本人输入验证码')
        latest = self.watch()['latest']
        self.assertFalse(latest['failure_manual'])
        self.assertEqual(latest['failure_reason'], self.job['reason'])
        self.analysis()
        self.finish_analysis('没能确认目标店铺', True)
        self.start()
        self.assertIn(self.job['reason'] + '（没能确认目标店铺）', self.turns[0])
        self.assertIn('"phase": "repair"', self.turns[0])
        self.assertFalse(self.watch()['latest']['failure_manual'])

    def test_previous_code_prompt_cleared_before_shop_wait(self):
        self.job['reason'] = '等待目标店铺超时'
        self.f.cloud.logs.return_value = [
            dict(time=self.at(46), level='错误', text=self.job['reason']),
            dict(time=self.at(52), level='信息', text='短信验证已通过'),
            dict(time=self.at(58), level='错误', text='请本人输入验证码'),
            dict(time=self.at(65), level='错误', text='短信验证码为123456')]
        self.queued()
        self.start()
        self.assertIn('"phase": "repair"', self.turns[0])
        self.assertNotIn('123456', self.turns[0])

    def test_sms_diagnosis_persists_and_never_counts_as_business_verification(self):
        self.job['reason'] = '等待手机验证码超过120秒'
        self.queued()
        self.analysis()
        self.finish_analysis('程序没等到验证码', False)
        self.start()
        self.assertIn('等待手机验证码超过120秒（程序没等到验证码）', self.turns[0])
        self.assertIn('只读排查', self.turns[0])
        self.assertIn('禁止操作浏览器', self.turns[0])
        self.assertNotIn('静默重跑本次业务', self.turns[0])
        binding = json.loads(db.fetch_one('SELECT binding FROM local_t3_runs')['binding'])
        self.assertEqual(binding['workflow']['phase'], 'diagnose')
        self.finish(cause='程序没等到验证码', fix='调整定位', verification='自报通过')
        self.assertEqual(self.case()['state'], 'failed')
        self.assertIn('未重跑', self.case()['note'])
        self.assertEqual(len(self.turns), 1)
        self.versions.assert_not_called()

    def test_code_locator_in_current_log_cannot_retry_or_send(self):
        self.job['reason'] = '页面等待超时'
        self.f.cloud.logs.return_value = [dict(time=self.at(50),level='错误',text='验证码输入框未找到')]
        self.sync()
        self.assertTrue(self.debug().json()['opened'])
        self.assertIn('"phase": "diagnose"', self.turns[0])
        self.finish(status='retry', error='定位仍有问题')
        self.assertEqual(len(self.turns), 1)
        self.assertEqual(self.case()['state'], 'failed')
        self.assertFalse(self.sent)
        self.versions.assert_not_called()

    def test_verification_found_in_thread_returns_to_original_analysis(self):
        self.job['reason'] = '等待目标店铺超时'
        self.queued()
        self.start()
        self.finish(status='retry', error='短信接收超时')
        self.assertIn('"phase": "diagnose"', self.turns[-1])
        self.finish(status='manual', error='页面明确要求本人输入短信验证码')
        self.assertEqual(self.case()['state'], 'human')
        self.assertTrue(self.watch()['latest']['maintenance']['has_thread'])
        self.assertTrue(self.debug(open_only=True).json()['opened'])
        self.start()
        self.assertEqual(len(self.starts), 1)
        self.assertEqual(len(self.turns), 2)
        self.assertEqual([r['event'] for r in db.fetch_all('SELECT event FROM repair_notices')], ['attention'])
        self.versions.assert_not_called()

    def test_explicit_verification_in_latest_logs_overrides_ordinary_timeout(self):
        self.job['reason'] = '等待目标店铺超时'
        self.queued()
        self.f.cloud.logs.return_value = [
            dict(time=self.at(45),level='错误',text=self.job['reason']),
            dict(time=self.at(49),level='信息',text='请本人扫码登录')]
        self.start()
        self.assertEqual(self.case()['state'], 'human')
        self.assertFalse(self.starts)
        for secret in ('验证码为123456', '验证码 123456', '123456 是您的验证码', '短信动态码是123456'):
            self.assertEqual(triage.clean(secret), '')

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
        self.finish(cause='日期错误',fix='调整',verification='通过')
        self.assertEqual(self.case()['state'],'analyzing')
        self.assertEqual(self.case()['thread_id'],self.thread)
        self.assertEqual(len(self.turns), 2)
        self.assertEqual(self.toggle(False).status_code,200)
        self.finish(receipt='om_test')
        self.assertEqual(self.case()['state'],'failed')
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
        self.assertEqual(self.case()['state'],'analyzing')
        db.execute('UPDATE repair_cases SET created=?',(self.at(3601),))
        local_guard.sweep()
        self.assertEqual(self.case()['state'],'failed')
        original = self.history()[0]
        self.assertEqual(original['maintenance']['label'], '失败')
        self.assertTrue(original['maintenance']['has_thread'])
        self.assertTrue(desktop.reserved())
        self.assertIn('60 分钟', original['maintenance']['note'])
        self.assertEqual(original['reason'], self.job['reason'])
        self.assertTrue(self.watch()['latest']['maintenance']['busy'])
        local_dispatch.check_threads(overdue=True, factory=lambda path:self.call)
        self.assertEqual(self.case()['state'],'failed')
        self.assertFalse(desktop.reserved())
        self.assertFalse(self.watch()['latest']['maintenance']['busy'])
        self.assertEqual(local_notice.deliver(self.lark),'sent')
        self.assertIn('red',str(self.sent))
        self.job.update(started=self.at(22), ended=self.at(14), state='success', machine='B')
        self.sync()
        self.assertNotIn('maintenance', self.history()[0])

    def review_report(self):
        self.queued()
        db.execute('UPDATE repair_cases SET created=?', (self.at(40),))
        # Existing pre-upgrade cases still consume independent CloudReport files.
        db.execute("UPDATE local_t3_runs SET binding=json_remove(binding,'$.workflow','$.title')")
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

    def test_independent_proof_after_interjection(self):
        self.queued()
        self.start()
        self.interjection = True
        self.proof_overrides = dict(latest='human')
        self.finish(cause='报表为空', fix='调整', verification='数量一致')
        self.assertEqual(len(self.turns), 2)
        self.assertTrue(desktop.reserved())
        self.interjection = False
        self.proof_overrides = {}
        self.finish(receipt='om_received')
        self.release()
        self.assertFalse(desktop.reserved())
        self.assertEqual(self.case()['state'], 'succeeded')

    def test_stale_proof_after_interjection(self):
        self.queued()
        self.start()
        self.interjection = True
        self.finish(cause='报表为空', fix='调整', verification='数量一致')
        self.assertEqual(self.case()['state'], 'failed')
        self.assertEqual(len(self.turns), 1)

    def test_recovery_without_release_or_synthetic_version(self):
        self.queued()
        self.changed = False
        self.start()
        self.finish(cause='同步慢', verification='数据一致', code_changed=False)
        self.finish(receipt='om_recovered')
        self.assertEqual(self.case()['state'], 'succeeded')
        self.assertIsNone(self.case()['published'])
        self.assertEqual(len(self.turns), 2)
        for message in self.turns:
            self.assertIn('异常开始北京时间', message)
            self.assertIn('异常结束北京时间', message)
            self.assertIn('业务日期提示', message)
        self.assertIn('重跑恢复，未发版', self.history()[0]['maintenance']['summary']['verification'])
        binding = json.loads(db.fetch_one('SELECT binding FROM local_t3_runs')['binding'])
        cloud_proof.changelog(binding, self.case()['id'], '未发版')
        log = (self.path/'docs'/'CHANGELOG.md').read_text(encoding='utf8')
        self.assertEqual(log.count(self.case()['id']), 1)
        self.assertIn('未发版', log)
        self.assertFalse(self.versions.called)
        self.assertFalse(desktop.reserved())

    def test_missing_independent_proof_even_without_changes(self):
        self.queued()
        self.changed = self.produce = False
        self.start()
        self.finish(cause='同步慢', verification='数据一致', code_changed=False)
        self.assertEqual(self.case()['state'], 'failed')
        self.assertEqual(len(self.turns), 1)

    def test_drift_during_release_cannot_become_baseline(self):
        self.queued()
        self.start()
        self.verify_and_notify()
        self.code.write_text('unverified')
        self.finish(versionId=str(uuid4()), version=9)
        self.assertEqual(self.case()['state'], 'failed')
        self.assertFalse(self.versions.called)
        self.assertFalse((self.path/'docs'/'CHANGELOG.md').exists())
        grant = json.loads(db.fetch_one('SELECT binding FROM cloud_t3_grants')['binding'])
        self.assertEqual(grant['source'], self.case()['baseline'])

    def test_claim_of_no_change_conflicts_with_flow(self):
        self.queued()
        self.start()
        self.finish(cause='同步慢', fix='无修改', verification='数据一致', code_changed=False)
        self.assertEqual(self.case()['state'], 'failed')
        self.assertEqual(len(self.turns), 1)

    def test_unrelated_success_during_repair(self):
        self.queued()
        self.start()
        self.job.update(state='success', started=self.at(20), ended=self.at(10), machine='B')
        self.sync()
        self.finish(cause='同步慢', fix='调整', verification='数据一致')
        self.assertEqual(self.case()['state'], 'failed')
        self.assertEqual(len(self.turns), 1)

    def test_empty_logs_read_only(self):
        self.queued()
        self.f.cloud.logs.return_value = []
        self.start()
        self.assertIn('本轮只读排查', self.turns[0])
        self.assertFalse(desktop.reserved())

    def test_missing_package_mapping_read_only(self):
        self.queued()
        (db.DATA_DIR/'maintenance-packages'/(self.app+'.json')).unlink()
        self.start()
        self.assertIn('本轮只读排查', self.turns[0])
        self.assertFalse(desktop.reserved())

    def test_webhook_code_is_not_a_message_receipt(self):
        self.queued()
        self.start()
        self.finish(cause='同步慢', fix='调整', verification='数据一致')
        self.finish(receipt='code=0')
        self.assertEqual(self.case()['state'], 'failed')
        self.assertEqual(len(self.turns), 2)

    def test_desktop_admission_and_registration_clock(self):
        self.queued()
        self.assertGreater(self.case()['created'], self.job['ended'])
        with desktop.controller_round:
            self.start()
        self.assertFalse(self.starts)
        with db.transaction() as conn:
            token = desktop.claim(conn, 'controller', 'python', 'another')
        self.start()
        self.assertFalse(self.starts)
        db.execute('DELETE FROM repair_desktops WHERE token=?', (token,))
        self.start()
        self.assertTrue(desktop.reserved())
        self.assertEqual(len(self.starts), 1)

    def test_source_guide_and_scratch_do_not_change_digest(self):
        self.queued()
        for directory in ('work', 'DOCS', '.venv'):
            (self.path/directory).mkdir()
            (self.path/directory/'temp.py').write_text('v2')
        (self.path/'AGENTS.md').write_text('guide updated')
        self.assertEqual(local_admin.source_digest(self.path), self.case()['baseline'])
        (self.path/'AGENTS.md').unlink()
        self.start()
        self.assertFalse(self.starts)

    def test_empty_repair_fields(self):
        for field in ('cause', 'verification', 'fix'):
            data = dict(request='unique', phase='repair', status='ok', cause='原因', verification='核验',
                        fix='修改', code_changed=True)
            data[field] = '   '
            message = dict(role='assistant', runId='one', text='SPIDERFLY_RESULT ' + json.dumps(data))
            with self.assertRaises(ValueError):
                cloud_workflow.parse([message], 'one', data)

    def test_changelog_failure_does_not_change_success(self):
        self.queued()
        self.start()
        self.verify_and_notify()
        (self.path/'docs').write_bytes(b'blocked')
        with self.assertLogs(cloud_proof.__name__, level='WARNING'):
            self.release()
        self.assertEqual(self.case()['state'], 'succeeded')
        self.assertEqual(self.case()['published'], 'v9')
        self.assertEqual((self.path/'docs').read_bytes(), b'blocked')

    def test_duplicate_batch_reserved_before_send(self):
        self.queued()
        self.start()
        row = self.case()
        db.execute('INSERT INTO repair_effects VALUES(?,?,?,?,?,?)',
                   (row['asset'], self.now.date().isoformat(), 'notify', 'business', row['id'], None))
        self.finish(cause='超时', fix='调整', verification='核对一致')
        self.assertEqual(self.case()['state'], 'failed')
        self.assertEqual(len(self.turns), 1)

    def test_no_change_different_online_package_stops_before_notify(self):
        self.queued()
        self.changed = False
        self.start()
        self.proof_overrides = dict(online_digest='b'*64)
        self.finish(cause='超时', verification='核对一致')
        self.assertEqual(self.case()['state'], 'failed')
        self.assertEqual(len(self.turns), 1)

    def test_identity_changed_stops_before_notify(self):
        self.queued()
        self.start()
        self.identity.side_effect = [None, cloud_proof.yingdao_read.Unavailable()]
        self.finish(cause='超时', fix='调整', verification='核对一致')
        self.assertEqual(self.case()['state'], 'failed')
        self.assertEqual(len(self.turns), 1)

    def test_log_read_failure_read_only(self):
        self.queued()
        self.f.cloud.logs.side_effect = cloud_proof.yingdao_read.Unavailable()
        self.start()
        self.assertIn('本轮只读排查', self.turns[0])
        self.assertFalse(desktop.reserved())

    def test_publish_read_retry_only(self):
        self.queued()
        self.start()
        self.verify_and_notify()
        version = str(uuid4())
        item = dict(versionId=version, version=9, versionStatus='Publish', isOnlineVersion=True,
                    appId=self.app, updateTime=db.utc_now())
        self.versions.side_effect = [cloud_proof.yingdao_read.Unavailable(), dict(items=[]), dict(items=[item])]
        self.finish(versionId=version, version=9)
        self.assertEqual(self.versions.call_count, 3)
        self.assertEqual(len(self.turns), 3)
        self.assertEqual(self.case()['state'], 'succeeded')

    def test_automatic_discovery_still_skips_old_failures(self):
        self.enable()
        db.execute('UPDATE cloud_t3_grants SET since=?', (self.at(8000),))
        self.job.update(started=self.at(4010), triggered=self.at(4011), ended=self.at(4000))
        self.sync()
        self.assertIsNone(self.case())
        self.assertFalse(self.starts)

    def test_changelog_rejects_hardlink(self):
        self.queued()
        self.start()
        self.verify_and_notify()
        (self.path/'docs').mkdir()
        (self.path/'docs'/'CHANGELOG.md').hardlink_to(self.code)
        with self.assertLogs(cloud_proof.__name__, level='WARNING'):
            self.release()
        self.assertEqual(self.case()['state'], 'succeeded')
        self.assertEqual(self.code.read_text(), 'v1')
