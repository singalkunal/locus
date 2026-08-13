from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]


def _run(*arguments: str, stdin: bytes | None = None):
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(ROOT / "backend" / "src")
    return subprocess.run(
        (sys.executable, *arguments),
        cwd=ROOT,
        env=environment,
        capture_output=True,
        input=stdin,
        check=False,
    )


def test_gate4_fixture_is_byte_identical_twice() -> None:
    first = _run("-m", "locus.cli.fixture_gate4")
    second = _run("-m", "locus.cli.fixture_gate4")
    assert first.returncode == second.returncode == 0
    assert first.stdout == second.stdout
    assert json.loads(first.stdout)["report_hash"].startswith("sha256:")


def test_cli_recall_succeeds_and_direct_write_fails_visibly(tmp_path: Path) -> None:
    recall_path = tmp_path / "recall.json"
    recall_path.write_text(
        json.dumps(
            {
                "contract_version": "v2",
                "operation": "recall",
                "request_id": "locus:request:cli-recall",
                "payload": {
                    "request": {"query": "BILL-317", "purpose": "answer_now"}
                },
            }
        )
    )
    recalled = _run(
        "-m",
        "locus.cli.retrieval_v2",
        "--request-file",
        str(recall_path),
    )
    assert recalled.returncode == 0
    response = json.loads(recalled.stdout)
    assert response["outcome"] == "succeeded"
    assert response["payload"]["bundle"]["token_count"] <= 4000

    write_path = tmp_path / "write.json"
    write_path.write_text(
        json.dumps(
            {
                "contract_version": "v2",
                "operation": "propose_save",
                "request_id": "locus:request:cli-write",
                "payload": {"statement": "UNAUTHORIZED WRITE CANARY"},
            }
        )
    )
    denied = _run(
        "-m",
        "locus.cli.retrieval_v2",
        "--request-file",
        str(write_path),
    )
    assert denied.returncode == 3
    assert json.loads(denied.stdout)["error"]["code"] == "operation_denied"
    assert b"UNAUTHORIZED WRITE CANARY" not in denied.stdout + denied.stderr


def test_mcp_stdio_process_serves_recall_and_rejects_write_tool() -> None:
    meta = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "pytest", "version": "1.0"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    calls = (
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "locus.recall",
                "arguments": {
                    "request": {"query": "BILL-317", "purpose": "answer_now"}
                },
                "_meta": meta,
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "locus.propose_save",
                "arguments": {"statement": "UNAUTHORIZED WRITE CANARY"},
                "_meta": meta,
            },
        },
    )
    stdin = b"".join(
        json.dumps(item, separators=(",", ":")).encode() + b"\n" for item in calls
    )
    process = _run(
        "-m",
        "locus.cli.retrieval_v2",
        "--mcp-stdio",
        stdin=stdin,
    )
    assert process.returncode == 0
    recall, denied = tuple(json.loads(line) for line in process.stdout.splitlines())
    assert recall["result"]["structuredContent"]["outcome"] == "succeeded"
    assert recall["result"]["structuredContent"]["payload"]["bundle"]["token_count"] <= 4000
    assert denied["error"] == {"code": -32602, "message": "Unknown tool"}
    assert b"UNAUTHORIZED WRITE CANARY" not in process.stdout + process.stderr
