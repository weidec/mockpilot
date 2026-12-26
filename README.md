# MockPilot

**A deterministic, OpenAI-compatible mock model server for testing tool-calling agents.**

Agent tests are flaky when they depend on a live model. MockPilot is a tiny stdlib HTTP server that replays a scripted list of assistant messages — including real `tool_calls` — in order. Point your agent at it instead of an LLM.

- **Zero dependencies.** Python 3.10+.
- **Real wire format.** `POST /v1/chat/completions` accepts OpenAI-style requests and returns OpenAI-style responses.
- **Expectations.** Assert that the agent actually sent a tool result before the next scripted turn; fail fast with HTTP 409 if it did not.
- **Observability.** `/health`, `/v1/models`, `POST /reset`, optional JSONL request log.
- **Finite scenarios.** When all scripted responses are used, the next call gets HTTP 410 instead of silently looping.

## Quick start

```bash
python -m mockpilot validate examples/calc.json
python -m mockpilot serve examples/calc.json --port 11435
```

Then point a compatible agent at `http://127.0.0.1:11435/v1` with model `mockpilot-1`. For example, with [HarnessCraft](https://github.com/weidec/harnesscraft) in a workspace that contains `calc.py`:

```bash
export HARNESSCRAFT_BASE_URL=http://127.0.0.1:11435/v1
python -m harnesscraft run "list the files" --workspace ./demo-any --model mockpilot-1
```

The supplied scenario asks for `list_files`, waits for a `tool` message containing `calc.py`, then returns a final assistant message.

## Scenario format

```json
{
  "name": "two-turn tool-call example",
  "models": ["mockpilot-1"],
  "responses": [
    {
      "expect": { "last_role": "user", "request_contains": "list the files" },
      "message": {
        "role": "assistant",
        "content": "",
        "tool_calls": [
          { "id": "call_1", "type": "function", "function": { "name": "list_files", "arguments": "{}" } }
        ]
      }
    },
    {
      "expect": { "last_role": "tool", "last_content_contains": "calc.py" },
      "message": { "role": "assistant", "content": "The workspace contains calc.py." }
    }
  ]
}
```

Supported `expect` keys:

| Key | Meaning |
|---|---|
| `last_role` | Role of the final message in the incoming request |
| `last_content_contains` | Substring required in the final message's content |
| `last_tool_call_id` | Tool call id expected on the final `tool` message |
| `request_contains` | Substring anywhere in the JSON-encoded incoming messages |
| `message_count` | Exact number of incoming messages |

If an expectation fails, MockPilot responds `409` with error type `mockpilot_expectation_failed` and **does not advance** the script. A failed expectation is visible in `/health`. Failed requests are still recorded in the request log before evaluation. `POST /reset` clears the script position and error state.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/v1/chat/completions` | Replay next scripted assistant message |
| `POST` | `/reset` | Reset script position and captured requests |
| `GET` | `/health` | Scenario name, served/remaining counts, last error |
| `GET` | `/v1/models` | List configured model ids |

## Test it

```bash
python -m unittest discover -s tests -v
```

6 tests cover validation, replay, expectation failures, exhaustion, reset/health/models, streaming rejection and request logging.

## Limits

- Non-streaming only (`stream: true` returns HTTP 400). This is first version, not a full OpenAI emulator.
- State is in-memory and process-local; one scenario per server.
- Usage numbers in responses are zero; no token accounting.
- No tool execution — that belongs to the agent under test.

MIT licensed. Part of the HarnessCraft toolkit.

