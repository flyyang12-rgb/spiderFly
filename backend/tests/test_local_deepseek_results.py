"""Real raw/Zstandard framing with synthetic Harness v4 records only."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

import zstandard

from app.services import local_deepseek_results as reader, local_automation_sources as sources
from tests.test_local_deepseek import add_deepseek
from tests import test_local_automations as fixtures


def events(message='message-0', turn=1, reason='completed', output='已生成今日简报。'):
    return [
        {'type': 'turn/start', 'data': {'turn': turn}},
        {'type': 'user/message', 'surfaceOp': 'append', 'data': {'id': message, 'role': 'user', 'source': {'kind': 'schedule'}, 'content': [{'type': 'text', 'text': '生成简报'}]}},
        {'type': 'assistant/message', 'surfaceOp': 'append', 'data': {'turn': turn, 'step': 1, 'message': {'role': 'assistant', 'content': [{'type': 'reasoning', 'text': '不展示的思考'}, {'type': 'text', 'text': output}]}}},
        {'type': 'turn/end', 'data': {'turn': turn, 'reason': {'kind': reason, 'error': {'message': '登录失败'}}}},
    ]


def write_log(root, values, *, session='session-daily', compressed=False, version=4):
    path = root / 'sessions' / '--project--' / reader._segment(session) / f'session.v{version}.jsonl'
    if compressed:
        path = path.with_suffix('.jsonl.zstd')
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [{'type': 'session', 'version': version, 'id': session, 'cwd': 'D:/project/example', 'isSeeded': False,
             'createdAt': 1796256000000, 'delegationDepth': 0}]
    rows.extend({**event, 'seq': i, 'time': 1796256000000 + i * 1000} for i, event in enumerate(values))
    lines = [(json.dumps(row, ensure_ascii=False) + '\n').encode() for row in rows]
    path.write_bytes(b''.join(zstandard.ZstdCompressor(write_checksum=True).compress(line) for line in lines) if compressed else b''.join(lines))
    return path


class HarnessResultTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.run = {'id': 'message-0', 'session_id': 'session-daily', 'record_kind': 'delivery', 'instruction': '冻结要求',
                    'state': {'kind': 'review'}, 'summary': '', 'error': ''}

    def test_raw_and_concatenated_compressed_frames_read_only(self):
        for compressed in (False, True):
            root = self.root / str(compressed)
            path = write_log(root, events(), compressed=compressed)
            original = path.read_bytes()
            result = reader.read_run(root, self.run)
            self.assertEqual(result['state']['kind'], 'finished')
            self.assertEqual(result['summary'], '已生成今日简报。')
            self.assertEqual(result['instruction'], '冻结要求')
            self.assertEqual(result['_project_path'], 'D:/project/example')
            self.assertEqual(path.read_bytes(), original)

    def test_receipt_selects_exact_turn_not_last_chat_reply(self):
        write_log(self.root, events(output='第一次结果') + events('message-1', 2, output='其他任务的结果'))
        self.assertEqual(reader.read_run(self.root, self.run)['summary'], '第一次结果')
        newer = {**self.run, 'id': 'message-1'}
        self.assertEqual(reader.read_run(self.root, newer)['summary'], '其他任务的结果')

    def test_explicit_failure_and_legacy_requirement_from_original_message(self):
        write_log(self.root, events(reason='error'))
        result = reader.read_run(self.root, {**self.run, 'instruction': None})
        self.assertEqual(result['state']['kind'], 'failed')
        self.assertEqual(result['error'], '登录失败')
        self.assertEqual(result['instruction'], '生成简报')

    def test_open_turn_unrelated_message_and_mixed_requests_abstain(self):
        for value, hint in [(events()[:-1], '尚无结束记录'), (events('unrelated'), '尚未读到'),
                            (events()[:2] + [events('other')[1]] + events()[2:], '混有其他请求')]:
            write_log(self.root, value)
            result = reader.read_run(self.root, self.run)
            self.assertIn(result['record_kind'], ('delivery', 'execution'))
            self.assertIn(hint, result['evidence_hint'])

    def test_torn_frames_partial_lines_bad_seq_and_wrong_identity_abstain(self):
        for compressed in (False, True):
            root = self.root / str(compressed)
            path = write_log(root, events(), compressed=compressed)
            path.write_bytes(path.read_bytes()[:-2])
            self.assertIn('evidence_hint', reader.read_run(root, self.run))
        path = write_log(self.root, events())
        data = path.read_text('utf8').replace('"seq": 2', '"seq": 22')
        path.write_text(data, encoding='utf8')
        self.assertIn('不完整', reader.read_run(self.root, self.run)['evidence_hint'])
        path = write_log(self.root, events())
        path.write_text(path.read_text('utf8').replace('"id": "session-daily"', '"id": "other"'), encoding='utf8')
        self.assertIn('不一致', reader.read_run(self.root, self.run)['evidence_hint'])

    def test_highest_unknown_generation_does_not_fall_back_to_old_success(self):
        write_log(self.root, events())
        write_log(self.root, events(), version=5)
        self.assertIn('格式暂不支持', reader.read_run(self.root, self.run)['evidence_hint'])

    def test_malformed_known_event_is_unknown_without_crashing_other_sources(self):
        values = events(); values[1]['data']['source'] = None
        write_log(self.root, values)
        self.assertIn('evidence_hint', reader.read_run(self.root, self.run))
        values = events(); values[-1]['data']['reason'] = 'unsupported'
        write_log(self.root, values)
        self.assertIn('evidence_hint', reader.read_run(self.root, self.run))

    def test_attachments_replacements_and_inherited_messages_abstain(self):
        cases = []
        values = events(); values[2]['data']['message']['content'].append({'type': 'image', 'url': 'private'})
        cases.append(values)
        values = events(); values[2]['surfaceOp'] = {'op': 'replace', 'startSeq': 0, 'endSeq': 1}; cases.append(values)
        cases.append(events() + [{'type': 'session/end-seed', 'data': {}}])
        for values in cases:
            write_log(self.root, values)
            self.assertIn('evidence_hint', reader.read_run(self.root, self.run))

    def test_escaped_session_id_cannot_traverse_and_duplicate_locations_abstain(self):
        self.assertNotIn('/', reader._segment('../outside'))
        path = write_log(self.root, events())
        duplicate = self.root / 'sessions' / 'second' / 'session-daily' / path.name
        duplicate.parent.mkdir(parents=True)
        duplicate.write_bytes(path.read_bytes())
        self.assertIn('唯一', reader.read_run(self.root, self.run)['evidence_hint'])

    def test_newest_delivery_enriches_overview_and_deletion_removes_it(self):
        fixture = fixtures.LocalAutomationTests(); fixture.setUp(); self.addCleanup(fixture.doCleanups)
        add_deepseek(fixture, deliveries=2)
        src = fixture.src('deepseek-harness')
        write_log(src['root'], events(reason='error') + events('message-1', 2))
        task = next(t for t in sources.overview()['tasks'] if t['source_id'] == 'deepseek-harness')
        self.assertEqual(task['latest_run']['id'], 'message-1')
        self.assertEqual(task['latest_run']['state']['kind'], 'finished')
        self.assertEqual(task['record_kind'], 'execution')
        document = json.loads(src['db'].read_text('utf8')); document['tables']['tasks'] = {}
        src['db'].write_text(json.dumps(document), encoding='utf8')
        self.assertFalse(any(t['source_id'] == 'deepseek-harness' for t in sources.overview()['tasks']))
