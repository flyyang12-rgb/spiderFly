"""Synthetic physical-device snapshots, with no installed software or credentials."""
from copy import deepcopy
import time
import io
import tempfile
import subprocess
import sys
import zipfile
from pathlib import Path
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app.services import local_automation_clients as clients
from app.services import local_automation_review as review
from app.services import local_automation_monitor as monitor, agent_updates, host_dispatch


def payload(machine, title):
    return {'format': 1, 'machine': machine, 'checked_at': '2026-12-04T00:00:00+00:00',
            'sources': [{'id': key, 'family': family, 'status': 'ready', 'count': 0}
                        for key, family in clients.SOURCE_FAMILIES.items()],
            'tasks': [{'source_id': 'codex', 'source_label': 'Codex', 'family': 'codex',
                       'id': 'account:same', 'name': title, 'origin': 'account', 'enabled': True,
                       'projects': [], 'latest_run': None, '_source_scope': 'C:/Users/test/.codex'}]}


class DeviceSnapshots(unittest.TestCase):
    def setUp(self):
        self.cache = patch.object(clients, '_snapshots', {})
        self.cache.start()
        self.addCleanup(self.cache.stop)
        self.host = patch.object(clients, '_host', side_effect=lambda identity: {'id': identity, 'machine_id': str(identity)})
        self.host.start()
        self.addCleanup(self.host.stop)

    def test_same_ids_on_different_computers_keep_device_source(self):
        clients.accept(4, payload('test-device-a', '测试账号计划'))
        clients.accept(5, payload('test-device-b', '另一台电脑的计划'))
        self.assertEqual(clients.snapshot(4)['tasks'][0]['name'], '测试账号计划')
        self.assertEqual(clients.snapshot(5)['tasks'][0]['name'], '另一台电脑的计划')
        self.assertNotEqual(clients.snapshot(4)['tasks'][0]['_source_scope'], clients.snapshot(5)['tasks'][0]['_source_scope'])
        changed = clients.snapshot(4)
        changed['tasks'].clear()
        self.assertEqual(len(clients.snapshot(4)['tasks']), 1)

    def test_disconnected_expired_and_changed_device_never_use_another_snapshot(self):
        clients.accept(4, payload('test-device-a', '测试账号计划'))
        with self.assertRaises(HTTPException):
            clients.snapshot(5)
        with patch.object(clients.time, 'time', return_value=time.time() + clients.MAX_AGE + 1), self.assertRaises(HTTPException):
            clients.snapshot(4)
        with patch.object(clients, '_host', return_value={'machine_id': 'replacement'}), self.assertRaises(HTTPException):
            clients.snapshot(4)

    def test_removed_tasks_replace_previous_snapshot(self):
        value = payload('test-device-a', '测试账号计划')
        clients.accept(4, value)
        value['tasks'].clear()
        clients.accept(4, value)
        self.assertEqual(clients.snapshot(4)['tasks'], [])

    def test_reports_cannot_choose_another_host_identity(self):
        value = payload('test-device-a', '测试账号计划')
        value['tasks'][0]['_remote_host_id'] = 5
        clients.accept(4, value)
        self.assertEqual(clients.snapshot(4)['tasks'][0]['_remote_host_id'], 4)

    def test_evaluation_uses_the_reporting_computers_evidence(self):
        value = payload('test-device-a', '测试账号计划')
        task = value['tasks'][0]
        task['_remote_evidence'] = {'requirement': '本机要求', 'output': '本机结果'}
        clients.accept(4, value)
        task = clients.snapshot(4)['tasks'][0]
        with patch.object(review.local_codex_account, 'run_evidence') as controller:
            self.assertEqual(review._evidence(task), ('本机要求', '本机结果'))
        controller.assert_not_called()

    def test_malformed_snapshot_leaves_the_last_valid_snapshot(self):
        value = payload('test-device-a', '测试账号计划')
        clients.accept(4, value)
        broken = deepcopy(value)
        broken['tasks'][0]['family'] = 'qoder'
        with self.assertRaises(HTTPException):
            clients.accept(4, broken)
        self.assertEqual(clients.snapshot(4)['tasks'][0]['name'], '测试账号计划')

    def test_notification_settings_belong_to_each_computer(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(monitor, 'DATA_DIR', Path(directory)), \
                patch.object(monitor, 'configured', return_value=True):
            with monitor.for_host(4):
                monitor.save_settings(True)
                self.assertTrue(monitor.status()['notifications_enabled'])
            with monitor.for_host(5):
                self.assertFalse(monitor.status()['notifications_enabled'])
            self.assertFalse(monitor.status()['notifications_enabled'])

    def test_signed_installation_contains_importable_shared_readers(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        source = Path(__file__).resolve().parents[2] / 'agent'
        bundle = agent_updates.build_package(source, host_dispatch.CURRENT_AGENT_VERSION, Ed25519PrivateKey.generate())
        with tempfile.TemporaryDirectory() as directory:
            with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
                archive.extractall(directory)
            package = str(Path(directory) / 'SpiderFlyAgent')
            code = "import sys;sys.path.insert(0,sys.argv[1]);from spiderfly_agent.local_automations import reader_modules;s,e=reader_modules();assert s.__file__.startswith(sys.argv[1]);assert e.__file__.startswith(sys.argv[1]);print('readers imported')"
            result = subprocess.run([sys.executable, '-I', '-c', code, package], capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
