"""Headless v2 CLI and MCP stdio composition over the governed pull executor."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Mapping

from pydantic import ValidationError

from locus.contracts.canonical import canonical_bytes
from locus.contracts.models_v2 import WireAgentContextRequest
from locus.transports import LocalMCPServerV2

from .gate4_runtime import FIXTURE_PATH, build_runtime, load_fixture


class CLIPullTransportV2:
    """One local CLI channel with a composition-owned identity binding."""

    def __init__(self, executor: Any) -> None:
        self._executor = executor

    def request(self, wire: WireAgentContextRequest):
        return self._executor.execute(
            "gate4-cli-binding",
            wire,
            transport="cli",
        )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m locus.cli.retrieval_v2")
    parser.add_argument(
        "--fixture",
        type=Path,
        default=FIXTURE_PATH,
        help="synthetic Gate 4 fixture used for deterministic local replay",
    )
    parser.add_argument(
        "--request-file",
        type=str,
        help="strict v2 WireAgentContextRequest JSON file, or '-' for stdin",
    )
    parser.add_argument(
        "--mcp-stdio",
        action="store_true",
        help="serve stateless MCP 2026-07-28 requests on stdio",
    )
    return parser


def _load_request(path: str) -> Mapping[str, object]:
    text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    value = json.loads(text)
    if not isinstance(value, Mapping):
        raise ValueError("request must be one JSON object")
    return value


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.mcp_stdio == bool(args.request_file):
        print("choose exactly one of --request-file or --mcp-stdio", file=sys.stderr)
        return 2
    try:
        fixture = load_fixture(args.fixture)
    except (OSError, ValueError, json.JSONDecodeError):
        print("invalid Gate 4 fixture", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="locus-gate4-cli-") as directory:
        runtime = build_runtime(Path(directory) / "memory", fixture)
        try:
            if args.mcp_stdio:
                LocalMCPServerV2(
                    runtime.executor,
                    binding_ref="gate4-mcp-binding",
                ).serve(sys.stdin, sys.stdout)
                return 0
            try:
                wire = WireAgentContextRequest.model_validate(
                    _load_request(args.request_file)
                )
            except (OSError, ValueError, json.JSONDecodeError, ValidationError):
                print("invalid v2 retrieval request", file=sys.stderr)
                return 2
            response = CLIPullTransportV2(runtime.executor).request(wire)
            sys.stdout.buffer.write(canonical_bytes(response) + b"\n")
            return 0 if response.outcome == "succeeded" else 3
        finally:
            runtime.close()


if __name__ == "__main__":
    raise SystemExit(main())
