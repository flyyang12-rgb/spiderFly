"""Offline T3 protocol and sales-report drill. All receipts and amounts are synthetic."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from datetime import date, timedelta
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from app import database as db
from app.repairs import codex, desktop, notices, queue, verification
from app.services import execution_queue
from tests.fixtures import sales_daily as sales

DAY = date(2026, 12, 28)
BASE = 'a' * 64
DIGEST = 'b' * 64
EVENT = queue.Event('app-A', '渠道部', 'job-A', DAY, BASE, 'missing_rows', 'controller', 7)
ALLOWED = dict(authorized=True, retry_finished=True, still_broken=True)
TARGETS = ['2026-12-26/' + shop for shop in sales.ALLOW_CREATE]


def report():
    source, before = {}, []
    for n in (1, 2):
        day = DAY - timedelta(days=n)
        for i, shop in enumerate(sales.SHOPS):
            value = (n * 10 + i) * 100
            source[day, shop] = value, value, 120
            if n == 1 or shop not in sales.ALLOW_CREATE:
                before.append(sales.Row(day, shop, value, None if n == 1 else value - 120))
    before.append(sales.Row(DAY - timedelta(days=3), '配饰', 0, 0))
    return source, before


def fake_codex(args, stdin):
    data = json.loads(stdin.splitlines()[-1])
    output = dict(request_id=data['id'], baseline=data['baseline'], action='verify',
                  cause='模型推测，待核验', change='模型输出不可直接发卡')
    return subprocess.CompletedProcess(args, 0, json.dumps(dict(
        providerInstanceId='codex', model='test-model',
        threadId='t-' + data['id'], runId='r-' + data['id'], status='completed', output=output)))


class Pilot(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.multiple(db, DATA_DIR=root, DB_PATH=root/'test.db',
                                           RPA_APPS_DIR=root/'apps', RPA_ENVS_DIR=root/'envs'))
        db.init_db()
        with db.transaction() as conn:
            queue.init(conn)
        self.channel = codex.Binding('渠道部', 7, 'controller', '渠道部', '日报', 'codex', 'test-model', fake_codex)
        self.options = dict(bindings={'app-A': self.channel}, recheck=lambda c: True)
        self.reserve = dict(recheck=lambda c: True, isolated=True, digest=DIGEST, targets=TARGETS)

    def submit(self, **kwargs):
        with db.transaction() as conn:
            return queue.enqueue(conn, replace(EVENT, **kwargs), **ALLOWED)

    def ready(self):
        key = self.submit()
        self.assertEqual(queue.analyze(**self.options), key)
        self.assertEqual(self.case(key)['state'], 'ready')
        return key

    def case(self, key):
        return db.fetch_one('SELECT * FROM repair_cases WHERE id=?', (key,))

    def result(self, key, token, counts=''):
        return verification.Result(key, token, 'job-1', DAY.isoformat(), BASE, DIGEST, DIGEST, DIGEST,
                                   'V26', True, True, True, True, 'msg-1', '两家店铺缺少原记录',
                                   '增加缺行补建与回读检查', counts)

    def test_retries_and_repeat_alias_after_close(self):
        with db.transaction() as conn:
            for flag in ALLOWED:
                self.assertIsNone(queue.enqueue(conn, EVENT, **dict(ALLOWED, **{flag: False})))
        with ThreadPoolExecutor(4) as pool:
            keys = list(pool.map(lambda i: self.submit(job=str(i)), range(8)))
        self.assertEqual(len(set(keys)), 1)
        with db.transaction() as conn:
            queue.close(conn, keys[0], 'human', '待确认', '未处理', '请检查来源')
        for i in range(8):
            self.assertEqual(self.submit(job=str(i)), keys[0])
        self.assertIsNone(queue.analyze(**self.options))
        self.assertNotEqual(self.submit(batch=DAY+timedelta(days=1)), keys[0])

    def test_two_departments_and_one_desktop(self):
        calls = []
        def capture(args, stdin):
            calls.append((args[-2], json.loads(stdin.splitlines()[-1])['project']))
            return fake_codex(args, stdin)
        self.options['bindings'] = {
            'app-A': replace(self.channel, transport=capture),
            'app-B': replace(self.channel, transport=capture, department='市场部', workspace='市场部', project='评价'),
            'app-C': replace(self.channel, transport=capture, project='周报'),
        }
        a = self.submit()
        later = self.submit(asset='app-C')
        b = self.submit(asset='app-B', department='市场部')
        with ThreadPoolExecutor(3) as pool:
            claimed = list(pool.map(lambda _: queue.analyze(**self.options), range(3)))
        self.assertCountEqual(claimed, [a, b, None])
        self.assertCountEqual(calls, [('渠道部', '日报'), ('市场部', '评价')])
        self.assertEqual(self.case(later)['state'], 'queued')
        self.assertIsNone(queue.reserve(a, **dict(self.reserve, isolated=False)))
        with desktop.controller_round:
            self.assertIsNone(queue.reserve(a, **self.reserve))
        with ThreadPoolExecutor(2) as pool:
            tokens = list(pool.map(lambda k: queue.reserve(k, **self.reserve), (a, b)))
        self.assertEqual(sum(bool(t) for t in tokens), 1)
        self.assertTrue(desktop.reserved())
        with patch('app.native_process.recover_settlements') as cleanup, patch('asyncio.sleep'):
            asyncio.run(execution_queue._queue_turn())
            cleanup.assert_not_called()
        with db.transaction() as conn:
            self.assertIsNone(desktop.claim(conn, 'controller', 'yingdao', 'another'))
            self.assertTrue(desktop.claim(conn, 'host-b', 'repair', 'independent'))

    def test_t3_receipt_schema_and_no_untrusted_data(self):
        calls = []
        def transport(args, stdin):
            schema = Path(args[args.index('--output-schema')+1])
            calls.append((args, stdin, json.loads(schema.read_text(encoding='utf-8'))))
            return fake_codex(args, stdin)
        self.options['bindings']['app-A'] = replace(self.channel, transport=transport)
        key = self.ready()
        args, stdin, schema = calls[0]
        self.assertEqual(args[:8], ['thread', 'start', '--json', '--wait', '--provider', 'codex', '--model', 'test-model'])
        self.assertEqual(args[-2:], ['渠道部', '-'])
        self.assertFalse(schema['additionalProperties'])
        self.assertEqual(set(json.loads(stdin.splitlines()[-1])), {'id', 'baseline', 'category', 'batch', 'project'})
        self.assertEqual(self.case(key)['thread_id'], 't-' + key)
        with self.assertRaises(ValueError):
            codex.diagnose(self.case(key), replace(self.channel, transport=transport, provider='other'))
        self.assertEqual(len(calls), 1)
        self.assertIsNone(queue.reserve(key, **dict(self.reserve, recheck=lambda case: False)))
        self.assertEqual(self.case(key)['state'], 'stale')

    def test_unknown_t3_result_never_relaunches(self):
        for i, response in enumerate([subprocess.CompletedProcess([], 2, ''),
                                      subprocess.CompletedProcess([], 0, '{}'),
                                      subprocess.TimeoutExpired('t3', 1)]):
            call = Mock(side_effect=[response])
            key = self.submit(job=str(i))
            self.options['bindings']['app-A'] = replace(self.channel, transport=call)
            queue.analyze(**self.options)
            self.assertEqual(self.case(key)['state'], 'human')
            self.assertIsNone(queue.analyze(**self.options))
            call.assert_called_once()

    def test_transport_handles_stdin_and_does_not_forward_controller_config(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = Path(sys.executable)
            with self.assertRaises(ValueError):
                codex.worker_transport(exe, root)
            (root / 'AGENTS.md').write_text('合成项目', encoding='utf-8')
            transport = codex.worker_transport(exe, root)
            script = ("import os,sys; assert 'SPIDERFLY_TEST' not in os.environ; "
                      "assert os.path.isfile('AGENTS.md'); sys.stdout.buffer.write(sys.stdin.buffer.read())")
            with patch.dict(os.environ, SPIDERFLY_TEST='do-not-pass'):
                result = transport(['-c', script], '合成数据 & %test%')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, '合成数据 & %test%')

    def test_response_cannot_substitute_provider_or_publish(self):
        for i, mismatch in enumerate(('provider', 'model_missing', 'publish', 'baseline')):
            def tamper(args, stdin):
                reply = fake_codex(args, stdin)
                data = json.loads(reply.stdout)
                if mismatch == 'provider':
                    data['providerInstanceId'] = 'other'
                elif mismatch == 'model_missing':
                    del data['model']
                elif mismatch == 'publish':
                    data['output']['action'] = 'publish'
                else:
                    data['output']['baseline'] = DIGEST
                reply.stdout = json.dumps(data)
                return reply
            self.options['bindings']['app-A'] = replace(self.channel, transport=tamper)
            key = self.submit(job=str(i))
            queue.analyze(**self.options)
            self.assertEqual(self.case(key)['state'], 'human')
            self.assertIsNone(queue.reserve(key, **self.reserve))

    def test_misbound_asset_has_no_model_access(self):
        call = Mock()
        self.options['bindings']['app-A'] = replace(self.channel, transport=call, owner=9)
        key = self.submit()
        queue.analyze(**self.options)
        self.assertEqual(self.case(key)['state'], 'human')
        call.assert_not_called()

    def test_lost_receipt_blocks_new_work_even_after_restart(self):
        key = self.ready()
        token = queue.reserve(key, **self.reserve)
        with db.transaction() as conn:
            self.assertFalse(queue.intent(conn, key, token, 'fill', TARGETS[0]))
            desktop.received(conn, token, 'job-1')
            self.assertTrue(queue.intent(conn, key, token, 'fill', TARGETS[0]))
        with db.transaction() as conn:
            queue.interrupt(conn)
            self.assertFalse(queue.intent(conn, key, token, 'fill', TARGETS[0]))
            self.assertFalse(queue.intent(conn, key, token, 'fill', TARGETS[1]))
            result = self.result(key, token)
            self.assertFalse(verification.settle(conn, replace(result, run='wrong')))
            self.assertFalse(verification.settle(conn, replace(result, cleaned=False)))
        self.assertTrue(desktop.reserved())
        self.assertEqual(self.case(key)['state'], 'uncertain')
        with db.transaction() as conn:
            self.assertFalse(verification.settle(conn, result))
        self.assertFalse(desktop.reserved())
        self.assertEqual(self.case(key)['state'], 'human')
        send = Mock(side_effect=TimeoutError())
        self.assertEqual(queue.deliver_one(send), 'uncertain')
        self.assertIsNone(queue.deliver_one(send))
        send.assert_called_once()
        other = self.submit(job='another')
        queue.analyze(**self.options)
        other_token = queue.reserve(other, **self.reserve)
        with db.transaction() as conn:
            desktop.received(conn, other_token, 'job-2')
            self.assertFalse(queue.intent(conn, other, other_token, 'fill', TARGETS[0]))

    def test_sales_conflicts_are_not_zero_filled(self):
        source, before = report()
        after = before + sales.missing(DAY, source, before)
        self.assertEqual(sales.missing(DAY, source, after), [])
        for invalid in (after + after[:1], after[:-1], [*after[:6], replace(after[6], income=1), *after[7:]]):
            with self.assertRaises(ValueError):
                sales.verify(DAY, source, before, invalid)
        with self.assertRaises(ValueError):
            sales.missing(DAY, source, before[:4])
        with self.assertRaises(ValueError):
            sales.missing(DAY, {}, before)

    def test_private_delivery_never_switches_receivers_or_leaks_diagnostics(self):
        key = self.submit()
        with db.transaction() as conn:
            queue.close(conn, key, 'human', '待核对', '未处理', '请检查登录状态')
        send = Mock()
        recipient = notices.Recipient(7, '渠道部', '每日销售额', 'personal-7')
        notify = notices.private_sender({'app-A': recipient}, send)
        with self.assertRaises(ValueError):
            notify(7, key, 'human', {'错误原因': 'password=qa', '处理进度': '未知', '需要操作': '检查'})
        incorrect = notices.private_sender({'app-A': replace(recipient, owner=6)}, send)
        self.assertEqual(queue.deliver_one(incorrect), 'uncertain')
        send.assert_not_called()

    def test_sales_end_to_end_with_independent_receipts(self):
        key = self.ready()
        token = queue.reserve(key, **self.reserve)
        args = key, token, 'job-1', DIGEST
        with db.transaction() as conn:
            desktop.received(conn, token, 'job-1')
            self.assertFalse(queue.intent(conn, key, token, 'fill', '2026-12-25/配饰'))
            self.assertFalse(queue.intent(conn, key, token, 'publish', DIGEST))
            self.assertFalse(verification.tested(conn, *args, muted=True, business_ok=True))
        source, before = report()
        after = before.copy()
        for row in sales.missing(DAY, source, before):
            target = f'{row.day}/{row.shop}'
            with db.transaction() as conn:
                self.assertTrue(queue.intent(conn, key, token, 'fill', target))
            after.append(row)
            with db.transaction() as conn:
                queue.confirm(conn, key, 'fill', target, 'receipt-' + row.shop)
                self.assertFalse(queue.intent(conn, key, token, 'fill', target))
        counts = sales.verify(DAY, source, before, after)
        self.assertEqual(counts, '收入 4/4，回款 4/4，新增 2 行')
        with db.transaction() as conn:
            self.assertFalse(verification.tested(conn, *args, muted=False, business_ok=True))
            self.assertTrue(verification.tested(conn, *args, muted=True, business_ok=True))
            self.assertFalse(queue.intent(conn, key, token, 'publish', BASE))
            self.assertTrue(queue.intent(conn, key, token, 'publish', DIGEST))
            self.assertFalse(verification.published(conn, *args, 'V26'))
            self.assertFalse(queue.intent(conn, key, token, 'notify', 'business'))
        with db.transaction() as conn:
            queue.confirm(conn, key, 'publish', DIGEST, 'release-id')
            self.assertFalse(verification.published(conn, key, token, 'job-1', BASE, 'V26'))
            self.assertTrue(verification.published(conn, *args, 'V26'))
            self.assertTrue(queue.intent(conn, key, token, 'notify', 'business'))
        with db.transaction() as conn:
            queue.confirm(conn, key, 'notify', 'business', 'msg-1')
            result = self.result(key, token, counts)
            self.assertTrue(verification.settle(conn, result))
            self.assertFalse(verification.settle(conn, result))
        self.assertEqual(self.case(key)['state'], 'succeeded')
        self.assertFalse(desktop.reserved())
        send = Mock(return_value='private-receipt')
        recipient = notices.Recipient(7, '渠道部', '每日销售额', 'personal-7')
        notify = notices.private_sender({'app-A': recipient}, send)
        self.assertEqual(queue.deliver_one(notify), 'sent')
        self.assertIsNone(queue.deliver_one(notify))
        send.assert_called_once()
        receiver, case, title, body = send.call_args.args
        self.assertEqual((receiver, case, title), ('personal-7', key, '渠道部 · 每日销售额 · 自动修复成功'))
        fields = dict(line.split('　', 1) for line in body.splitlines())
        self.assertEqual(list(fields), ['错误原因', '修改内容', '处理结果'])
        self.assertIn(counts, fields['处理结果'])
        self.assertIn('V26', fields['处理结果'])
        self.assertNotIn('模型', str(fields))
        self.assertEqual(db.fetch_one('SELECT receipt FROM repair_notices')['receipt'], 'private-receipt')
