"""Python task dispatch, including rejection of retired watch jobs."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from app import database as db
from app.repairs import local_dispatch, remote_t3
from app.api.hosts import T3RepairReport, parse
from tests import test_local_maintenance

AGENT_ROOT = Path(__file__).resolve().parents[2] / 'agent'
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))
from spiderfly_agent import t3_repair  # noqa: E402


class RemoteT3MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.c = test_local_maintenance.Controller()
        self.addCleanup(self.c.doCleanups)
        self.c.setUp()
        self.host_id = 4
        self.enterContext(patch.dict('os.environ', {'SPIDERFLY_T3_REMOTE_HOST': 'QA'}))
        db.execute("""UPDATE agent_hosts SET dispatch_enabled=1,agent_dispatch_enabled=1,
                   interactive_session=1,agent_version='0.5.8',last_seen_at=? WHERE id=4""", (db.utc_now(),))
        self.c.enable()
        self.c.remote()
        self.c.result()
        self.enterContext(patch.object(local_dispatch, 'transport', side_effect=AssertionError('unexpected local T3')))

    def test_python_dispatch_and_independent_review(self):
        local_dispatch.start_one()
        self.assertIsNone(remote_t3.poll(4, ready=False)['dispatch'])
        self.assertIsNone(remote_t3.poll(5)['dispatch'])
        item = remote_t3.poll(4)['dispatch']
        self.assertEqual(item['kind'], 'python')
        self.assertIn('Python', item['prompt'])
        self.assertNotIn('phase', item)
        self.assertNotIn('app', item)
        self.assertIsNone(remote_t3.poll(4)['dispatch'])
        with db.connection() as conn:
            self.assertTrue(remote_t3.busy(conn, 4))
        key = item['case_id']
        def send(event, **kwargs):
            body = dict(request=key, event=event, thread_id='thread', run_id='run', **kwargs)
            return remote_t3.report(4, key, parse(T3RepairReport, json.dumps(body).encode()))
        send('started')
        self.assertEqual(remote_t3.poll(4)['track'][0]['thread_id'], 'thread')
        self.assertEqual(send('finished', status='completed', assistant_text='已修正解析逻辑')['state'], 'review')
        with db.connection() as conn:
            self.assertFalse(remote_t3.busy(conn, 4))

    def test_legacy_watch_is_not_started_polled_or_accepted(self):
        key = self.c.case()['id']
        db.execute("UPDATE local_t3_runs SET kind='cloud' WHERE case_id=?", (key,))
        local_dispatch.start_one()
        self.assertFalse(db.fetch_all('SELECT * FROM remote_t3_jobs'))
        db.execute("UPDATE repair_cases SET state='analyzing' WHERE id=?", (key,))
        with db.transaction() as conn:
            remote_t3.enqueue_job(conn, key, self.host_id, self.c.binding, 'retired')
        self.assertIsNone(remote_t3.poll(4)['dispatch'])
        db.execute("UPDATE remote_t3_jobs SET state='running' WHERE case_id=?", (key,))
        self.assertEqual(remote_t3.poll(4)['track'], [])
        with self.assertRaises(HTTPException) as error:
            remote_t3.report(4, key, dict(event='finished', request=key))
        self.assertEqual(error.exception.status_code, 404)
        with db.connection() as conn:
            self.assertFalse(remote_t3.busy(conn, 4))

    def test_pausing_or_revoking_before_delivery_blocks_python_start(self):
        local_dispatch.start_one()
        db.execute('UPDATE agent_hosts SET dispatch_enabled=0 WHERE id=4')
        self.assertIsNone(remote_t3.poll(4)['dispatch'])
        db.execute('UPDATE agent_hosts SET dispatch_enabled=1 WHERE id=4')
        db.execute('DELETE FROM local_t3_grants')
        self.assertIsNone(remote_t3.poll(4)['dispatch'])
        self.assertEqual(self.c.case()['state'], 'human')

    def test_agent_ignores_untyped_and_cloud_offers(self):
        fake = SimpleNamespace(server='http://127.0.0.1', key=None, host_id=4)
        with patch.object(t3_repair, 'Api') as api:
            worker = t3_repair.T3RepairWorker(fake)
            with patch.object(worker, '_handle_dispatch') as dispatch, patch.object(worker, '_handle_track') as track:
                for offer in (dict(case_id='old'), dict(case_id='cloud', kind='cloud', phase='repair')):
                    api.return_value.request.return_value = dict(dispatch=offer, track=[offer])
                    worker.tick()
                dispatch.assert_not_called()
                track.assert_not_called()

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
                                'case_id': 'c1', 'kind': 'python', 'department': '市场部', 'title': '维护 12-30｜测试应用',
                                'prompt': '按 AGENTS.md 修复异常，仅做离线验证。\n目录：D:\\p\n异常：超时',
                                'provider': 'codex', 'model': 'gpt-6.3-astra',
                            },
                            'track': [],
                        }
                    return {
                        'dispatch': None,
                        'track': [{'case_id': 'c1', 'kind': 'python', 'department': '市场部', 'title': '维护 12-30｜测试应用', 'thread_id': 'th-1', 'run_id': 'run-1'}],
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
                    'messages': [{'role': 'assistant', 'runId': 'run-1', 'text': '已完成离线验证。'}],
                }), stderr='')
            raise AssertionError(f'unexpected args {args}')

        fake_api = FakeApi()
        with patch.object(t3_repair, 'Api', return_value=fake_api), \
             patch.object(t3_repair, 'find_cli', side_effect=AssertionError('poll must not look up the CLI')), \
             patch.object(t3_repair, 'run_t3', side_effect=fake_run_t3), \
             patch.object(t3_repair, 'ensure_department_project', return_value=Path('C:/projects/市场部')):
            worker = t3_repair.T3RepairWorker(fake_api)
            worker.tick()
            worker.tick()
            self.assertEqual(fake_api.polls, 2)

        self.assertEqual(len(reports), 2)
        self.assertEqual(reports[0][1]['event'], 'started')
        self.assertEqual(reports[0][1]['thread_id'], 'th-1')
        self.assertEqual(reports[1][1]['event'], 'finished')
        self.assertEqual(reports[1][1]['status'], 'completed')
        self.assertIn('离线验证', reports[1][1]['assistant_text'])


if __name__ == '__main__':
    unittest.main()
