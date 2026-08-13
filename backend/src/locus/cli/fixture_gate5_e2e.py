"""Deterministic Gate 5 fixture and manual local JSONL harness."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

from locus.contracts.canonical import canonical_bytes
from locus.integration.fixture import run_gate5_e2e_fixture
from locus.integration.service import Gate5E2EService
from locus.transports.native_gate5_v2 import NativeGate5JSONLServerV2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="locus-gate5-e2e")
    parser.add_argument("--serve", action="store_true", help="serve bounded local JSONL on stdio")
    parser.add_argument("--root", type=Path, help="private SQLite fixture root for --serve")
    parser.add_argument(
        "--clock-start",
        default="2026-08-13T00:00:00+00:00",
        help="normalized fixture clock",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.serve:
        if args.root is None:
            print("error: --serve requires --root", file=sys.stderr)
            return 2
        service = Gate5E2EService(
            args.root,
            clock_start=datetime.fromisoformat(args.clock_start),
        )
        server = NativeGate5JSONLServerV2(service)
        try:
            return server.serve(sys.stdin.buffer, sys.stdout.buffer)
        finally:
            service.close()
    if args.root is not None:
        print("error: --root is only valid with --serve", file=sys.stderr)
        return 2
    print(canonical_bytes(run_gate5_e2e_fixture()).decode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
