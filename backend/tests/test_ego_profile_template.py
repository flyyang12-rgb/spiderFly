"""Offline tests for examples/ego_profile_template.py."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

TEMPLATE_PATH = Path(__file__).resolve().parents[2] / "examples" / "ego_profile_template.py"


def load_template():
    spec = importlib.util.spec_from_file_location("ego_profile_template", TEMPLATE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class EgoProfileTemplateTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_template()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_chinese_names_with_same_prefix_never_collide(self):
        d1 = self.mod.profile_dir_for("JD_自营")
        d2 = self.mod.profile_dir_for("JD_旗舰店")
        d3 = self.mod.profile_dir_for("PDD_母婴玩具")
        d4 = self.mod.profile_dir_for("PDD_儿童服饰")
        d5 = self.mod.profile_dir_for("纯中文店铺甲")
        d6 = self.mod.profile_dir_for("纯中文店铺乙")
        self.assertEqual(len({d1, d2, d3, d4, d5, d6}), 6)
        self.assertTrue(d1.startswith("SF_JD_"))
        self.assertTrue(d3.startswith("SF_PDD_"))
        self.assertEqual(d1, self.mod.profile_dir_for("JD_自营"))

    def test_platform_avatar_mapping(self):
        self.assertEqual(self.mod.avatar_index_for("JD_自营"), 28)
        self.assertEqual(self.mod.avatar_index_for("PDD_母婴玩具"), 30)
        self.assertEqual(self.mod.avatar_index_for("TM_官方店"), 27)
        self.assertEqual(self.mod.avatar_index_for("TB_旗舰店"), 27)
        self.assertEqual(self.mod.avatar_index_for("DY_抖店"), 31)
        self.assertEqual(self.mod.avatar_index_for("JST_主账号"), 34)
        self.assertEqual(self.mod.avatar_index_for("WPH_供应商"), 36)
        self.assertEqual(self.mod.avatar_index_for("OTHER_示例"), 33)

    def test_empty_or_reserved_profile_name_is_rejected(self):
        with patch.object(self.mod, "find_ego_cli", return_value="ego-browser"):
            for bad in ("", "   ", "Default", "Your ego", "Ego Auth"):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    self.mod.EgoSession.with_profile(bad, task_prefix="demo")
            with self.assertRaises(TypeError):
                self.mod.EgoSession(profile_name="JD_示例", task_prefix="demo")

    def test_ephemeral_uses_dedicated_public_profile_never_default(self):
        with patch.object(self.mod, "find_ego_cli", return_value="ego-browser"):
            session = self.mod.EgoSession.ephemeral(task_prefix="public-check")
        self.assertEqual(session.profile_name, "PUBLIC_通用")
        self.assertTrue(session.profile_dir.startswith("SF_PUBLIC_"))

    def test_auto_create_writes_preferences_waits_for_local_state_and_locks(self):
        user_data = self.root / "User Data"
        user_data.mkdir()
        expected_dir = self.mod.profile_dir_for("JD_示例店")

        def fake_popen(cmd, **kwargs):
            # 模拟 Ego 登记并刷盘 Local State
            (user_data / "Local State").write_text(
                json.dumps({"profile": {"info_cache": {expected_dir: {"name": "JD_示例店"}}}}, ensure_ascii=False),
                encoding="utf-8",
            )
            proc = MagicMock()
            proc.poll.return_value = 0
            return proc

        list_calls = [
            [{"id": "Profile 1", "name": "个人"}],
            [{"id": "Profile 1", "name": "个人"}],
            [{"id": "Profile 1", "name": "个人"}, {"id": expected_dir, "name": "JD_示例店"}],
        ]
        with patch.object(self.mod, "find_ego_cli", return_value="ego-browser"), \
             patch.object(self.mod, "ego_user_data_dir", return_value=user_data), \
             patch.object(self.mod, "find_ego_exe", return_value=r"C:\Mock\ego.exe"), \
             patch.object(self.mod.subprocess, "Popen", side_effect=fake_popen) as popen, \
             patch.object(self.mod.time, "sleep"):
            session = self.mod.EgoSession.with_profile("JD_示例店", task_prefix="jd-demo", env_override="")
            with patch.object(session, "list_profiles", side_effect=list_calls):
                profile_id = session.ensure_profile()

        self.assertEqual(profile_id, expected_dir)
        pref = json.loads((user_data / expected_dir / "Preferences").read_text(encoding="utf-8"))
        self.assertEqual(pref["profile"], {
            "name": "JD_示例店",
            "using_default_name": False,
            "avatar_index": 28,
            "using_default_avatar": False,
        })
        self.assertEqual(popen.call_args.args[0], [
            r"C:\Mock\ego.exe", f"--profile-directory={expected_dir}", "--no-startup-window", "--no-first-run"
        ])

    def test_duplicate_profile_names_raise_instead_of_guessing(self):
        with patch.object(self.mod, "find_ego_cli", return_value="ego-browser"):
            session = self.mod.EgoSession.with_profile("JD_示例店", task_prefix="jd-demo", env_override="")
            with patch.object(session, "list_profiles", return_value=[
                {"id": "Profile 2", "name": "JD_示例店"},
                {"id": "Profile 9", "name": "JD_示例店"},
            ]):
                with self.assertRaisesRegex(self.mod.EgoError, "冲突分身"):
                    session.ensure_profile()

    def test_context_manager_finishes_on_normal_error_and_handoffs_on_verification(self):
        with patch.object(self.mod, "find_ego_cli", return_value="ego-browser"):
            # 1) 普通异常自动 finish 关窗
            s1 = self.mod.EgoSession.with_profile("JD_示例店", task_prefix="jd-demo", env_override="")
            s1.ensure_profile = MagicMock(return_value="SF_JD_12345678")
            s1.execute = MagicMock(side_effect=lambda body, args=None, **kw: setattr(s1, "space_id", 7) or {})
            s1.finish = MagicMock()
            s1.hand_off = MagicMock()
            with self.assertRaises(RuntimeError):
                with s1:
                    raise RuntimeError("transient")
            s1.finish.assert_called_once()
            s1.hand_off.assert_not_called()

            # 2) 人工验证异常自动 handOff 留窗
            s2 = self.mod.EgoSession.with_profile("JD_示例店", task_prefix="jd-demo", env_override="")
            s2.ensure_profile = MagicMock(return_value="SF_JD_12345678")
            s2.execute = MagicMock(side_effect=lambda body, args=None, **kw: setattr(s2, "space_id", 8) or {})
            s2.finish = MagicMock()
            s2.hand_off = MagicMock()
            with self.assertRaises(self.mod.ManualVerificationRequired):
                with s2:
                    raise self.mod.ManualVerificationRequired("需要滑块验证", profile_name="JD_示例店", space_id=8)
            s2.hand_off.assert_called_once()
            s2.finish.assert_not_called()

    def test_payload_via_env_never_collides_with_js_body_text(self):
        captured = {}

        def fake_run(cmd, **kwargs):
            captured["input"] = kwargs["input"]
            captured["payload"] = json.loads(kwargs["env"]["SPIDERFLY_EGO_PAYLOAD"])
            # 模拟 Windows Ego 将输出打到 stderr
            return SimpleNamespace(
                stdout="",
                stderr='__SF_EGO__' + json.dumps({"ok": True, "spaceId": 5, "spaceName": "demo-1", "result": "ok"}),
            )

        with patch.object(self.mod, "find_ego_cli", return_value="ego-browser"), \
             patch.object(self.mod.subprocess, "run", side_effect=fake_run):
            s = self.mod.EgoSession.with_profile("JD_示例店", task_prefix="demo", env_override="")
            s.profile_id = "SF_JD_deadbeef"
            res = s.execute("const PAYLOAD = 'user-text'; return PAYLOAD;", args={"x": 1})
        self.assertEqual(res, "ok")
        self.assertIn("const PAYLOAD = 'user-text'", captured["input"])
        self.assertEqual(captured["payload"]["args"], {"x": 1})
        self.assertEqual(captured["payload"]["profileId"], "SF_JD_deadbeef")


if __name__ == "__main__":
    unittest.main()
