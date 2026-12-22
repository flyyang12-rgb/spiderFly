"""Task ownership uses a separate revision and preserves historical attribution."""

import unittest

from fastapi.testclient import TestClient

from app import database, maintenance, security
from app.main import app
from app.services import host_dispatch
from tests import test_app_api


class OwnershipTests(unittest.TestCase):
    def setUp(self):
        helper = test_app_api.ManagedAppApiTests()
        item = self.enterContext(helper.fixture())
        self.admin = item["user"]
        self.task = helper.create_task(item["app_id"], self.admin)
        self.task_id = self.task["id"]
        now = database.utc_now()
        self.member = database.execute(
            """INSERT INTO users(username,display_name,password_hash,role,active,must_change_password,created_at,updated_at)
               VALUES ('recipient','接手成员','unused','member',1,0,?,?)""", (now, now))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.login(self.admin["id"])
        self.url = f"/api/tasks/{self.task_id}/transfer"

    def login(self, user_id):
        self.client.cookies.set(security.SESSION_COOKIE_NAME, security.create_session(user_id)[0])

    def transfer(self, owner_id, revision=0):
        return self.client.post(self.url, json={"owner_id": owner_id, "owner_revision": revision})

    def test_legacy_transfer_preserves_schedule_code_and_creator(self):
        self.assertEqual(self.task["owner_id"], self.admin["id"])
        database.execute("UPDATE tasks SET owner_id=NULL,trigger_type='daily',next_run_at=? WHERE id=?",
                         (database.utc_now(), self.task_id))
        database.init_db()
        rows = self.client.get("/api/tasks").json()
        self.assertEqual(rows[0]["owner_name"], self.admin["display_name"])
        before = database.fetch_one("SELECT * FROM tasks WHERE id=?", (self.task_id,))
        result = self.transfer(self.member)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["owner_name"], "接手成员")
        self.assertEqual(result.json()["created_by"], self.admin["id"])
        self.assertEqual(result.json()["owner_revision"], 1)
        after = database.fetch_one("SELECT * FROM tasks WHERE id=?", (self.task_id,))
        self.assertEqual(after, dict(before, owner_id=self.member, owner_revision=1))
        self.assertEqual(self.transfer(self.admin["id"]).status_code, 409)
        self.assertEqual(self.transfer(self.member, 1).status_code, 400)
        audit = database.fetch_all("SELECT summary FROM audit_logs WHERE action='transfer_task'")
        self.assertEqual(len(audit), 1)
        self.assertIn("接手成员", audit[0]["summary"])

    def test_permissions_and_inactive_owner(self):
        self.login(self.member)
        self.assertEqual(self.transfer(self.member).status_code, 403)
        self.login(self.admin["id"])
        self.assertEqual(self.transfer(self.member).status_code, 200)
        database.execute("UPDATE users SET active=0 WHERE id=?", (self.member,))
        self.assertIsNone(self.client.get("/api/tasks").json()[0]["owner_id"])
        self.assertEqual(self.transfer(self.admin["id"], 1).status_code, 200)
        self.assertEqual(self.transfer(self.member, 2).status_code, 400)
        self.assertEqual(self.transfer(99999, 2).status_code, 400)

    def test_upload_owner_and_replay(self):
        def upload(owner):
            return self.client.post("/api/apps", data={"name": "定向任务", "owner_id": owner,
                "request_id": "test-task-owner-001"}, files={"script": ("demo.py", b"print(1)")})
        self.assertEqual(upload(99999).status_code, 400)
        response = upload(self.member)
        self.assertEqual(response.status_code, 201, response.text)
        task = response.json()["task"]
        self.assertEqual(task["owner_id"], self.member)
        self.assertEqual(task["created_by"], self.admin["id"])
        self.assertEqual(upload(self.member).json()["task"]["id"], task["id"])
        self.assertEqual(upload(self.admin["id"]).status_code, 409)
        self.assertEqual(self.client.post(f"/api/tasks/{task['id']}/transfer",
            json={"owner_id": self.admin["id"], "owner_revision": 0}).status_code, 200)
        policy = database.fetch_one("SELECT owner_id FROM maintenance_policies WHERE task_id=?", (task["id"],))
        self.assertEqual(policy["owner_id"], self.admin["id"])

    def test_failure_summary_matches_detail_without_disclosing_log_or_calling_ai(self):
        from unittest.mock import patch
        now = database.utc_now()
        error = "Ego 空间 43 需要验证码，在原空间完成后用 --resume 继续。诊断文件 private.png"
        with patch("app.ai_settings.model_request") as model:
            run = database.execute("""INSERT INTO executions(task_id,status,created_at,ended_at,
                                   business_outcome,result_code,result_message,stderr)
                                   VALUES(?, 'failed',?,?,'manual_required','JD_LOGIN_REQUIRED',?,?)""",
                                   (self.task_id, now, now, error, error))
            notices = self.client.get("/api/maintenance/notices")
            notice, = notices.json()["failures"]
            self.assertEqual(notice["failure_reason"], "Ego 空间 43 需要验证码")
            self.assertNotIn("private.png", notices.text)
            detail = self.client.get(f"/api/executions/{run}").json()
            self.assertEqual(detail["failure_reason"], notice["failure_reason"])
            self.assertEqual(detail["stderr"], error)
            model.assert_not_called()

    def test_unknown_exception_uses_only_type_once_and_updates_same_notice(self):
        from unittest.mock import patch
        from app.services import failure_reason

        now = database.utc_now()
        def fail():
            return database.execute("""INSERT INTO executions(task_id,status,created_at,ended_at,stderr)
                                       VALUES(?, 'failed',?,?,?)""", (self.task_id, now, now,
                                       'UnicodeDecodeError: private.txt token=not-for-ai'))
        with patch("app.ai_settings.settings", return_value={"key_configured": True}), \
                patch("app.ai_settings.model_request") as model:
            failure_reason.refresh_settings()
            run = fail()
            notice, = maintenance.notices(self.admin)["failures"]
            self.assertTrue(notice["failure_pending"])
            self.assertEqual(notice["failure_reason"], "UnicodeDecodeError: private.txt")
            model.assert_not_called()
            model.return_value = {"choices": [{"finish_reason": "stop", "message": {
                "content": '{"reason":"文件编码不匹配"}'}}]}
            self.assertTrue(failure_reason.process_next())
            self.assertEqual(model.call_args.args[0][-1]["content"], "UnicodeDecodeError")
            database.execute("UPDATE executions SET status='failed' WHERE id=?", (run,))
            self.assertFalse(failure_reason.process_next())
            model.assert_called_once()
            updated, = maintenance.notices(self.admin)["failures"]
            self.assertEqual((updated["id"], updated["failure_reason"]), (notice["id"], notice["failure_reason"]+"（文件编码不匹配）"))
            self.assertEqual(self.client.get(f"/api/executions/{run}").json()["failure_reason"], updated["failure_reason"])
            database.execute("DELETE FROM executions WHERE id=?", (run,))
            self.assertFalse(database.fetch_all("SELECT * FROM failure_reasons"))
            model.side_effect = TimeoutError()
            fail()
            self.assertTrue(failure_reason.process_next())
            self.assertFalse(failure_reason.process_next())
            result = maintenance.notices(self.admin)
            self.assertEqual(result["unread_count"], 1)
            self.assertFalse(result["failures"][0]["failure_pending"])
            self.assertEqual(result["failures"][0]["failure_reason"], notice["failure_reason"])

    def test_unmanaged_failure_goes_to_owner_at_completion_once(self):
        now = database.utc_now()
        run = database.execute("INSERT INTO executions(task_id,status,created_at) VALUES(?, 'running',?)",
                               (self.task_id, now))
        self.assertEqual(self.transfer(self.member).status_code, 200)
        for _ in range(2):
            database.execute("UPDATE executions SET status='timeout',ended_at=? WHERE id=?", (now, run))
        self.assertEqual(self.transfer(self.admin["id"], 1).status_code, 200)
        self.assertEqual(self.client.get("/api/maintenance/notices").json()["unread_count"], 0)
        self.login(self.member)
        result = self.client.get("/api/maintenance/notices").json()
        self.assertEqual(result["unread_count"], 1)
        notice, = result["failures"]
        self.assertEqual(notice["execution_id"], run)
        self.assertEqual(notice["status"], "timeout")
        self.assertEqual(notice["failure_reason"], "运行超时")
        url = f"/api/maintenance/failures/{notice['id']}/read"
        self.login(self.admin["id"])
        self.assertEqual(self.client.post(url).status_code, 404)
        self.login(self.member)
        self.assertEqual(self.client.post(url).status_code, 200)
        self.assertEqual(self.client.get("/api/maintenance/notices").json()["unread_count"], 0)
        database.execute("DELETE FROM executions WHERE id=?", (run,))
        self.assertFalse(self.client.get("/api/maintenance/notices").json()["failures"])

    def test_member_remote_summary_does_not_grant_log_access_or_duplicate_admin_inbox(self):
        host_dispatch.init_tables()
        maintenance.init_tables()
        now = database.utc_now()
        host = database.execute("""INSERT INTO agent_hosts(machine_id,name,public_key,approval_status,
            created_at,updated_at) VALUES ('qa','QA-PC','test','approved',?,?)""", (now, now))
        for key in ("first", "second"):
            run = database.execute("""INSERT INTO remote_runs(host_id,task_id,task_name,script,requirements,
                package_hash,request_id,timeout_seconds,status,error,created_at)
                VALUES (?,?,'示例任务','demo','','qa',?,60,'running','private log',?)""",
                (host, self.task_id, key, now))
            database.execute("""INSERT INTO remote_events VALUES(?,1,?,?)""",
                             (run, '{"kind":"stderr","text":"private log: 需要滑块验证"}', now))
            database.execute("UPDATE remote_runs SET status='failed',finished_at=? WHERE id=?", (now, run))
            if key == "first":
                self.assertEqual(self.transfer(self.member).status_code, 200)
        self.assertFalse(self.client.get("/api/maintenance/notices").json()["failures"])
        self.assertEqual(self.client.get("/api/remote-run-notices").json()["unread_count"], 2)
        self.login(self.member)
        result = self.client.get("/api/maintenance/notices")
        notice, = result.json()["failures"]
        self.assertEqual(notice["source"], "remote")
        self.assertEqual(notice["failure_reason"], "需要滑块验证")
        self.assertEqual(host_dispatch.list_failure_notices(self.admin)["items"][0]["failure_reason"], "private log: 需要滑块验证")
        self.assertIsNone(notice["execution_id"])
        self.assertNotIn("private log", result.text)
        self.assertEqual(self.client.get("/api/remote-run-notices").status_code, 403)

    def test_remote_background_reason_updates_history_activity_and_notice(self):
        from unittest.mock import patch
        from app.services import failure_reason
        host_dispatch.init_tables()
        now = database.utc_now()
        host = database.execute("""INSERT INTO agent_hosts(machine_id,name,public_key,approval_status,
            created_at,updated_at) VALUES ('qa','QA-PC','test','approved',?,?)""", (now, now))
        with patch("app.ai_settings.settings", return_value={"key_configured": True}), \
                patch("app.ai_settings.model_request") as model:
            maintenance.init_tables()
            run = database.execute("""INSERT INTO remote_runs(host_id,task_id,task_name,script,requirements,
                package_hash,request_id,timeout_seconds,status,error,created_at,started_at)
                VALUES (?,?,'示例任务','demo','','qa','test',60,'running','Python 退出码 1',?,?)""",
                (host, self.task_id, now, now))
            database.execute("""INSERT INTO remote_events VALUES(?,1,?,?)""",
                             (run, '{"kind":"stderr","text":"[09:00:21] 京麦弹出短信验证码"}', now))
            database.execute("UPDATE remote_runs SET status='failed',finished_at=? WHERE id=?", (now, run))

            def views():
                return [self.client.get(path).json()["items"][0]["failure_reason"] for path in (
                    "/api/executions/history?host=all", f"/api/tasks/{self.task_id}/activity", "/api/remote-run-notices")]
            self.assertEqual(views(), ["京麦弹出短信验证码"]*3)
            model.assert_not_called()
            model.return_value = {"choices":[{"finish_reason":"stop","message":{"content":'{"reason":"需人工输入验证码"}'}}]}
            self.assertTrue(failure_reason.process_next())
            self.assertEqual(views(), ["京麦弹出短信验证码（需人工输入验证码）"]*3)
            model.assert_called_once()

    def test_completed_notices_do_not_move_on_transfer(self):
        def finish():
            now = database.utc_now()
            run = database.execute("INSERT INTO executions(task_id,status,created_at,ended_at) VALUES(?, 'failed',?,?)",
                                   (self.task_id, now, now))
            return database.execute("""INSERT INTO maintenance_jobs(task_id,execution_id,status,snapshot,model_config,
                fingerprint,created_at,ended_at) VALUES (?,?,'failed','{}','{}','fixture',?,?)""",
                (self.task_id, run, now, now))
        old = finish()
        self.assertFalse(maintenance.notices(self.admin)["failures"])
        self.assertEqual(self.transfer(self.member).status_code, 200)
        recent = finish()
        self.assertEqual(self.transfer(self.admin["id"], 1).status_code, 200)
        self.assertEqual([i["id"] for i in maintenance.notices(self.admin)["items"]], [old])
        member = {"id": self.member, "role": "member"}
        self.assertEqual([i["id"] for i in maintenance.notices(member)["items"]], [recent])
        maintenance.read_notice(recent, member)
        self.assertEqual(maintenance.notices(member)["unread_count"], 0)
