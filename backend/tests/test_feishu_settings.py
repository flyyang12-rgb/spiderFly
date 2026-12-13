"""A legacy configuration must never restore platform delivery or its secret endpoints."""
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from app import main
from app.api.settings import settings


class RetiredPlatformNotificationTests(unittest.TestCase):
    def test_old_configuration_cannot_be_read_or_changed(self):
        with patch.dict(os.environ, {"FEISHU_APP_ID": "synthetic", "FEISHU_APP_SECRET": "fake-only"}):
            with self.subTest("public settings"):
                metadata = settings({})
                self.assertFalse({"feishu_configured", "receiver_id_type", "receiver_masked",
                                  "notification_policy"} & metadata.keys())
            client = TestClient(main.app)
            self.addCleanup(client.close)
            for path in ("/api/settings/feishu", "/api/settings/feishu/credentials"):
                for method in ("GET", "PUT", "DELETE"):
                    response = client.request(method, path)
                    self.assertIn(response.status_code, (404, 405))
                    self.assertNotIn("fake-only", response.text)

    def test_task_inputs_no_longer_accept_platform_notification_settings(self):
        from app.schemas import TaskPatch, TaskPayload
        for model in (TaskPatch, TaskPayload):
            self.assertFalse({"notify_on_success", "notify_on_failure", "failure_screenshot"} & model.model_fields.keys())
