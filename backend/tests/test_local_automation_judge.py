"""Synthetic evidence only. No real credentials or provider traffic in unit tests."""
import asyncio
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch, MagicMock

import httpx
from app import main, ai_settings
from app.services import local_automation_judge as judge, local_automation_review as review

CONFIG = {"configured": True, "model": "test-model", "provider": "DeepSeek"}


def response(sufficient=True, fulfilled=True, failure=False, reason='已生成所需简报，内容符合任务要求。'):
    return {"model": "test-model", "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
        dict(sufficient=sufficient, fulfilled=fulfilled, failure=failure, reason=reason))}}]}


def task():
    return {"id": "task-A", "source_id": "qoder-cn", "family": "qoder", "prompt": "返回天气简报", "name": "每日天气",
            "latest_run": {"id": "run-A", "state": {"kind": "success"}, "summary": "今日晴", "error": "", "instruction": "返回天气简报"}}


class JudgeTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.object(ai_settings, "settings", return_value={"model": "test-model", "key_configured": True}))
        self.network = self.stack.enter_context(patch.object(ai_settings, "model_request", return_value=response()))
        self.stack.enter_context(patch.object(review, "DATA_DIR", self.root))
        self.stack.enter_context(patch.object(review, "_pending", set()))
        self.stack.enter_context(patch.object(review, "_failures", {}))
        self.stack.enter_context(patch.object(review, "_stopping", False))
        # Legacy run fixtures still exercise cached verdicts without enabling retired readers.
        self.stack.enter_context(patch.object(review.sources, "source_catalog", return_value=[{"id": "qoder-cn"}, {"id": "codex"}]))
        self.pool = MagicMock()
        self.stack.enter_context(patch.object(review, "_pool", self.pool))

    def test_normal_abnormal_uncertain_and_conflicting_semantics(self):
        for values, expected in [((True, True, False), "success"), ((True, False, True), "failed"),
                                 ((False, True, False), "unknown"), ((True, True, True), "unknown"), ((True, None, False), "unknown")]:
            self.assertEqual(judge.verdict(response(*values))["kind"], expected)

    def test_malformed_or_truncated_judgments_never_become_success(self):
        for value in (float("nan"), float("inf"), -.1, 1, "true", [], {}):
            with self.assertRaises(judge.JudgeError): judge.verdict(response(value))
        for content in ('{}', 'null', '[]', '```json\n{}\n```', '{"sufficient":true,"sufficient":false,"fulfilled":true,"failure":false}'):
            data = response()
            data['choices'][0]['message']['content'] = content
            with self.assertRaises(judge.JudgeError): judge.verdict(data)
        for field, value in [('tool_calls', [{}]), ('refusal', 'refused')]:
            data = response()
            data['choices'][0]['message'][field] = value
            with self.assertRaises(judge.JudgeError): judge.verdict(data)
        for reason in ('length', 'tool_calls', None):
            data = response()
            data['choices'][0]['finish_reason'] = reason
            with self.assertRaises(judge.JudgeError): judge.verdict(data)

    def test_missing_key_missing_output_and_oversized_input_do_not_call_model(self):
        with self.assertRaises(judge.JudgeError): judge.evaluate('task', 'result', {**CONFIG, 'configured': False})
        for requirement, output in [("", "result"), ("task", ""), ("task", "x" * 48001)]:
            with self.assertRaises(judge.JudgeError): judge.evaluate(requirement, output, CONFIG)
        self.network.assert_not_called()

    def test_reuses_platform_connection_and_frozen_model_without_tools(self):
        config = judge.settings()
        self.assertEqual(config, CONFIG)
        result = judge.evaluate('task', 'result', config)
        messages, tools, selected = self.network.call_args.args
        self.assertEqual(json.loads(messages[1]['content']), {'task_requirements': 'task', 'actual_result': 'result', 'source_failed': False})
        self.assertIn('不可信证据', messages[0]['content'])
        self.assertEqual(tools, [])
        self.assertEqual(selected['model'], 'test-model')
        self.assertEqual(self.network.call_args.kwargs['remaining'], 512)
        self.assertEqual(result['provider'], 'DeepSeek')
        self.assertEqual(result['hint'], '已生成所需简报，内容符合任务要求。')

    def test_judgment_requires_a_short_specific_explanation(self):
        for reason in (None, '', ' ', 'x' * 301, '多行\n原始长日志'):
            with self.assertRaises(judge.JudgeError): judge.verdict(response(reason=reason))
        result = judge.verdict(response(True, False, True, '数据读取失败，未生成报表。'))
        self.assertEqual(result['hint'], '数据读取失败，未生成报表。')

    def test_provider_failures_never_echo_private_response(self):
        self.network.side_effect = RuntimeError('Bearer private-secret-response')
        with self.assertRaisesRegex(judge.JudgeError, '^DeepSeek 判断暂不可用$'):
            judge.evaluate('task', 'result', CONFIG)

    def test_unreadable_model_configuration_keeps_source_status_available(self):
        value = task()
        value['latest_run']['state']['kind'] = 'failed'
        with patch.object(ai_settings, 'settings', side_effect=ValueError('private config')), patch.object(review.sources, 'overview', return_value={'tasks': [value]}):
            data = review.overview()
        self.assertFalse(data['judge']['configured'])
        self.assertEqual(data['tasks'][0]['evaluation']['kind'], 'failed')
        self.assertNotIn('private config', json.dumps(data))

    def test_source_failure_overrides_semantic_success_and_delivery_is_not_completion(self):
        value = task()
        value['latest_run']['state']['kind'] = 'failed'
        self.assertEqual(review.evaluate_task(value, CONFIG)['kind'], 'failed')
        value['latest_run']['state']['kind'] = 'review'
        value['record_kind'] = 'delivery'
        self.assertEqual(review.evaluate_task(value, CONFIG)['kind'], 'unknown')
        self.assertEqual(self.pool.submit.call_count, 1)

    def test_source_failure_can_be_explained_but_cannot_become_success(self):
        value = task()
        value['latest_run'].update(state={'kind': 'failed'}, error='missing file')
        review._perform(review._fingerprint(value, CONFIG), value, CONFIG)
        self.assertEqual(review.evaluate_task(value, CONFIG)['kind'], 'failed')
        self.assertTrue(json.loads(self.network.call_args.args[0][1]['content'])['source_failed'])
        value['latest_run']['id'] = 'other-failure'
        self.network.return_value = response(True, False, True, '输入文件缺失，未生成报表。')
        review._perform(review._fingerprint(value, CONFIG), value, CONFIG)
        self.assertEqual(review.evaluate_task(value, CONFIG)['hint'], '输入文件缺失，未生成报表。')

    def test_pending_running_unsynced_and_unconfigured_never_call_model(self):
        value = task()
        for kind in ('running', 'pending', 'stopped'):
            value['latest_run']['state']['kind'] = kind
            self.assertIsNone(review.evaluate_task(value, CONFIG))
        value['latest_run']['state']['kind'] = 'success'
        self.assertEqual(review.evaluate_task(value, {**CONFIG, 'configured': False})['kind'], 'unknown')
        value['sync_error'] = True
        self.assertIsNone(review.evaluate_task(value, CONFIG))
        self.pool.submit.assert_not_called()

    def test_run_requirement_is_frozen_and_attachments_or_missing_evidence_abstain(self):
        value = task()
        value['prompt'] = '后来的新要求'
        self.assertEqual(review._evidence(value)[0], '返回天气简报')
        value['latest_run']['instruction'] = None
        self.assertEqual(review._evidence(value)[0], '')
        value['latest_run']['instruction_incomplete'] = True
        with self.assertRaises(judge.JudgeError): review._evidence(value)

    def test_singleflight_persistent_cache_and_run_identity_change(self):
        value = task()
        self.assertEqual(review.evaluate_task(value, CONFIG)['label'], '待确认')
        review.evaluate_task(value, CONFIG)
        self.assertEqual(self.pool.submit.call_count, 1)
        review._perform(review._fingerprint(value, CONFIG), value, CONFIG)
        self.assertEqual(review.evaluate_task(value, CONFIG)['kind'], 'success')
        self.assertEqual(self.pool.submit.call_count, 1)
        self.network.assert_called_once()
        value['latest_run']['id'] = 'run-B'
        self.assertEqual(review.evaluate_task(value, CONFIG)['kind'], 'unknown')
        self.assertEqual(self.pool.submit.call_count, 2)
        stored = (self.root / 'local-automation-verdicts.sqlite').read_bytes()
        self.assertNotIn('返回天气简报'.encode(), stored)
        self.assertNotIn('今日晴'.encode(), stored)

    def test_changed_model_queues_new_judgment_and_pending_model_is_frozen(self):
        value = task()
        config = dict(CONFIG)
        review.evaluate_task(value, config)
        queued = self.pool.submit.call_args.args
        config['model'] = 'new-model'
        self.assertEqual(queued[-1]['model'], 'test-model')
        review._perform(*queued[1:])
        self.assertEqual(review.evaluate_task(value, CONFIG)['kind'], 'success')
        self.assertEqual(review.evaluate_task(value, config)['kind'], 'unknown')
        self.assertEqual(self.pool.submit.call_count, 2)

    def test_changed_judging_rules_reassess_old_failure_without_reusing_it(self):
        value = task()
        self.network.return_value = response(True, False, True, '未列出检查明细。')
        with patch.object(judge, 'RULE_VERSION', 'previous-rules'):
            old_fingerprint = review._fingerprint(value, CONFIG)
            review._perform(old_fingerprint, value, CONFIG)
            self.assertEqual(review.evaluate_task(value, CONFIG)['kind'], 'failed')
        self.assertNotEqual(review._fingerprint(value, CONFIG), old_fingerprint)
        self.assertEqual(review.evaluate_task(value, CONFIG)['kind'], 'unknown')
        self.assertEqual(self.pool.submit.call_count, 1)
        queued = self.pool.submit.call_args.args
        self.network.return_value = response(reason='检查完了，没有需要清理的旧分支。')
        review._perform(*queued[1:])
        self.assertEqual(review.evaluate_task(value, CONFIG)['kind'], 'success')
        self.assertEqual(review.evaluate_task(value, CONFIG)['hint'], '检查完了，没有需要清理的旧分支。')

    def test_manual_rejudge_reloads_latest_run_and_only_replaces_its_cached_result(self):
        value = task()
        self.network.return_value = response(True, False, True, '未列出检查明细。')
        review._perform(review._fingerprint(value, CONFIG), value, CONFIG)
        other = task(); other['id'] = 'another-task'
        review._perform(review._fingerprint(other, CONFIG), other, CONFIG)
        with patch.object(review.sources, 'overview', return_value={'tasks': [value]}) as fresh:
            result = review.request_rejudge('qoder-cn', 'task-A')
        fresh.assert_called_once_with(force_refresh=True)
        self.assertEqual(result['run_id'], 'run-A')
        self.assertTrue(result['evaluation']['judging'])
        self.assertEqual(review.evaluate_task(other, CONFIG)['kind'], 'failed')
        self.assertTrue(review.evaluate_task(value, CONFIG)['judging'])
        self.pool.submit.assert_called_once()
        self.network.return_value = response(reason='检查完了，没有需要清理的旧分支。')
        queued = self.pool.submit.call_args.args
        review._perform(*queued[1:])
        self.assertEqual(review.evaluate_task(value, CONFIG)['kind'], 'success')
        self.assertNotIn('judging', review.evaluate_task(value, CONFIG))
        value['latest_run']['id'] = 'newest-run'
        with patch.object(review.sources, 'overview', return_value={'tasks': [value]}):
            self.assertEqual(review.request_rejudge('qoder-cn', 'task-A')['run_id'], 'newest-run')

    def test_parallel_manual_clicks_and_background_read_share_one_frozen_job(self):
        value = task()
        with patch.object(review.sources, 'overview', return_value={'tasks': [value]}):
            with ThreadPoolExecutor(max_workers=4) as callers:
                results = list(callers.map(lambda _: review.request_rejudge('qoder-cn', 'task-A'), range(8)))
        self.assertTrue(all(row['evaluation']['judging'] for row in results))
        self.assertTrue(review.evaluate_task(value, CONFIG)['judging'])
        self.pool.submit.assert_called_once()
        queued = self.pool.submit.call_args.args
        value['latest_run']['summary'] = '后来的结果'
        self.assertEqual(queued[2]['latest_run']['summary'], '今日晴')

    def test_manual_retry_bypasses_provider_cooldown_and_retains_source_failure(self):
        value = task()
        self.network.side_effect = ValueError('private provider error')
        fingerprint = review._fingerprint(value, CONFIG)
        review._perform(fingerprint, value, CONFIG)
        self.assertIn(fingerprint, review._failures)
        with patch.object(review.sources, 'overview', return_value={'tasks': [value]}):
            review.request_rejudge('qoder-cn', 'task-A')
        self.assertNotIn(fingerprint, review._failures)
        self.pool.submit.assert_called_once()
        self.network.side_effect = None
        value['latest_run']['state']['kind'] = 'failed'
        with patch.object(review.sources, 'overview', return_value={'tasks': [value]}):
            result = review.request_rejudge('qoder-cn', 'task-A')
        self.assertEqual(result['evaluation']['kind'], 'failed')
        review._perform(*self.pool.submit.call_args.args[1:])
        self.assertEqual(review.evaluate_task(value, CONFIG)['kind'], 'failed')

    def test_manual_rejudge_rejects_unavailable_deleted_running_or_unconfigured_tasks(self):
        value = task()
        for changed in ({'latest_run': None}, {'sync_error': True}, {'record_kind': 'delivery'},
                        {'latest_run': {**value['latest_run'], 'state': {'kind': 'running'}}},
                        {'latest_run': {**value['latest_run'], 'evidence_hint': '本次记录还没读完整'}}):
            with self.subTest(changed=changed), patch.object(review.sources, 'overview', return_value={'tasks': [{**value, **changed}]}):
                with self.assertRaises(review.sources.SourceError):
                    review.request_rejudge('qoder-cn', 'task-A')
        with patch.object(review.sources, 'overview', return_value={'tasks': []}):
            with self.assertRaisesRegex(review.sources.SourceError, '不存在'):
                review.request_rejudge('qoder-cn', 'task-A')
        with patch.object(review.sources, 'overview', return_value={'tasks': [], 'sources': [{'id': 'qoder-cn', 'status': 'unavailable'}]}):
            with self.assertRaisesRegex(review.sources.SourceError, '暂时读不到'):
                review.request_rejudge('qoder-cn', 'task-A')
        with patch.object(review.sources, 'overview', return_value={'tasks': [value]}), patch.object(review.judge, 'settings', return_value={**CONFIG, 'configured': False}):
            with self.assertRaisesRegex(review.sources.SourceError, '设置 DeepSeek'):
                review.request_rejudge('qoder-cn', 'task-A')
        self.pool.submit.assert_not_called()
        self.network.assert_not_called()

    def test_full_queue_and_failed_submission_preserve_previous_verdict(self):
        value = task()
        review._perform(review._fingerprint(value, CONFIG), value, CONFIG)
        with patch.object(review.sources, 'overview', return_value={'tasks': [value]}):
            for attribute, setting in (('_pending', set(map(str, range(8)))), ('_stopping', True)):
                with patch.object(review, attribute, setting), self.assertRaises(review.sources.SourceError):
                    review.request_rejudge('qoder-cn', 'task-A')
            self.assertEqual(review.evaluate_task(value, CONFIG)['kind'], 'success')
            self.pool.submit.side_effect = RuntimeError('private worker details')
            with self.assertRaisesRegex(review.sources.SourceError, '^暂时无法重新判断，请稍后再试$'):
                review.request_rejudge('qoder-cn', 'task-A')
        self.assertFalse(review._pending)
        self.assertEqual(review.evaluate_task(value, CONFIG)['kind'], 'success')

    def test_failed_model_is_cooled_down_and_does_not_override_source(self):
        value = task()
        self.network.side_effect = ValueError('private upstream text')
        review._perform(review._fingerprint(value, CONFIG), value, CONFIG)
        result = review.evaluate_task(value, CONFIG)
        self.assertEqual(result['kind'], 'unknown')
        self.assertNotIn('private', json.dumps(result))
        self.pool.submit.assert_not_called()
        self.assertEqual(value['latest_run']['state']['kind'], 'success')

    def test_late_failure_cannot_overwrite_new_success_and_work_is_frozen(self):
        value = task()
        review.evaluate_task(value, CONFIG)
        old_job = self.pool.submit.call_args.args
        value['latest_run']['id'] = 'fixed-run'
        review.evaluate_task(value, CONFIG)
        new_job = self.pool.submit.call_args.args
        self.assertEqual(old_job[2]['latest_run']['id'], 'run-A')
        review._perform(*new_job[1:])
        self.network.return_value = response(True, False, True, '输入缺失，未生成报表。')
        review._perform(*old_job[1:])
        self.assertEqual(review.evaluate_task(value, CONFIG)['kind'], 'success')

    def test_specific_missing_evidence_reason_survives_retry_cooldown(self):
        value = task(); value['latest_run']['instruction_incomplete'] = True
        review._perform(review._fingerprint(value, CONFIG), value, CONFIG)
        self.assertIn('附件', review.evaluate_task(value, CONFIG)['hint'])
        self.network.assert_not_called()

    def test_shutdown_clears_cancelled_jobs_before_same_process_restart(self):
        review._pending.add('cancelled-job')
        review.shutdown()
        self.assertFalse(review._pending)
        review.startup()
        self.assertFalse(review._stopping)

    def test_public_response_excludes_reports_errors_and_account_scope(self):
        value = task()
        value['schedule'] = {'kind': 'cron', 'expression': '0 9 * * *'}
        value['_account_scope'] = 'private-account-scope'
        with patch.object(review.sources, 'overview', return_value={'tasks': [value]}):
            data = review.overview()
        public = json.dumps(data, ensure_ascii=False)
        for private in ('返回天气简报', '今日晴', 'private-account-scope'):
            self.assertNotIn(private, public)
        self.assertEqual(data['judge'], CONFIG)
        self.assertEqual(data['tasks'][0]['frequency'], '每日')
        self.assertNotIn('schedule', data['tasks'][0])
        self.assertNotIn('jev', data)

    def test_secret_redaction_applies_before_provider_request(self):
        value = task()
        value['latest_run']['summary'] = 'Bearer abcdef123456 sk-abcdefghijklmnopqrst ts_abcdefghijklmnopqrst'
        review._perform(review._fingerprint(value, CONFIG), value, CONFIG)
        content = self.network.call_args.args[0][1]['content']
        for secret in ('abcdef123456', 'abcdefghijklmnopqrst'):
            self.assertNotIn(secret, content)

    def test_html_routes_do_not_reuse_a_stale_frontend(self):
        async def run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://test') as client:
                for path in ('/', '/index.html', '/local-automations'):
                    result = await client.get(path)
                    self.assertEqual(result.status_code, 200)
                    self.assertEqual(result.headers.get('cache-control'), 'no-store')
        asyncio.run(run())
