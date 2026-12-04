"""Only synthetic source modules are supplied to the personal-task reporter."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from spiderfly_agent import local_automations


class LocalTaskReader(unittest.TestCase):
    def test_reads_the_current_computers_sources_and_account(self):
        task = {'id': 'account:test-plan', 'source_id': 'codex', 'origin': 'account',
                'name': '测试账号计划', 'latest_run': None}
        source = SimpleNamespace(overview=lambda **kwargs: {'machine': 'test-device-a', 'tasks': [task], 'sources': []})
        evidence = SimpleNamespace(read_evidence=lambda task: ('要求', '结果'))
        with patch.object(local_automations, 'reader_modules', return_value=(source, evidence)):
            result = local_automations.collect()
        self.assertEqual(result['machine'], 'test-device-a')
        self.assertEqual(result['tasks'][0]['name'], '测试账号计划')
        self.assertNotIn('_remote_evidence', result['tasks'][0])

    def test_keeps_incomplete_results_unconfirmed(self):
        task = {'id': 'a', 'source_id': 'codex', 'latest_run': {'state': {'kind': 'finished'}}}
        source = SimpleNamespace(overview=lambda **kwargs: {'machine': 'device', 'tasks': [task], 'sources': []})
        def missing(task):
            raise ValueError('synthetic incomplete evidence')
        evidence = SimpleNamespace(read_evidence=missing)
        with patch.object(local_automations, 'reader_modules', return_value=(source, evidence)):
            result = local_automations.collect()
        self.assertIn('_remote_evidence_error', result['tasks'][0])
        self.assertNotIn('_remote_evidence', result['tasks'][0])


if __name__ == '__main__':
    unittest.main()
