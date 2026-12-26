"""Stdlib HTTP server that replays scripted assistant messages in order."""
from __future__ import annotations

import copy
import json
import threading
import uuid
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


class ScenarioError(ValueError):
    pass


@dataclass
class MockPilotConfig:
    name: str = "mockpilot scenario"
    responses: list[dict[str, Any]] = field(default_factory=list)
    status: int = 200
    models: list[str] = field(default_factory=lambda: ["mockpilot-1"])


def load_scenario(path: str | Path) -> MockPilotConfig:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ScenarioError(f"could not read scenario {path}: {exc}") from exc
    return validate_scenario(raw)


def validate_scenario(raw: Any) -> MockPilotConfig:
    if not isinstance(raw, dict):
        raise ScenarioError("scenario must be a JSON object")
    responses = raw.get("responses")
    if not isinstance(responses, list) or not responses:
        raise ScenarioError("responses must be a non-empty list")
    for index, item in enumerate(responses, 1):
        if not isinstance(item, dict) or not isinstance(item.get("message"), dict):
            raise ScenarioError(f"responses[{index}] must have a 'message' object")
        message = item["message"]
        if message.get("role") != "assistant":
            raise ScenarioError(f"responses[{index}].message.role must be 'assistant'")
        if not isinstance(message.get("content", ""), (str, type(None))) or not isinstance(message.get("tool_calls", []), list):
            raise ScenarioError(f"responses[{index}] has an invalid content/tool_calls type")
    return MockPilotConfig(name=str(raw.get("name") or "mockpilot scenario"), responses=responses, status=int(raw.get("error_status", 200)), models=list(raw.get("models") or ["mockpilot-1"]))


def _new_handler(config: MockPilotConfig, state: dict[str, Any], request_log: Path | None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "MockPilot/0.1"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            return  # keep test output quiet; explicit requests are logged below

        def _send(self, status: int, payload: Any) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            except (ValueError, UnicodeDecodeError) as exc:
                raise ScenarioError(f"invalid JSON request body: {exc}") from exc
            if not isinstance(body, dict):
                raise ScenarioError("request body must be a JSON object")
            return body

        def _log(self, entry: dict[str, Any]) -> None:
            if config_log := request_log:
                try:
                    with config_log.open("a", encoding="utf-8", newline="\n") as handle:
                        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
                except OSError:
                    pass

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path == "/health":
                self._send(200, {"ok": True, "name": config.name, "served": state["served"], "remaining": len(config.responses) - state["served"], **({"error": state["error"]} if state.get("error") else {})})
            elif path in {"/v1/models", "/models"}:
                self._send(200, {"object": "list", "data": [{"id": name, "object": "model", "created": 0, "owned_by": "mockpilot"} for name in config.models]})
            else:
                self._send(404, {"error": {"message": f"unknown MockPilot endpoint: {path}", "type": "invalid_request_error"}})

        def do_POST(self) -> None:
            path = self.path.split("?", 1)[0]
            if path in {"/reset", "/v1/reset"}:
                with state["lock"]:
                    state["served"] = 0
                    state["error"] = None
                    state["requests"] = []
                self._send(200, {"ok": True})
                return
            if path not in {"/v1/chat/completions", "/chat/completions"}:
                self._send(404, {"error": {"message": f"unknown MockPilot endpoint: {path}", "type": "invalid_request_error"}})
                return
            try:
                body = self._json_body()
            except ScenarioError as exc:
                self._send(400, {"error": {"message": str(exc), "type": "invalid_request_error"}})
                return
            if body.get("stream"):
                self._send(400, {"error": {"message": "MockPilot v0.1 supports non-streaming requests only (stream:false)", "type": "invalid_request_error"}})
                return
            with state["lock"]:
                index = state["served"]
                entry = {"index": index, "path": path, "body": body, "authorization_present": bool(self.headers.get("Authorization"))}
                state["requests"].append(entry)
                self._log(entry)
                if index >= len(config.responses):
                    state["error"] = "scenario exhausted"
                    self._send(410, {"error": {"message": f"MockPilot scenario exhausted after {len(config.responses)} responses", "type": "mockpilot_exhausted"}})
                    return
                step = config.responses[index]
                expectation = step.get("expect") or {}
                problem = check_expectation(expectation, body.get("messages") or [])
                if problem:
                    state["error"] = problem
                    self._send(409, {"error": {"message": f"MockPilot expectation failed at request {index + 1}: {problem}", "type": "mockpilot_expectation_failed"}})
                    return
                state["served"] += 1
                state["error"] = None
                payload = {
                    "id": "chatcmpl-mockpilot-" + uuid.uuid4().hex[:12],
                    "object": "chat.completion",
                    "created": 0,
                    "model": body.get("model") or config.models[0],
                    "choices": [{"index": 0, "message": copy.deepcopy(step["message"]), "finish_reason": "tool_calls" if step["message"].get("tool_calls") else "stop"}],
                    "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                }
            self._send(config.status, payload)

    return Handler


def check_expectation(expectation: dict[str, Any], messages: list[dict[str, Any]]) -> str | None:
    """Return a human-readable mismatch, or None when all expectations hold."""
    if not expectation:
        return None
    if not isinstance(expectation, dict):
        return "expect must be an object"
    if "request_contains" in expectation:
        raw = json.dumps(messages, ensure_ascii=False)
        if not isinstance(expectation["request_contains"], str) or expectation["request_contains"] not in raw:
            return f"request_contains text not found in messages: {expectation['request_contains']!r}"
    last = messages[-1] if messages else {}
    if "last_role" in expectation and last.get("role") != expectation["last_role"]:
        return f"expected last role {expectation['last_role']!r}, got {last.get('role')!r}"
    if "last_tool_call_id" in expectation and last.get("tool_call_id") != expectation["last_tool_call_id"]:
        return f"expected last tool_call_id {expectation['last_tool_call_id']!r}, got {last.get('tool_call_id')!r}"
    if "last_content_contains" in expectation:
        wanted = expectation["last_content_contains"]
        if not isinstance(wanted, str) or wanted not in str(last.get("content") or ""):
            return f"last content does not contain {wanted!r}"
    if "message_count" in expectation and len(messages) != expectation["message_count"]:
        return f"expected {expectation['message_count']} messages, got {len(messages)}"
    return None


def create_server(config: MockPilotConfig | str | Path, host: str = "127.0.0.1", port: int = 0, log_file: str | Path | None = None) -> ThreadingHTTPServer:
    if isinstance(config, dict):
        config = validate_scenario(config)
    elif not isinstance(config, MockPilotConfig):
        config = load_scenario(config)
    log_path = Path(log_file).resolve() if log_file else None
    state: dict[str, Any] = {"served": 0, "error": None, "requests": [], "lock": threading.Lock()}
    server = ThreadingHTTPServer((host, port), _new_handler(config, state, log_path))
    server.mockpilot_state = state  # type: ignore[attr-defined]
    server.mockpilot_config = config  # type: ignore[attr-defined]
    return server


def run_server(config: MockPilotConfig | str | Path, host: str = "127.0.0.1", port: int = 11434, log_file: str | Path | None = None) -> None:
    server = create_server(config, host, port, log_file)
    print(f"MockPilot '{server.mockpilot_config.name}' listening on http://{host}:{server.server_port}/v1")
    print(f"Scripted responses: {len(server.mockpilot_config.responses)}; health: /health; reset: POST /reset")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nMockPilot stopped")
    finally:
        server.server_close()
