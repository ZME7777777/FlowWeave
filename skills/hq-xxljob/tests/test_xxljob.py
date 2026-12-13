#!/usr/bin/env python3
"""Offline contract tests for the credential-ephemeral XXL-JOB CLI."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


CLI = Path(__file__).parents[1] / "scripts" / "xxljob.py"


class AdminHandler(BaseHTTPRequestHandler):
    requests: list[dict[str, object]] = []

    def log_message(self, _format: str, *_args: object) -> None:
        pass

    def response(self, payload: dict[str, object]) -> None:
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def record(self, body: bytes = b"") -> tuple[str, dict[str, list[str]]]:
        parsed = urlsplit(self.path)
        self.requests.append({
            "method": self.command, "path": parsed.path, "query": parse_qs(parsed.query),
            "body": body.decode(), "headers": dict(self.headers),
        })
        return parsed.path, parse_qs(parsed.query)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        path, _ = self.record(self.rfile.read(length))
        if path == "/login":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Set-Cookie", "XXL_JOB_LOGIN_IDENTITY=offline-test; HttpOnly")
            self.end_headers()
            self.wfile.write(b'{"code":200}')
            return
        self.response({"code": 200, "content": "accepted"})

    def do_GET(self) -> None:
        path, _ = self.record()
        if path == "/jobinfo/pageList" and "offline-test" not in self.headers.get("Cookie", ""):
            self.response({"code": 500, "msg": "missing login cookie"})
            return
        self.response({"recordsTotal": 1, "recordsFiltered": 1, "data": [{"id": 17, "jobDesc": "offline fixture"}]})


class XxlJobCliTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), AdminHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.thread.join()
        cls.server.server_close()

    def setUp(self) -> None:
        AdminHandler.requests.clear()

    def run_cli(
        self, *arguments: str, input_text: str = "test-password\n", environment: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        target_args = ["--base-url", self.base_url]
        return subprocess.run(
            [sys.executable, str(CLI), *target_args, *arguments],
            input=input_text, text=True, capture_output=True, check=False,
            env=environment,
        )

    def test_legacy_list_logs_in_then_uses_get_query_and_cookie(self) -> None:
        completed = self.run_cli("--username", "offline", "--password-stdin", "jobs", "list", "--group-id", "42", "--status", "1")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual([item["path"] for item in AdminHandler.requests], ["/login", "/jobinfo/pageList"])
        query = AdminHandler.requests[1]["query"]
        self.assertEqual(AdminHandler.requests[1]["method"], "GET")
        self.assertEqual(query["jobGroup"], ["42"])
        self.assertEqual(query["triggerStatus"], ["1"])
        self.assertIn("offline-test", AdminHandler.requests[1]["headers"].get("Cookie", ""))

    def test_legacy_list_accepts_flowweave_injected_credential_variable_names(self) -> None:
        environment = {
            **os.environ,
            "FLOWWEAVE_AUTH_TEST_USERNAME": "runtime-user",
            "FLOWWEAVE_AUTH_TEST_PASSWORD": "runtime-password",
        }
        completed = self.run_cli(
            "--username-env", "FLOWWEAVE_AUTH_TEST_USERNAME",
            "--password-env", "FLOWWEAVE_AUTH_TEST_PASSWORD",
            "groups", "list", environment=environment,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(AdminHandler.requests[0]["path"], "/login")
        self.assertNotIn("runtime-password", completed.stderr + completed.stdout)

    def test_base_url_is_required_before_network_access(self) -> None:
        completed = subprocess.run(
            [sys.executable, str(CLI), "--username", "offline", "groups", "list"],
            input="test-password\n", text=True, capture_output=True, check=False,
        )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("--base-url", completed.stderr)
        self.assertEqual(AdminHandler.requests, [])

    def test_write_without_confirmation_never_logs_in_or_calls_admin(self) -> None:
        completed = self.run_cli("--username", "offline", "--password-stdin", "job", "trigger", "--id", "17")
        self.assertEqual(completed.returncode, 2)
        self.assertIn("--confirm", completed.stderr)
        self.assertEqual(AdminHandler.requests, [])

    def test_legacy_add_uses_logged_in_management_session(self) -> None:
        payload = self._temporary_json({
            "jobGroup": 42, "jobDesc": "offline task", "author": "offline",
            "scheduleConf": "0 0 * * * ?", "executorHandler": "offlineHandler",
            "timezone": "Asia/Shanghai",
        })
        completed = self.run_cli(
            "--username", "offline", "--password-stdin", "job", "add",
            "--data-file", str(payload), "--confirm",
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual([item["path"] for item in AdminHandler.requests], ["/login", "/jobinfo/add"])
        form = parse_qs(AdminHandler.requests[1]["body"])
        self.assertEqual(form["executorHandler"], ["offlineHandler"])
        self.assertEqual(form["jobCron"], ["0 0 * * * ?"])
        self.assertNotIn("scheduleConf", form)
        self.assertEqual(form["executorTimeout"], ["0"])
        self.assertEqual(form["executorFailRetryCount"], ["0"])
        self.assertEqual(form["executorRouteStrategy"], ["FIRST"])
        self.assertEqual(form["glueType"], ["BEAN"])
        self.assertNotIn("timezone", form)

    def test_legacy_cron_aliases_are_normalized_to_job_cron(self) -> None:
        from importlib.util import module_from_spec, spec_from_file_location

        spec = spec_from_file_location("xxljob_module", CLI)
        module = module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(module)
        self.assertEqual(module.legacy_job_form({"scheduleConf": "0 20 9 ? * MON-FRI"})["jobCron"], "0 20 9 ? * MON-FRI")
        self.assertEqual(module.legacy_job_form({"cronExpression": "0 20 9 ? * MON-FRI"})["jobCron"], "0 20 9 ? * MON-FRI")
        with self.assertRaises(module.XxlJobError):
            module.legacy_job_form({
                "scheduleConf": "0 20 9 ? * MON-FRI", "jobCron": "0 0 9 ? * MON-FRI",
            })

    def test_legacy_add_requires_user_confirmed_description_and_author(self) -> None:
        payload = self._temporary_json({
            "jobGroup": 42, "scheduleConf": "0 0 * * * ?", "executorHandler": "offlineHandler",
        })
        completed = self.run_cli(
            "--username", "offline", "--password-stdin", "job", "add",
            "--data-file", str(payload), "--confirm",
        )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("jobDesc, author", completed.stderr)
        self.assertEqual([item["path"] for item in AdminHandler.requests], ["/login"])

    def test_legacy_update_requires_id_inside_payload(self) -> None:
        payload = self._temporary_json({"jobDesc": "offline task"})
        completed = self.run_cli(
            "--username", "offline", "--password-stdin", "job", "update",
            "--data-file", str(payload), "--confirm",
        )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("必须包含 id", completed.stderr)
        self.assertEqual([item["path"] for item in AdminHandler.requests], ["/login"])

    def _temporary_json(self, payload: dict[str, object]) -> Path:
        import tempfile
        handle = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".json", delete=False)
        self.addCleanup(lambda: Path(handle.name).unlink(missing_ok=True))
        json.dump(payload, handle)
        handle.close()
        return Path(handle.name)

    def test_api_trigger_uses_official_json_and_headers(self) -> None:
        completed = self.run_cli(
            "--mode", "api", "--app-name", "offline-executor", "--access-token-stdin",
            "job", "trigger", "--id", "17", "--executor-param", "dry-run", "--confirm",
            input_text="offline-token\n",
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(len(AdminHandler.requests), 1)
        request = AdminHandler.requests[0]
        self.assertEqual(request["path"], "/api/triggerJob")
        self.assertEqual(request["headers"].get("Xxl-Job-Access-Token"), "offline-token")
        self.assertEqual(request["headers"].get("Xxl-Job-Appname"), "offline-executor")
        self.assertEqual(json.loads(request["body"]), {
            "id": 17, "executorParam": "dry-run", "addressList": "",
        })

    def test_api_trigger_accepts_flowweave_injected_token_variable_name(self) -> None:
        completed = self.run_cli(
            "--mode", "api", "--app-name", "offline-executor",
            "--access-token-env", "FLOWWEAVE_AUTH_TEST_TOKEN",
            "job", "start", "--id", "17", "--confirm",
            input_text="", environment={**os.environ, "FLOWWEAVE_AUTH_TEST_TOKEN": "runtime-token"},
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(AdminHandler.requests[0]["headers"].get("Xxl-Job-Access-Token"), "runtime-token")
        self.assertNotIn("runtime-token", completed.stderr + completed.stdout)


if __name__ == "__main__":
    unittest.main()
