"""DeepSeek schedule-domain fixtures; no installed Harness is touched."""
import copy
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from app import ai_settings
from app.services import local_automation_sources as sources, local_automations as actions
from tests import test_local_automations as fixtures


def add_deepseek(fixture, identity="daily", *, deliveries=0, status="active"):
    path = fixture.src("deepseek-harness")["db"]
    document = json.loads(path.read_text("utf-8"))
    receipts = [{"messageId": f"message-{i}", "targetSessionId": "session-" + identity,
                 "scheduledAt": f"2026-12-03T00:00:{i:02}.000Z", "deliveredAt": f"2026-12-03T00:00:{i:02}.000Z",
                 "prompt": "本次冻结的指令"} for i in range(deliveries)]
    task = {"record": {"id": identity, "kind": "daily", "title": "DeepSeek 日报", "prompt": "合成指令",
                       "time": "09:30:00.000", "timeZone": "Asia/Shanghai", "scheduledAt": "2026-12-03T01:30:00.000Z"},
            "target": {"kind": "session", "sessionId": "session-" + identity}, "status": status,
            "deliveryHistory": {"records": receipts, "earlierRecordsUnavailable": False, "earlierRecordsPruned": False}}
    if receipts:
        task["lastDelivery"] = {key: value for key, value in receipts[-1].items() if key != "prompt"}
    document["tables"]["tasks"][identity] = task
    path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    return task


class DeepSeekScheduleTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.LocalAutomationTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.path = self.fixture.src("deepseek-harness")["db"]

    def change(self, operation):
        document = json.loads(self.path.read_text("utf-8"))
        operation(document)
        self.path.write_text(json.dumps(document), encoding="utf-8")

    def test_plan_visible_before_first_delivery_and_no_source_writes(self):
        add_deepseek(self.fixture)
        original = self.path.read_bytes()
        overview = sources.overview()
        task = next(task for task in overview["tasks"] if task["source_id"] == "deepseek-harness")
        self.assertEqual(task["name"], "DeepSeek 日报")
        self.assertTrue(task["enabled"])
        self.assertIsNone(task["latest_run"])
        self.assertEqual(task["next_run_at"], "2026-12-03T01:30:00+00:00")
        self.assertEqual(sources.history("deepseek-harness", "daily")["total"], 0)
        self.assertEqual(self.path.read_bytes(), original)

    def test_receipts_are_never_reported_as_success_or_finished_runs(self):
        add_deepseek(self.fixture, deliveries=1)
        result = actions.detail("deepseek-harness", "daily", "message-0")
        self.assertEqual(result["run"]["state"], {"kind": "review", "label": "待确认", "raw": "delivered"})
        self.assertIsNone(result["run"]["finished_at"])
        self.assertEqual(result["run"]["instruction"], "本次冻结的指令")
        self.assertIsNone(result["open_url"])
        self.assertIsNone(result["draft_url"])
        self.assertEqual(result["reply_mode"], "unavailable")

    def test_append_order_pagination_and_exact_task_binding(self):
        add_deepseek(self.fixture, deliveries=35)
        add_deepseek(self.fixture, "other")
        first = sources.history("deepseek-harness", "daily", 1)
        second = sources.history("deepseek-harness", "daily", 2)
        self.assertEqual(first["total"], 35)
        self.assertEqual(first["runs"][0]["id"], "message-34")
        self.assertEqual(len(second["runs"]), 15)
        self.assertFalse({r["id"] for r in first["runs"]} & {r["id"] for r in second["runs"]})
        with self.assertRaises(sources.SourceError):
            sources.run_detail("deepseek-harness", "other", "message-34")

    def test_legacy_last_receipt_keeps_destination_and_marks_incomplete_history(self):
        add_deepseek(self.fixture, deliveries=1)
        def legacy(document):
            document["unit"]["version"] = 1
            task = document["tables"]["tasks"]["daily"]
            task["sessionId"] = task.pop("target")["sessionId"]
            task.pop("deliveryHistory")
            task["lastDelivery"].pop("targetSessionId")
        self.change(legacy)
        result = sources.history("deepseek-harness", "daily")
        self.assertTrue(result["history_incomplete"])
        self.assertEqual(result["runs"][0]["session_id"], "session-daily")
        self.assertIsNone(result["runs"][0]["instruction"])

    def test_bad_format_is_unavailable_not_an_empty_list(self):
        add_deepseek(self.fixture, deliveries=1)
        base = json.loads(self.path.read_text("utf-8"))
        mutations = [
            lambda d: d["unit"].update(version=3),
            lambda d: d["tables"]["tasks"]["daily"]["record"].update(id="other"),
            lambda d: d["tables"]["tasks"]["daily"]["record"].update(scheduledAt="broken"),
            lambda d: d["tables"]["tasks"]["daily"]["deliveryHistory"]["records"].append("invalid"),
            lambda d: d["tables"]["tasks"]["daily"]["lastDelivery"].update(messageId="not-latest"),
            lambda d: d["tables"]["tasks"]["daily"].update(status="future-unknown"),
        ]
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                document = copy.deepcopy(base)
                mutation(document)
                self.path.write_text(json.dumps(document), encoding="utf-8")
                source = next(item for item in sources.overview()["sources"] if item["id"] == "deepseek-harness")
                self.assertEqual(source["status"], "unavailable")
                self.assertIsNone(source["count"])

    def test_new_session_receipt_without_destination_is_rejected(self):
        add_deepseek(self.fixture, deliveries=1)
        def missing(document):
            task = document["tables"]["tasks"]["daily"]
            task["target"] = {"kind": "new", "create": {"cwd": "D:/project/current"}}
            task["lastDelivery"].pop("targetSessionId")
            task["deliveryHistory"]["records"][0].pop("targetSessionId")
        self.change(missing)
        with self.assertRaises(sources.SourceError):
            sources.history("deepseek-harness", "daily")

    def test_current_project_is_not_invented_as_delivery_project(self):
        add_deepseek(self.fixture, deliveries=1)
        self.change(lambda d: d["tables"]["tasks"]["daily"].update(target={"kind": "new", "create": {"cwd": "D:/project/new"}}))
        detail = sources.run_detail("deepseek-harness", "daily", "message-0")
        self.assertEqual(detail["task"]["projects"][0]["path"], "D:/project/new")
        self.assertIsNone(detail["run"]["project"])

    def test_ended_and_paused_plans_do_not_advertise_a_next_run(self):
        for status in ("paused", "ended", "inactive"):
            add_deepseek(self.fixture, status=status)
            task = sources.history("deepseek-harness", "daily")["task"]
            self.assertFalse(task["enabled"])
            self.assertIsNone(task["next_run_at"])

    def test_deepseek_cannot_send_through_codex_cli(self):
        add_deepseek(self.fixture, deliveries=1)
        with patch.object(actions.subprocess, "run") as cli:
            with self.assertRaises(sources.SourceError):
                actions.queue_reply("deepseek-harness", "daily", "message-0", "test", str(uuid4()), 1)
        cli.assert_not_called()

    def test_ai_is_told_this_is_delivery_evidence_only(self):
        add_deepseek(self.fixture, deliveries=1)
        with patch.object(ai_settings, "settings", return_value={}), patch.object(ai_settings, "model_request", return_value={"choices": [{"message": {"content": "完成情况待确认。"}}]}) as model:
            result = actions.explain("deepseek-harness", "daily", "message-0")
        self.assertIn("不能据此判断", model.call_args.args[0][1]["content"])
        self.assertIn("本次冻结的指令", model.call_args.args[0][1]["content"])
        self.assertNotIn("合成指令", model.call_args.args[0][1]["content"])
        self.assertEqual(result["content"], "完成情况待确认。")
