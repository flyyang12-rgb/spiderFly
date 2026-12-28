import hashlib
import json
import unittest
from unittest.mock import patch

from fastapi import HTTPException, Request
from app import database as db, environments as env, project_release as api, project_packages as pp
from tests import test_app_api as fixtures
from tests.test_project_import import archive


class ProjectReleaseTests(unittest.TestCase):
    def setUp(self):
        fixture = self.enterContext(fixtures.ManagedAppApiTests().fixture())
        self.actor = dict(fixture["user"], role="super_admin")
        db.execute("UPDATE users SET role='super_admin' WHERE id=?", (self.actor["id"],))
        self.request = Request({"type": "http", "client": ("local-cli", 0), "headers": []})
        old = archive({"main.py": "raise RuntimeError('old must never run')\n"})
        project = pp.inspect(old, "main.py")
        project["analysis"] = pp.analyze_dependencies(old, "main.py")
        created = env.create_managed_task_bundle("project", "main.py", project["source"], "",
            self.actor["id"], trigger_type="daily", trigger_config='{"time":"07:00"}',
            project=project, project_content=old)
        self.task = created["task_id"]
        self.app = created["id"]
        self.old = project["digest"]
        self.new = archive({"main.py":"raise RuntimeError('never run this')\n", "helper.py":"import os"})
        directory = env.RPA_ENVS_DIR / f"app_{self.app}_r1_01234567"
        self.make_env(directory, "")
        db.execute("UPDATE rpa_apps SET env_path=?,environment_status='ready' WHERE id=?",
                   (str(directory), self.app))
        db.execute("UPDATE tasks SET first_environment_ready=1,next_run_at=? WHERE id=?",
                   ("2030-12-12T23:00:00+00:00", self.task))
        self.base = api.inspect_active(self.task, self.actor)
        self.prepare = self.enterContext(patch.object(api, "_prepare", side_effect=self.make_env))

    @staticmethod
    def make_env(folder, requirements):
        python = env._environment_python(folder)
        python.parent.mkdir(parents=True)
        python.write_bytes(b"synthetic")
        return {"packages":[]}

    def publish(self, **options):
        args = dict(base=self.old, version=self.base["version"], decisions=[],
                    digest=hashlib.sha256(self.new).hexdigest())
        args.update(options)
        return api.release(self.request, self.actor, self.task, self.new, **args)

    def test_same_task_plan_no_execution_and_old_archive_preserved(self):
        updated = self.publish()
        self.assertEqual(updated["sequence"], 2)
        self.assertEqual(updated["digest"], hashlib.sha256(self.new).hexdigest())
        self.assertEqual(updated, api.inspect_active(self.task, self.actor))
        for key in ("enabled", "trigger", "plan", "next_run", "last_run", "task", "entry"):
            self.assertEqual(updated[key], self.base[key])
        self.assertEqual(db.fetch_all("SELECT id FROM executions"), [])
        self.assertEqual(len(db.fetch_all("SELECT id FROM tasks")), 1)
        self.assertEqual(len(db.fetch_all("SELECT * FROM audit_logs WHERE action='update_project_package'")), 1)
        self.assertTrue(pp.archive_path(env.RPA_APPS_DIR / str(self.app), self.old).is_file())
        self.assertEqual(len(db.fetch_all("SELECT id FROM task_code_versions")), 2)
        facts = db.fetch_one("SELECT evidence FROM environment_records")
        self.assertEqual(json.loads(facts["evidence"])["project_digest"], updated["digest"])
        with self.assertRaises(ValueError):
            self.publish()

    def test_unapproved_or_stale_inputs_do_not_prepare(self):
        for changes in ({"version": -1}, {"base": "0"*64}, {"digest": "f"*64}):
            with self.assertRaises(ValueError):
                self.publish(**changes)
        self.actor["role"] = "admin"
        with self.assertRaises(HTTPException):
            self.publish()
        self.prepare.assert_not_called()

    def test_bad_zip_no_change(self):
        self.new = archive({"other.py":"pass"})
        with self.assertRaises(ValueError):
            self.publish()
        self.assertEqual(self.base, api.inspect_active(self.task, self.actor))

    def test_busy_before_and_during_prepare(self):
        for results in (["busy"], ["", "busy"]):
            with patch.object(api.cron_runs, "_busy_reason", side_effect=results):
                with self.assertRaisesRegex(ValueError, "busy"):
                    self.publish()
        self.assertEqual(self.base, api.inspect_active(self.task, self.actor))

    def test_environment_and_audit_failure_do_not_publish(self):
        self.prepare.side_effect = RuntimeError("venv failure")
        with self.assertRaises(RuntimeError):
            self.publish()
        self.prepare.side_effect = self.make_env
        with patch.object(api.security, "write_audit", side_effect=RuntimeError("audit failure")):
            with self.assertRaises(RuntimeError):
                self.publish()
        self.assertEqual(self.base, api.inspect_active(self.task, self.actor))
        self.assertEqual(len(db.fetch_all("SELECT id FROM task_code_versions")), 1)
        self.assertEqual(db.fetch_all("SELECT id FROM executions"), [])
        self.assertEqual(self.publish()["sequence"], 2)

    def client(self):
        from contextlib import closing
        from fastapi.testclient import TestClient
        from app.main import app
        session = api.security.create_session(self.actor["id"])[0]
        self.url = f"/api/tasks/{self.task}/project-versions"
        return self.enterContext(closing(TestClient(app, cookies={api.security.SESSION_COOKIE_NAME: session})))

    def test_preview_entry_publish_and_restore_preserve_task(self):
        client = self.client()
        info = client.get(self.url).json()
        self.assertEqual(info["versions"][0]["entry"], "main.py")
        data = dict(version=info["version"], base=info["digest"])
        files = {"project_archive": ("bundle.zip", archive({"run.py": "raise Exception('do not run')", "lib.py": "pass"}))}
        first = client.post(self.url + "/preview", data=data, files=files).json()
        self.assertEqual(first["entries"], ["lib.py", "run.py"])
        self.assertNotIn("confirmation", first)
        data.update(entry="run.py")
        preview = client.post(self.url + "/preview", data=data, files=files).json()
        self.assertEqual(preview["requirements"], [])
        self.prepare.assert_not_called()
        data.update(confirmation=preview["confirmation"])
        for changed in (dict(data, entry="lib.py"), dict(data, confirmation="0"*64)):
            self.assertEqual(client.post(self.url + "/publish", data=changed, files=files).status_code, 400)
        self.prepare.assert_not_called()
        updated = client.post(self.url + "/publish", data=data, files=files)
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["entry"], "run.py")
        self.assertEqual(client.post(self.url + "/publish", data=data, files=files).status_code, 400)
        data = dict(version=updated.json()["version"], base=updated.json()["digest"], restore=1)
        self.assertEqual(client.post(self.url + "/preview", data=dict(data, restore=100)).status_code, 400)
        preview = client.post(self.url + "/preview", data=data)
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()["entry"], "main.py")
        data.update(confirmation=preview.json()["confirmation"])
        restored = client.post(self.url + "/publish", data=data)
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertEqual(restored.json()["sequence"], 3)
        for field in ("entry", "digest", "next_run", "last_run", "plan", "enabled", "task"):
            self.assertEqual(restored.json()[field], self.base[field])
        versions = client.get(self.url).json()["versions"]
        self.assertEqual([row["sequence"] for row in versions], [3, 2, 1])
        self.assertEqual(versions[0]["restored_from"], 1)
        self.assertTrue(versions[1]["restorable"])
        self.assertFalse(versions[2]["restorable"])
        self.assertEqual(db.fetch_all("SELECT id FROM executions"), [])
        self.assertEqual(db.fetch_one("SELECT script_filename FROM rpa_apps WHERE id=?", (self.app,))["script_filename"], "main.py")

    def test_publish_and_rollback_preserve_manual_description_and_current_schedule(self):
        from app import ai_settings
        client = self.client()
        self.enterContext(patch.object(ai_settings, "settings", return_value={"key_configured": True}))
        model = self.enterContext(patch.object(ai_settings, "model_request"))
        description = "同步订单\n关联数据表　demo.public.manual\n项目目录　D:\\Workspace\\测试部\\订单"
        db.execute("UPDATE tasks SET description=? WHERE id=?", (description, self.task))

        def current():
            return db.fetch_one("SELECT description,trigger_config FROM tasks WHERE id=?", (self.task,))

        def change(task, table=None):
            before = current()
            data = dict(version=task["version"], base=task["digest"])
            files = None
            if table:
                content = archive({"main.py": "import orders\norders.save()",
                    "orders.py": "def save():\n db=connect(dbname='demo')\n db.execute('INSERT INTO public."
                                 + table + " VALUES (1)')"})
                files = {"project_archive": ("bundle.zip", content)}
            else:
                data["restore"] = 2
            preview = client.post(self.url + "/preview", data=data, files=files)
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertNotIn("description", preview.json())
            self.assertEqual(current(), before)
            data["confirmation"] = preview.json()["confirmation"]
            published = client.post(self.url + "/publish", data=data, files=files)
            self.assertEqual(published.status_code, 200, published.text)
            self.assertNotIn("description", published.json())
            self.assertEqual(current(), before)
            self.assertEqual(published.json()["plan"], json.loads(before["trigger_config"]))
            return published.json()

        v2 = change(self.base, "orders")
        v3 = change(v2, "returns")
        self.assertNotEqual(v2["digest"], v3["digest"])
        updated = description.replace("同步订单", "按新计划同步订单")
        db.execute("UPDATE tasks SET description=?,trigger_config=? WHERE id=?",
                   (updated, '{"time":"11:30"}', self.task))
        v4 = change(v3)
        self.assertEqual(v4["digest"], v2["digest"])
        self.assertEqual(v4["plan"], {"time":"11:30"})
        self.assertEqual(current()["description"], updated)
        model.assert_not_called()
        self.assertEqual(db.fetch_all("SELECT id FROM executions"), [])

    def test_identical_entry_replaces_entire_tree_and_rollback_restores_it(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        client = self.client()
        common = {"main.py": "raise RuntimeError('must not run')\n", "requirements.txt": "requests==2.32.5\n"}
        old = dict(common, **{"helpers/data.py": "value = 1", "config.json": '{"v":1}',
                              "templates/report.xlsx": b"old-template", "old-only.txt": "obsolete"})
        current = dict(common, **{"helpers/data.py": "value = 2", "config.json": '{"v":2}',
                                  "templates/report.xlsx": b"new-template", "assets/new.js": "var a = 1"})

        def update(base, files, restore=None):
            form = dict(version=base["version"], base=base["digest"])
            upload = None
            if restore:
                form["restore"] = restore
            else:
                upload = {"project_archive": ("full.zip", archive(files))}
            preview = client.post(self.url + "/preview", data=form, files=upload).json()
            self.assertEqual(preview["entry"], "main.py")
            self.assertEqual(preview["file_count"], len(files))
            self.assertEqual(preview["python_count"], 2)
            self.assertEqual(preview["requirements"], ["requests==2.32.5"])
            result = client.post(self.url + "/publish", data=dict(form, confirmation=preview["confirmation"]), files=upload)
            self.assertEqual(result.status_code, 200, result.text)
            with db.connection() as conn:
                snapshot = pp.for_task(conn, self.task)
            # The runner materializes this exact project before it starts Python.
            with patch.object(pp.config, "RPA_APPS_DIR", env.RPA_APPS_DIR), TemporaryDirectory() as tmp:
                script, root = pp.prepare(snapshot, Path(tmp))
                self.assertEqual(script, root / "main.py")
                tree = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}
                self.assertEqual(tree, {k: v.encode() if isinstance(v, str) else v for k, v in files.items()})
            return result.json()

        v2 = update(self.base, old)
        v3 = update(v2, current)
        self.assertNotEqual(v2["digest"], v3["digest"])
        v4 = update(v3, old, restore=2)
        self.assertEqual(v4["digest"], v2["digest"])
        self.assertEqual(v4["sequence"], 4)
        self.assertEqual(db.fetch_all("SELECT id FROM executions"), [])

    def test_legacy_snapshot_mapping_and_tampered_history(self):
        updated = self.publish()
        client = self.client()
        db.execute("UPDATE task_version_details SET evidence=''")
        self.assertFalse(client.get(self.url).json()["versions"][1]["restorable"])
        path = db.fetch_one("SELECT path FROM task_code_versions WHERE task_id=? AND sequence=1", (self.task,))["path"]
        execution = db.execute("""INSERT INTO executions(task_id,status,trigger_source,script_path_snapshot,created_at)
             VALUES(?,'success','manual',?,?)""", (self.task, path, db.utc_now()))
        db.execute("INSERT INTO project_executions VALUES(?,?,?,?)", (execution, self.app, "main.py", self.old))
        self.assertTrue(client.get(self.url).json()["versions"][1]["restorable"])
        data = dict(version=updated["version"], base=updated["digest"], restore=1)
        token = client.post(self.url + "/preview", data=data).json()["confirmation"]
        pp.archive_path(env.RPA_APPS_DIR / str(self.app), self.old).write_bytes(b"damaged")
        result = client.post(self.url + "/publish", data=dict(data, confirmation=token))
        self.assertEqual(result.status_code, 400)
        self.assertEqual(updated, api.inspect_active(self.task, self.actor))

    def test_preview_reuses_declared_distribution_and_blocks_bad_inputs(self):
        client = self.client()
        data = dict(version=self.base["version"], base=self.old)
        for payload in (b"bad", archive({"main.py": "if"}), archive({"../main.py": "pass"})):
            response = client.post(self.url + "/preview", data=data, files={"project_archive": ("pkg.zip", payload)})
            self.assertEqual(response.status_code, 400, response.text)
        db.execute("UPDATE dependency_analyses SET analysis=?", (json.dumps(dict(decisions=[
            dict(id="unknown:psycopg2", action="package", requirement="psycopg2-binary>=2.8")])),))
        pkg = archive({"main.py":"import psycopg2", "requirements.txt": "psycopg2-binary>=2.9"})
        files = {"project_archive": ("pkg.zip", pkg)}
        output = client.post(self.url + "/preview", data=data, files=files)
        self.assertEqual(output.json()["requirements"], ["psycopg2-binary>=2.9"], output.text)
        db.execute("UPDATE users SET role='admin' WHERE id=?", (self.actor["id"],))
        self.assertEqual(client.get(self.url).status_code, 403)
        self.assertEqual(client.post(self.url + "/preview", data=data, files=files).status_code, 403)
        self.assertEqual(client.post(self.url + "/publish", data=dict(data, confirmation="0"*64), files=files).status_code, 403)
        self.prepare.assert_not_called()
