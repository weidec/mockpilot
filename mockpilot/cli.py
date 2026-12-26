from __future__ import annotations

import argparse
import json
import sys

from . import __version__
from .server import ScenarioError, load_scenario, run_server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mockpilot", description="Deterministic mock OpenAI-compatible server for agent tests.")
    parser.add_argument("--version", action="version", version=f"mockpilot {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="serve a scenario")
    serve.add_argument("scenario", help="scenario JSON file")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=11434)
    serve.add_argument("--log-file", help="append each incoming request body as JSONL")
    validate = sub.add_parser("validate", help="validate a scenario file")
    validate.add_argument("scenario")
    args = parser.parse_args(argv)
    try:
        scenario = load_scenario(args.scenario)
    except ScenarioError as exc:
        print(f"Scenario error: {exc}", file=sys.stderr)
        return 2
    if args.command == "validate":
        print(json.dumps({"ok": True, "name": scenario.name, "responses": len(scenario.responses)}, ensure_ascii=False))
        return 0
    try:
        run_server(scenario, args.host, args.port, args.log_file)
    except OSError as exc:
        print(f"Could not start MockPilot: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

