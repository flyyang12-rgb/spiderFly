"""No real T3 process or business data."""
import os
from pathlib import Path, PureWindowsPath
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import security
from app.api.local_t3 import router
from app.services import local_t3 as t3

BASE = "/api/local-t3/"
OK = subprocess.CompletedProcess([], 0, '{"threadId":"abc-123"}', "")


class LocalT3(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[security.ready_user] = lambda: {}
        self.client = TestClient(app, client=("127.0.0.1", 1234))
        self.remote = TestClient(app, client=("192.0.2.4", 1234))
        self.cli = self.enterContext(patch.object(t3, "find_cli", return_value="t3.cmd"))
        self.run = self.enterContext(patch.object(subprocess, "run", return_value=OK))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "Workspace/市场部/京东/Project_018"
        self.path.mkdir(parents=True)
        self.project = {"project_path": str(self.path)}
        self.debug = dict(self.project, task_name="自动化", context_text="异常\n日志 & 详情")

    def test_workspace(self):
        root = PureWindowsPath("D:/workspace")
        for name, expected in [("市场部/京东/Project_018", "市场部"), ("公共/Project_001", "公共"),
                               ("Project_01", "Project_01"), ("Project_01/SpiderFly", "Project_01/SpiderFly")]:
            self.assertEqual(t3.resolve_workspace_root(root / name), root / expected)
        self.assertEqual(t3.resolve_workspace_root(root.parent / "app"), root.parent / "app")

    def test_access(self):
        for action, body in [("open", self.project), ("debug", self.debug)]:
            self.assertEqual(self.remote.post(BASE + action, json=body).status_code, 403)
            for headers in ({"Via": "proxy"}, {"Origin": "https://example.org"}):
                self.assertEqual(self.client.post(BASE + action, json=body, headers=headers).status_code, 403)
        self.assertFalse(self.remote.get(BASE + "capabilities").json()["can_launch"])
        self.assertEqual(self.client.get(BASE + "capabilities").json(), {"can_launch": True, "cli_available": True})
        self.cli.return_value = None
        self.assertFalse(self.client.get(BASE + "capabilities").json()["can_launch"])
        self.run.assert_not_called()

    def test_validation(self):
        for raw in ("relative", r"\\server\share", "D:/a/../b", "D:/a\nb", "D:/a&b", str(self.path / "missing")):
            self.assertEqual(self.client.post(BASE + "open", json={"project_path": raw}).status_code, 400)
        for fields in ({"extra": 1}, {"context_text": "a" * 12001}):
            self.assertEqual(self.client.post(BASE + "debug", json=self.debug | fields).status_code, 422)
        self.run.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows desktop")
    def test_launch(self):
        keys = dict.fromkeys(("SSH_CLIENT", "SSH_CONNECTION", "SSH_TTY"), "test")
        with patch.dict(os.environ, keys):
            response = self.client.post(BASE + "open", json=self.project)
            self.assertEqual(response.json(), {"ok": True, "workspace_name": "市场部", "project_name": "Project_018"})
            response = self.client.post(BASE + "debug", json=self.debug)
            self.assertEqual(response.json()["thread_id"], "abc-123")
            self.assertTrue(keys.keys() <= os.environ.keys())
        root = str(self.path.parents[1])
        app = ["t3.cmd", "app", root]
        self.assertEqual([c.args[0] for c in self.run.call_args_list], [
            app, ["t3.cmd", "thread", "start", "--json", "--title", "排错：自动化", root, "-"], app])
        for call in self.run.call_args_list:
            self.assertFalse(keys.keys() & call.kwargs["env"].keys())
            self.assertFalse(call.kwargs["shell"])
        self.assertIn(self.debug["context_text"], self.run.call_args_list[1].kwargs["input"])

    @unittest.skipUnless(os.name == "nt", "Windows desktop")
    def test_retry(self):
        self.run.side_effect = [subprocess.CompletedProcess([], 1, "", "Project not found"), OK,
                                subprocess.CompletedProcess([], 0, "abc-123\nok", ""), OK]
        result = self.client.post(BASE + "debug", json=dict(self.debug, title="长" * 90)).json()
        self.assertEqual(result["thread_id"], "abc-123")
        self.assertEqual(len(result["title"]), 80)
        self.assertEqual([c.args[0][1] for c in self.run.call_args_list], ["thread", "app", "thread", "app"])

    @unittest.skipUnless(os.name == "nt", "Windows desktop")
    def test_no_blind_retry(self):
        self.run.side_effect = [subprocess.TimeoutExpired("cmd", 30), subprocess.CompletedProcess([], 1, "", "private")]
        for expected in (504, 502):
            response = self.client.post(BASE + "debug", json=self.debug)
            self.assertEqual(response.status_code, expected)
            self.assertNotIn("private", response.text)
        self.assertEqual(self.run.call_count, 2)
