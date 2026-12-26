# Changelog

## 0.1.0 — 2026-12-26

- Deterministic stdlib mock OpenAI-compatible chat completions server.
- Scenario expectations: last_role, last_content_contains, last_tool_call_id, request_contains, message_count.
- HTTP 409 on failed expectation, 410 on exhausted scenario; /health, /reset, /v1/models, JSONL request logging.
- CLI validate/serve; 6 tests.
