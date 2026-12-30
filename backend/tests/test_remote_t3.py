"""Remote T3 maintenance tests: simple 3-line prompt dispatched to Agent host and reported back."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from app import config, database as db
from app.repairs import cloud_maintenance, local_dispatch, local_notice, remote_t3
from app.services import host_dispatch, watch_sync
from tests import test_cloud_maintenance, test_hosts

AGENT_ROOT = Path(__file__).resolve().parents[2] / 'agent'
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))
from spiderfly_agent import t3_repair  # noqa: E402


class RemoteT3MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.c = test_cloud_maintenance.CloudMaintenanceTests()
        self.addCleanup(self.c.doCleanups)
        self.c.setUp()
        host_dispatch.init_tables()
        self.enterContext(patch.dict('os.environ', {'SPIDERFLY_T3_REMOTE_HOST': 'test-maintenance-host'}))
        now = db.utc_now()
        self.host_id = db.execute(
            """INSERT INTO agent_hosts
               (machine_id, name, public_key, approval_status, dispatch_enabled,
                agent_dispatch_enabled, interactive_session, agent_version, last_seen_at,
                created_at, updated_at)
               VALUES (?,?,?,'approved',1,1,1,'0.5.6',?,?,?)""",
            (str(uuid4()), 'test-maintenance-host', 'pub', now, now, now),
        )
        # Ensure controller local T3 transport is never called when remote host is configured.
        self.enterContext(patch.object(local_dispatch, 'transport', side_effect=AssertionError('local T3 should not run')))

    def test_simple_prompt_matches_expected_three_lines(self):
        text = remote_t3.simple_prompt(
            r'D:\Workspace\测试部\日报',
            summary='2026-12-29 商品效果报表等待生成超时，已检查 6 次（没找到可下载的新报表）',
        )
        lines = text.splitlines()
        self.assertEqual(lines[0], '按 AGENTS.md 修复异常，验证前不发业务通知，通过后发布并补发通知。')
        self.assertEqual(lines[1], r'目录：D:\Workspace\测试部\日报')
        self.assertEqual(lines[2], '异常：2026-12-29 商品效果报表等待生成超时，已检查 6 次（没找到可下载的新报表）')
        with db.connection() as conn:
            self.assertEqual(
                remote_t3.format_title(conn, '每日_评价抓取', '2026-12-30T06:05:00+00:00'),
                '维护 12-30｜每日_评价抓取',
            )

    def test_cloud_auto_maintenance_dispatches_to_remote_host_and_completes(self):
        self.c.enable()
        self.c.sync()
        db.execute("UPDATE cloud_t3_attempts SET first_seen=?", (self.c.at(60),))
        self.c.job['reason'] = '2026-12-29 商品效果报表等待生成超时，已检查 6 次'
        self.c.f.cloud.jobs.side_effect = lambda _: [dict(self.c.job)]
        self.c.f.cloud.logs.return_value = [dict(time=self.c.at(55), level='error', text=self.c.job['reason'])]
        with patch.object(cloud_maintenance.triage, 'assess', return_value=cloud_maintenance.triage.Analysis('', False, self.c.job['reason'])):
            local_dispatch.start_one()

        polled = remote_t3.poll(self.host_id)
        item = polled['dispatch']
        self.assertIsNotNone(item)
        self.assertEqual(item['department'], '渠道部')
        self.assertEqual(item['provider'], 'codex')
        self.assertEqual(item['model'], 'gpt-6.3-astra')
        prompt_lines = item['prompt'].splitlines()
        self.assertEqual(prompt_lines[0], '按 AGENTS.md 修复异常，验证前不发业务通知，通过后发布并补发通知。')
        self.assertEqual(prompt_lines[1], f'目录：{self.c.path}')
        self.assertEqual(prompt_lines[2], f"异常：{self.c.job['reason']}")
        self.assertNotIn('SPIDERFLY_RESULT', item['prompt'])
        self.assertNotIn('第 1/3 轮', item['prompt'])

        case_id = item['case_id']
        env_id = str(uuid4())
        tid = 'mcp:remote-thread-1'
        link = f'https://app.t3.codes/threads/{env_id}/{tid}'
        res_start = remote_t3.report(self.host_id, case_id, {
            'event': 'started', 'thread_id': tid, 'run_id': 'run-1', 'thread_link': link, 'status': 'running',
        })
        self.assertEqual(res_start['state'], 'analyzing')
        self.assertEqual(db.fetch_one('SELECT state, thread_id FROM repair_cases WHERE id=?', (case_id,))['thread_id'], tid)

        # Simulate remote completion with natural summary reply (no JSON required).
        res_done = remote_t3.report(self.host_id, case_id, {
            'event': 'finished',
            'status': 'completed',
            'thread_id': tid,
            'run_id': 'run-1',
            'thread_link': link,
            'assistant_text': '已定位报表等待时间偏短并修复，静默重跑 2026-12-29 数据验证通过，已发布 v14 并补发通知。',
        })
        self.assertEqual(res_done['state'], 'succeeded')
        case = db.fetch_one('SELECT state, note FROM repair_cases WHERE id=?', (case_id,))
        self.assertEqual(case['state'], 'succeeded')
        note = json.loads(case['note'])
        self.assertIn('错误原因', note)
        self.assertIn('修改内容', note)
        self.assertIn('处理结果', note)
        # Personal green notice queued for auto-maintenance.
        notice = db.fetch_one("SELECT event, state FROM repair_notices WHERE case_id=?", (case_id,))
        self.assertEqual(notice['event'], 'succeeded')
        self.assertEqual(local_notice.deliver(self.c.lark), 'sent')

    def test_manual_debug_retries_failed_attempt_on_remote_host(self):
        self.c.sync()
        with patch.object(cloud_maintenance.triage, 'assess', return_value=cloud_maintenance.triage.Analysis('', False, '报表生成超时')):
            res = self.c.api.post(self.c.f.base + '/1/maintenance/debug', json={
                'job': self.c.job['job_uuid'], 'started': self.c.job['started'], 'revision': 1, 'open_only': False,
            })
        self.assertEqual(res.status_code, 200, res.text)
        self.assertFalse(res.json()['opened'])
        polled = remote_t3.poll(self.host_id)
        case_1 = polled['dispatch']['case_id']
        remote_t3.report(self.host_id, case_1, {'event': 'finished', 'status': 'interrupted', 'thread_id': 't1'})
        self.assertEqual(db.fetch_one('SELECT state FROM repair_cases WHERE id=?', (case_1,))['state'], 'failed')

        # Retrying via manual debug creates a fresh case instead of reopening the failed thread.
        with patch.object(cloud_maintenance.triage, 'assess', return_value=cloud_maintenance.triage.Analysis('', False, '报表生成超时')):
            res2 = self.c.api.post(self.c.f.base + '/1/maintenance/debug', json={
                'job': self.c.job['job_uuid'], 'started': self.c.job['started'], 'revision': 1, 'open_only': False,
            })
        self.assertEqual(res2.status_code, 200, res2.text)
        polled2 = remote_t3.poll(self.host_id)
        self.assertIsNotNone(polled2['dispatch'])
        self.assertNotEqual(polled2['dispatch']['case_id'], case_1)

    def test_remote_manual_required_reply_routes_to_human(self):
        self.c.enable()
        self.c.sync()
        db.execute("UPDATE cloud_t3_attempts SET first_seen=?", (self.c.at(60),))
        with patch.object(cloud_maintenance.triage, 'assess', return_value=cloud_maintenance.triage.Analysis('', False, '店铺页超时')):
            local_dispatch.start_one()
        case_id = remote_t3.poll(self.host_id)['dispatch']['case_id']
        res = remote_t3.report(self.host_id, case_id, {
            'event': 'finished',
            'status': 'completed',
            'thread_id': 't2',
            'assistant_text': '当前需要本人扫码登录后才能继续运行，已暂停处理。',
        })
        self.assertEqual(res['state'], 'human')

    def test_agent_t3_repair_worker_dispatches_and_reports(self):
        reports = []

        class FakeApi:
            server = 'http://127.0.0.1:8383'
            key = None
            host_id = 4

            def __init__(self):
                self.session = SimpleNamespace(close=lambda: None)
                self.polls = 0

            def request(self, method, path, payload=None):
                if path == '/api/agent/t3-repairs/poll':
                    self.polls += 1
                    if self.polls == 1:
                        return {
                            'dispatch': {
                                'case_id': 'c1', 'department': '市场部', 'title': '维护 12-30｜测试应用',
                                'prompt': '按 AGENTS.md 修复异常，验证前不发业务通知，通过后发布并补发通知。\n目录：D:\\p\n异常：超时',
                                'provider': 'codex', 'model': 'gpt-6.3-astra',
                            },
                            'track': [],
                        }
                    return {
                        'dispatch': None,
                        'track': [{'case_id': 'c1', 'department': '市场部', 'title': '维护 12-30｜测试应用', 'thread_id': 'th-1', 'run_id': 'run-1'}],
                    }
                reports.append((path, payload))
                return {'ok': True}

        def fake_run_t3(args, stdin_text='', **kwargs):
            if args[:2] == ['thread', 'list']:
                return SimpleNamespace(returncode=0, stdout='[]', stderr='')
            if args[:2] == ['thread', 'start']:
                self.assertIn('按 AGENTS.md 修复异常', stdin_text)
                return SimpleNamespace(returncode=0, stdout=json.dumps({'threadId': 'th-1', 'runId': 'run-1'}), stderr='')
            if args[:2] == ['thread', 'show']:
                status = 'running' if '--messages' in args and args[args.index('--messages') + 1] == '0' else 'completed'
                return SimpleNamespace(returncode=0, stdout=json.dumps({
                    'thread': {'threadId': 'th-1', 'latestRunId': 'run-1', 'status': status,
                               'link': f'https://app.t3.codes/threads/{uuid4()}/th-1'},
                    'messages': [{'role': 'assistant', 'text': '已修复并重跑成功，已补发通知。'}],
                }), stderr='')
            raise AssertionError(f'unexpected args {args}')

        fake_api = FakeApi()
        with patch.object(t3_repair, 'Api', return_value=fake_api), \
             patch.object(t3_repair, 'find_cli', return_value=Path('C:/t3.cmd')), \
             patch.object(t3_repair, 'run_t3', side_effect=fake_run_t3), \
             patch.object(t3_repair, 'ensure_department_project', return_value=Path('C:/projects/市场部')):
            worker = t3_repair.T3RepairWorker(fake_api)
            worker.tick()
            worker.tick()

        self.assertEqual(len(reports), 2)
        self.assertEqual(reports[0][1]['event'], 'started')
        self.assertEqual(reports[0][1]['thread_id'], 'th-1')
        self.assertEqual(reports[1][1]['event'], 'finished')
        self.assertEqual(reports[1][1]['status'], 'completed')
        self.assertIn('重跑成功', reports[1][1]['assistant_text'])


if __name__ == '__main__':
    unittest.main()
