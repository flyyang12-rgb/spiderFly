"""Synthetic local sources only. Run from an isolated source copy."""
import asyncio
import json
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx

from app import main, database, security, ai_settings
from app.api import local_automations as local_api
from app.services import local_automation_sources as sources, local_automations as actions
from app.services import local_codex_account
from app.services import local_automation_monitor as monitor


@contextmanager
def writable(path):
    conn = sqlite3.connect(path)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def fixture_sources(root):
    result = []
    for sid, family in (("codex", "codex"), ("deepseek-harness", "deepseek"), ("qoder-cn", "qoder")):
        base = root / sid
        base.mkdir(parents=True)
        path = base / "tasks.sqlite"
        if family == "deepseek":
            path = base / "schedule.json"
            path.write_text(json.dumps({"unit": {"name": "schedule", "version": 2}, "global": None, "tables": {"tasks": {}}}), encoding="utf-8")
            result.append(dict(id=sid, label="DeepSeek Harness", family=family, root=base, db=path, scheme=""))
            continue
        with writable(path) as conn:
            if family == "codex":
                conn.executescript("""
                    CREATE TABLE automations(id TEXT PRIMARY KEY,name TEXT,prompt TEXT,status TEXT,rrule TEXT,cwds TEXT,next_run_at INTEGER,last_run_at INTEGER,remote_host TEXT,execution_environment TEXT);
                    CREATE TABLE automation_runs(thread_id TEXT PRIMARY KEY,automation_id TEXT,status TEXT,created_at INTEGER,updated_at INTEGER,inbox_summary TEXT,source_cwd TEXT);
                """)
            else:
                conn.executescript("""
                    CREATE TABLE scheduled_tasks(task_id TEXT PRIMARY KEY,name TEXT,prompt TEXT,enabled INTEGER,deleted_at INTEGER,cwd TEXT,schedule_json TEXT,next_run_at INTEGER,last_run_at INTEGER,execution_scope_json TEXT);
                    CREATE TABLE scheduled_task_run_logs(run_log_id TEXT PRIMARY KEY,task_id TEXT,status TEXT,started_at INTEGER,finished_at INTEGER,result_summary TEXT,error TEXT,session_id TEXT,execution_session_id TEXT);
                """)
        result.append(dict(id=sid, label={"codex": "Codex", "qoder-cn": "Qoder CN"}[sid], family=family, root=base, db=path, scheme=sid))
    return result


class LocalAutomationTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.catalog = fixture_sources(self.root)
        self.stack.enter_context(patch.object(sources, "source_catalog", return_value=self.catalog))
        self.installations = self.stack.enter_context(patch.object(sources.local_harness_installation, 'snapshot', return_value={item['id']: 'installed' for item in self.catalog}))
        self.stack.enter_context(patch.object(actions, "DATA_DIR", self.root / "platform"))
        self.cli = self.root / "codex.exe"
        self.cli.write_bytes(b"synthetic-never-executed")
        self.stack.enter_context(patch.object(actions, "_cli_path", return_value=self.cli))
        self.stack.enter_context(patch.object(actions, "_supports_queue", return_value=True))
        self.run_id = str(uuid4())
        self.add_task("codex", "same", "项目 A")
        self.add_task("qoder-cn", "same", "日更")
        self.add_run("codex", "same", self.run_id, "PENDING_REVIEW")
        self.add_run("qoder-cn", "same", "qrun", "failed")
        base = self.catalog[0]["root"]
        rollout = base / "sessions/session.jsonl"
        rollout.parent.mkdir()
        rollout.write_text(json.dumps({"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "完整的合成回复"}]}}, ensure_ascii=False) + "\n", encoding="utf-8")
        with writable(base / "state_5.sqlite") as conn:
            conn.execute("CREATE TABLE threads(id TEXT PRIMARY KEY,rollout_path TEXT)")
            conn.execute("INSERT INTO threads VALUES(?,?)", (self.run_id, str(rollout)))

    def src(self, sid):
        return next(item for item in self.catalog if item["id"] == sid)

    def add_task(self, sid, task_id, name):
        with writable(self.src(sid)["db"]) as conn:
            if sid == "codex":
                conn.execute("INSERT INTO automations VALUES(?,?,?,'ACTIVE','FREQ=DAILY;BYHOUR=9;BYMINUTE=30',?,1900000000000,NULL,NULL,'local')", (task_id, name, "合成任务说明", json.dumps(["D:/projects/" + name])))
            else:
                conn.execute("INSERT INTO scheduled_tasks VALUES(?,?,?,1,NULL,?,'{\"cron\":\"0 9 * * *\"}',1900000000000,NULL,'{\"kind\":\"local\"}')", (task_id, name, "合成任务说明", "D:/projects/" + name))

    def add_run(self, sid, task_id, run_id, status, at=1800000000000):
        with writable(self.src(sid)["db"]) as conn:
            if sid == "codex":
                conn.execute("INSERT INTO automation_runs VALUES(?,?,?,?,?,'合成结果','D:/projects/A')", (run_id, task_id, status, at, at))
            else:
                conn.execute("INSERT INTO scheduled_task_run_logs VALUES(?,?,?,?,?,'合成结果','合成错误','old-session','actual-session')", (run_id, task_id, status, at, at + 1000))

    def test_ownership_and_never_run_tasks_are_preserved(self):
        self.add_task("codex", "not-started", "项目 B")
        result = sources.overview()
        self.assertEqual(len(result["tasks"]), 3)
        codex = next(item for item in result["tasks"] if item["id"] == "not-started")
        self.assertIsNone(codex["latest_run"])
        self.assertEqual(codex["projects"][0]["name"], "项目 B")
        self.assertEqual({item["source_id"] for item in result["tasks"] if item["id"] == "same"}, {"codex", "qoder-cn"})

    def test_deleted_plans_disappear_even_when_run_history_remains(self):
        from tests.test_local_deepseek import add_deepseek
        add_deepseek(self, deliveries=1)
        self.assertEqual(len(sources.overview()['tasks']), 3)
        with writable(self.src('codex')['db']) as conn:
            conn.execute("DELETE FROM automations WHERE id='same'")
        with writable(self.src('qoder-cn')['db']) as conn:
            conn.execute("UPDATE scheduled_tasks SET deleted_at=1800000000000 WHERE task_id='same'")
        path = self.src('deepseek-harness')['db']
        document = json.loads(path.read_text('utf-8'))
        document['tables']['tasks'].clear()
        path.write_text(json.dumps(document), 'utf-8')
        self.assertEqual(sources.overview(True)['tasks'], [])
        for identity in ('codex', 'qoder-cn'):
            with self.assertRaises(sources.SourceError): sources.history(identity, 'same')

    def test_missing_programs_do_not_reuse_leftover_source_data(self):
        self.installations.return_value = {item['id']: 'not_installed' for item in self.catalog}
        with patch.object(local_codex_account, 'snapshot') as account:
            result = sources.overview(True)
        self.assertEqual(result['tasks'], [])
        self.assertTrue(all(item['installation'] == 'not_installed' and item['count'] == 0 for item in result['sources']))
        account.assert_not_called()

    def test_combines_local_tasks_with_the_account_saved_on_this_computer(self):
        from tests.test_local_codex_account import plan
        shared = {'status': 'ready', 'message': '', 'tasks': [local_codex_account._task(plan())]}
        with patch.object(local_codex_account, 'snapshot', return_value=shared) as account:
            result = sources.overview(True)
        codex = [task for task in result['tasks'] if task['source_id'] == 'codex']
        self.assertEqual([task['name'] for task in codex], ['项目 A', '每周阅读'])
        self.assertEqual(codex[1]['projects'][0]['name'], '账号任务')
        account.assert_called_once_with(self.src('codex')['root'], force_refresh=True)

    def test_installed_without_task_file_is_distinct_from_not_installed(self):
        self.src('deepseek-harness')['db'].unlink()
        result = next(item for item in sources.overview()['sources'] if item['id'] == 'deepseek-harness')
        self.assertEqual(result['installation'], 'installed')
        self.assertEqual(result['status'], 'not_found')

    def test_readonly_and_cloud_exclusion(self):
        with sources.readonly(self.src("codex")["db"]) as conn:
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("UPDATE automations SET name='changed'")
        self.add_task("codex", "remote", "不应出现")
        with writable(self.src("codex")["db"]) as conn:
            conn.execute("UPDATE automations SET remote_host='another-computer' WHERE id='remote'")
        self.assertEqual(len(sources.overview()["tasks"]), 2)
        with self.assertRaises(sources.SourceError):
            sources.history("codex", "remote")

    def test_absent_and_incompatible_sources_not_reported_as_empty_success(self):
        self.src("deepseek-harness")["db"].unlink()
        with writable(self.src("qoder-cn")["db"]) as conn:
            conn.execute("DROP TABLE scheduled_task_run_logs")
        result = {item["id"]: item for item in sources.overview()["sources"]}
        self.assertEqual(result["deepseek-harness"]["status"], "not_found")
        self.assertEqual(result["qoder-cn"]["status"], "unavailable")
        self.assertIsNone(result["qoder-cn"]["count"])

    def test_codex_inbox_status_is_not_execution_success(self):
        for raw in ("PENDING_REVIEW", "ACCEPTED", "ARCHIVED", "completed"):
            self.assertNotEqual(sources.state(raw, "codex")["kind"], "success")

    def test_empty_local_database_retains_account_coverage_status(self):
        with writable(self.src("codex")["db"]) as conn:
            conn.execute("DELETE FROM automation_runs")
            conn.execute("DELETE FROM automations")
        result = sources.overview()
        source = next(item for item in result["sources"] if item["id"] == "codex")
        self.assertEqual(source["status"], "ready")
        self.assertEqual(source["count"], 0)
        self.assertEqual(source["coverage"], "local_only")
        self.assertIn("登录 Codex", source["coverage_message"])
        self.assertEqual([item["source_id"] for item in result["tasks"]], ["qoder-cn"])
        self.assertEqual(sources.state("completed", "qoder")["kind"], "success")
        self.assertEqual(sources.state("new-unknown-state", "qoder")["kind"], "unknown")

    def test_history_has_stable_backend_pagination_and_exact_run_binding(self):
        for i in range(43):
            self.add_run("codex", "same", f"run-{i:02}", "ARCHIVED", 1800000000100 + i)
        first, second = sources.history("codex", "same", 1), sources.history("codex", "same", 2)
        self.assertEqual(first["total"], 44)
        self.assertFalse({item["id"] for item in first["runs"]} & {item["id"] for item in second["runs"]})
        self.add_task("codex", "other", "另一个项目")
        with self.assertRaises(sources.SourceError):
            sources.run_detail("codex", "other", self.run_id)

    def test_qoder_navigation_uses_execution_session_and_exact_edition(self):
        result = sources.run_detail("qoder-cn", "same", "qrun")
        self.assertEqual(result["open_url"], "qoder-cn://chat/open?sessionId=actual-session")
        self.assertIn("qoder-cn://chat/insert?", result["draft_url"])
        self.assertEqual(result["run"]["state"]["kind"], "failed")

    def test_detail_reads_complete_messages_but_never_arbitrary_paths(self):
        result = actions.detail("codex", "same", self.run_id)
        self.assertEqual(result["messages"][0]["text"], "完整的合成回复")
        self.assertEqual(result["reply_mode"], "queue")
        with writable(self.src("codex")["root"] / "state_5.sqlite") as conn:
            conn.execute("UPDATE threads SET rollout_path=?", (str(self.root / "private.jsonl"),))
        self.assertEqual(actions.detail("codex", "same", self.run_id)["messages"], [])

    def test_reply_is_idempotent_and_uses_literal_argv(self):
        token = str(uuid4())
        message = '检查结果 $(echo SHOULD_NOT_EXECUTE); "\\n"'
        with patch.object(subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout="", stderr="resume failed")) as execute:
            one = actions.queue_reply("codex", "same", self.run_id, message, token, 7)
            two = actions.queue_reply("codex", "same", self.run_id, message, token, 7)
        self.assertEqual(one["status"], "queued")
        self.assertTrue(two["duplicate"])
        self.assertEqual(execute.call_count, 1)
        self.assertEqual(execute.call_args.args[0], [str(self.cli), "queue", "--thread", self.run_id, "--message", message, "--resume"])
        self.assertNotIn("shell", execute.call_args.kwargs)
        with self.assertRaises(sources.SourceError):
            actions.queue_reply("codex", "same", self.run_id, "changed", token, 7)

    def test_timeout_is_uncertain_and_never_replayed(self):
        token = str(uuid4())
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("codex", 20)) as execute:
            first = actions.queue_reply("codex", "same", self.run_id, "hello", token, 7)
            second = actions.queue_reply("codex", "same", self.run_id, "hello", token, 7)
        self.assertEqual(first["status"], "uncertain")
        self.assertEqual(second["status"], "uncertain")
        self.assertEqual(execute.call_count, 1)

    def test_reply_rejects_other_task_qoder_and_missing_session(self):
        self.add_task("codex", "other", "另一个项目")
        with patch.object(subprocess, "run") as execute:
            for sid, task, run in (("codex", "other", self.run_id), ("qoder-cn", "same", "qrun")):
                with self.assertRaises(sources.SourceError):
                    actions.queue_reply(sid, task, run, "hello", str(uuid4()), 7)
            execute.assert_not_called()

    def test_deepseek_is_opt_in_data_only_and_does_not_change_source_status(self):
        with patch.object(ai_settings, "settings", return_value={"model": "test"}), patch.object(ai_settings, "model_request", return_value={"choices": [{"message": {"content": "证据不足，建议核对原结果。"}}]}) as model:
            result = actions.explain("codex", "same", self.run_id)
        self.assertEqual(result["provider"], "DeepSeek")
        self.assertEqual(model.call_args.args[1], [])
        self.assertEqual(sources.run_detail("codex", "same", self.run_id)["run"]["state"]["raw"], "PENDING_REVIEW")


class LocalAutomationApiTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.object(monitor, 'DATA_DIR', root / 'monitor'))
        self.stack.enter_context(patch.object(monitor, 'configured', return_value=True))
        for name, path in {"DATA_DIR": root, "DB_PATH": root / "test.db", "RPA_APPS_DIR": root / "apps", "RPA_ENVS_DIR": root / "envs"}.items():
            self.stack.enter_context(patch.object(database, name, path))
        database.init_db()
        now = database.utc_now()
        self.tokens = {}
        for role in ("super_admin", "admin", "operator"):
            uid = database.execute("INSERT INTO users(username,display_name,password_hash,role,active,must_change_password,created_at,updated_at) VALUES(?,?,'unused',?,1,0,?,?)", (role, role, role, now, now))
            self.tokens[role] = security.create_session(uid)[0]
        self.stack.enter_context(patch.object(local_api.host_dispatch, "list_hosts", return_value=[]))
        self.overview = self.stack.enter_context(patch.object(sources, "overview", return_value={"tasks": [], "sources": []}))

    def request(self, method="GET", *, peer="127.0.0.1", role="super_admin", host="localhost", headers=None, path="", body=None):
        actual = {"Cookie": f'{security.SESSION_COOKIE_NAME}={self.tokens[role]}'} if role else {}
        actual.update(headers or {})
        async def run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app, client=(peer, 999)), base_url="http://" + host) as client:
                return await client.request(method, "/api/local-automations" + path, headers=actual, json=body)
        return asyncio.run(run())

    def test_all_signed_in_roles_can_read_and_anonymous_users_are_rejected(self):
        for role in ('super_admin', 'admin', 'operator'):
            with self.subTest(role=role):
                result = self.request(role=role)
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual(result.headers['cache-control'], 'no-store')
        self.overview.reset_mock()
        self.assertEqual(self.request(role=None).status_code, 401)
        self.overview.assert_not_called()

    def test_manual_refresh_reaches_the_source_adapter(self):
        self.assertEqual(self.request(path='?refresh=true').status_code, 200)
        self.overview.assert_called_with(True)
        self.assertEqual(self.request().status_code, 200)
        self.overview.assert_called_with(False)

    def test_remote_computer_without_reader_never_reads_controller_tasks(self):
        result = self.request(peer="192.168.1.7", host="192.168.1.4:8000")
        self.assertEqual(result.status_code, 409, result.text)
        self.overview.assert_not_called()
        self.assertTrue(self.request().json()['viewer']['can_open_local_apps'])
        self.overview.reset_mock()
        proxy = self.request(headers={"X-Forwarded-For": "192.168.1.7"})
        self.assertEqual(proxy.status_code, 409)
        self.overview.assert_not_called()

    def test_remote_computer_reads_its_own_snapshot(self):
        device = {'machine': 'test-device-a', 'sources': [], 'tasks': []}
        with patch.object(local_api.host_presence, 'viewer', return_value={'kind': 'agent', 'host_id': 4}), \
                patch.object(local_api.clients, 'snapshot', return_value=device) as snapshot, \
                patch.object(local_api.review, 'overview', return_value=device) as overview:
            for role in ('super_admin', 'admin', 'operator'):
                result = self.request(role=role, peer='192.168.1.7', host='192.168.1.4:8000')
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual(result.json()['machine'], 'test-device-a')
                self.assertEqual(result.json()['viewer']['host_id'], 4)
                self.assertTrue(result.json()['viewer']['can_open_local_apps'])
        self.assertEqual(snapshot.call_count, 3)
        snapshot.assert_called_with(4)
        self.assertEqual(overview.call_count, 3)
        overview.assert_called_with(data=device)
        self.overview.assert_not_called()

    def test_cross_origin_is_still_rejected_before_source_read(self):
        for kwargs in ({"headers": {"Origin": "http://evil.example"}}, {"headers": {"Origin": "https://localhost"}}):
            self.assertEqual(self.request(**kwargs).status_code, 403)
        self.overview.assert_not_called()

    def test_rejudge_allows_signed_in_roles_with_same_origin(self):
        result = {'source_id': 'qoder-cn', 'task_id': 'same', 'run_id': 'newest-run',
                  'evaluation': {'kind': 'unknown', 'label': '待确认', 'hint': '正在判断', 'judging': True}}
        with patch.object(local_api.review, 'request_rejudge', return_value=result) as operation:
            path = '/qoder-cn/tasks/same/rejudge'
            self.assertEqual(self.request('POST', role=None, path=path, headers={'Origin': 'http://localhost'}, body={}).status_code, 401)
            for headers in ({}, {'Origin': 'http://evil.example'}, {'Origin': 'https://localhost'}):
                self.assertEqual(self.request('POST', path=path, headers=headers, body={}).status_code, 403)
            operation.assert_not_called()
            for role in ('super_admin', 'admin', 'operator'):
                reply = self.request('POST', role=role, path=path, headers={'Origin': 'http://localhost'}, body={})
                self.assertEqual(reply.status_code, 202, reply.text)
                self.assertEqual(reply.headers['cache-control'], 'no-store')
                self.assertEqual(reply.json(), result)
            self.assertEqual(operation.call_count, 3)
        self.assertEqual(len(database.fetch_all("SELECT id FROM audit_logs WHERE action='local_automation_rejudge'")), 3)

    def test_same_computer_lan_address_keeps_local_desktop_links(self):
        from starlette.requests import Request
        request = Request({"type": "http", "headers": [], "client": ("192.168.1.4", 999), "server": ("192.168.1.4", 8000)})
        self.assertTrue(local_api.viewer(request)["can_open_local_apps"])

    def test_remote_browser_cannot_open_its_own_harness_by_mistake(self):
        def value(*_):
            return {"open_url": "qoder-cn://chat/open?sessionId=target", "draft_url": "qoder-cn://chat/insert?sessionId=target", "reply_mode": "draft"}
        with patch.object(actions, "detail", side_effect=value):
            remote = self.request(peer="192.168.1.7", host="192.168.1.4", path="/qoder-cn/tasks/a/runs/b")
            self.assertEqual(remote.status_code, 409)
            self.assertIsNotNone(self.request(path="/qoder-cn/tasks/a/runs/b").json()["open_url"])

    def test_lan_reply_cannot_use_the_controller_harness(self):
        with patch.object(actions, "queue_reply", return_value={"status": "queued"}) as queue:
            response = self.request("POST", peer="192.168.1.7", host="192.168.1.4:8000", headers={"Origin": "http://192.168.1.4:8000"},
                path="/codex/tasks/a/runs/b/reply", body={"message": "check", "request_id": str(uuid4())})
        self.assertEqual(response.status_code, 409, response.text)
        queue.assert_not_called()

    def test_post_requires_same_origin_and_valid_payload(self):
        path = "/codex/tasks/a/runs/b/reply"
        with patch.object(actions, "queue_reply", return_value={"status": "queued"}) as queue:
            body = {"message": "hello", "request_id": str(uuid4())}
            self.assertEqual(self.request("POST", path=path, body=body).status_code, 403)
            self.assertEqual(self.request("POST", path=path, body={**body, "message": " "}, headers={"Origin": "http://localhost"}).status_code, 422)
            self.assertEqual(self.request("POST", path=path, body=body, headers={"Origin": "http://localhost"}).status_code, 200)
            self.assertEqual(queue.call_count, 1)

    def test_notification_settings_allow_signed_in_roles_and_validate_origin_and_boolean(self):
        args = dict(path='/monitor', headers={'Origin': 'http://localhost'}, body={'notifications_enabled': True})
        self.assertEqual(self.request('POST', role=None, **args).status_code, 401)
        self.assertEqual(self.request('POST', **{**args, 'headers': {}}).status_code, 403)
        self.assertEqual(self.request('POST', **{**args, 'body': {'notifications_enabled': 'true'}}).status_code, 422)
        for role in ('super_admin', 'admin', 'operator'):
            response = self.request('POST', role=role, **args)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()['notifications_enabled'])
            self.assertTrue(self.request(role=role).json()['monitor']['notifications_enabled'])


if __name__ == "__main__":
    unittest.main()
