"""Offline tests. Never talk to a real Yingdao tenant or use a developer project."""
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from threading import Event, Lock, Thread
from uuid import uuid4

from fastapi.testclient import TestClient
from app import database as db, main
from app.security import ready_user
from app.services import watch_sync as sync, yingdao_read as yd
from app.services import local_automation_sources as sources, local_automation_clients as clients


class Watches(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.object(db, 'DATA_DIR', self.root))
        stack.enter_context(patch.object(db, 'DB_PATH', self.root / 'example.db'))
        stack.enter_context(patch.object(sync, '_clients', {}))
        stack.enter_context(patch.object(sync, '_log_scan_cache', {}))
        stack.enter_context(patch.object(sync, '_wake'))
        stack.enter_context(patch.object(sync, '_stop', Event()))
        stack.enter_context(patch.object(sync.ai_settings, '_crypt', side_effect=lambda value, decrypt: value))
        stack.enter_context(patch.object(yd, '_pace'))
        self.api = stack.enter_context(patch.object(yd.Client, '_request', return_value={'data': {'accessToken':'synthetic'}}))
        db.init_db()
        db.init_db()
        for i in (1, 2):
            db.execute("INSERT INTO users (username,display_name,password_hash,created_at,updated_at) VALUES(?,?,'-','-','-')", (str(i),str(i)))
        self.me = {'id':1, 'role':'operator'}
        stack.enter_context(patch.dict(main.app.dependency_overrides, {ready_user:lambda: self.me}))
        self.client = TestClient(main.app, headers={'Origin':'http://testserver'})
        self.addCleanup(self.client.close)
        self.app = str(uuid4())
        self.job = str(uuid4())
        self.form = dict(app_uuid=self.app, name='订单同步', tables=['订单','订单','退款'], project=r'D:\项目\订单同步')
        self.base = '/api/my-automations'
        self.post = lambda path, data: self.client.post(self.base + path, json=data)

    def test_access_is_user_scoped_and_cancel_does_not_call_yingdao(self):
        self.assertEqual(self.client.post(self.base+'/watches', json=self.form, headers={'Origin':'http://other'}).status_code, 403)
        self.assertEqual(self.post('/watches', self.form).status_code, 200)
        self.assertEqual(self.post('/watches', self.form).status_code, 409)
        self.assertEqual(self.post('/watches', dict(self.form, revision=1)).status_code, 200)
        self.assertEqual(self.post('/watches', dict(self.form, revision=1)).status_code, 409)
        self.assertEqual(self.client.get(self.base).json()['watches'][0]['tables'], ['订单','退款'])
        self.me['id'] = 2
        self.assertEqual(self.client.get(self.base).json()['watches'], [])
        self.assertEqual(self.post('/watches', self.form).status_code, 200)
        self.assertEqual(self.client.get(self.base+'/1/history').status_code, 404)
        self.assertEqual(self.client.get(self.base+'/1/jobs/'+self.job+'/logs').status_code, 404)
        self.assertEqual(self.post('/1/remove', {}).status_code, 404)
        self.me['id'] = 1
        self.assertEqual(self.post('/1/remove', {}).status_code, 200)
        self.assertEqual(len(sync.watch_rows(2)),1)
        self.api.assert_not_called()

    def test_sync_pagination_history_and_redaction(self):
        self.post('/watches',self.form)
        self.assertTrue(self.post('/connect',dict(key='synthetic-key', secret='never-echo')).json()['connected'])
        row = db.fetch_one('SELECT w.*, a.revision AS key_revision FROM automation_watches w JOIN personal_yingdao a USING(owner)')
        new = dict(robotUuid=self.app, jobUuid=str(uuid4()), status='finish', startTime=str(datetime.now(yd.CN).date())+' 13:00:00')
        old = dict(new, jobUuid=self.job, status='error', startTime=new['startTime'].replace('13:', '08:'), remark='token=never-echo')
        self.api.side_effect = [{'data':{'dataList':[new], 'hasData':True, 'nextId':35}},
                                {'data':{'dataList':[old, new], 'hasData':False}},
                                {'data':{'logs':[]}},
                                {'data':[dict(robotUuid=self.app, robotName='订单同步新版')]},
                                {'data':[dict(scheduleUuid='a', robotList=[{'robotUuid':self.app}], cronInterface={'type':'week'},
                                              robotClientList=[dict(robotClientName='甲机')]),
                                          dict(scheduleUuid='b', robotList=[{'robotUuid':self.app}], robotClientList=[],
                                               cronInterface={'type':'day', 'hour':8, 'minute':35})]},
                                {'data':{'logs':[{'level':'ERROR','content':'password=never-echo'}]}}]
        sync.sync_one(row)
        sync.sync_plans(1, [row])
        self.assertEqual(self.api.call_args_list[2].args[1]['cursorId'], 35)
        data = self.client.get(self.base).json()
        self.assertNotIn('never-echo',str(data))
        watch = data['watches'][0]
        self.assertEqual(watch['name'], '订单同步新版')
        self.assertEqual(watch['latest']['state'],'success')
        self.assertEqual(watch['failures'],1)
        self.assertEqual([(p['frequency'], p['clock']) for p in watch['plans']], [('每周', ''), ('每日', '08:35')])
        self.assertEqual([p['machine'] for p in watch['plans']], ['甲机', ''])
        self.assertEqual(len(self.client.get(self.base+'/1/history').json()['runs']),2)
        self.assertEqual(self.client.get(self.base+'/1/jobs/'+str(uuid4())+'/logs').status_code,404)
        logs = self.client.get(self.base+'/1/jobs/'+self.job+'/logs').json()
        self.assertNotIn('never-echo',str(logs))
        self.assertEqual(logs['logs'][0]['level'],'ERROR')
        self.api.side_effect = yd.Unavailable('暂时不可用')
        sync.sync_one(row)
        self.assertTrue(sync.watch_rows(1)[0]['sync_error'])
        self.assertEqual(self.post('/disconnect',{}).status_code,200)
        self.assertIsNone(sync.watch_rows(1)[0]['latest'])

    def _cloud_watch(self):
        self.assertEqual(self.post('/watches', self.form).status_code, 200)
        sync.connect(1, 'test', 'test')
        row = db.fetch_one('SELECT w.*, a.revision AS key_revision FROM automation_watches w JOIN personal_yingdao a USING(owner)')
        return row, sync.connection(1)[1]

    def test_cloud_failure_is_read_only_even_for_local_admin(self):
        self.me['role'] = 'super_admin'
        row, client = self._cloud_watch()
        stamp = datetime.now(yd.CN).isoformat()
        job = dict(job_uuid=self.job, started=stamp, triggered=stamp, ended=stamp,
                   state='failed', reason='报表下载超时', machine='test')
        with patch.object(client, 'jobs', return_value=[job]):
            sync.sync_one(row)
        watch = self.client.get(self.base).json()['watches'][0]
        self.assertEqual(watch['latest']['state'], 'failed')
        self.assertFalse({'can_maintain', 'maintenance_enabled', 'can_observe', 'can_debug_cloud'} & watch.keys())
        self.assertNotIn('maintenance', watch['latest'])
        self.assertNotIn('maintenance', self.client.get(self.base+'/1/history').json()['runs'][0])
        for action in ('maintenance', 'maintenance/debug', 'maintenance/manual-check', 'repair-observation'):
            response = self.post('/1/'+action, dict(enabled=True, revision=1))
            self.assertIn(response.status_code, (404,405))
        self.assertFalse(db.fetch_all('SELECT 1 FROM repair_cases'))
        self.assertFalse(db.fetch_all('SELECT 1 FROM local_t3_runs'))
        with db.connection() as conn:
            for table in ('cloud_t3_grants', 'cloud_t3_attempts', 'repair_observers', 'repair_approvals'):
                self.assertFalse(db.table_exists(conn, table))

    def test_five_minutes_between_plan_scans_includes_detail_fetch_time(self):
        row, client = self._cloud_watch()
        with patch.object(client, 'apps', return_value={}), patch.object(client, 'query', return_value={'data': []}) as query, \
             patch.object(yd.time, 'monotonic', return_value=1000) as clock:
            sync.sync_plans(1, [row])
            clock.return_value = 1075
            self.assertEqual(sync._plan_delay([1]), 225)
            clock.return_value = 1299
            sync.sync_plans(1, [row])
            query.assert_called_once()
            clock.return_value = 1300
            sync.sync_plans(1, [row])
            self.assertEqual(query.call_count, 2)

    def test_refresh_plans_bypasses_cache_but_list_reads_do_not(self):
        row, client = self._cloud_watch()
        schedule = dict(scheduleUuid='s', enabled=True)
        detail = dict(robotList=[dict(robotUuid=self.app)], robotClientList=[dict(robotClientName='新机器')],
                      cronInterface=dict(type='day', hour=17, minute=35))
        with patch.object(client, 'apps', return_value={}), patch.object(client, 'query', side_effect=[
                {'data':[]}, {'data':[schedule]}, {'data':detail}, {'data':[schedule]}, {'data':dict(detail, enabled=False)}
        ]) as query:
            sync.sync_plans(1, [row])
            self.assertFalse(self.client.get(self.base).json()['watches'][0]['plans'])
            query.assert_called_once()
            self.assertEqual(self.post('/refresh-plans', {}).json(), {'refreshed':True})
            plan, = self.client.get(self.base).json()['watches'][0]['plans']
            self.assertEqual((plan['clock'], plan['machine']), ('17:35', '新机器'))
            self.assertEqual(query.call_count, 3)
            self.assertEqual(query.call_args_list[1].args[0], yd.DISPATCH + 'schedule/list')
            self.assertTrue(query.call_args_list[1].args[1]['enabled'])
            self.assertTrue(self.post('/refresh-plans', {}).json()['refreshed'])
            self.assertEqual(sync.watch_rows(1)[0]['plans'], [])
            self.assertIsNone(sync.watch_rows(1)[0]['synced_at'])

    def test_plan_refresh_failed_detail_keeps_snapshot_and_manual_retry_is_immediate(self):
        row, client = self._cloud_watch()
        original = dict(scheduleUuid='s', robotList=[dict(robotUuid=self.app)], robotClientList=[],
                        cronInterface=dict(type='day', hour=7, minute=9))
        with patch.object(client, 'apps', return_value={}), patch.object(client, 'query', side_effect=[
            {'data':[original]}, {'data':[dict(scheduleUuid='s')]}, yd.Unavailable('never-echo'), {'data':[]}
        ]) as query:
            sync.sync_plans(1, [row])
            failure = self.post('/refresh-plans', {})
            self.assertEqual(failure.status_code, 503)
            self.assertNotIn('never-echo', failure.text)
            sync.sync_plans(1, [row])
            self.assertEqual(query.call_count, 3)
            watch, = sync.watch_rows(1)
            self.assertTrue(watch['plan_error'])
            self.assertEqual(watch['plans'][0]['clock'], '07:09')
            self.assertTrue(self.post('/refresh-plans', {}).json()['refreshed'])
            watch, = sync.watch_rows(1)
            self.assertFalse(watch['plans'] or watch['plan_error'])
            self.assertNotIn('plan_retry', client._cache)

    def test_plan_refresh_is_private_and_reconnect_rejects_late_result(self):
        row, client = self._cloud_watch()
        self.assertEqual(self.client.post(self.base+'/refresh-plans', json={}, headers={'Origin':'http://other'}).status_code, 403)
        with patch.object(client, 'plans') as plans:
            self.me['id'] = 2
            self.assertEqual(self.post('/refresh-plans', {'owner':1}).status_code, 422)
            self.assertFalse(self.post('/refresh-plans', {}).json()['refreshed'])
            self.post('/watches', self.form)
            self.assertFalse(self.post('/refresh-plans', {}).json()['refreshed'])
            plans.assert_not_called()
            self.me['id'] = 1
            def reconnect(*args, **kwargs):
                sync.connect(1, 'new', 'test')
                return {self.app:{'old':{'clock':'09:30'}}}
            plans.side_effect = reconnect
            self.assertEqual(self.post('/refresh-plans', {}).status_code, 503)
            for owner in (1, 2):
                watch, = sync.watch_rows(owner)
                self.assertFalse(watch['plans'] or watch['plan_error'])

    def test_concurrent_manual_refreshes_share_one_scan(self):
        row, client = self._cloud_watch()
        entered, waiting = Event(), Event()
        mutex = Lock()
        class ObservedLock:
            def __enter__(self):
                if mutex.locked():
                    waiting.set()
                mutex.acquire()
            def __exit__(self, *args):
                mutex.release()
        def scan(stop, *, force):
            entered.set()
            self.assertTrue(force and waiting.wait(3))
            return {}
        results = []
        def refresh():
            results.append(sync.sync_plans(1, [row], manual=True))
        with patch.object(client, 'plan_lock', ObservedLock()), patch.object(client, 'plans', side_effect=scan) as plans:
            first, second = Thread(target=refresh), Thread(target=refresh)
            first.start()
            self.assertTrue(entered.wait(3))
            second.start()
            for thread in (first, second):
                thread.join(5)
            self.assertEqual(results, [True, True])
            plans.assert_called_once()

    def test_cloud_rename_without_runs_survives_old_history(self):
        row, client = self._cloud_watch()
        self.me['id'] = 2
        self.assertEqual(self.post('/watches', self.form).status_code, 200)
        old = dict(robotUuid=self.app, robotName='历史名称', jobUuid=self.job,
                   startTime='2020-01-01 08:00:00', status='finish')
        with patch.object(client, 'apps', return_value={self.app:'目录新名'}), \
             patch.object(client, 'plans', return_value={}):
            sync.sync_plans(1, [row])
        watch, = sync.watch_rows(1)
        self.assertEqual(watch['name'], '目录新名')
        self.assertIsNone(watch['latest'])
        self.assertEqual(sync.watch_rows(2)[0]['name'], self.form['name'])
        self.api.return_value = {'data': [old]}
        sync.sync_one(row)
        watch, = sync.watch_rows(1)
        self.assertEqual(watch['latest']['job_uuid'], self.job)
        self.assertEqual(watch['name'], '目录新名')

    def test_missing_cloud_name_keeps_previous_name_and_syncs_plans(self):
        row, client = self._cloud_watch()
        for apps in ({str(uuid4()):'其他应用'}, {self.app:''}, yd.Unavailable()):
            plan = dict(name=str(uuid4()), frequency='不定时')
            with self.subTest(apps=apps), patch.object(client, 'apps', side_effect=[apps]), \
                 patch.object(client, 'plans', return_value={self.app:{'a':plan}}):
                sync.sync_plans(1, [row])
                watch, = sync.watch_rows(1)
                self.assertEqual(watch['name'], self.form['name'])
                self.assertFalse(watch['plan_error'])
                self.assertEqual(watch['plans'][0]['name'], plan['name'])

    def test_cloud_name_updates_during_plan_failure_and_backoff(self):
        row, client = self._cloud_watch()
        with patch.object(client, 'apps', side_effect=[{self.app:'新名'}, {self.app:'再次改名'}]), \
             patch.object(client, 'plans', side_effect=yd.Unavailable()) as plans:
            for expected in ('新名', '再次改名'):
                sync.sync_plans(1, [row])
                watch, = sync.watch_rows(1)
                self.assertEqual(watch['name'], expected)
                self.assertTrue(watch['plan_error'])
            plans.assert_called_once()

    def test_reconnect_discards_inflight_directory(self):
        row, client = self._cloud_watch()

        def reconnect(stop):
            self.assertIs(stop, sync._stop)
            sync.connect(1, 'replacement', 'test')
            return {self.app:'旧连接的名称'}

        with patch.object(client, 'apps', side_effect=reconnect), \
             patch.object(client, 'plans', return_value={}):
            sync.sync_plans(1, [row])
        self.assertNotEqual(sync.connection(1)[0], row['key_revision'])
        self.assertEqual(sync.watch_rows(1)[0]['name'], self.form['name'])

    def test_log_date_level_and_priority(self):
        day = '2026-12-25'
        detect = lambda *lines: sync.detect_log_error(lines, day)
        line = lambda text, time='09:00:00', level='错误': dict(time=time, level=level, text=text)
        self.assertEqual(detect(line('错误', level='信息'), line('异常', level='INFO'),
                                line('历史', '2026-12-24'), line('次日', '2026-12-25T16:00:00Z'),
                                line('未发现异常'), line('无异常。'), line('0 个异常'), line(' ')), '')
        self.assertEqual(detect(line('当天', '2026-12-24T16:00:00Z', 'FATAL')), '当天')
        self.assertEqual(detect(line('早'), line('晚', '12/25/2026 11:00:00', '严重错误')), '晚')
        fault = '【主流程】中第【38】条指令出错: 等待触发文件下载超时'
        self.assertEqual(detect(line('退出', '12:00:00'), line(fault, '2026/12/25 09:24:48', 'Error'),
                                line('中第【1】条指令出错')), fault)
        self.assertEqual(detect(line('无异常，但下载失败 token=secret')), '无异常，但下载失败 [已隐藏]')
        self.assertEqual(len(detect(line('错' * 700))), 600)

    def test_log_failure_retry_cache_and_resolution(self):
        self.post('/watches', self.form)
        sync.connect(1, 'test', 'test')
        row = db.fetch_one('SELECT w.*, a.revision AS key_revision FROM automation_watches w JOIN personal_yingdao a USING(owner)')
        with db.transaction() as conn:
            sync.failure_reason.init_tables(conn)
            conn.execute('UPDATE failure_settings SET enabled=1')
        day = datetime.now(yd.CN).date().isoformat()
        job = dict(job_uuid=self.job, started=None, triggered=day+'T08:00:00', ended=day+'T10:00:00',
                   state='success', reason='原备注', machine='')
        fault = '【主流程】中第【38】条指令出错: 等待触发文件下载超时'
        client = sync.connection(1)[1]
        with patch.object(client, 'jobs', side_effect=lambda _: [
                dict(job), dict(job, job_uuid='old', started='2001-01-01', ended='2001-01-01'),
                dict(job, job_uuid='busy', state='running', started=day+'T07:00:00')]), \
             patch.object(client, 'logs', side_effect=[yd.Unavailable(), RuntimeError(),
                         [dict(time='09:24:48', level='错误', text=fault)], [], []]) as logs:
            for _ in range(2):
                sync.sync_one(row)
                watch = sync.watch_rows(1)[0]
                self.assertFalse(watch['sync_error'])
                self.assertEqual(watch['latest']['state'], 'success')
                self.assertFalse(sync._log_scan_cache)
            for _ in range(2):
                sync.sync_one(row)
                watch = sync.watch_rows(1)[0]
                self.assertEqual(watch['failures'], 1)
                self.assertEqual(watch['latest']['state'], 'failed')
                self.assertEqual(watch['latest']['reason'], fault+'\n影刀备注：原备注')
            self.assertEqual(logs.call_count, 3)
            key = f"{row['id']}:{self.job}"
            self.assertTrue(db.fetch_one("SELECT 1 FROM failure_reasons WHERE source='cloud' AND run_id=?", (key,)))
            result = self.client.post('/api/issue-resolutions', json=dict(source='yingdao_cloud', run_key=key))
            self.assertEqual(result.status_code, 200, result.text)
            job['started'] = day+'T08:01:00'
            sync.sync_one(row)
            sync.sync_one(row)
            self.assertEqual(logs.call_count, 4)
            self.assertEqual(sync.watch_rows(1)[0]['failures'], 0)
            job['ended'] = day+'T10:01:00'
            sync.sync_one(row)
            self.assertEqual(logs.call_count, 5)
            self.assertTrue(all(call.args == (self.job, 1) for call in logs.call_args_list))
            sync.disconnect(1)
            self.assertFalse(sync._log_scan_cache)

    def test_cloud_retry_machine_change_and_notice_receipts(self):
        self.post('/watches', self.form)
        sync.connect(1, 'test', 'test')
        row = db.fetch_one('SELECT w.*, a.revision AS key_revision FROM automation_watches w JOIN personal_yingdao a USING(owner)')
        client = sync.connection(1)[1]
        with db.transaction() as conn:
            sync.failure_reason.init_tables(conn)
            conn.execute('UPDATE failure_settings SET enabled=1')
        day = datetime.now(yd.CN).date().isoformat()
        run = dict(job_uuid=self.job, triggered=day+'T07:20:01', started=day+'T07:20:01',
                   ended=day+'T07:29:00', state='success', machine='A', reason='')
        lines = [dict(time='07:25:54', level='错误', text='旧错误')]
        def current():
            return self.client.get(self.base).json()['watches'][0]['latest']
        def retry():
            sync.sync_one(row)
            return current()
        def read(key):
            return self.post('/notices/cloud/'+key+'/read', {})
        with patch.object(client, 'jobs', side_effect=lambda _: [dict(run)]), patch.object(client, 'logs', return_value=lines):
            first = retry()
            self.assertEqual(first['state'], 'failed')
            key = first['notice_id']
            read_at = read(key).json()['read_at']
            self.assertEqual(read(key).json()['read_at'], read_at)
            self.assertEqual(retry()['notice_read_at'], read_at)
            self.me['id'] = 2
            self.assertEqual(read(key).status_code, 404)
            self.me['id'] = 1
            db.execute("UPDATE failure_reasons SET state='ai',reason='旧分析' WHERE source='cloud'")
            run.update(started=day+'T08:30:00', ended=day+'T08:40:00', machine='B', state='failed', reason='新失败')
            second = retry()
            self.assertNotEqual(second['notice_id'], key)
            self.assertNotIn('notice_read_at', second)
            self.assertEqual(read(key).status_code, 404)
            self.assertEqual(db.fetch_one("SELECT state FROM failure_reasons WHERE source='cloud'")['state'], 'pending')
            run.update(started=day+'T09:57:54', ended=day+'T10:04:34', state='success', reason='')
            lines[:0] = [dict(time='10:04:35', level='错误', text='结束之后'),
                         dict(time='10:04:34.123', level='信息', text='失败0段'),
                         dict(time=day+'T01:57:54Z', level='信息', text='开始')]
            latest = retry()
            self.assertEqual((latest['machine'], latest['state']), ('B', 'success'))
            self.assertNotIn('notice_id', latest)
            self.assertEqual(read(second['notice_id']).status_code, 404)
            self.assertIsNone(db.fetch_one("SELECT 1 FROM failure_reasons WHERE source='cloud'"))
            url = self.base + '/1/jobs/' + self.job + '/logs'
            result = self.client.get(url).json()
            self.assertTrue(result['scoped'])
            self.assertEqual([line['text'] for line in result['logs']], ['失败0段', '开始'])
            self.assertFalse(any(line['is_error'] for line in result['logs']))
            def changed(*args):
                db.execute("UPDATE automation_jobs SET started=? WHERE job_uuid=?", (day+'T11:00:00', self.job))
                return lines
            with patch.object(client, 'logs', side_effect=changed):
                self.assertEqual(self.client.get(url).status_code, 409)

    def test_cloud_overlapping_pages_keep_newer_machine(self):
        client = yd.Client('test', 'test')
        day = datetime.now(yd.CN).date().isoformat()
        current = dict(robotUuid=self.app, jobUuid=self.job, status='success', robotClientName='B',
                       triggerTime=day+'T07:20:01', startTime=day+'T09:57:54')
        previous = dict(current, startTime=current['triggerTime'], status='failed', robotClientName='A')
        with patch.object(client, 'query', side_effect=[
                {'data': {'jobList': [current], 'hasData': True, 'nextId': 2}},
                {'data': {'jobList': [previous], 'hasData': False}}]):
            latest, = client.jobs(self.app)
        self.assertEqual((latest['machine'], latest['state']), ('B', 'success'))

    def test_midnight_and_unattributed_errors(self):
        job = dict(started='2026-12-27T23:58:00+08:00', ended='2026-12-28T00:02:00+08:00')
        lines = [dict(time=t, level='error', text=t or '未知时间')
                 for t in ['00:01:01', '2026-12-27T23:59:00', '2026-12-27T00:01:00', '23:55:00', '']]
        selected, more = sync.attempt_logs(lines, job)
        self.assertEqual([line['time'] for line in selected if line['is_error']], ['00:01:01', '2026-12-27T23:59:00'])
        self.assertFalse(more)
        self.assertFalse(sync.detect_log_error(lines[2:], '2026-12-28', job))
        self.assertTrue(sync.detect_log_error(lines, '2026-12-28', job))

    def test_only_codex_and_legacy_client(self):
        self.assertEqual([item['id'] for item in sources.source_catalog()], ['codex'])
        with patch.object(clients,'_host',return_value={'machine_id':'test'}),patch.object(clients,'_snapshots',{}):
            both = [{'id':k,'family':v} for k,v in clients.SOURCE_FAMILIES.items()]
            clients.accept(8,dict(format=1,machine='test',sources=both,tasks=[{'source_id':'qoder-cn'}]))
            self.assertEqual(clients.snapshot(8)['tasks'],[])
            self.assertEqual(len(clients.snapshot(8)['sources']),1)
            clients.accept(8,dict(format=1,machine='test',sources=both[:1],tasks=[]))
            self.assertEqual(len(clients.snapshot(8)['sources']),1)

    def test_personal_uses_current_login_and_restores_latest_without_cloud(self):
        from app.api import my_automations as api
        from app.services import local_triggers as local
        from datetime import timedelta
        self.assertEqual(self.client.get(self.base+'/personal-apps').status_code, 403)
        self.post('/watches',self.form)
        future = datetime.now(yd.CN).replace(hour=12, minute=0)
        status = dict(taskId=self.job,appId=self.app,appName='订单同步',sourceName='每天采集',
                      createTime=future.isoformat(),statusName='faulted',error='password=do-not-expose')
        old_job = str(uuid4())
        events = [dict(status,taskId=old_job,createTime=(future-timedelta(days=2)).isoformat()),
                  dict(status,sourceName='API'),dict(status,sourceName='订单同步'),dict(status,sourceName='手动运行')]
        scope = {'loggedIn':True,'userId':'fixture'}
        plans = [dict(appId=self.app,appName=None,id='plan',name='每天采集',details={'cron':'0 0 8 * * ?'}, enabled=True),
                 dict(appId=self.app,appName=None,id='weekly',name='每周汇总',cron='0 9 * * 2')]
        def cli(*args):
            if args==('auth','current'): return scope
            if args==('console','trigger','list'): return dict(items=plans)
            if args[:2]==('console','app'): return dict(items=[dict(appId=self.app,appName='订单同步')])
            if args[:3]==('console','task','history'):
                self.assertEqual(args[3:5],('--page','1'))
                return dict(items=events if scope['userId']=='fixture' else [])
            if args[:3]==('console','task','logs'):
                self.assertEqual(args[4],self.job)
                return dict(lines=[dict(level='error',message='token=do-not-expose')],taskId=self.job,nextCursor=9,hasMore=True)
            raise AssertionError(args)
        with patch.object(api,'viewer',return_value={'can_open_local_apps':True}),patch.object(local,'_query',side_effect=cli) as call, patch.object(local,'_visible_jobs',{}),patch.object(local,'_titles',{}):
            current=lambda:self.client.get(self.base+'/personal-apps').json()['watches']
            personal,=current()
            self.assertEqual(personal['name'],'订单同步')
            self.assertEqual([p['frequency'] for p in personal['plans']],['每日','每周'])
            form=dict(self.form,origin='personal',selection=personal['selection'])
            self.assertEqual(self.post('/watches',dict(form,app_uuid=str(uuid4()))).status_code,409)
            self.assertEqual(self.post('/watches',form).status_code,200)
            self.assertEqual(self.post('/watches',form).status_code,409)
            self.assertEqual(personal['latest']['job_uuid'],old_job)
            self.assertNotIn('notice_id', personal['latest'])
            self.assertEqual(personal['latest']['state'],'failed')
            with patch.object(local,'recent',side_effect=yd.Unavailable('temporarily unavailable')):
                self.assertEqual(self.client.get(self.base+'/personal-apps').status_code,503)
            self.assertEqual(current()[0]['latest']['job_uuid'],old_job)
            status["error"] = "【】任务失败，在【主流程】中第11行：出错：京麦弹出短信验证码"
            events.append(status)
            self.assertEqual(current()[0]["latest"]["failure_reason"], "京麦弹出短信验证码")
            self.assertEqual(self.post('/disconnect',{}).status_code,200)
            personal,=current()
            self.assertEqual(personal['latest']['state'],'failed')
            self.assertEqual(personal['latest']['job_uuid'],self.job)
            notice = '/notices/personal/' + personal['latest']['notice_id'] + '/read'
            self.assertEqual(self.post(notice, {}).status_code, 200)
            self.assertTrue(current()[0]['latest']['notice_read_at'])
            self.assertEqual(personal['tables'],['订单','退款'])
            self.assertNotIn('do-not-expose',str(personal))
            self.assertEqual(sync.watch_rows(1)[0]['origin'],'cloud')
            self.assertIsNone(sync.watch_rows(1)[0]['latest'])
            url=self.base+'/'+personal['id']+'/jobs/'+self.job+'/logs'
            logs=self.client.get(url).json()
            self.assertNotIn('do-not-expose',str(logs))
            self.assertEqual(logs['cursor'],9)
            self.me['id']=2
            self.assertEqual(self.post(notice, {}).status_code, 404)
            self.assertEqual(current()[0]['tables'],[])
            self.me['id']=1
            scope['userId']='someone-else'
            self.assertEqual(self.post(notice, {}).status_code, 404)
            self.assertEqual(self.client.get(url).status_code,503)
            self.assertEqual(self.post('/watches',form).status_code,503)
            other,=current()
            self.assertNotEqual(other['id'],personal['id'])
            self.assertFalse(other['project'])
            self.assertIsNone(other['latest'])
            scope['userId']='fixture'
            restored,=current()
            self.assertEqual(restored['tables'],['订单','退款'])
            self.assertEqual(restored['latest']['job_uuid'],self.job)
            plans.clear()
            self.assertEqual(self.client.get(url).status_code,503)
            call.reset_mock()
            self.assertEqual(current(),[])
            self.assertFalse(any(c.args[:3]==('console','task','history') for c in call.call_args_list))
            self.assertFalse(db.fetch_all('SELECT * FROM automation_jobs'))
            self.api.assert_not_called()

    def test_existing_plan_name_can_equal_app_but_old_deleted_and_manual_runs_do_not_match(self):
        from app.services import local_triggers as local
        plan = dict(appId=self.app, appName='订单', name='订单', id='on', enabled=True,
                    createTime='2026-12-01T00:00:00')
        plans = [plan, dict(plan, name='已停用计划', id='off', enabled=False)]
        record = dict(appId=self.app, taskId=self.job, appName='订单', sourceName='订单',
                      createTime='2026-12-06T18:39:00', statusName='faulted')
        events = [dict(record,appId=str(uuid4())), dict(record,sourceType='manual'),
                  dict(record,sourceName='手动运行'), dict(record,sourceType='api'),
                  dict(record,triggerId='off'), dict(record,sourceName='已停用计划'),
                  dict(record,triggerId='deleted'), dict(record,sourceName='已经删除',sourceType='schedule'),
                  dict(record,createTime='2026-11-01T18:39:00')]
        def read():
            apps = local._plans(plans)
            with patch.object(local, '_identity'), patch.object(local, '_query', return_value=dict(items=events)):
                return local.recent('synthetic', apps).get(self.app)
        self.assertIsNone(read())
        events.append(record)
        self.assertEqual(read()['state'],'failed')
        events.append(dict(record,taskId=str(uuid4()),sourceName='「计划」 订单',
                           createTime='2026-12-06T18:51:00',statusName='completed'))
        self.assertEqual(read()['state'],'success')
        plans.append(dict(plan,id='other'))
        self.assertIsNone(read())
        events.append(dict(record,triggerId='on'))
        self.assertEqual(read()['state'],'failed')
        plans[:] = [dict(plan,enabled=False)]
        self.assertEqual(read()['state'],'success')

    def test_same_name_separate_times_and_logs_across_pages(self):
        from app.services import local_triggers as local
        template = dict(appId=self.app, appName='补单', name='补单')
        plans = [dict(template, id='pm', cron='0 30 16 * * ?'), dict(template, id='am', cron='0 11 * * *')]
        morning = dict(appId=self.app, sourceName='补单', taskId=self.job, createTime='2026-12-04T11:00:17',
                       startTime='2026-12-04T16:38:00', statusName='completed')
        late = dict(morning, taskId=str(uuid4()), createTime='2026-12-04T16:30:00',
                    startTime='2026-12-04T16:33:00', statusName='faulted')
        unknown = dict(late, taskId=str(uuid4()), createTime='2026-12-05T16:35:00', startTime='2026-12-05T16:40:00')
        def query(*args):
            if args == ('auth','current'): return dict(loggedIn=True,userId='fixture')
            if args == ('console','trigger','list'): return dict(items=plans)
            if args[:3] == ('console','task','history'):
                return dict(page=int(args[4]),pageSize=2,items=[unknown,morning] if args[4]=='1' else [late])
            if args[:3] == ('console','task','logs'): return dict(taskId=args[4],lines=[])
            raise AssertionError(args)
        with patch.object(local,'_query',side_effect=query),patch.object(local,'_visible_jobs',{}):
            scope, apps = local.current()
            pm, am = apps[self.app]['plans']
            self.assertEqual([(p['clock'],p['latest']['state']) for p in (am,pm)], [('11:00','success'),('16:30','failed')])
            for job in (self.job,late['taskId']):
                self.assertEqual(local.current_logs(scope,self.app,job,0)['logs'],[])
            with self.assertRaises(yd.Unavailable):
                local.current_logs(scope,self.app,unknown['taskId'],0)
            plans[0]['cron'] = '0 30 17 * * ?'
            with self.assertRaises(yd.Unavailable):
                local.current_logs(scope,self.app,late['taskId'],0)

    def test_explicit_clock_lists_and_cloud_results(self):
        times = list(yd.scheduled_plans([dict(rule='0 5 8,16 * * ?'),dict(rule='0 */10 * * * ?')]))
        self.assertEqual([p['clock'] for p in times], ['08:05','16:05',''])
        self.post('/watches',self.form)
        db.execute("""UPDATE automation_watches SET plans_json='[{"rule":"0 5 8,16 * * ?"},{"rule":"0 */10 * * * ?"}]'""")
        today = datetime.now(yd.CN).date().isoformat()
        for clock, start, state in [('08:05:20','16:07:34','failed'), ('16:05:00','16:09:00','success')]:
            db.execute("INSERT INTO automation_jobs VALUES(1,?,?,?,NULL,?,'','')",
                       (clock,today+'T'+start,today+'T'+clock,state))
        times = sync.watch_rows(1)[0]['plans']
        self.assertEqual([p['failures'] for p in times], [1,0,0])
        self.assertEqual(times[1]['latest']['state'],'success')
        self.assertIsNone(times[2]['latest'])
        plans = self.client.get(self.base).json()['watches'][0]['plans']
        self.assertIn('notice_id', plans[0]['latest'])
        self.assertNotIn('notice_id', plans[1]['latest'])

    def test_personal_latest_beyond_page_one_and_identity_change_during_paging(self):
        from app.services import local_triggers as local
        other = str(uuid4())
        apps = local._plans([dict(appId=app,name='定时',id=app) for app in (self.app,other)])
        def event(app):
            return dict(appId=app,taskId=str(uuid4()),sourceName='定时',
                        createTime='2026-12-06T18:39:00',statusName='completed')
        pages = [dict(page=1, items=[event(other) for _ in range(100)]),
                 dict(page=2, items=[event(self.app) for _ in range(100)])]
        with patch.object(local,'_query',side_effect=pages) as query,patch.object(local,'_identity') as identity:
            found = local.recent('scope',apps)
            self.assertEqual(set(found),{other,self.app})
            self.assertEqual(found[self.app]['job_uuid'],pages[1]['items'][0]['taskId'])
            self.assertEqual([call.args[4] for call in query.call_args_list],['1','2'])
            self.assertEqual(identity.call_count,2)
        with patch.object(local,'_query',side_effect=pages),patch.object(local,'_identity',side_effect=['scope',yd.Unavailable()]):
            with self.assertRaises(yd.Unavailable):
                local.recent('scope',apps)
        with patch.object(local,'_query',return_value=pages[0]) as query,patch.object(local,'_identity'):
            with self.assertRaises(yd.Unavailable):
                local.recent('scope',apps)
            self.assertEqual(query.call_count,2)

    def test_dispatch_targets_belong_to_the_schedule_even_without_history(self):
        row, client = self._cloud_watch()
        other = str(uuid4())
        apps = [dict(robotUuid=key, robotName='与计划不同的应用名') for key in (self.app, other)]
        schedules = [
            dict(scheduleUuid='a', robotList=apps, cronInterface=dict(type='day', hour=10, minute=5)),
            dict(scheduleUuid='b'), dict(scheduleUuid='c', enabled=False)]
        details = [dict(robotClientList=[dict(robotClientName=name) for name in (' 甲 ', '甲', '', '乙')]),
                   dict(robotList=apps, cronInterface=dict(type='cron', cronExpression='0 0 11,16 * * ?'),
                        robotClientList=[dict(robotClientName='丙'), {}, None])]
        with patch.object(client, 'apps', return_value={}), patch.object(
                client, 'query', side_effect=[dict(data=schedules), *(dict(data=d) for d in details)]) as query:
            sync.sync_plans(1, [row])
            plans = client.plans(Event())
        self.assertEqual(query.call_count, 3)
        self.assertEqual(plans[self.app], plans[other])
        watch = sync.watch_rows(1)[0]
        self.assertIsNone(watch['latest'])
        self.assertEqual([(p['clock'], p['machine']) for p in watch['plans']],
                         [('10:05', '甲、乙'), ('11:00', '丙'), ('16:00', '丙')])

    def test_plan_name_alone_is_not_a_dispatch_target(self):
        row, client = self._cloud_watch()
        schedule, robot = str(uuid4()), str(uuid4())
        item = dict(scheduleUuid=schedule, robotList=[dict(robotUuid=self.app)],
                    robotClientList=[dict(robotClientName='计划机器')], cronInterface=dict(type='day', hour=9, minute=10))
        detail = dict(robotClientList=[dict(robotClientName='计划机器', uuid=robot)], enabled=True)
        with patch.object(client, 'apps', return_value={}), patch.object(
                client, 'query', side_effect=[dict(data=[item]), dict(data=detail)]):
            sync.sync_plans(1, [row])
        plan = sync.watch_rows(1)[0]['plans'][0]
        self.assertEqual((plan['schedule_id'], plan['client_id'], plan['machine']), (schedule, robot, '计划机器'))

    def test_cloud_schedule_detail_clocks(self):
        rules = [
            dict(type='week', hour=0, minute=0),
            dict(type='monthly', hour='09', minute='05'),
            dict(type='day', hour=24, minute=0),
            dict(type='day', hour=8, minute=60),
            dict(type='day', hour=8, nextTime='2026-12-15 08:35:00'),
            dict(type='day', hour=None, minute='xx'),
            dict(type='minute', hour=0, minute=10),
            dict(type='cron', cronExpression='0 5 8,16 * * ?'),
        ]
        client = yd.Client('synthetic-key', 'synthetic-secret')
        schedules = [dict(scheduleUuid=str(i)) for i in range(len(rules))]
        details = [dict(data=dict(robotList=[dict(robotUuid=self.app)], cronInterface=rule)) for rule in rules]
        with patch.object(client, 'query', side_effect=[dict(data=schedules), *details]):
            plans = client.plans(Event())[self.app].values()
        self.assertEqual([p['clock'] for p in yd.scheduled_plans(plans)],
                         ['00:00', '09:05', '', '', '', '', '', '08:05', '16:05'])

    def test_cloud_async_cache(self):
        from app.services import failure_reason
        self.post('/watches',self.form)
        now = datetime.now(yd.CN).isoformat()
        raw = "【】任务失败，在【主流程】中第11行：出错：推广下载中心未刷出报表"
        with patch.object(sync.ai_settings,"settings",return_value={"key_configured":True}), \
                patch.object(sync.ai_settings,"model_request") as model:
            with db.transaction() as conn:
                failure_reason.init_tables(conn)
                conn.execute("INSERT INTO automation_jobs VALUES(1,?,?,?,?,'failed',?,'')", (self.job,now,now,now,raw))
                conn.execute("UPDATE automation_jobs SET state='failed'")
            latest = self.client.get(self.base).json()["watches"][0]["latest"]
            self.assertEqual(latest["failure_reason"],"推广下载中心未刷出报表")
            self.assertTrue(latest["failure_pending"])
            model.assert_not_called()
            model.return_value = {"choices":[{"finish_reason":"stop","message":{"content":'{"reason":"网页等待超时"}'}}]}
            self.assertTrue(failure_reason.process_next())
            self.assertFalse(failure_reason.process_next())
            self.assertEqual(sync.watch_rows(1)[0]["latest"]["failure_reason"],"推广下载中心未刷出报表（网页等待超时）")
            model.assert_called_once()

    def test_cadences(self):
        for cron, expected in [('0 7,9 * * *','每日'), ('0 9 * * 1-5','每周'), ('0 9 1 * *','每月')]:
            self.assertEqual(yd.cadence({'type':'cron','cronExpress':cron}),expected)
        self.assertEqual(yd.cadence({'type':'once'}),'不定时')
