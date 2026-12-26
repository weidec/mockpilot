from __future__ import annotations

import json
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from mockpilot.server import ScenarioError, create_server, validate_scenario


def scenario():
    return {
        "name": "unit scenario",
        "responses": [
            {"expect": {"last_role": "user"}, "message": {"role": "assistant", "content": "", "tool_calls": [{"id": "call_1", "type": "function", "function": {"name": "list_files", "arguments": "{}"}}]}},
            {"expect": {"last_role": "tool", "last_content_contains": "calc.py"}, "message": {"role": "assistant", "content": "listed"}},
        ],
    }


class MockPilotTests(unittest.TestCase):
    def setUp(self):
        self.server = create_server(scenario(), port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def request(self, method, path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_scenario_validation_errors_are_clear(self):
        with self.assertRaises(ScenarioError):
            validate_scenario({"responses": []})
        with self.assertRaises(ScenarioError):
            validate_scenario({"responses": [{"message": {"role": "assistant", "content": 123}}]})
        config = validate_scenario(scenario())
        self.assertEqual(2, len(config.responses))

    def test_replay_and_expectation_checks(self):
        status, first = self.request("POST", "/v1/chat/completions", {"model": "m", "messages": [{"role": "user", "content": "go"}]})
        self.assertEqual(200, status)
        self.assertEqual("call_1", first["choices"][0]["message"]["tool_calls"][0]["id"])
        self.assertEqual("tool_calls", first["choices"][0]["finish_reason"])
        status, second = self.request("POST", "/v1/chat/completions", {"model": "m", "messages": [{"role": "user", "content": "go"}, {"role": "tool", "tool_call_id": "call_1", "content": "calc.py"}]})
        self.assertEqual(200, status)
        self.assertEqual("listed", second["choices"][0]["message"]["content"])
        self.assertEqual("stop", second["choices"][0]["finish_reason"])
        self.assertEqual(2, len(self.server.mockpilot_state["requests"]))
        self.assertEqual("go", self.server.mockpilot_state["requests"][0]["body"]["messages"][-1]["content"])

    def test_failed_expectation_returns_409_and_does_not_advance(self):
        status, body = self.request("POST", "/v1/chat/completions", {"messages": [{"role": "assistant", "content": "unexpected"}]})
        self.assertEqual(409, status)
        self.assertEqual("mockpilot_expectation_failed", body["error"]["type"])
        self.assertEqual(0, self.server.mockpilot_state["served"])
        _, health = self.request("GET", "/health")
        self.assertEqual(0, health["served"])
        self.assertIn("expected last role", health["error"])

    def test_exhaustion_returns_410(self):
        messages = [{"role": "user", "content": "go"}]
        self.assertEqual(200, self.request("POST", "/v1/chat/completions", {"messages": messages})[0])
        messages.append({"role": "tool", "tool_call_id": "call_1", "content": "calc.py"})
        self.assertEqual(200, self.request("POST", "/v1/chat/completions", {"messages": messages})[0])
        status, body = self.request("POST", "/v1/chat/completions", {"messages": messages})
        self.assertEqual(410, status)
        self.assertEqual("mockpilot_exhausted", body["error"]["type"])

    def test_reset_health_models_and_stream_rejection(self):
        status, models = self.request("GET", "/v1/models")
        self.assertEqual(200, status)
        self.assertEqual("mockpilot-1", models["data"][0]["id"])
        status, _ = self.request("POST", "/v1/chat/completions", {"messages": [{"role": "user", "content": "go"}]})
        self.assertEqual(200, status)
        status, _ = self.request("POST", "/reset")
        self.assertEqual(200, status)
        _, health = self.request("GET", "/health")
        self.assertEqual(2, health["remaining"])
        status, body = self.request("POST", "/v1/chat/completions", {"stream": True, "messages": [{"role": "user", "content": "go"}]})
        self.assertEqual(400, status)
        self.assertIn("non-streaming", body["error"]["message"])

    def test_log_file_records_request(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "requests.jsonl"
            server = create_server(scenario(), port=0, log_file=log)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                req = urllib.request.Request(f"http://127.0.0.1:{server.server_port}/v1/chat/completions", data=json.dumps({"messages": [{"role": "user", "content": "go"}]}).encode(), headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=5).read()
                self.assertIn("go", log.read_text(encoding="utf-8"))
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
