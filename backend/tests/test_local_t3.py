"""No real T3 process or business data."""
import json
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
        for raw in ("relative", r"\\server\share", "D:/a/../b", "D:/a\nb", "D:/a:b", "D:/a\x7f", "D:/a*/b",
                    str(self.path) + ".", str(self.path) + " ", str(self.path / "missing")):
            self.assertEqual(self.client.post(BASE + "open", json={"project_path": raw}).status_code, 400)
        for fields in ({"extra": 1}, {"context_text": "a" * 12001}):
            self.assertEqual(self.client.post(BASE + "debug", json=self.debug | fields).status_code, 422)
        self.run.assert_not_called()

    def test_desktop_wrapper(self):
        cli = self.path / "t3.cmd"
        exe = self.path / "T3 Code (Beta).exe"
        entry = self.path / "bin.mjs"
        exe.touch()
        entry.touch()
        cli.write_text(f'@echo off\n:run\n"{exe}" "{entry}" %*\n', encoding="utf-8")
        args = ("app", str(self.path / "研发部 (一)&二"))
        with patch.dict(os.environ, {"SSH_AUTH_SOCK": "test"}):
            os.environ.pop("T3CODE_HOME", None)
            t3._run(str(cli), *args)
            call = self.run.call_args
            self.assertEqual(call.args[0], [str(exe), str(entry), *args])
            self.assertFalse(call.kwargs["shell"])
            env = call.kwargs["env"]
            self.assertFalse(any(k.startswith("SSH_") for k in env))
            self.assertEqual(env["T3CODE_CLI_PATH"], str(cli))
            self.assertEqual(env["T3CODE_HOME"], str(Path.home() / ".t3"))
            self.assertEqual(env["ELECTRON_RUN_AS_NODE"], "1")
            self.assertEqual(env["T3CODE_DESKTOP_CLI_LAUNCHER"], "1")
            os.environ["T3CODE_HOME"] = str(self.path)
            t3._run(str(cli), "thread", "--title", "排错(微)&邮")
            self.assertEqual(self.run.call_args.kwargs["env"]["T3CODE_HOME"], str(self.path))

    def test_packaged_entry(self):
        archive = self.path / "server.asar"
        header = json.dumps({"files": {"bin.mjs": {"size": 1, "offset": "0"}}}).encode()
        archive.write_bytes(bytes(12) + len(header).to_bytes(4, "little") + header + b"x")
        exe = self.path / "desktop.exe"
        exe.touch()
        entry = archive / "bin.mjs"
        cli = self.path / "t3.cmd"
        cli.write_text(f'"{exe}" "{entry}" %*', encoding="utf-8")
        self.assertEqual(t3._desktop_command(cli), [str(exe), str(entry)])
        archive.write_bytes(b"invalid")
        self.assertIsNone(t3._desktop_command(cli))

    @unittest.skipUnless(os.name == "nt", "Windows desktop")
    def test_fallback_checks_only_arguments(self):
        cli = self.path / "t3.cmd"
        cli.write_text("@echo off\nunknown %*")
        self.cli.return_value = str(cli)
        for char in "&|<>^%!()":
            with self.assertRaises(t3.HTTPException) as error:
                t3._run(str(cli), "app", "root" + char)
            self.assertEqual(error.exception.status_code, 400)
            response = self.client.post(BASE + "debug", json=dict(self.debug, title="任务" + char))
            self.assertEqual(response.status_code, 400)
        self.run.assert_not_called()
        project = self.path.parent / "Project_002_(微)不定时_市场部_企微收发缺补单"
        project.mkdir()
        self.assertEqual(t3.project_directory(str(project)), project)
        response = self.client.post(BASE + "debug", json=dict(self.debug, project_path=str(project)))
        self.assertEqual(response.status_code, 200)
        thread, app = self.run.call_args_list
        self.assertIn(str(project), thread.kwargs["input"])
        self.assertNotIn(str(project), thread.args[0])
        self.assertEqual(app.args[0], [str(cli), "app", str(project.parents[1])])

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
