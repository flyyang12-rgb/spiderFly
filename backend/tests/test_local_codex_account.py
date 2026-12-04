"""Account schedules use synthetic credentials and a mocked, read-only transport."""
import copy
import io
import json
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch, MagicMock

from app.services import local_codex_account as account, local_automation_sources as sources

CHAT = "10000000-0000-0000-0000-000000000001"


def plan(identity="Automation_test"):
    return {"id": identity, "title": "每周阅读", "executor": "cloud", "team_id": None,
            "is_enabled": True, "next_run_times": ["2026-12-05T16:00:00+08:00"],
            "last_run_time": None, "prompt": "推荐一篇文章", "conversation_id": CHAT,
            "last_edited_at": "2026-12-01T00:00:00+00:00",
            "schedule": "RRULE:FREQ=WEEKLY;BYDAY=SA;BYHOUR=16;BYMINUTE=0",
            "schedule_components": {"frequency": "weekly"}, "timing_mode": "exact_schedule",
            "thread_mode": "existing_chat"}


class AccountScheduleTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.write_auth()
        self.patcher = patch.object(account, "_cache", None)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        install = patch.object(sources.local_harness_installation, 'snapshot', return_value={identity: 'installed' for identity in ('codex', 'qoder-cn', 'deepseek-harness')})
        install.start()
        self.addCleanup(install.stop)

    def write_auth(self, identity="test-account"):
        (self.root / "auth.json").write_text(json.dumps({"auth_mode": "chatgpt", "tokens": {
            "access_token": "synthetic-token-not-a-real-secret", "account_id": identity}}))

    def transport(self, path, headers, deadline):
        self.assertEqual(headers["User-Agent"], account.USER_AGENT)
        self.assertGreater(deadline, time.monotonic())
        if path.startswith("/automations?"):
            return {"items": [plan()], "cursor": None}
        return {"last_run": None, "latest_update": None}

    def test_never_run_chat_plan_and_original_link_are_preserved(self):
        with patch.object(account, "_get", side_effect=self.transport) as read:
            result = account.snapshot(self.root)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["tasks"][0]["id"], "account:Automation_test")
        self.assertIsNone(result["tasks"][0]["latest_run"])
        self.assertEqual(result["tasks"][0]["conversation"]["id"], CHAT)
        self.assertEqual(result["tasks"][0]["schedule"]["rrule"], plan()["schedule"])
        self.assertEqual(read.call_count, 2)
        self.assertNotIn("synthetic-token", json.dumps(result))

    def test_cache_copies_data_and_invalidates_on_account_change_or_logout(self):
        with patch.object(account, "_get", side_effect=self.transport) as read:
            one = account.snapshot(self.root)
            one["tasks"][0]["name"] = "changed"
            self.assertEqual(account.snapshot(self.root)["tasks"][0]["name"], "每周阅读")
            self.assertEqual(read.call_count, 2)
            self.write_auth("another-account")
            account.snapshot(self.root)
            self.assertEqual(read.call_count, 4)
            (self.root / "auth.json").unlink()
            self.assertEqual(account.snapshot(self.root)["tasks"], [])

    def test_expired_cache_failure_never_presents_stale_success(self):
        with patch.object(account, "_get", side_effect=self.transport):
            account.snapshot(self.root)
        account._cache["until"] = 0
        with patch.object(account, "_get", side_effect=account.AccountError("读取失败")):
            result = account.snapshot(self.root)
        self.assertEqual(result["status"], "unavailable")
        self.assertTrue(result["tasks"][0]["sync_error"])

    def test_manual_refresh_removes_deleted_tasks_without_waiting_for_cache(self):
        with patch.object(account, '_get', side_effect=self.transport):
            self.assertEqual(len(account.snapshot(self.root)['tasks']), 1)
        with patch.object(account, '_get', return_value={'items': [], 'cursor': None}) as read:
            self.assertEqual(len(account.snapshot(self.root)['tasks']), 1)
            read.assert_not_called()
            self.assertEqual(account.snapshot(self.root, force_refresh=True)['tasks'], [])
            read.assert_called_once()
            self.assertEqual(account.snapshot(self.root)['tasks'], [])

    def test_failed_manual_refresh_does_not_misreport_deletion(self):
        with patch.object(account, '_get', side_effect=self.transport): account.snapshot(self.root)
        with patch.object(account, '_get', side_effect=account.AccountError('读取失败')):
            result = account.snapshot(self.root, force_refresh=True)
        self.assertEqual(result['status'], 'unavailable')
        self.assertTrue(result['tasks'][0]['sync_error'])

    def test_run_failure_keeps_plan_visible_but_unconfirmed(self):
        def read(path, *args):
            if path.startswith("/automations?"):
                return {"items": [plan()], "cursor": None}
            raise account.AccountError("无法读取")
        with patch.object(account, "_get", side_effect=read):
            result = account.snapshot(self.root)
        self.assertEqual(result["status"], "partial")
        self.assertTrue(result["tasks"][0]["sync_error"])

    def test_pagination_and_local_team_scope_exclusion(self):
        def read(path, *args):
            if path == "/automations?limit=25":
                return {"items": [plan(), {**plan("local"), "executor": "local"}, {**plan("team"), "team_id": "team"}], "cursor": "next"}
            if path.startswith("/automations?"):
                return {"items": [plan("other")], "cursor": None}
            return {"last_run": None}
        with patch.object(account, "_get", side_effect=read):
            result = account.snapshot(self.root)
        self.assertEqual([t["id"] for t in result["tasks"]], ["account:Automation_test", "account:other"])

    def test_unknown_status_and_no_update_are_never_success(self):
        task = account._task(plan())
        for status in ("new-format", "PENDING_REVIEW", "no_update"):
            self.assertNotEqual(account._run({"id": "r1", "status": status}, task)["state"]["kind"], "success")
        self.assertEqual(account._run({"id": "r1", "status": "failed"}, task)["state"]["kind"], "failed")

    def test_http_uses_real_user_agent_fixed_origin_and_disallows_redirects(self):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b'{"items":[],"cursor":null}'
        opener = MagicMock()
        opener.open.return_value = response
        with patch.object(account.urllib.request, "build_opener", return_value=opener) as build:
            account._get("/automations?limit=25", {"User-Agent": account.USER_AGENT}, time.monotonic() + 10)
        self.assertIsInstance(build.call_args.args[0], account.NoRedirect)
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://chatgpt.com/backend-api/automations?limit=25")
        self.assertEqual(request.get_method(), "GET")
        self.assertIsNone(account.NoRedirect().redirect_request(None, None, None, None, None, None))

    def test_http_error_does_not_echo_private_response(self):
        opener = MagicMock()
        opener.open.side_effect = urllib.error.HTTPError("ignored", 403, "private-details", {}, io.BytesIO(b"private-evidence"))
        with patch.object(account.urllib.request, "build_opener", return_value=opener), self.assertRaises(account.AccountError) as error:
            account._get("/automations?limit=25", {}, time.monotonic() + 10)
        self.assertNotIn("private", str(error.exception))

    def test_account_tasks_never_enter_legacy_cli_reply_route(self):
        source = {"id": "codex", "family": "codex", "root": self.root, "db": self.root / "missing.db"}
        with patch.object(sources, "source_catalog", return_value=[source]):
            for method, args in ((sources.history, ("codex", "account:test")), (sources.run_detail, ("codex", "account:test", "run"))):
                with self.assertRaisesRegex(sources.SourceError, "原对话"):
                    method(*args)

    def test_account_tasks_load_without_local_sqlite(self):
        source = {"id": "codex", "label": "Codex", "family": "codex", "root": self.root, "db": self.root / "missing.db"}
        with patch.object(sources, "source_catalog", return_value=[source]), patch.object(account, "_get", side_effect=self.transport):
            result = sources.overview()
        self.assertEqual(result["sources"][0]["coverage"], "local_and_chat")
        self.assertEqual(result["sources"][0]["count"], 1)
        self.assertEqual(result['tasks'][0]['projects'][0]['name'], '账号任务')

    def test_switching_this_computers_account_removes_the_previous_accounts_tasks(self):
        source = {"id": "codex", "label": "Codex", "family": "codex", "root": self.root, "db": self.root / "missing.db"}
        def read(path, headers, deadline):
            if path.startswith('/automations?'):
                identity = headers['ChatGPT-Account-Id']
                return {'items': [{**plan('Automation_' + identity), 'title': identity + '的任务'}], 'cursor': None}
            return {'last_run': None}
        with patch.object(sources, 'source_catalog', return_value=[source]), patch.object(account, '_get', side_effect=read):
            first = sources.overview()
            self.write_auth('second-account')
            second = sources.overview()
            (self.root / 'auth.json').unlink()
            signed_out = sources.overview()
        self.assertEqual([task['name'] for task in first['tasks']], ['test-account的任务'])
        self.assertEqual([task['name'] for task in second['tasks']], ['second-account的任务'])
        self.assertEqual(signed_out['tasks'], [])

    def test_changed_account_cannot_read_old_run_evidence(self):
        with patch.object(account, "_get", side_effect=self.transport):
            task = account.snapshot(self.root)["tasks"][0]
        self.write_auth("changed-account")
        with patch.object(account, "_get") as read, self.assertRaises(account.AccountError):
            account.run_evidence(self.root, task)
        read.assert_not_called()

    def test_evidence_contains_only_run_interval_and_visible_final_answer(self):
        with patch.object(account, "_get", side_effect=self.transport):
            task = account.snapshot(self.root)["tasks"][0]
        task["latest_run"] = {"started_at": "2026-12-03T00:00:00+00:00", "finished_at": "2026-12-03T00:01:00+00:00", "conversation": {"type": "chatgpt", "id": CHAT}}
        mapping = {}
        for i, (when, text, channel) in enumerate([(1796255900, "old", None), (1796256010, "analysis", "analysis"), (1796256030, "actual", "final"), (1796256200, "later", "final")]):
            mapping[str(i)] = {"parent": str(i - 1) if i else None, "message": {"author": {"role": "assistant"}, "create_time": when, "channel": channel, "status": "finished_successfully", "content": {"content_type": "text", "parts": [text]}}}
        with patch.object(account, "_get", return_value={"mapping": mapping, "current_node": "3"}):
            self.assertEqual(account.run_evidence(self.root, task)[1], "actual")

    def test_invalid_credentials_never_issue_network_requests(self):
        (self.root / "auth.json").write_text('{"auth_mode":"apikey","OPENAI_API_KEY":"unused"}')
        with patch.object(account, "_get") as read:
            self.assertEqual(account.snapshot(self.root)["status"], "not_signed_in")
        read.assert_not_called()
