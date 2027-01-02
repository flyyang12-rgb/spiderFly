"""Agent v1 HTTP contract checks; run only from an isolated source copy.

The tests use synthetic tasks, fresh SQLite databases and real Ed25519 signatures.
ASGITransport deliberately does not run the application lifespan or background workers.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch
from urllib.parse import quote, unquote

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app import database, main, maintenance, remote_maintenance, security
from app.api import host_presence, hosts as hosts_api, tasks as tasks_api
from app.services import host_dispatch, agent_updates


class HostApiTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(host_presence, "_recent", {}))
        self.stack.enter_context(patch.object(host_presence, "_ego", {}))
        self.client_ip = "127.0.0.1"
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        for attribute, value in {
            "DATA_DIR": self.root,
            "DB_PATH": self.root / "test.db",
            "RPA_APPS_DIR": self.root / "apps",
            "RPA_ENVS_DIR": self.root / "envs",
        }.items():
            self.stack.enter_context(patch.object(database, attribute, value))
        self.stack.enter_context(patch.object(host_dispatch, "DATA_DIR", self.root))
        self.stack.enter_context(patch.object(maintenance, "RPA_APPS_DIR", self.root / "apps"))
        database.init_db()
        host_dispatch.init_tables()
        maintenance.init_tables()
        now = database.utc_now()
        self.tokens = {}
        for username, role in (("admin", "admin"), ("member", "operator")):
            user_id = database.execute(
                """INSERT INTO users
                (username,display_name,password_hash,role,created_at,updated_at)
                VALUES (?,?,'unused',?,?,?)""",
                (username, username, role, now, now),
            )
            self.tokens[username] = security.create_session(user_id)[0]
        self.keys = {}
        self.task_id, self.script_path, self.app_id = self.make_task()

    def make_task(self, source="print('synthetic task')\n", requirements=""):
        name = "合成任务 " + uuid.uuid4().hex[:10]
        path = self.root / "apps" / (uuid.uuid4().hex + ".py")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8", newline="")
        now = database.utc_now()
        app_id = database.execute(
            """INSERT INTO rpa_apps
            (name,script_path,requirements_text,environment_status,created_at,updated_at)
            VALUES (?,?,?,'ready',?,?)""",
            (name, str(path), requirements, now, now),
        )
        task_id = database.execute(
            """INSERT INTO tasks
            (name,app_id,script_path,notify_on_success,notify_on_failure,created_at,updated_at)
            VALUES (?,?,?,0,0,?,?)""",
            (name, app_id, str(path), now, now),
        )
        return task_id, path, app_id

    def request(self, method, path, body=None, *, raw=None, user="admin", headers=None, origin=True):
        actual_headers = {}
        if user is not None and method in {"POST", "PATCH", "PUT", "DELETE"}:
            actual_headers["Content-Type"] = "application/json"
        if body is not None:
            raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            actual_headers["Content-Type"] = "application/json"
        if user is not None:
            actual_headers["Cookie"] = f"{security.SESSION_COOKIE_NAME}={self.tokens[user]}"
        if origin:
            actual_headers["Origin"] = "http://testserver"
        actual_headers.update(headers or {})

        async def send():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=main.app, client=(self.client_ip, 12345)), base_url="http://testserver"
            ) as client:
                return await client.request(method, path, content=raw or b"", headers=actual_headers)

        return asyncio.run(send())

    def success(self, response):
        self.assertIn(response.status_code, (200, 201, 202), response.text)
        return response.json()

    def new_code(self):
        return self.success(self.request("POST", "/api/hosts/enrollment-codes"))["code"]

    def registration(self, code=None, machine_id=None, key=None):
        private_key = key or Ed25519PrivateKey.generate()
        public_bytes = private_key.public_key().public_bytes(
            encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw
        )
        payload = {
            "enrollment_code": code or self.new_code(),
            "machine_id": machine_id or uuid.uuid4().hex,
            "name": "合成 Windows 宿主机",
            "public_key": base64.b64encode(public_bytes).decode("ascii"),
            "agent_version": "0.3.0",
            "protocol_version": 1,
        }
        return payload, private_key

    def register(self, *, approved=True, enabled=True):
        payload, key = self.registration()
        result = self.success(self.request("POST", "/api/agent/register", payload, user=None))
        host_id = result["host_id"]
        self.keys[host_id] = key
        if approved:
            self.success(self.request("POST", f"/api/hosts/{host_id}/approve"))
            if enabled:
                self.success(self.request("PATCH", f"/api/hosts/{host_id}/mode", {"dispatch_enabled": True}))
            self.heartbeat(host_id)
        return host_id

    def signed_headers(self, host_id, method, path, raw=b"", *, key=None, timestamp=None, nonce=None):
        timestamp = str(int(time.time()) if timestamp is None else timestamp)
        nonce = nonce or uuid.uuid4().hex
        canonical = "\n".join((timestamp, nonce, method.upper(), unquote(path), hashlib.sha256(raw).hexdigest()))
        signature = (key or self.keys[host_id]).sign(canonical.encode("utf-8"))
        return {
            "X-SpiderFly-Host": str(host_id),
            "X-SpiderFly-Time": timestamp,
            "X-SpiderFly-Nonce": nonce,
            "X-SpiderFly-Signature": base64.b64encode(signature).decode("ascii"),
        }

    def agent(self, host_id, method, path, body=None, *, raw=None, **signature_options):
        headers = {}
        if body is not None:
            raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            headers["Content-Type"] = "application/json"
        raw = raw or b""
        headers.update(self.signed_headers(host_id, method, path, raw, **signature_options))
        return self.request(method, path, raw=raw, headers=headers, user=None, origin=False)

    def heartbeat(self, host_id, **changes):
        payload = {
            "protocol_version": 1,
            "agent_version": "0.3.0",
            "dispatch_enabled": True,
            "interactive_session": True,
            "active_run_id": None,
            "recovery_required": False,
            **changes,
        }
        return self.success(self.agent(host_id, "POST", "/api/agent/heartbeat", payload))

    def test_computer_name_is_display_only_and_independent_of_alias_and_identity(self):
        host_id = self.register()
        before = self.host(host_id)
        self.assertTrue(self.heartbeat(host_id)["report_computer_name"])
        for name in ("DESKTOP-TEST01", "OFFICE-02"):
            self.heartbeat(host_id, agent_version=host_dispatch.CURRENT_AGENT_VERSION, computer_name=name)
            row = self.host(host_id)
            self.assertEqual(row["computer_name"], name)
            for field in ("id", "name", "machine_id"):
                self.assertEqual(row[field], before[field])
            self.assertFalse(row["agent_update_available"])
        self.heartbeat(host_id, agent_version="0.5.5")
        self.assertIsNone(self.host(host_id)["computer_name"])

    def test_shared_mode_is_host_scoped_survives_reconnect_and_rejects_stale_changes(self):
        host, other = self.register(), self.register()
        path = f"/api/hosts/{host}/mode"
        def beat(**changes):
            return self.heartbeat(host, agent_version="2.0.1", **changes)["host"]
        # Startup's legacy argument may contradict the controller. It must never win.
        before = beat(dispatch_enabled=False)
        self.assertTrue(before["shared_dispatch"])
        self.assertEqual(before["state"], "idle")
        change = dict(revision=before["dispatch_revision"], enabled=False)
        paused = beat(dispatch_change=change)
        self.assertFalse(self.host(host)["dispatch_enabled"])
        self.assertTrue(self.host(other)["dispatch_enabled"])
        self.assertFalse(beat(dispatch_enabled=True)["agent_dispatch_enabled"])
        self.assertEqual(self.request("PATCH", path, {"dispatch_enabled": True,
                         "revision": change["revision"]}).status_code, 409)
        enabled = self.success(self.request("PATCH", path, {"dispatch_enabled": True,
                                "revision": paused["dispatch_revision"]}))
        self.assertTrue(enabled["agent_dispatch_enabled"])
        self.assertTrue(beat(dispatch_change=change)["dispatch_enabled"])
        off = self.success(self.request("PATCH", path, {"dispatch_enabled": False}))
        self.assertFalse(beat()["dispatch_enabled"])
        self.queue(host)
        self.assertIsNone(self.heartbeat(host, agent_version="2.0.1")["run"])
        self.assertEqual(beat(dispatch_change=dict(revision=off["dispatch_revision"], enabled=True),
                              interactive_session=False)["state"], "non_dispatch")
        self.assertEqual(beat()["state"], "running")

    def test_pending_and_running_hosts_cannot_toggle_by_heartbeat(self):
        pending = self.register(approved=False)
        result = self.heartbeat(pending, agent_version="2.0.1",
                                dispatch_change={"revision": 0, "enabled": True})
        self.assertFalse(result["host"]["dispatch_enabled"])
        host, run = self.leased()
        rev = self.host(host)["dispatch_revision"]
        result = self.heartbeat(host, agent_version="2.0.1", active_run_id=run["id"],
                                dispatch_change={"revision": rev, "enabled": False})
        self.assertTrue(result["host"]["dispatch_enabled"])
        self.assertEqual(result["host"]["dispatch_revision"], rev)

    def test_takeover_precedes_release_and_replay_cannot_override_resume(self):
        host, run = self.leased()
        self.heartbeat(host, agent_version="2.0.1", active_run_id=run["id"])
        queued = self.queue(host)
        events = ({"seq": 1, "kind": "takeover"},
                  {"seq": 2, "kind": "finished", "status": "cancelled"})
        self.success(self.events(host, run["id"], *events))
        self.assertFalse(self.host(host)["dispatch_enabled"])
        self.assertIsNone(self.heartbeat(host, agent_version="2.0.1")["run"])
        self.success(self.request("PATCH", f"/api/hosts/{host}/mode", {"dispatch_enabled": True}))
        self.success(self.events(host, run["id"], *events))
        self.assertEqual(self.heartbeat(host, agent_version="2.0.1")["run"]["id"], queued["id"])

    def test_ego_status_is_signed_temporary_and_scoped_to_an_eligible_host(self):
        host = self.register()
        other = self.register()
        def details():
            return {row["id"]: row for row in self.success(self.request("GET", "/api/hosts?with_viewer=true"))["hosts"]}

        self.assertFalse(self.heartbeat(other, agent_version="0.5.4")["ego_probe_enabled"])
        self.assertFalse(details()[other]["supports_ego_probe"])
        for state in ("missing", "stopped", "unreachable", "ready"):
            response = self.heartbeat(host, agent_version="0.5.5", ego_status=state)
            self.assertTrue(response["ego_probe_enabled"])
            rows = details()
            self.assertEqual(rows[host]["ego_status"], state)
            self.assertIsNone(rows[other]["ego_status"])
        with patch.object(host_presence, "monotonic", return_value=time.monotonic()+1000):
            self.assertIsNone(details()[host]["ego_status"])
        self.heartbeat(host, agent_version="0.5.5")
        self.assertIsNone(details()[host]["ego_status"])
        for flag in ("interactive_session", "dispatch_enabled"):
            result = self.heartbeat(host, agent_version="0.5.5", ego_status="ready", **{flag: False})
            self.assertFalse(result["ego_probe_enabled"])
            self.assertIsNone(details()[host]["ego_status"])
        bad = self.agent(host, "POST", "/api/agent/heartbeat", dict(
            protocol_version=1, agent_version="0.5.5", interactive_session=True,
            dispatch_enabled=True, ego_status="private unrecognised content"))
        self.assertEqual(bad.status_code, 422)
        self.assertNotIn("private", bad.text)

    def test_current_computer_follows_browser_address_not_admin_session(self):
        def viewer(**kwargs):
            response = self.request("GET", "/api/hosts?with_viewer=true", **kwargs)
            self.assertIn("no-store", response.headers["cache-control"])
            return self.success(response)["viewer"]

        self.assertEqual(viewer(), {"kind": "controller"})
        first, second = self.register(), self.register()
        self.client_ip = "192.168.7.20"
        self.heartbeat(first)
        self.client_ip = "192.168.7.21"
        self.heartbeat(second)
        self.assertEqual(viewer(), {"kind": "agent", "host_id": second})
        self.client_ip = "::ffff:192.168.7.20"
        self.assertEqual(viewer(), {"kind": "agent", "host_id": first})
        self.assertEqual(viewer(headers={"X-Forwarded-For": "192.168.7.21"}), {"kind": "unknown"})
        self.assertIsInstance(self.success(self.request("GET", "/api/hosts")), list)
        self.assertEqual(self.request("GET", "/api/hosts?with_viewer=true", user="member").status_code, 403)

        self.heartbeat(second)
        self.assertEqual(viewer(), {"kind": "shared"})
        with patch.object(host_presence, "monotonic", return_value=float("inf")):
            self.assertEqual(viewer(), {"kind": "unknown"})
        self.client_ip = "192.168.7.90"
        self.assertEqual(viewer(), {"kind": "unknown"})

    def queue(self, host_id, *, task_id=None, request_id=None):
        return self.success(self.request("POST", f"/api/hosts/{host_id}/runs", {
            "task_id": task_id or self.task_id,
            "request_id": request_id or str(uuid.uuid4()),
        }))

    def leased(self):
        host_id = self.register()
        run = self.queue(host_id)
        self.assertEqual(self.heartbeat(host_id)["run"]["id"], run["id"])
        self.success(self.agent(host_id, "POST", f"/api/agent/runs/{run['id']}/claim"))
        return host_id, run

    def events(self, host_id, run_id, *events):
        return self.agent(host_id, "POST", f"/api/agent/runs/{run_id}/events", {"events": list(events)})

    def detail(self, run_id):
        return self.success(self.request("GET", f"/api/remote-runs/{run_id}"))

    def host(self, host_id):
        return next(item for item in self.success(self.request("GET", "/api/hosts")) if item["id"] == host_id)

    def task_status(self, user="admin"):
        items = self.success(self.request("GET", "/api/tasks", user=user))
        return next(item for item in items if item["id"] == self.task_id)["target_host_status"]

    def test_task_center_status_reuses_host_state_without_exposing_host_records(self):
        host_id = self.register()
        database.execute("UPDATE tasks SET target_host_id=? WHERE id=?", (host_id, self.task_id))
        status = self.task_status()
        self.assertEqual(set(status), {"state", "last_seen_at", "agent_version", "task_name"})
        self.assertEqual(status["state"], "idle")
        self.assertEqual(status["agent_version"], "0.3.0")
        self.assertTrue(status["last_seen_at"])
        self.assertEqual(self.task_status("member"), {"state": "idle"})
        self.heartbeat(host_id, dispatch_enabled=False)
        self.assertEqual(self.task_status()["state"], "non_dispatch")
        stale = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
        database.execute("UPDATE agent_hosts SET last_seen_at=? WHERE id=?", (stale, host_id))
        self.assertEqual(self.task_status()["state"], "offline")
        database.execute("UPDATE agent_hosts SET last_seen_at=NULL WHERE id=?", (host_id,))
        self.assertEqual(self.task_status()["state"], "unknown")

    def test_task_center_uses_current_lease_name_and_never_changes_it(self):
        host_id, run = self.leased()
        another, _, _ = self.make_task()
        database.execute("UPDATE tasks SET target_host_id=?", (host_id,))
        with patch.object(host_dispatch, "_expire_leases", side_effect=AssertionError("read only")):
            rows = self.success(self.request("GET", "/api/tasks"))
            self.assertEqual({row["id"] for row in rows}, {self.task_id, another})
            self.assertEqual({row["id"]: row.get("active_remote_run_id") for row in rows},
                             {self.task_id: run["id"], another: None})
            for row in rows:
                self.assertEqual(row["target_host_status"]["state"], "running")
                self.assertEqual(row["target_host_status"]["task_name"], run["task_name"])
            self.assertEqual(self.task_status("member"), {"state": "running"})
            database.execute("UPDATE remote_runs SET status='uncertain' WHERE id=?", (run["id"],))
            self.assertEqual(self.task_status()["state"], "uncertain")

    def test_registration_code_is_consumed_and_same_identity_retry_is_idempotent(self):
        payload, _ = self.registration()
        first = self.success(self.request("POST", "/api/agent/register", payload, user=None))
        retry = self.success(self.request("POST", "/api/agent/register", payload, user=None))
        self.assertEqual(first, retry)
        self.assertEqual(first["approval_status"], "pending")
        self.assertEqual(first["protocol_version"], 1)
        second_payload, _ = self.registration(code=payload["enrollment_code"])
        self.assertIn(self.request("POST", "/api/agent/register", second_payload, user=None).status_code, (400, 403, 409))
        self.assertEqual(len(self.success(self.request("GET", "/api/hosts"))), 1)

    def test_incompatible_registration_is_rejected_without_consuming_code(self):
        payload, _ = self.registration()
        payload["agent_version"] = "0.2.0"
        response = self.request("POST", "/api/agent/register", payload, user=None)
        self.assertEqual(response.status_code, 409)
        self.assertIn("最低支持 0.3.0", response.json()["detail"])
        payload["agent_version"] = "0.3.0"
        result = self.success(self.request("POST", "/api/agent/register", payload, user=None))
        self.assertEqual(result["minimum_agent_version"], "0.3.0")
        self.assertEqual(result["current_agent_version"], host_dispatch.CURRENT_AGENT_VERSION)

    def test_incompatible_heartbeat_never_receives_queued_run(self):
        host_id = self.register()
        run = self.queue(host_id)
        response = self.agent(host_id, "POST", "/api/agent/heartbeat", {
            "protocol_version": 1, "agent_version": "0.2.0", "dispatch_enabled": True,
            "interactive_session": True, "active_run_id": None, "recovery_required": False,
        })
        self.assertEqual(response.status_code, 409)
        self.assertIn("人工升级", response.json()["detail"])
        self.assertEqual(self.detail(run["id"])["status"], "queued")

    def test_existing_machine_id_cannot_be_rebound_to_another_key(self):
        payload, _ = self.registration()
        original = self.success(self.request("POST", "/api/agent/register", payload, user=None))
        changed, _ = self.registration(machine_id=payload["machine_id"])
        self.assertEqual(self.request("POST", "/api/agent/register", changed, user=None).status_code, 409)
        self.assertEqual(len(self.success(self.request("GET", "/api/hosts"))), 1)
        self.assertEqual(self.host(original["host_id"])["approval_status"], "pending")

    def test_expired_enrollment_code_cannot_register(self):
        payload, _ = self.registration()
        database.execute("UPDATE agent_enrollment_codes SET expires_at = ?", (time.time() - 1,))
        self.assertIn(self.request("POST", "/api/agent/register", payload, user=None).status_code, (400, 403, 410))
        self.assertEqual(self.success(self.request("GET", "/api/hosts")), [])

    def test_pending_host_can_report_state_but_cannot_receive_tasks(self):
        host_id = self.register(approved=False)
        heartbeat = self.heartbeat(host_id)
        self.assertIsNone(heartbeat["run"])
        self.assertEqual(heartbeat["host"]["approval_status"], "pending")
        response = self.request("POST", f"/api/hosts/{host_id}/runs", {
            "task_id": self.task_id, "request_id": str(uuid.uuid4()),
        })
        self.assertIn(response.status_code, (400, 403, 409))

    def test_revoked_or_rejected_identity_cannot_call_agent_endpoints(self):
        for action, approved in (("revoke", True), ("reject", False)):
            with self.subTest(action=action):
                host_id = self.register(approved=approved)
                result = self.success(self.request("POST", f"/api/hosts/{host_id}/{action}"))
                self.assertEqual(result["approval_status"], "revoked" if approved else "rejected")
                response = self.agent(host_id, "POST", "/api/agent/heartbeat", {
                    "protocol_version": 1, "agent_version": "0.3.0", "dispatch_enabled": True,
                    "interactive_session": True, "active_run_id": None, "recovery_required": False,
                })
                self.assertIn(response.status_code, (401, 403))

    def test_signature_rejects_foreign_key_old_timestamp_and_replayed_nonce(self):
        host_id = self.register()
        path = "/api/agent/heartbeat"
        body = {"protocol_version": 1, "agent_version": "0.3.0", "dispatch_enabled": False,
                "interactive_session": True, "active_run_id": None, "recovery_required": False}
        for changes in ({"key": Ed25519PrivateKey.generate()}, {"timestamp": int(time.time()) - 120},
                        {"timestamp": int(time.time()) + 120}):
            with self.subTest(changes=list(changes)):
                self.assertIn(self.agent(host_id, "POST", path, body, **changes).status_code, (401, 403))
        nonce = uuid.uuid4().hex
        self.success(self.agent(host_id, "POST", path, body, nonce=nonce))
        self.assertIn(self.agent(host_id, "POST", path, body, nonce=nonce).status_code, (401, 403, 409))

    def test_signature_covers_raw_body_and_cookie_cannot_replace_machine_identity(self):
        host_id = self.register()
        path = "/api/agent/heartbeat"
        original = b'{"protocol_version":1,"dispatch_enabled":false}'
        headers = self.signed_headers(host_id, "POST", path, original)
        headers["Content-Type"] = "application/json"
        tampered = original.replace(b"false", b"true")
        self.assertIn(self.request("POST", path, raw=tampered, headers=headers, user=None).status_code, (401, 403))
        self.assertIn(self.request("POST", path, raw=original, headers={"Content-Type": "application/json"}).status_code, (401, 403))

    def test_admin_writes_require_same_origin_and_member_cannot_manage_hosts(self):
        host_id = self.register(approved=False)
        writes = [
            ("POST", "/api/hosts/enrollment-codes", None),
            ("POST", f"/api/hosts/{host_id}/approve", None),
            ("POST", f"/api/hosts/{host_id}/reject", None),
            ("POST", f"/api/hosts/{host_id}/revoke", None),
            ("PATCH", f"/api/hosts/{host_id}/mode", {"dispatch_enabled": True}),
            ("POST", f"/api/hosts/{host_id}/runs", {"task_id": self.task_id, "request_id": str(uuid.uuid4())}),
        ]
        for method, path, body in writes:
            with self.subTest(path=path):
                self.assertEqual(self.request(method, path, body, user="member").status_code, 403)
                self.assertEqual(self.request(method, path, body, headers={"Origin": "https://foreign.invalid"}).status_code, 403)
        self.assertEqual(self.request("POST", "/api/hosts/enrollment-codes", origin=False).status_code, 403)
        self.assertEqual(self.request("GET", "/api/hosts", user=None).status_code, 401)

    def test_origin_scheme_and_port_are_part_of_same_origin_check(self):
        for origin in ("https://testserver", "http://testserver:99", "http://testserver.evil.invalid", "null"):
            with self.subTest(origin=origin):
                response = self.request("POST", "/api/hosts/enrollment-codes", headers={"Origin": origin})
                self.assertEqual(response.status_code, 403)

    def test_bodyless_admin_writes_reject_form_and_plain_text_content_types(self):
        for content_type in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data"):
            with self.subTest(content_type=content_type):
                response = self.request("POST", "/api/hosts/enrollment-codes", headers={"Content-Type": content_type})
                self.assertEqual(response.status_code, 415)

    def test_revocation_between_signature_check_and_heartbeat_prevents_state_update(self):
        host_id = self.register()
        authenticate = host_dispatch.authenticate
        actor = database.fetch_one("SELECT * FROM users WHERE username='admin'")

        def revoke_after_authentication(*args, **kwargs):
            verified_id = authenticate(*args, **kwargs)
            host_dispatch.change_approval(verified_id, "revoke", actor)
            return verified_id

        with patch.object(host_dispatch, "authenticate", side_effect=revoke_after_authentication):
            response = self.agent(host_id, "POST", "/api/agent/heartbeat", {
                "protocol_version": 1, "agent_version": "revoked-must-not-write",
                "dispatch_enabled": True, "interactive_session": True,
                "active_run_id": None, "recovery_required": False,
            })
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.host(host_id)["agent_version"], "0.3.0")

    def test_admin_actions_are_audited_without_registration_secrets(self):
        payload, _ = self.registration()
        result = self.success(self.request("POST", "/api/agent/register", payload, user=None))
        self.success(self.request("POST", f"/api/hosts/{result['host_id']}/approve"))
        records = database.fetch_all("SELECT action,summary FROM audit_logs")
        self.assertGreaterEqual(len(records), 2)
        serialized = json.dumps(records)
        self.assertNotIn(payload["enrollment_code"], serialized)
        self.assertNotIn(payload["public_key"], serialized)

    def make_agent_sources(self, missing=None):
        root = self.root / ("agent-source-" + uuid.uuid4().hex)
        modules = agent_updates.MODULES
        sources = {"README.md": "Synthetic Agent instructions\n", "requirements.txt": "cryptography\n",
                   "start.ps1": "# synthetic launcher\n", "manage.ps1": "# synthetic operations\n",
                   "setup.ps1": "# synthetic setup wizard\n", "install-python.ps1": "# synthetic Python installer\n",
                   "安装并接入Agent.bat": "@echo off\n"}
        sources.update({f"spiderfly_agent/{name}.py": f"# synthetic {name}\n" for name in modules})
        sources.update({f"spiderfly_agent/{name}.py": (Path(agent_updates.__file__).parent / (name + '.py')).read_bytes().decode('utf-8')
                        for name in agent_updates.LOCAL_READERS})
        sources['spiderfly_agent/__init__.py']='__version__ = "'+host_dispatch.CURRENT_AGENT_VERSION+'"\n'
        sources.update({name:'# synthetic updater\n' for name in ('upgrade.ps1','upgrade-core.ps1','upgrade-ui.ps1','upgrade-transport.py','升级Agent.bat','remote-upgrade.ps1')})
        for relative, content in sources.items():
            if relative == missing:
                continue
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="")
        for relative in (
            "identity.json", "config.json", "journal.sqlite3", ".env", "data/identity.json",
            "spiderfly_agent/credentials.json", "spiderfly_agent/local_secret_dump.py",
            "spiderfly_agent/__pycache__/identity.pyc", ".venv/Lib/site-packages/private.py",
            "tests/test_agent.py", "runs/1/artifacts/private.csv",
        ):
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("SYNTHETIC_LOCAL_SECRET_DO_NOT_PACKAGE", encoding="utf-8")
        return root, sources

    def test_admin_download_contains_only_complete_agent_sources_and_no_local_secrets(self):
        root, sources = self.make_agent_sources()
        with patch.object(hosts_api, "AGENT_ROOT", root):
            response = self.request("GET", "/api/hosts/agent-download")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "application/zip")
        self.assertIn("attachment", response.headers["content-disposition"])
        self.assertIn(f"SpiderFlyAgent-{host_dispatch.CURRENT_AGENT_VERSION}.zip", response.headers["content-disposition"])
        self.assertEqual(response.headers["cache-control"], "no-store")
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            self.assertEqual(set(archive.namelist()), {"SpiderFlyAgent/" + name for name in sources} | {'SpiderFlyAgent/update-manifest.json','SpiderFlyAgent/controller-trust.json'})
            manifest=json.loads(archive.read('SpiderFlyAgent/update-manifest.json'))
            self.assertEqual(manifest['version'],host_dispatch.CURRENT_AGENT_VERSION)
            self.assertEqual(manifest['files'],{name:hashlib.sha256(archive.read('SpiderFlyAgent/'+name)).hexdigest() for name in list(sources)+['controller-trust.json']})
            for name, source in sources.items():
                self.assertEqual(archive.read("SpiderFlyAgent/" + name), source.encode("utf-8"))
            self.assertTrue(all(b"SYNTHETIC_LOCAL_SECRET" not in archive.read(name) for name in archive.namelist()))

    def test_agent_download_requires_administrator_session(self):
        for user, expected in ((None, 401), ("member", 403)):
            with self.subTest(user=user), patch.object(hosts_api, "AGENT_ROOT", self.root / "missing"):
                self.assertEqual(self.request("GET", "/api/hosts/agent-download", user=user).status_code, expected)

    def test_agent_download_refuses_incomplete_launcher_or_module_package(self):
        for missing in ("start.ps1", "manage.ps1", "setup.ps1", "install-python.ps1", "安装并接入Agent.bat",
                        "spiderfly_agent/worker.py", "spiderfly_agent/desktop.py", "spiderfly_agent/ego_probe.py"):
            with self.subTest(missing=missing):
                root, _ = self.make_agent_sources(missing=missing)
                with patch.object(hosts_api, "AGENT_ROOT", root):
                    response = self.request("GET", "/api/hosts/agent-download")
                self.assertEqual(response.status_code, 503)
                self.assertNotIn("SYNTHETIC_LOCAL_SECRET", response.text)

    def test_both_dispatch_switches_and_interactive_session_gate_claims(self):
        host_id = self.register(enabled=False)
        run = self.queue(host_id)
        self.assertIsNone(self.heartbeat(host_id)["run"])
        self.success(self.request("PATCH", f"/api/hosts/{host_id}/mode", {"dispatch_enabled": True}))
        self.assertIsNone(self.heartbeat(host_id, dispatch_enabled=False)["run"])
        self.assertIsNone(self.heartbeat(host_id, interactive_session=False)["run"])
        self.assertEqual(self.detail(run["id"])["status"], "queued")
        self.assertEqual(self.heartbeat(host_id)["run"]["id"], run["id"])

    def test_offline_target_stays_queued_without_switching_to_another_host(self):
        host_id = self.register()
        other_id = self.register()
        stale = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
        database.execute("UPDATE agent_hosts SET last_seen_at=? WHERE id=?", (stale, host_id))
        run = self.queue(host_id)
        self.assertIsNone(self.heartbeat(other_id)["run"])
        self.assertEqual(self.detail(run["id"])["host_id"], host_id)
        self.assertEqual(self.detail(run["id"])["status"], "queued")
        self.assertFalse(self.host(host_id)["online"])
        self.assertEqual(self.heartbeat(host_id)["run"]["id"], run["id"])

    def test_request_id_deduplication_and_conflicting_task_or_host(self):
        host_id = self.register()
        other_id = self.register()
        other_task, _, _ = self.make_task()
        request_id = str(uuid.uuid4())
        first = self.queue(host_id, request_id=request_id)
        self.assertEqual(self.queue(host_id, request_id=request_id)["id"], first["id"])
        for target, task in ((other_id, self.task_id), (host_id, other_task)):
            response = self.request("POST", f"/api/hosts/{target}/runs", {"task_id": task, "request_id": request_id})
            self.assertEqual(response.status_code, 409)
        self.assertEqual(len(self.success(self.request("GET", "/api/remote-runs"))), 1)

    def test_concurrent_retries_create_only_one_run(self):
        host_id = self.register()
        request_id = str(uuid.uuid4())
        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(lambda _: self.queue(host_id, request_id=request_id), range(8)))
        self.assertEqual(len({item["id"] for item in results}), 1)
        self.assertEqual(len(self.success(self.request("GET", "/api/remote-runs"))), 1)

    def test_concurrent_heartbeats_cannot_claim_two_runs(self):
        host_id = self.register()
        first = self.queue(host_id)
        second = self.queue(host_id)
        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(lambda _: self.heartbeat(host_id), range(4)))
        claimed_ids = {(item["run"] or {}).get("id") for item in results}
        self.assertNotIn(second["id"], claimed_ids)
        self.assertIn(first["id"], claimed_ids)
        self.assertEqual(self.host(host_id)["active_run_id"], first["id"])
        self.assertEqual(self.detail(second["id"])["status"], "queued")

    def test_first_increment_rejects_template_inputs_and_non_native_runtime(self):
        host_id = self.register()
        database.execute("UPDATE rpa_apps SET template_path=? WHERE id=?", (str(self.root / "input.xlsx"), self.app_id))
        payload = {"task_id": self.task_id, "request_id": str(uuid.uuid4())}
        self.assertIn(self.request("POST", f"/api/hosts/{host_id}/runs", payload).status_code, (400, 409))
        database.execute("UPDATE rpa_apps SET template_path='' WHERE id=?", (self.app_id,))
        maintenance.init_tables()
        database.execute(
            "INSERT INTO maintenance_policies(task_id,owner_id,runtime,updated_at) VALUES (?,0,'readonly-v1',?)",
            (self.task_id, database.utc_now()),
        )
        for runtime in ("readonly-v1", "collection-v1", "drissionpage-v1"):
            with self.subTest(runtime=runtime):
                database.execute("UPDATE maintenance_policies SET runtime=? WHERE task_id=?", (runtime, self.task_id))
                self.assertIn(self.request("POST", f"/api/hosts/{host_id}/runs", payload).status_code, (400, 409))
        self.assertEqual(self.success(self.request("GET", "/api/remote-runs")), [])

    def test_queue_does_not_preexecute_or_syntax_validate_the_uploaded_script(self):
        host_id = self.register()
        self.script_path.write_text("print(\n", encoding="utf-8", newline="")
        run = self.queue(host_id)
        self.assertEqual(run["status"], "queued")
        self.heartbeat(host_id)
        self.success(self.agent(host_id, "POST", f"/api/agent/runs/{run['id']}/claim"))
        package = self.success(self.agent(host_id, "GET", f"/api/agent/runs/{run['id']}/package"))
        self.assertEqual(package["script"], "print(\n")

    def test_project_schedule_freezes_whole_archive_and_waits_for_capable_host(self):
        from fastapi import HTTPException
        from app import scheduling, project_packages
        host, other = self.register(), self.register()
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("demo/main.py", "print('ok')")
            bundle.writestr("demo/values.txt", "42")
        content = archive.getvalue()
        digest = hashlib.sha256(content).hexdigest()
        app_dir = database.RPA_APPS_DIR / str(self.app_id)
        app_dir.mkdir()
        path = project_packages.archive_path(app_dir, digest)
        slot = database.utc_now()
        database.execute("INSERT INTO project_packages VALUES(?,?,?)", (self.app_id, "demo/main.py", digest))
        database.execute("""UPDATE tasks SET target_host_id=?,trigger_type='daily',trigger_config=?,
            next_run_at=?,first_environment_ready=0 WHERE id=?""",
            (host, json.dumps({"time":"08:00"}), slot, self.task_id))
        task = database.fetch_one("SELECT * FROM tasks WHERE id=?", (self.task_id,))
        with self.assertRaises(HTTPException):
            scheduling._queue_remote_project_slot(task, slot)
        self.assertEqual(database.fetch_one("SELECT next_run_at FROM tasks WHERE id=?", (self.task_id,))["next_run_at"], slot)
        path.write_bytes(content)
        scheduling._queue_remote_project_slot(task, slot)
        scheduling._queue_remote_project_slot(task, slot)
        rows = database.fetch_all("SELECT * FROM remote_runs")
        self.assertEqual(len(rows), 1)
        run = rows[0]
        self.assertEqual((run["host_id"], run["trigger_source"], run["project_entry"], run["project_digest"]),
                         (host, "schedule", "demo/main.py", digest))
        self.assertFalse(database.fetch_all("SELECT id FROM executions"))
        path.unlink()
        self.assertIsNone(self.heartbeat(host)["run"])
        ordinary_id, _, _ = self.make_task()
        ordinary = self.queue(host, task_id=ordinary_id)
        self.assertEqual(self.heartbeat(host)["run"]["id"], ordinary["id"])
        base = f"/api/agent/runs/{ordinary['id']}"
        self.assertEqual(self.success(self.agent(host, "POST", base + "/claim"))["trigger_source"], "manual")
        self.success(self.events(host, ordinary["id"], {"seq":1, "kind":"finished", "status":"cancelled", "text":"", "exit_code":None}))
        base = f"/api/agent/runs/{run['id']}"
        self.assertEqual(self.heartbeat(host, agent_version="0.5.3")["run"]["id"], run["id"])
        self.assertEqual(self.agent(host, "GET", base + "/project.zip").status_code, 409)
        self.assertEqual(self.success(self.agent(host, "POST", base + "/claim"))["trigger_source"], "schedule")
        self.assertEqual(self.agent(other, "GET", base + "/project.zip").status_code, 404)
        descriptor = self.success(self.agent(host, "GET", base + "/package"))
        self.assertNotIn("script", descriptor)
        self.assertEqual(descriptor["project"], {"entry":"demo/main.py","digest":digest,"size":len(content)})
        self.assertEqual(self.agent(host, "GET", base + "/project.zip").content, content)
        self.success(self.request("POST", f"/api/remote-runs/{run['id']}/stop"))
        self.assertEqual(self.agent(host, "GET", base + "/project.zip").status_code, 409)

    def test_frozen_source_and_requirements_survive_task_changes(self):
        original = self.script_path.read_bytes().decode("utf-8")
        requirements = "sample-package==1.2.3\n"
        database.execute("UPDATE rpa_apps SET requirements_text=? WHERE id=?", (requirements, self.app_id))
        host_id = self.register()
        request_id = str(uuid.uuid4())
        run = self.queue(host_id, request_id=request_id)
        self.script_path.write_text("raise RuntimeError('changed')\n", encoding="utf-8")
        database.execute("UPDATE rpa_apps SET requirements_text='' WHERE id=?", (self.app_id,))
        self.assertEqual(self.queue(host_id, request_id=request_id)["id"], run["id"])
        self.heartbeat(host_id)
        self.success(self.agent(host_id, "POST", f"/api/agent/runs/{run['id']}/claim"))
        package = self.success(self.agent(host_id, "GET", f"/api/agent/runs/{run['id']}/package"))
        self.assertEqual(package["script"], original)
        self.assertEqual(package["requirements"], requirements)
        expected = hashlib.sha256(original.encode("utf-8") + b"\0" + requirements.encode("utf-8")).hexdigest()
        self.assertEqual(package["package_hash"], expected)
        self.assertEqual(run["package_hash"], expected)
        detail = self.detail(run["id"])
        self.assertEqual(detail["version_sequence"], 1)
        self.assertIsInstance(detail["code_version_id"], int)
        version = database.fetch_one("SELECT * FROM task_code_versions WHERE id=?", (detail["code_version_id"],))
        self.assertEqual((version["source"], version["requirements"]), (original, requirements))

    def test_remote_run_is_bound_to_immutable_version_sequence(self):
        host_id = self.register()
        first = self.queue(host_id)
        self.assertEqual(first["version_sequence"], 1)
        self.script_path.write_text("print('v2')\n", encoding="utf-8")
        second = self.queue(host_id)
        self.assertEqual(second["version_sequence"], 2)
        self.assertNotEqual(first["code_version_id"], second["code_version_id"])
        self.assertEqual(self.detail(first["id"])["package_hash"], first["package_hash"])
        self.assertEqual(database.fetch_one(
            "SELECT source FROM task_code_versions WHERE id=?", (first["code_version_id"],)
        )["source"], "print('synthetic task')\n")

    def test_only_assigned_host_can_download_leased_package_or_write_events(self):
        host_id = self.register()
        other_id = self.register()
        run = self.queue(host_id)
        package_path = f"/api/agent/runs/{run['id']}/package"
        self.assertIn(self.agent(host_id, "GET", package_path).status_code, (403, 409))
        self.heartbeat(host_id)
        self.success(self.agent(host_id, "POST", f"/api/agent/runs/{run['id']}/claim"))
        self.success(self.agent(host_id, "GET", package_path))
        self.assertIn(self.agent(other_id, "GET", package_path).status_code, (403, 404))
        self.assertIn(self.events(other_id, run["id"], {"seq": 1, "kind": "started"}).status_code, (403, 404))
        self.assertIn(self.request("GET", package_path).status_code, (401, 403))

    def test_one_host_has_one_lease_and_other_hosts_run_independently(self):
        host_id = self.register()
        other_id = self.register()
        first = self.queue(host_id)
        second = self.queue(host_id)
        independent = self.queue(other_id)
        self.assertEqual(self.heartbeat(host_id)["run"]["id"], first["id"])
        self.assertEqual(self.heartbeat(host_id, active_run_id=first["id"])["host"]["active_run_id"], first["id"])
        self.assertEqual(self.heartbeat(other_id)["run"]["id"], independent["id"])
        self.assertEqual(self.detail(second["id"])["status"], "queued")
        self.success(self.events(host_id, first["id"], {"seq": 1, "kind": "finished", "status": "succeeded", "exit_code": 0}))
        self.assertEqual(self.heartbeat(host_id)["run"]["id"], second["id"])

    def test_active_host_cannot_disable_dispatch_before_stopping(self):
        host_id, run = self.leased()
        self.assertEqual(self.request("PATCH", f"/api/hosts/{host_id}/mode", {"dispatch_enabled": False}).status_code, 409)
        self.assertTrue(self.host(host_id)["dispatch_enabled"])
        self.success(self.request("POST", f"/api/remote-runs/{run['id']}/stop"))
        self.success(self.events(host_id, run["id"], {"seq": 1, "kind": "finished", "status": "cancelled", "exit_code": None}))
        self.assertFalse(self.success(self.request("PATCH", f"/api/hosts/{host_id}/mode", {"dispatch_enabled": False}))["dispatch_enabled"])

    def test_events_retry_is_idempotent_and_altered_replay_or_gap_conflicts(self):
        host_id, run = self.leased()
        started = {"seq": 1, "kind": "started", "text": "开始"}
        output = {"seq": 2, "kind": "stdout", "text": "第二行\n"}
        self.assertEqual(self.success(self.events(host_id, run["id"], started, output))["ack_seq"], 2)
        self.assertEqual(self.success(self.events(host_id, run["id"], started, output))["ack_seq"], 2)
        self.assertEqual(self.events(host_id, run["id"], {**output, "text": "更改旧日志"}).status_code, 409)
        self.assertEqual(self.events(host_id, run["id"], {"seq": 4, "kind": "stdout", "text": "缺少第三条"}).status_code, 409)
        detail = self.detail(run["id"])
        self.assertEqual(detail["ack_seq"], 2)
        self.assertEqual(len(detail["events"]), 2)

    def test_stdout_progress_is_assembled_persisted_and_exposed(self):
        host_id, run = self.leased()
        prefix = 'SPIDERFLY_PROGRESS {"event":"progress","stage":"分页采集",'
        self.success(self.events(
            host_id, run["id"],
            {"seq": 1, "kind": "started"},
            {"seq": 2, "kind": "stdout", "text": prefix},
            {"seq": 3, "kind": "stdout", "text": '"page":2,"collected":18,"total":30}\n普通日志\n'},
        ))
        detail = self.detail(run["id"])
        progress = detail["collection_progress"]
        self.assertEqual(progress["latest"]["stage"], "分页采集")
        self.assertEqual(progress["latest"]["page"], 2)
        self.assertEqual(progress["latest"]["collected"], 18)
        self.assertEqual(progress["latest"]["total"], 30)
        self.assertEqual(progress["event_count"], 1)
        listed = next(item for item in self.success(self.request("GET", "/api/remote-runs")) if item["id"] == run["id"])
        self.assertEqual(listed["collection_progress"]["latest"]["collected"], 18)

    def test_retired_remote_notice_endpoints_are_absent(self):
        self.assertEqual(self.request("GET", "/api/remote-run-notices").status_code, 404)
        self.assertEqual(self.request("POST", "/api/remote-run-notices/1/read").status_code, 404)

    def test_remote_failure_stays_local_even_when_legacy_switch_is_enabled(self):
        database.execute("UPDATE tasks SET notify_on_failure=1 WHERE id=?", (self.task_id,))
        host_id, run = self.leased()
        self.success(self.events(
            host_id, run["id"],
            {"seq": 1, "kind": "finished", "status": "failed", "exit_code": 7,
             "text": "synthetic boom token=sk-super-secret-value"},
        ))
        detail = self.detail(run["id"])
        self.assertEqual(detail["status"], "failed")
        self.assertNotIn("notification_status", detail)
        self.assertNotIn("notification_error", detail)
        self.assertNotIn("notify_on_failure", detail)
        state = database.fetch_one("SELECT notify_on_failure,notification_status FROM remote_runs WHERE id=?", (run["id"],))
        self.assertEqual(state, {"notify_on_failure": 0, "notification_status": "disabled"})
        self.assertFalse(hasattr(host_dispatch, "notify_next"))

    def test_invalid_event_batch_rolls_back_earlier_entries(self):
        host_id, run = self.leased()
        response = self.events(host_id, run["id"],
            {"seq": 1, "kind": "started"}, {"seq": 3, "kind": "stdout", "text": "gap"})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.detail(run["id"])["ack_seq"], 0)
        self.assertEqual(self.detail(run["id"])["events"], [])

    def test_terminal_event_cannot_be_overwritten_but_exact_replay_is_accepted(self):
        host_id, run = self.leased()
        finished = {"seq": 1, "kind": "finished", "status": "failed", "exit_code": 1, "text": "original failure"}
        self.success(self.events(host_id, run["id"], finished))
        self.success(self.events(host_id, run["id"], finished))
        for event in ({**finished, "status": "succeeded", "exit_code": 0},
                      {"seq": 2, "kind": "finished", "status": "succeeded", "exit_code": 0},
                      {"seq": 2, "kind": "started"}):
            self.assertEqual(self.events(host_id, run["id"], event).status_code, 409)
        detail = self.detail(run["id"])
        self.assertEqual((detail["status"], detail["exit_code"], detail["ack_seq"]), ("failed", 1, 1))
        self.assertIsNone(self.host(host_id)["active_run_id"])

    def test_event_size_and_batch_limits(self):
        host_id, run = self.leased()
        cases = [
            [{"seq": 1, "kind": "stdout", "text": "x" * 16001}],
            [{"seq": seq, "kind": "stdout", "text": "x"} for seq in range(1, 102)],
        ]
        for batch in cases:
            self.assertIn(self.events(host_id, run["id"], *batch).status_code, (400, 413, 422))
        self.assertEqual(self.detail(run["id"])["ack_seq"], 0)

    def test_stop_queued_run_cancels_without_dispatch(self):
        host_id = self.register()
        run = self.queue(host_id)
        stopped = self.success(self.request("POST", f"/api/remote-runs/{run['id']}/stop"))
        self.assertEqual(stopped["status"], "cancelled")
        self.assertIsNone(self.heartbeat(host_id)["run"])
        self.assertEqual(self.success(self.request("POST", f"/api/remote-runs/{run['id']}/stop"))["status"], "cancelled")

    def test_stop_active_run_keeps_lease_until_agent_terminal_confirmation(self):
        host_id, run = self.leased()
        second = self.queue(host_id)
        stopped = self.success(self.request("POST", f"/api/remote-runs/{run['id']}/stop"))
        self.assertEqual(stopped["status"], "stopping")
        heartbeat = self.heartbeat(host_id, active_run_id=run["id"])
        self.assertTrue(heartbeat["stop_requested"])
        self.assertEqual(self.host(host_id)["active_run_id"], run["id"])
        self.assertEqual(self.detail(second["id"])["status"], "queued")
        self.success(self.events(host_id, run["id"], {"seq": 1, "kind": "finished", "status": "cancelled", "exit_code": None}))
        self.assertEqual(self.heartbeat(host_id)["run"]["id"], second["id"])

    def test_stop_before_package_download_returns_cancel_signal_without_source(self):
        host_id, run = self.leased()
        self.success(self.request("POST", f"/api/remote-runs/{run['id']}/stop"))
        package = self.success(self.agent(host_id, "GET", f"/api/agent/runs/{run['id']}/package"))
        self.assertEqual(package, {"stop_requested": True})
        self.assertEqual(self.host(host_id)["active_run_id"], run["id"])
        self.assertEqual(self.detail(run["id"])["status"], "stopping")
        self.success(self.events(host_id, run["id"], {"seq": 1, "kind": "finished", "status": "cancelled", "exit_code": None}))
        self.assertEqual(self.detail(run["id"])["status"], "cancelled")
        self.assertIsNone(self.host(host_id)["active_run_id"])

    def test_lost_unclaimed_offer_is_safely_requeued_and_offered_again(self):
        host_id = self.register()
        run = self.queue(host_id)
        self.heartbeat(host_id)  # Simulate the response being lost before local claim.
        stale = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
        database.execute("UPDATE agent_hosts SET last_seen_at=? WHERE id=?", (stale, host_id))
        self.assertEqual(self.detail(run["id"])["status"], "queued")
        self.assertIsNone(self.host(host_id)["active_run_id"])
        reconnected = self.heartbeat(host_id)
        self.assertEqual(reconnected["run"]["id"], run["id"])
        self.assertEqual(reconnected["host"]["active_run_id"], run["id"])

    def test_durable_local_claim_reattaches_after_offer_timeout_before_authorization(self):
        host_id = self.register()
        run = self.queue(host_id)
        self.heartbeat(host_id)  # Agent persisted the offer, but claim POST was lost.
        stale = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
        database.execute("UPDATE agent_hosts SET last_seen_at=? WHERE id=?", (stale, host_id))
        self.detail(run["id"])
        reconnected = self.heartbeat(host_id, active_run_id=run["id"])
        self.assertEqual(reconnected["run"]["id"], run["id"])
        authorized = self.success(self.agent(host_id, "POST", f"/api/agent/runs/{run['id']}/claim"))
        self.assertEqual(authorized["package_hash"], run["package_hash"])
        self.success(self.agent(host_id, "GET", f"/api/agent/runs/{run['id']}/package"))

    def test_package_requires_durable_claim_and_claim_retry_is_idempotent(self):
        host_id = self.register()
        run = self.queue(host_id)
        self.heartbeat(host_id)
        package_path = f"/api/agent/runs/{run['id']}/package"
        self.assertEqual(self.agent(host_id, "GET", package_path).status_code, 409)
        first = self.success(self.agent(host_id, "POST", f"/api/agent/runs/{run['id']}/claim"))
        retry = self.success(self.agent(host_id, "POST", f"/api/agent/runs/{run['id']}/claim"))
        self.assertEqual(first, retry)
        self.success(self.agent(host_id, "GET", package_path))

    def test_claim_retries_keep_frozen_maintenance_source(self):
        host = self.register()
        actor = database.fetch_one("SELECT id,username FROM users WHERE username='admin'")
        run = host_dispatch.create_run(host, self.task_id, str(uuid.uuid4()), actor, trigger_source="maintenance")
        self.assertEqual(self.heartbeat(host, agent_version=host_dispatch.CURRENT_AGENT_VERSION)["run"]["id"], run["id"])
        for _ in range(2):
            claim = self.success(self.agent(host, "POST", f"/api/agent/runs/{run['id']}/claim"))
            self.assertEqual(claim["trigger_source"], "maintenance")
            self.assertEqual(claim["package_hash"], run["package_hash"])

    def test_controller_never_reoffers_an_authorized_claim_to_empty_journal(self):
        host_id = self.register()
        run = self.queue(host_id)
        self.heartbeat(host_id)
        self.success(self.agent(host_id, "POST", f"/api/agent/runs/{run['id']}/claim"))
        response = self.heartbeat(host_id, active_run_id=None)
        self.assertIsNone(response["run"])
        self.assertEqual(response["host"]["state"], "uncertain")
        self.assertEqual(self.detail(run["id"])["status"], "uncertain")

    def test_late_started_event_does_not_clear_stop_request(self):
        host_id, run = self.leased()
        self.success(self.request("POST", f"/api/remote-runs/{run['id']}/stop"))
        result = self.success(self.events(host_id, run["id"], {"seq": 1, "kind": "started"}))
        self.assertTrue(result["stop_requested"])
        self.assertEqual(self.detail(run["id"])["status"], "stopping")

    def test_disconnect_and_recovery_keep_uncertain_lease_without_running_next_task(self):
        host_id, run = self.leased()
        second = self.queue(host_id)
        self.success(self.events(host_id, run["id"], {"seq": 1, "kind": "started"}))
        stale = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
        database.execute("UPDATE agent_hosts SET last_seen_at=? WHERE id=?", (stale, host_id))
        self.assertEqual(self.host(host_id)["state"], "uncertain")
        self.assertEqual(self.detail(run["id"])["status"], "uncertain")
        reconnected = self.heartbeat(host_id, active_run_id=run["id"], recovery_required=True)
        self.assertEqual(reconnected["host"]["active_run_id"], run["id"])
        self.assertEqual(reconnected["host"]["state"], "uncertain")
        self.assertEqual(self.detail(second["id"])["status"], "queued")
        self.assertNotEqual((reconnected["run"] or {}).get("id"), second["id"])
        self.success(self.events(host_id, run["id"], {"seq": 2, "kind": "finished", "status": "failed", "exit_code": 1}))
        self.assertEqual(self.heartbeat(host_id, recovery_required=False)["run"]["id"], second["id"])

    def test_migration_is_repeatable_without_losing_active_lease_or_events(self):
        host_id, run = self.leased()
        self.success(self.events(host_id, run["id"], {"seq": 1, "kind": "started"}))
        host_dispatch.init_tables()
        host_dispatch.init_tables()
        self.assertEqual(self.host(host_id)["active_run_id"], run["id"])
        self.assertEqual(self.detail(run["id"])["ack_seq"], 1)
        self.assertEqual(len(self.detail(run["id"])["events"]), 1)

    def test_artifact_upload_replay_conflict_and_authenticated_download(self):
        host_id, run = self.leased()
        path = f"/api/agent/runs/{run['id']}/artifacts/result.csv"
        content = b"name,value\nsynthetic,1\n"
        self.success(self.agent(host_id, "POST", path, raw=content))
        self.success(self.agent(host_id, "POST", path, raw=content))
        self.assertEqual(self.agent(host_id, "POST", path, raw=b"different").status_code, 409)
        artifacts = self.detail(run["id"])["artifacts"]
        self.assertEqual(len(artifacts), 1)
        artifact = artifacts[0]
        self.assertEqual((artifact["name"], artifact["size"], artifact["sha256"]),
                         ("result.csv", len(content), hashlib.sha256(content).hexdigest()))
        response = self.request("GET", artifact["download_url"])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, content)
        self.assertEqual(self.request("GET", artifact["download_url"], user=None).status_code, 401)
        self.assertEqual(self.request("GET", artifact["download_url"], user="member").status_code, 403)

    def test_artifact_write_requires_assigned_active_host_and_rejects_unsafe_names(self):
        host_id, run = self.leased()
        other_id = self.register()
        prefix = f"/api/agent/runs/{run['id']}/artifacts/"
        self.assertIn(self.agent(other_id, "POST", prefix + "result.txt", raw=b"data").status_code, (403, 404))
        for filename in ("..%5Coutside.txt", "C%3Aoutside.txt", "name%3F.txt", "%2E%2E"):
            with self.subTest(filename=filename):
                response = self.agent(host_id, "POST", prefix + filename, raw=b"data")
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["detail"], "产物文件名不安全")
        # A decoded slash creates an extra route segment, so this never reaches the handler.
        nested = self.agent(host_id, "POST", prefix + "nested%2Foutside.txt", raw=b"data")
        self.assertIn(nested.status_code, (404, 405))  # The optional frontend adds a GET catch-all.
        self.assertEqual(self.detail(run["id"])["artifacts"], [])
        self.success(self.events(host_id, run["id"], {"seq": 1, "kind": "finished", "status": "succeeded", "exit_code": 0}))
        self.assertIn(self.agent(host_id, "POST", prefix + "late.txt", raw=b"data").status_code, (403, 409))

    def test_unicode_artifact_paths_are_signed_and_downloadable(self):
        host_id, run = self.leased()
        content = "姓名,数值\n合成数据,1\n".encode("utf-8")
        self.success(self.agent(host_id, "POST", f"/api/agent/runs/{run['id']}/artifacts/中文结果.csv", raw=content))
        artifact = self.detail(run["id"])["artifacts"][0]
        self.assertEqual(artifact["name"], "中文结果.csv")
        response = self.request("GET", artifact["download_url"])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, content)

    def test_artifact_signature_distinguishes_hash_from_literal_percent_escape(self):
        host_id, run = self.leased()
        prefix = f"/api/agent/runs/{run['id']}/artifacts/"
        names = ("报表 #1.csv", "报表 %231.csv")
        paths = [prefix + quote(name, safe="") for name in names]
        content = b"synthetic"
        # A signature for the literal percent sequence must not authenticate the other name.
        headers = self.signed_headers(host_id, "POST", paths[1], content)
        response = self.request("POST", paths[0], raw=content, headers=headers, user=None, origin=False)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.detail(run["id"])["artifacts"], [])

        for path in paths:
            self.success(self.agent(host_id, "POST", path, raw=content))
        artifacts = self.detail(run["id"])["artifacts"]
        self.assertCountEqual([item["name"] for item in artifacts], names)
        for item in artifacts:
            download = self.request("GET", item["download_url"])
            self.assertEqual(download.status_code, 200)
            self.assertEqual(download.content, content)

    def test_unicode_case_colliding_artifact_names_cannot_overwrite_windows_file(self):
        host_id, run = self.leased()
        prefix = f"/api/agent/runs/{run['id']}/artifacts/"
        self.success(self.agent(host_id, "POST", prefix + "Évidence.txt", raw=b"original evidence"))
        self.assertEqual(self.agent(host_id, "POST", prefix + "évidence.txt", raw=b"changed evidence").status_code, 409)
        artifact = self.detail(run["id"])["artifacts"][0]
        response = self.request("GET", artifact["download_url"])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"original evidence")

    def test_artifact_upload_rejects_oversized_body(self):
        host_id, run = self.leased()
        response = self.agent(host_id, "POST", f"/api/agent/runs/{run['id']}/artifacts/large.bin", raw=b"x" * (16 * 1024 * 1024 + 1))
        self.assertEqual(response.status_code, 413)
        self.assertEqual(self.detail(run["id"])["artifacts"], [])

    def test_member_cannot_stop_or_read_remote_run_details(self):
        host_id, run = self.leased()
        for method, path in (("GET", f"/api/remote-runs/{run['id']}"),
                             ("POST", f"/api/remote-runs/{run['id']}/stop")):
            self.assertEqual(self.request(method, path, user="member").status_code, 403)
        self.assertEqual(self.detail(run["id"])["status"], "preparing")

    def failed_remote_job(self):
        host_id, run = self.leased()
        self.success(self.events(host_id, run["id"],
            {"seq": 1, "kind": "finished", "status": "failed", "exit_code": 1, "text": "synthetic failure"}))
        return database.fetch_one("SELECT * FROM remote_maintenance_jobs WHERE remote_run_id=?", (run["id"],))

    def test_unknown_remote_usage_keeps_reservation_for_timeout_exception_and_bad_usage(self):
        for response in (TimeoutError("unknown response"), RuntimeError("connection lost"),
                         {"usage": {}}, {"usage": None}, {"usage": {"prompt_tokens": True, "completion_tokens": 0}}):
            with self.subTest(response=response):
                job = self.failed_remote_job()
                kwargs = {"side_effect": response} if isinstance(response, Exception) else {"return_value": response}
                with patch.object(maintenance, "settings", return_value={"unlimited": True}), \
                     patch.object(remote_maintenance.ai_settings, "model_request", **kwargs):
                    asyncio.run(remote_maintenance.generate_next())
                final = database.fetch_one("SELECT * FROM remote_maintenance_jobs WHERE id=?", (job["id"],))
                self.assertEqual(final["status"], "failed")
                self.assertEqual(final["calls"], 1)
                self.assertEqual(final["reserved_tokens"], json.loads(job["model_config"])["max_tokens"])
                self.assertEqual(final["input_tokens"] + final["output_tokens"], 0)

    def test_remote_service_cancellation_and_restart_keep_unknown_reservation(self):
        job = self.failed_remote_job()
        with patch.object(remote_maintenance.ai_settings, "model_request", side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(remote_maintenance.generate_next())
        final = database.fetch_one("SELECT * FROM remote_maintenance_jobs WHERE id=?", (job["id"],))
        self.assertEqual(final["status"], "interrupted"); self.assertGreater(final["reserved_tokens"], 0)
        database.execute("UPDATE remote_maintenance_jobs SET status='generating' WHERE id=?", (job["id"],))
        with database.transaction() as conn:
            remote_maintenance.init_tables(conn)
        restarted = database.fetch_one("SELECT * FROM remote_maintenance_jobs WHERE id=?", (job["id"],))
        self.assertEqual(restarted["reserved_tokens"], final["reserved_tokens"])
        self.assertEqual(restarted["status"], "interrupted")

    def test_before_model_failure_releases_reservation_without_calling_provider(self):
        job = self.failed_remote_job()
        with patch.object(remote_maintenance, "_failure_context", side_effect=InterruptedError("changed version")), \
             patch.object(remote_maintenance.ai_settings, "model_request") as model:
            asyncio.run(remote_maintenance.generate_next())
        model.assert_not_called()
        final = database.fetch_one("SELECT * FROM remote_maintenance_jobs WHERE id=?", (job["id"],))
        self.assertEqual((final["calls"], final["reserved_tokens"], final["status"]), (0, 0, "cancelled"))

    def test_confirmed_remote_usage_settles_even_if_tool_response_is_invalid(self):
        for message in ({"content": "advice"}, {"tool_calls": [{"function": {"name": "bad", "arguments": "{}"}}]}):
            job = self.failed_remote_job()
            reply = {"usage": {"prompt_tokens": 11, "completion_tokens": 9}, "choices": [{"message": message}]}
            with patch.object(remote_maintenance.ai_settings, "model_request", return_value=reply):
                asyncio.run(remote_maintenance.generate_next())
            final = database.fetch_one("SELECT * FROM remote_maintenance_jobs WHERE id=?", (job["id"],))
            self.assertEqual((final["input_tokens"], final["output_tokens"], final["reserved_tokens"]), (11, 9, 0))

    def test_unknown_usage_blocks_next_job_until_rolling_budget_expires(self):
        first = self.failed_remote_job()
        with patch.object(remote_maintenance.ai_settings, "model_request", side_effect=TimeoutError("unknown")):
            asyncio.run(remote_maintenance.generate_next())
        second = self.failed_remote_job()
        limits = {"unlimited": False, "daily_seconds": 999999, "daily_tokens": json.loads(first["model_config"])["max_tokens"]}
        with patch.object(maintenance, "settings", return_value=limits), \
             patch.object(remote_maintenance.ai_settings, "model_request") as model:
            asyncio.run(remote_maintenance.generate_next())
        model.assert_not_called()
        self.assertEqual(database.fetch_one("SELECT status FROM remote_maintenance_jobs WHERE id=?", (second["id"],))["status"], "budget")
        database.execute("UPDATE remote_maintenance_jobs SET started_at=? WHERE id=?",
                         ((datetime.now(timezone.utc)-timedelta(hours=25)).isoformat(), first["id"]))
        third = self.failed_remote_job()
        reply = {"usage": {"prompt_tokens": 0, "completion_tokens": 0}, "choices": [{"message": {"content": "advice"}}]}
        with patch.object(maintenance, "settings", return_value=limits), patch.object(remote_maintenance.ai_settings, "model_request", return_value=reply) as model:
            asyncio.run(remote_maintenance.generate_next())
        model.assert_called_once()
        self.assertEqual(database.fetch_one("SELECT status FROM remote_maintenance_jobs WHERE id=?", (third["id"],))["status"], "review")

    def test_remote_failure_candidate_requires_admin_confirmation_before_rerun(self):
        host_id, run = self.leased()
        original_version = run["code_version_id"]
        self.success(self.events(
            host_id, run["id"],
            {"seq": 1, "kind": "stderr", "text": "ValueError: synthetic failure"},
            {"seq": 2, "kind": "finished", "status": "failed", "exit_code": 1,
             "text": "ValueError: synthetic failure"},
        ))
        pending = self.detail(run["id"])["maintenance"]
        self.assertEqual(pending["status"], "pending")
        self.assertEqual(database.fetch_one("SELECT COUNT(*) AS count FROM remote_runs")["count"], 1)
        self.assertEqual(
            database.fetch_one("SELECT active_version_id FROM maintenance_policies WHERE task_id=?", (self.task_id,))["active_version_id"],
            original_version,
        )

        repaired_source = "print('synthetic repair candidate')\n"
        reply = {
            "usage": {"prompt_tokens": 30, "completion_tokens": 20},
            "choices": [{"message": {"tool_calls": [{"function": {
                "name": "submit_fix",
                "arguments": json.dumps({
                    "source": repaired_source,
                    "explanation": "修正合成异常，保留原任务行为；尚未试跑。",
                }, ensure_ascii=False),
            }}]}}],
        }
        with patch.object(remote_maintenance.ai_settings, "model_request", return_value=reply):
            self.assertTrue(asyncio.run(remote_maintenance.generate_next()))

        candidate = self.detail(run["id"])["maintenance"]
        self.assertEqual(candidate["status"], "candidate")
        self.assertEqual(candidate["sequence"], 2)
        self.assertIsNotNone(candidate["update_id"])
        self.assertEqual(database.fetch_one("SELECT COUNT(*) AS count FROM remote_runs")["count"], 1)
        self.assertEqual(
            database.fetch_one("SELECT active_version_id FROM maintenance_policies WHERE task_id=?", (self.task_id,))["active_version_id"],
            original_version,
        )

        activated = self.success(self.request(
            "POST", f"/api/task-versions/updates/{candidate['update_id']}/activate"
        ))
        self.assertEqual(activated["version"], 2)
        self.assertIsInstance(activated["remote_run_id"], int)
        rerun = self.detail(activated["remote_run_id"])
        self.assertEqual((rerun["host_id"], rerun["task_id"], rerun["version_sequence"]),
                         (host_id, self.task_id, 2))
        self.assertEqual(rerun["controller_url"], "http://testserver")
        self.assertEqual(rerun["status"], "queued")
        self.assertEqual(database.fetch_one(
            "SELECT source FROM task_code_versions WHERE id=?", (rerun["code_version_id"],)
        )["source"], repaired_source)
        completed = self.detail(run["id"])["maintenance"]
        self.assertEqual(completed["status"], "activated")
        self.assertEqual(completed["rerun_remote_run_id"], rerun["id"])

    def test_remote_maintenance_can_return_advice_without_creating_or_running_code(self):
        host_id, run = self.leased()
        self.success(self.events(
            host_id, run["id"],
            {"seq": 1, "kind": "finished", "status": "timed_out", "exit_code": None,
             "text": "外部桌面软件未响应，现有证据不足"},
        ))
        reply = {
            "usage": {"prompt_tokens": 12, "completion_tokens": 8},
            "choices": [{"message": {"content": "需要管理员先确认目标电脑上的桌面软件状态。"}}],
        }
        with patch.object(remote_maintenance.ai_settings, "model_request", return_value=reply):
            self.assertTrue(asyncio.run(remote_maintenance.generate_next()))
        result = self.detail(run["id"])["maintenance"]
        self.assertEqual(result["status"], "review")
        self.assertIn("桌面软件", result["note"])
        self.assertIsNone(result["candidate_version_id"])
        self.assertEqual(database.fetch_one("SELECT COUNT(*) AS count FROM remote_runs")["count"], 1)
        self.assertEqual(database.fetch_one(
            "SELECT COUNT(*) AS count FROM task_code_versions WHERE task_id=?", (self.task_id,)
        )["count"], 1)

    def test_remote_candidate_activation_rolls_back_when_original_host_is_revoked(self):
        host_id, run = self.leased()
        self.success(self.events(
            host_id, run["id"],
            {"seq": 1, "kind": "finished", "status": "failed", "exit_code": 1, "text": "boom"},
        ))
        reply = {
            "usage": {"prompt_tokens": 10, "completion_tokens": 10},
            "choices": [{"message": {"tool_calls": [{"function": {
                "name": "submit_fix",
                "arguments": json.dumps({
                    "source": "print('candidate for revoked host')\n",
                    "explanation": "修正合成失败；尚未试跑。",
                }, ensure_ascii=False),
            }}]}}],
        }
        with patch.object(remote_maintenance.ai_settings, "model_request", return_value=reply):
            asyncio.run(remote_maintenance.generate_next())
        candidate = self.detail(run["id"])["maintenance"]
        original_version = run["code_version_id"]
        self.success(self.request("POST", f"/api/hosts/{host_id}/revoke"))
        response = self.request("POST", f"/api/task-versions/updates/{candidate['update_id']}/activate")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(database.fetch_one(
            "SELECT active_version_id FROM maintenance_policies WHERE task_id=?", (self.task_id,)
        )["active_version_id"], original_version)
        self.assertEqual(database.fetch_one(
            "SELECT status FROM task_version_updates WHERE id=?", (candidate["update_id"],)
        )["status"], "candidate")
        self.assertEqual(database.fetch_one(
            "SELECT status FROM remote_maintenance_jobs WHERE remote_run_id=?", (run["id"],)
        )["status"], "candidate")
        self.assertEqual(database.fetch_one("SELECT COUNT(*) AS count FROM remote_runs")["count"], 1)

    def test_scheduled_dispatch_freezes_one_remote_occurrence_and_is_idempotent(self):
        host_id = self.register(enabled=False)
        scheduled_for = "2026-09-21T01:00:00+00:00"
        database.execute(
            """UPDATE tasks SET target_host_id=?,trigger_type='daily',
               trigger_config='{"time":"09:00"}',last_triggered_at=? WHERE id=?""",
            (host_id, scheduled_for, self.task_id),
        )
        with patch.object(host_dispatch, "SERVER_URL", "http://192.168.1.50:9356"):
            first = host_dispatch.dispatch_scheduled_task(self.task_id)
            second = host_dispatch.dispatch_scheduled_task(self.task_id)
        self.assertEqual(first, second)
        self.assertEqual(database.fetch_one("SELECT COUNT(*) AS count FROM executions")["count"], 0)
        run = database.fetch_one("SELECT * FROM remote_runs WHERE id=?", (first,))
        self.assertEqual(run["host_id"], host_id)
        self.assertEqual(run["trigger_source"], "schedule")
        self.assertEqual(run["scheduled_for"], scheduled_for)
        self.assertEqual(run["controller_url"], "http://192.168.1.50:9356")
        self.assertEqual(run["status"], "queued")
        self.assertIsNotNone(run["code_version_id"])

    def test_monthly_http_preview_and_scheduler_dispatch_only_to_assigned_agent(self):
        self.check_monthly_agent_schedule(31, '2027-03-31T01:00:00+00:00')

    def test_month_end_http_preview_and_scheduler_dispatch_only_to_assigned_agent(self):
        self.check_monthly_agent_schedule('last', '2027-02-28T01:00:00+00:00')

    def check_monthly_agent_schedule(self, day, expected_next):
        from app import scheduling
        from app.services import runtime
        host_id = self.register(enabled=False)
        # A new Agent task prepares its business environment on that Agent.
        database.execute('UPDATE tasks SET first_environment_ready=0 WHERE id=?', (self.task_id,))
        saved = self.success(self.request('PATCH', f'/api/tasks/{self.task_id}', {
            'target_host_id': host_id, 'trigger_type': 'monthly',
            'trigger_config': {'day': day, 'time': '09:00'},
        }))
        self.assertEqual(saved['trigger_type'], 'monthly')
        self.assertEqual(saved['trigger_config'], {'day':day,'time':'09:00'})
        preview = self.success(self.request('POST', '/api/schedules/preview-plan', {
            'trigger_type':'monthly', 'trigger_config':{'day':day,'time':'09:00'},
            'after':'2027-01-31T01:00:00+00:00',
        }))
        self.assertEqual(preview['times'][0], expected_next)
        self.assertEqual(len(preview['times']), 5)
        invalid = self.request('PATCH', f'/api/tasks/{self.task_id}', {
            'trigger_type':'monthly','trigger_config':{'day':0,'time':'09:00'},
        })
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(database.fetch_one('SELECT version FROM tasks WHERE id=?',(self.task_id,))['version'], saved['version'])
        database.execute('UPDATE tasks SET next_run_at=? WHERE id=?', ('2027-01-31T01:00:00+00:00',self.task_id))
        for now in ('2027-01-31T01:00:01+00:00', '2027-01-31T01:00:02+00:00'):
            with patch.object(scheduling, 'utc_now', return_value=now), patch.object(scheduling.asyncio, 'sleep', new=AsyncMock(side_effect=asyncio.CancelledError)):
                with self.assertRaises(asyncio.CancelledError):
                    asyncio.run(scheduling.scheduler_loop(runtime._dispatch_scheduled_task))
        runs = database.fetch_all('SELECT * FROM remote_runs')
        self.assertEqual(len(runs), 1)
        self.assertEqual((runs[0]['host_id'],runs[0]['scheduled_for'],runs[0]['trigger_source']),
                         (host_id,'2027-01-31T01:00:00+00:00','schedule'))
        self.assertEqual(database.fetch_one('SELECT COUNT(*) AS n FROM executions')['n'], 0)
        self.assertEqual(database.fetch_one('SELECT next_run_at FROM tasks WHERE id=?',(self.task_id,))['next_run_at'], expected_next)

    def test_task_center_manual_run_stays_on_bound_offline_host_and_retries_once(self):
        host_id = self.register(enabled=False)
        database.execute("UPDATE tasks SET target_host_id=? WHERE id=?", (host_id, self.task_id))
        request_id = "task-manual-" + uuid.uuid4().hex
        url = f"/api/tasks/{self.task_id}/run"
        first = self.success(self.request("POST", url, {"request_id": request_id}))
        self.assertEqual(first["run_type"], "remote")
        self.assertEqual(first["target_host_id"], host_id)
        self.assertEqual(first["status"], "queued")
        self.assertTrue(first["waiting_reason"])
        self.assertEqual(database.fetch_one("SELECT COUNT(*) AS count FROM executions")["count"], 0)
        again = self.success(self.request("POST", url, {"request_id": request_id}))
        self.assertEqual(again["remote_run_id"], first["remote_run_id"])
        queued = self.success(self.request("GET", "/api/tasks"))
        self.assertEqual(queued[0]["active_remote_run_id"], first["remote_run_id"])
        member = self.success(self.request("GET", "/api/tasks", user="member"))
        self.assertNotIn("active_remote_run_id", member[0])
        duplicate = self.request("POST", url, {"request_id": "another-" + uuid.uuid4().hex})
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(database.fetch_one("SELECT COUNT(*) AS count FROM remote_runs")["count"], 1)
        database.execute("UPDATE tasks SET target_host_id=NULL WHERE id=?", (self.task_id,))
        retried = self.success(self.request("POST", url, {"request_id": request_id}))
        self.assertEqual(retried["remote_run_id"], first["remote_run_id"])
        self.assertEqual(database.fetch_one("SELECT COUNT(*) AS count FROM executions")["count"], 0)

    def test_task_center_remote_run_rejects_member_and_revoked_host_without_local_fallback(self):
        host_id = self.register(enabled=False)
        database.execute("UPDATE tasks SET target_host_id=? WHERE id=?", (host_id, self.task_id))
        url = f"/api/tasks/{self.task_id}/run"
        self.assertEqual(self.request("POST", url, user="member").status_code, 403)
        self.success(self.request("POST", f"/api/hosts/{host_id}/revoke"))
        # Revocation disables scheduled tasks; re-enable only in this synthetic test
        # to verify the manual endpoint rejects the revoked target itself.
        database.execute("UPDATE tasks SET enabled=1 WHERE id=?", (self.task_id,))
        self.assertEqual(self.request("POST", url).status_code, 409)
        self.assertEqual(database.fetch_one("SELECT COUNT(*) AS count FROM executions")["count"], 0)
        self.assertEqual(database.fetch_one("SELECT COUNT(*) AS count FROM remote_runs")["count"], 0)

    def test_manual_local_queue_guard_rejects_bound_remote_task(self):
        from app.services.execution_queue import _enqueue_task_sync
        host_id = self.register(enabled=False)
        database.execute("UPDATE tasks SET target_host_id=? WHERE id=?", (host_id, self.task_id))
        with self.assertRaisesRegex(Exception, "不能在主控本机运行"):
            _enqueue_task_sync(self.task_id, "manual", 1)
        self.assertEqual(database.fetch_one("SELECT COUNT(*) AS count FROM executions")["count"], 0)

    def test_task_center_unbound_task_keeps_local_route(self):
        with patch.object(tasks_api, "_enqueue_task", new_callable=AsyncMock, return_value=42) as enqueue:
            result = self.success(self.request("POST", f"/api/tasks/{self.task_id}/run"))
        self.assertEqual(result["run_type"], "local")
        self.assertEqual(result["execution_id"], 42)
        self.assertIsNone(result["target_host_id"])
        enqueue.assert_awaited_once_with(self.task_id, "manual", unittest.mock.ANY)

    def test_revoking_target_host_disables_future_schedule_and_cancels_queued_run(self):
        host_id = self.register()
        database.execute(
            """UPDATE tasks SET target_host_id=?,trigger_type='daily',
               trigger_config='{"time":"09:00"}',next_run_at='2026-09-22T01:00:00+00:00'
               WHERE id=?""",
            (host_id, self.task_id),
        )
        run_id = host_dispatch.dispatch_scheduled_task(self.task_id)
        self.success(self.request("POST", f"/api/hosts/{host_id}/revoke"))
        task = database.fetch_one("SELECT enabled,next_run_at,target_host_id FROM tasks WHERE id=?", (self.task_id,))
        self.assertEqual(task, {"enabled": 0, "next_run_at": None, "target_host_id": host_id})
        run = database.fetch_one("SELECT status,error FROM remote_runs WHERE id=?", (run_id,))
        self.assertEqual(run["status"], "cancelled")
        self.assertIn("撤销", run["error"])


@unittest.skipUnless(os.name == "nt", "Windows PowerShell required")
class ControllerDistributionTests(unittest.TestCase):
    """Exercise the actual PowerShell entry points in disposable, synthetic repositories."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="sf-share-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / "SpiderFly"
        self.scripts = self.project / "scripts"
        self.scripts.mkdir(parents=True)
        for name in ("setup-controller.ps1", "build-share-bundle.ps1"):
            shutil.copyfile(Path(__file__).resolve().parents[2] / "scripts" / name, self.scripts / name)
        main_diagram = Path(__file__).resolve().parents[2] / "00_新手上手流程图.png"
        if main_diagram.is_file():
            shutil.copyfile(main_diagram, self.project / main_diagram.name)
        bundle_assets = Path(__file__).resolve().parents[2] / "scripts" / "share_bundle"
        if bundle_assets.is_dir():
            shutil.copytree(bundle_assets, self.scripts / "share_bundle")
        self.output = self.root / "分享 目录"
        self.vault = self.root / "Obsidian"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("SPIDERFLY_", "GIT_"))}
        self.env.update(TEMP=str(self.root), TMP=str(self.root), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

    def powershell(self, script, *args, fail=False):
        result = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-STA", "-File",
                                 self.scripts / script, *args], cwd=self.root, env=self.env, capture_output=True,
                                creationflags=subprocess.CREATE_NO_WINDOW, timeout=30)
        self.assertEqual(result.returncode != 0, fail, (result.stdout, result.stderr))
        return result

    def commit(self, repo):
        for args in (["init", "-q"], ["add", "-f", "."], ["-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                                                        "commit", "-qm", "fixture"]):
            subprocess.run(["git", *args], cwd=repo, env=self.env, check=True, capture_output=True)

    def test_share_bundle_uses_commits_and_keeps_workspace_clean(self):
        self.commit(self.project)
        (self.project / ".env").touch()
        self.vault.mkdir()
        guide = self.vault / "知识库.md"
        guide.write_text("committed", encoding="utf-8")
        self.commit(self.vault)
        guide.write_text("private draft", encoding="utf-8")
        self.powershell("build-share-bundle.ps1", "-OutputDir", self.output, "-Zip")
        bundle = self.output / "自动化工具箱"
        self.assertTrue((bundle / "开始使用.md").is_file())
        self.assertTrue((bundle / "00_新手上手流程图.png").is_file())
        self.assertFalse((bundle / "新手上手指南.html").exists())
        self.assertIn("万能指令", (bundle / "开始使用.md").read_text(encoding="utf-8"))
        self.assertEqual((bundle / "Obsidian" / guide.name).read_text(encoding="utf-8"), "committed")
        self.assertTrue((bundle / "SpiderFly/scripts/setup-controller.ps1").is_file())
        self.assertIn("$port.Text = '8383'", (bundle / "SpiderFly/scripts/setup-controller.ps1").read_text(encoding="utf-8"))
        self.assertFalse((bundle / "SpiderFly/.env").exists())
        workspace = bundle / "Workspace"
        self.assertTrue(workspace.is_dir())
        self.assertEqual(list(workspace.iterdir()), [])
        with zipfile.ZipFile(bundle.with_suffix(".zip")) as archive:
            self.assertIn("自动化工具箱/Workspace/", archive.namelist())
            self.assertIn("自动化工具箱/开始使用.md", archive.namelist())
            self.assertIn("自动化工具箱/00_新手上手流程图.png", archive.namelist())
            self.assertNotIn("自动化工具箱/新手上手指南.html", archive.namelist())

    def test_share_bundle_filters_unversioned_vault_and_blocks_committed_private_files(self):
        self.commit(self.project)
        for name in (".env", ".env.before-setup-1", "data/db", ".venv/a", "node_modules/a", "a.dpapi",
                     "本机凭据/a", "a.credential.xml", "nested/.git/config", "guide.md"):
            path = self.vault / "知识库" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        self.powershell("build-share-bundle.ps1", "-OutputDir", self.output, "-ObsidianPath", self.vault)
        copied = self.output / "自动化工具箱/Obsidian/知识库"
        self.assertEqual([p for p in copied.rglob("*") if p.is_file()], [copied / "guide.md"])
        self.assertFalse((copied / "nested/.git").exists())
        (self.project / ".env.before-setup-test").touch()
        self.commit(self.project)
        blocked = self.root / "blocked"
        failure = self.powershell("build-share-bundle.ps1", "-OutputDir", blocked, "-Zip", fail=True)
        self.assertIn(b".env.before-setup-test", failure.stderr)
        self.assertFalse(list(blocked.iterdir()))
        self.powershell("build-share-bundle.ps1", "-Commit", "HEAD~1", "-OutputDir", blocked)
        self.assertTrue((blocked / "自动化工具箱").is_dir())
        self.powershell("build-share-bundle.ps1", "-OutputDir", self.project / "bundle", fail=True)
        self.assertFalse((self.project / "bundle").exists())
        self.powershell("build-share-bundle.ps1", "-Commit", "HEAD~1", "-OutputDir", str(self.project) + os.sep, fail=True)
        self.assertFalse((self.project / "自动化工具箱").exists())

    def test_wizard_defaults_only_when_both_t3_keys_absent(self):
        # Replace only the modal entry point. Never launch a service or configure the firewall.
        script = self.scripts / "setup-controller.ps1"
        probe = r"""
Set-Variable HOME $projectRoot -Force
$env:PATH = $projectRoot
$env:APPDATA = $projectRoot
$env:T3CODE_CLI_PATH = ''
$before = Get-OptionalChecks
$env:T3CODE_CLI_PATH = Join-Path $projectRoot 'test.cmd'
[IO.File]::WriteAllText($env:T3CODE_CLI_PATH, 'exit 1')
[IO.File]::WriteAllText((Join-Path $projectRoot 'lark-cli.exe'), '')
[void][IO.Directory]::CreateDirectory((Join-Path (Split-Path $projectRoot) 'Workspace'))
$after = Get-OptionalChecks
$results = foreach ($line in @('', '# SPIDERFLY_T3_ENVIRONMENT_ID=old', 'SPIDERFLY_T3_ENVIRONMENT_ID=',
        'SPIDERFLY_T3_ENVIRONMENT_ID = other', ' SPIDERFLY_T3_REMOTE_HOST = ', 'SPIDERFLY_T3_REMOTE_HOST=电脑甲')) {
    if ($line) { [IO.File]::WriteAllLines($envPath, @($line), [Text.UTF8Encoding]::new($false)) }
    Set-EnvValues @{ SPIDERFLY_PORT = 8000 }
    Set-EnvValues @{ SPIDERFLY_PORT = 8001 }
    @{line=$line; saved=[IO.File]::ReadAllLines($envPath)}
}
[IO.File]::WriteAllText((Join-Path $projectRoot 'checks.json'), (@{before=$before;after=$after;results=$results;
    python=$pythonState.Text} | ConvertTo-Json -Depth 5))
"""
        original = script.read_text(encoding="utf-8-sig")
        self.assertIn("[void]$form.ShowDialog()", original)
        script.write_text(original.replace("[void]$form.ShowDialog()", probe), encoding="utf-8-sig")
        self.powershell(script.name)
        checks = json.loads((self.project / "checks.json").read_text(encoding="utf-8"))
        self.assertIn("Python 3.12", checks["python"])
        self.assertIn("普通任务可照常使用", checks["before"][0])
        self.assertIn("同级", checks["before"][1])
        self.assertIn("未安装（可选，已跳过）", checks["before"][2])
        self.assertEqual(sum("已就绪" in line for line in checks["after"]), 3)
        for index, case in enumerate(checks["results"]):
            expected = [case["line"]] if case["line"] else []
            if index < 2:
                expected.append("SPIDERFLY_T3_ENVIRONMENT_ID=local")
            self.assertEqual(case["saved"], expected + ["SPIDERFLY_PORT=8001"])


if __name__ == "__main__":
    unittest.main()
