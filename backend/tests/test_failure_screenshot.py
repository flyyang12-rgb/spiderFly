from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app import runner, execution_results


class FailureScreenshotTests(unittest.TestCase):
    def run_script(self, source, *, timeout=10):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            scripts = root / "apps"
            scripts.mkdir()
            script = scripts / "main.py"
            script.write_text(source, encoding="utf-8")
            output = {"stdout": "", "stderr": ""}
            task = dict(id=1, name="合成截图测试", script_path_snapshot=str(script),
                        python_path_snapshot=sys.executable, failure_screenshot=True,
                        notify_on_failure=True, notify_on_success=True)
            order = []
            def cleanup(*args):
                order.append("cleanup")
            original_terminate = runner._terminate_process
            async def terminate(process):
                order.append("terminate")
                await original_terminate(process)
            def append(execution_id, field, value):
                output[field] += value
            async def finalize_execution(*args):
                order.append("finalize")
            with (
                patch.object(runner, "RPA_APPS_DIR", scripts),
                patch.object(runner, "RPA_ENVS_DIR", Path(sys.executable).resolve().parents[1]),
                patch.object(runner, "WORK_DIR", root / "work"),
                patch.object(execution_results, "EXECUTIONS_DIR", root / "executions"),
                patch.object(runner, "fetch_one", side_effect=lambda sql, params: output if "SELECT stdout" in sql else task),
                patch.object(runner, "append_execution_output", side_effect=append),
                patch.object(runner, "execute"),
                patch.object(runner, "_finalize", new=AsyncMock(side_effect=finalize_execution)) as finalize,
                patch("PIL.ImageGrab.grab", side_effect=AssertionError("unexpected platform screenshot")) as capture,
                patch.object(runner, "cleanup_after_run", side_effect=cleanup),
                patch.object(runner, "_terminate_process", side_effect=terminate),
                patch.object(runner, "DEFAULT_TASK_TIMEOUT_SECONDS", timeout),
            ):
                asyncio.run(runner.run_execution(1))
            saved = [p.read_bytes() for p in (root / "executions/1/artifacts").glob("failure-*.jpg")]
            capture.assert_not_called()
            finalize.assert_awaited_once()
            return finalize.call_args.args[2], saved, output, order

    def test_legacy_switch_keeps_traceback_without_a_screenshot_or_delivery(self):
        outcome, saved, output, order = self.run_script("raise ValueError('browser click failed')")
        self.assertEqual(outcome.status, "failed")
        self.assertIn("browser click failed", output["stderr"])
        self.assertEqual(saved, [])
        self.assertFalse(hasattr(runner, "_send_notification"))

    def test_timeout_still_terminates_the_program(self):
        outcome, saved, _, order = self.run_script("import time; time.sleep(10)", timeout=.1)
        self.assertEqual(outcome.status, "timeout")
        self.assertIn("terminate", order)
        self.assertEqual(saved, [])

    def test_zero_exit_business_failure_still_uses_script_result(self):
        source = "import json, os; from pathlib import Path; Path(os.environ['SPIDERFLY_RESULT_FILE']).write_text(json.dumps({'schema_version': 1, 'outcome': 'failure', 'code': 'CLICK_FAILED', 'message': 'click failed'}))"
        outcome, saved, _, order = self.run_script(source)
        self.assertEqual(outcome.status, "failed")
        self.assertEqual(outcome.result_code, "CLICK_FAILED")
        self.assertEqual(saved, [])
