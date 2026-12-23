import json
import unittest

from app import database, ego_profiles, runner, security
from app.services import host_dispatch
from tests import test_app_api, test_member_management


class EgoProfilesTests(unittest.TestCase):
    request = test_member_management.MemberManagementTests.request

    def setUp(self):
        self.helper = test_app_api.ManagedAppApiTests()
        self.item = self.enterContext(self.helper.fixture())
        self.task = self.helper.create_task(self.item["app_id"], self.item["user"])
        self.admin_token = security.create_session(self.item["user"]["id"])[0]
        member = security.create_user("demo_member", "普通成员", "operator", "123456")
        self.member_token = security.create_session(member["id"])[0]

    def test_auth_and_all_members_crud_plaintext(self):
        self.assertEqual(self.request("GET", "/api/ego-profiles")[0], 401)
        self.assertEqual(self.request("POST", "/api/ego-profiles", {"name": "JD_自营"})[0], 401)

        code, created = self.request(
            "POST",
            "/api/ego-profiles",
            {
                "name": "  JD_自营 ",
                "shop_name": "示例京东自营旗舰店",
                "username": "demo_jd_user",
                "password": "demo_plain_password_123",
                "note": "主机 A",
            },
            self.member_token,
        )
        self.assertEqual(code, 201, created)
        self.assertEqual(created["name"], "JD_自营")
        self.assertEqual(created["username"], "demo_jd_user")
        self.assertEqual(created["password"], "demo_plain_password_123")
        self.assertEqual(created["task_count"], 0)

        # Case-insensitive duplicate rejected.
        dup_code, _ = self.request(
            "POST", "/api/ego-profiles", {"name": "jd_自营"}, self.member_token
        )
        self.assertEqual(dup_code, 409)

        # Audit log must never record the plaintext password.
        audits = database.fetch_all("SELECT action, summary FROM audit_logs WHERE target_type='ego_profile'")
        self.assertEqual(len(audits), 1)
        self.assertEqual(audits[0]["action"], "create_ego_profile")
        self.assertNotIn("demo_plain_password_123", audits[0]["summary"])

        # Ordinary member can list, update, and delete.
        list_code, items = self.request("GET", "/api/ego-profiles", token=self.member_token)
        self.assertEqual(list_code, 200)
        self.assertEqual(len(items), 1)

        patch_code, updated = self.request(
            "PATCH",
            f"/api/ego-profiles/{created['id']}",
            {"password": "", "note": "已改为扫码"},
            self.member_token,
        )
        self.assertEqual(patch_code, 200, updated)
        self.assertEqual(updated["password"], "")
        self.assertEqual(updated["note"], "已改为扫码")

        del_code, _ = self.request(
            "DELETE", f"/api/ego-profiles/{created['id']}", token=self.member_token
        )
        self.assertEqual(del_code, 204)
        self.assertEqual(self.request("GET", "/api/ego-profiles", token=self.admin_token)[1], [])

    def test_task_binding_rename_cascade_and_runtime_env(self):
        code, profile = self.request(
            "POST",
            "/api/ego-profiles",
            {"name": "PDD_母婴玩具", "shop_name": "示例母婴店"},
            self.admin_token,
        )
        self.assertEqual(code, 201)

        patch_code, task = self.request(
            "PATCH",
            f"/api/tasks/{self.task['id']}",
            {
                "ego_profiles": [" PDD_母婴玩具 ", "pdd_母婴玩具", "PDD_旗舰店"],
                "version": self.task["version"],
            },
            self.admin_token,
        )
        self.assertEqual(patch_code, 200, task)
        self.assertEqual(task["ego_profiles"], ["PDD_母婴玩具", "PDD_旗舰店"])

        # Usage count reflects bound tasks.
        _, profiles = self.request("GET", "/api/ego-profiles", token=self.admin_token)
        self.assertEqual(profiles[0]["task_count"], 1)

        # Renaming profile cascades to bound task.
        rename_code, renamed = self.request(
            "PATCH",
            f"/api/ego-profiles/{profile['id']}",
            {"name": "PDD_母婴"},
            self.admin_token,
        )
        self.assertEqual(rename_code, 200, renamed)
        self.assertEqual(renamed["task_count"], 1)

        _, tasks = self.request("GET", "/api/tasks", token=self.admin_token)
        refreshed = next(item for item in tasks if item["id"] == self.task["id"])
        self.assertEqual(refreshed["ego_profiles"], ["PDD_母婴", "PDD_旗舰店"])

        # Runtime environment injection rules.
        self.assertEqual(ego_profiles.ego_runtime_env([]), {})
        single_env = runner._runtime_environment(ego_profiles=["JD_自营"])
        self.assertEqual(single_env["SPIDERFLY_EGO_PROFILE"], "JD_自营")
        self.assertEqual(json.loads(single_env["SPIDERFLY_EGO_PROFILES"]), ["JD_自营"])

        multi_env = runner._runtime_environment(ego_profiles=["PDD_母婴", "PDD_旗舰店"])
        self.assertNotIn("SPIDERFLY_EGO_PROFILE", multi_env)
        self.assertEqual(json.loads(multi_env["SPIDERFLY_EGO_PROFILES"]), ["PDD_母婴", "PDD_旗舰店"])

        # Clearing bindings with empty list works.
        clear_code, cleared = self.request(
            "PATCH",
            f"/api/tasks/{self.task['id']}",
            {"ego_profiles": [], "version": refreshed["version"]},
            self.admin_token,
        )
        self.assertEqual(clear_code, 200, cleared)
        self.assertEqual(cleared["ego_profiles"], [])

    def test_remote_run_freezes_ego_profiles_in_package(self):
        host_dispatch.init_tables()
        now = database.utc_now()
        host_id = database.execute(
            """INSERT INTO agent_hosts(machine_id,name,public_key,approval_status,dispatch_enabled,
               agent_dispatch_enabled,interactive_session,agent_version,last_seen_at,created_at,updated_at)
               VALUES('m-ego','Host-Ego','pk','approved',1,1,1,'0.5.5',?,?,?)""",
            (now, now, now),
        )
        database.execute("UPDATE rpa_apps SET template_path='', template_filename='' WHERE id=?", (self.item["app_id"],))
        code, _ = self.request(
            "PATCH",
            f"/api/tasks/{self.task['id']}",
            {"ego_profiles": ["JD_自营"], "version": self.task["version"]},
            self.admin_token,
        )
        self.assertEqual(code, 200)
        run = host_dispatch.create_run(host_id, self.task["id"], "req-ego-freeze-0001", self.item["user"])
        self.assertEqual(run["ego_profiles"], ["JD_自营"])
        with database.transaction() as conn:
            conn.execute("UPDATE agent_hosts SET active_run_id=? WHERE id=?", (run["id"], host_id))
            conn.execute(
                "UPDATE remote_runs SET status='preparing', claimed_at=? WHERE id=?",
                (now, run["id"]),
            )
        pkg = host_dispatch.package(host_id, run["id"])
        self.assertEqual(pkg["ego_profiles"], ["JD_自营"])
