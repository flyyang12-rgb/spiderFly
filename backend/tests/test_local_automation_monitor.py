import copy
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from app.services import local_automation_monitor as monitor, local_automation_review as review
from tests.test_local_automation_judge import CONFIG, task


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack(); self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.object(monitor, 'DATA_DIR', self.root))
        self.stack.enter_context(patch.object(monitor, '_stop', threading.Event()))
        self.stack.enter_context(patch.object(monitor, '_thread', None))
        self.stack.enter_context(patch.object(monitor, 'configured', return_value=True))
        self.sender = self.stack.enter_context(patch.object(monitor, 'FeishuNotifier'))
        self.item = task(); self.item['source_label'] = 'Qoder CN'; self.item['projects'] = [{'name': '项目A'}]
        self.data = {'tasks': [self.item], 'sources': [{'id': 'qoder-cn', 'status': 'ready'}], 'judge': CONFIG, 'machine': '测试电脑'}
        self.stack.enter_context(patch.object(review, 'assess', side_effect=lambda: copy.deepcopy(self.data)))
        self.stack.enter_context(patch.object(review, 'evaluate_task', side_effect=lambda task, config: task.get('evaluation')))
        self.stack.enter_context(patch.object(monitor.sources, 'overview', side_effect=lambda **kw: copy.deepcopy(self.data)))
        monitor.save_settings(True)

    def result(self, run_id, kind, hint='本次输入缺失，未能生成报表。'):
        self.item['latest_run'].update(id=run_id, started_at=datetime.now(timezone.utc).isoformat(), state={'kind': 'success'})
        self.item['evaluation'] = {'kind': kind, 'hint': hint, 'provider': 'DeepSeek', 'label': kind}

    def test_new_failure_once_recovery_once_and_persistent_restart_dedup(self):
        self.result('failed-run', 'failed')
        monitor.check_once(); monitor.check_once()
        self.assertEqual(self.sender.return_value.send_local_automation_result.call_count, 1)
        # SQLite is reopened for every check, including after a simulated restart.
        with patch.object(monitor, '_last_checked', None): monitor.check_once()
        self.assertEqual(self.sender.return_value.send_local_automation_result.call_count, 1)
        self.result('fixed-run', 'success', '报表已生成，数据完整。')
        monitor.check_once(); monitor.check_once()
        calls = self.sender.return_value.send_local_automation_result.call_args_list
        self.assertEqual(len(calls), 2)
        self.assertFalse(calls[0].kwargs['recovered']); self.assertTrue(calls[1].kwargs['recovered'])
        self.assertEqual(calls[1].kwargs['note'], '报表已生成，数据完整。')

    def test_historical_runs_initial_success_and_unknown_never_notify(self):
        self.result('old', 'failed'); self.item['latest_run']['started_at'] = '2020-01-01T00:00:00Z'
        monitor.check_once()
        self.result('new', 'success'); monitor.check_once()
        self.result('uncertain', 'unknown'); monitor.check_once()
        self.sender.assert_not_called()

    def test_observed_active_run_remains_eligible_while_model_is_pending(self):
        self.result('active', 'running'); self.item['latest_run']['started_at'] = '2020-01-01T00:00:00Z'
        monitor.check_once()
        self.item['evaluation'].update(kind='unknown', hint='正在判断'); monitor.check_once()
        self.item['evaluation'].update(kind='failed', hint='数据下载失败，未生成简报。'); monitor.check_once()
        self.sender.return_value.send_local_automation_result.assert_called_once()

    def test_old_judgment_after_new_run_or_deletion_cannot_alert(self):
        self.result('old', 'failed')
        current = copy.deepcopy(self.data); current['tasks'][0]['latest_run']['id'] = 'new'
        for tasks in (current['tasks'], []):
            with patch.object(monitor.sources, 'overview', return_value={**current, 'tasks': tasks}): monitor.check_once()
        self.sender.assert_not_called()

    def test_notification_error_does_not_change_verdict_or_retry(self):
        self.result('bad', 'failed')
        self.sender.return_value.send_local_automation_result.side_effect = RuntimeError('private token')
        monitor.check_once(); monitor.check_once()
        self.assertEqual(self.sender.return_value.send_local_automation_result.call_count, 1)
        self.assertEqual(self.item['evaluation']['kind'], 'failed')
        self.assertNotIn('private', str(monitor.status()))
        self.assertIn('未确认送达', monitor.status()['notification_hint'])

    def test_rejudging_the_same_run_suppresses_a_notification_from_its_old_verdict(self):
        self.result('same-run', 'failed')
        for current in ({'kind': 'unknown', 'hint': '正在判断', 'judging': True},
                        {'kind': 'success', 'hint': '检查完了，没有旧分支。'}):
            with patch.object(review, 'evaluate_task', return_value=current):
                monitor.check_once()
        self.sender.assert_not_called()

    def test_same_run_manual_correction_sends_recovery_once_and_does_not_repeat_old_alert(self):
        self.result('same-run', 'failed'); monitor.check_once()
        self.item['evaluation'].update(kind='unknown', hint='正在判断', judging=True)
        monitor.check_once()
        self.assertEqual(self.sender.return_value.send_local_automation_result.call_count, 1)
        self.result('same-run', 'success', '检查完了，没有旧分支。')
        monitor.check_once(); monitor.check_once()
        self.assertEqual(self.sender.return_value.send_local_automation_result.call_count, 2)
        self.assertTrue(self.sender.return_value.send_local_automation_result.call_args.kwargs['recovered'])
        self.result('same-run', 'failed'); monitor.check_once()
        self.assertEqual(self.sender.return_value.send_local_automation_result.call_count, 2)

    def test_disabled_or_unavailable_source_never_sends_and_deleted_task_loses_incident(self):
        monitor.save_settings(False); self.result('bad', 'failed'); monitor.check_once()
        self.sender.assert_not_called()
        monitor.save_settings(True); self.result('bad2', 'failed')
        self.data['sources'][0]['status'] = 'unavailable'; monitor.check_once()
        self.sender.assert_not_called()
        self.data['sources'][0]['status'] = 'ready'; monitor.check_once()
        self.data['tasks'] = []; monitor.check_once()
        with monitor._db() as conn: self.assertEqual(conn.execute('SELECT COUNT(*) FROM observations').fetchone()[0], 0)

    def test_distinct_software_project_account_scopes_do_not_share_incidents(self):
        self.result('bad', 'failed'); self.item['_source_scope'] = 'sourceA'; monitor.check_once()
        self.item['_source_scope'] = 'sourceB'; self.result('good', 'success'); monitor.check_once()
        self.assertEqual(self.sender.return_value.send_local_automation_result.call_count, 1)

    def test_background_checker_runs_without_page_requests_and_stops(self):
        completed = threading.Event()
        with patch.object(monitor, 'check_once', side_effect=lambda: completed.set()), patch.object(review, 'startup'), patch.object(review, 'shutdown') as shutdown:
            monitor.start()
            self.assertTrue(completed.wait(3))
            thread = monitor._thread
            monitor.start(); self.assertIs(thread, monitor._thread)
            monitor.stop(); self.assertFalse(thread.is_alive())
            shutdown.assert_called_once()

    def test_switch_rechecked_after_source_read_and_api_configuration_required(self):
        self.result('bad', 'failed')
        def changed(**kwargs):
            monitor.save_settings(False)
            return copy.deepcopy(self.data)
        with patch.object(monitor.sources, 'overview', side_effect=changed): monitor.check_once()
        self.sender.assert_not_called()
        with patch.object(monitor, 'configured', return_value=False):
            with self.assertRaisesRegex(ValueError, '管理配置'): monitor.save_settings(True)
