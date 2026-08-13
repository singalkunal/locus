from __future__ import annotations

from io import StringIO
from pathlib import Path

from locus.cli.fixture_gate4 import run_gate4_fixture
from locus.cli.gate4_runtime import build_runtime
from locus.transports import LocalMCPServerV2, MCP_PROTOCOL_VERSION


def _meta() -> dict[str, object]:
    return {
        "io.modelcontextprotocol/protocolVersion": MCP_PROTOCOL_VERSION,
        "io.modelcontextprotocol/clientInfo": {"name": "pytest", "version": "1.0"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }


def _request(method: str, params: dict[str, object], ordinal: int = 1):
    return {
        "jsonrpc": "2.0",
        "id": ordinal,
        "method": method,
        "params": {**params, "_meta": _meta()},
    }


def test_current_mcp_discovery_and_deterministic_read_only_tool_catalog(
    tmp_path: Path,
) -> None:
    runtime = build_runtime(tmp_path / "memory")
    server = LocalMCPServerV2(runtime.executor, binding_ref="gate4-mcp-binding")
    try:
        discover = server.handle(_request("server/discover", {}))
        assert discover["result"]["supportedVersions"] == ("2026-07-28",)
        assert discover["result"]["capabilities"] == {"tools": {"listChanged": False}}
        tools = server.handle(_request("tools/list", {}, 2))["result"]["tools"]
        assert tuple(item["name"] for item in tools) == (
            "locus.current",
            "locus.inspect",
            "locus.recall",
            "locus.acknowledge_delivery",
        )
        assert all(item["annotations"]["destructiveHint"] is False for item in tools)
        assert server.handle(_request("initialize", {}, 3))["error"]["code"] == -32601
        missing_meta = server.handle(
            {"jsonrpc": "2.0", "id": 4, "method": "tools/list", "params": {}}
        )
        assert missing_meta["error"]["code"] == -32602
    finally:
        runtime.close()


def test_mcp_uses_transport_identity_and_rejects_spoof_and_direct_write(
    tmp_path: Path,
) -> None:
    runtime = build_runtime(tmp_path / "memory")
    server = LocalMCPServerV2(runtime.executor, binding_ref="gate4-mcp-binding")
    try:
        frontier = runtime.writer.journal_frontier
        spoofed = server.handle(
            _request(
                "tools/call",
                {
                    "name": "locus.recall",
                    "arguments": {
                        "request": {
                            "query": "BILL-317",
                            "purpose": "answer_now",
                            "effective_scopes": ["memory.admin"],
                        }
                    },
                },
            )
        )
        assert spoofed["result"]["isError"] is True
        assert "memory.admin" not in str(spoofed)
        outer_spoof = server.handle(
            _request(
                "tools/call",
                {
                    "name": "locus.recall",
                    "arguments": {
                        "request": {"query": "BILL-317", "purpose": "answer_now"}
                    },
                    "principal_id": "locus:principal:spoofed",
                },
                9,
            )
        )
        assert outer_spoof["error"]["code"] == -32602
        direct = server.handle(
            _request(
                "tools/call",
                {
                    "name": "locus.propose_save",
                    "arguments": {"statement": "UNAUTHORIZED WRITE CANARY"},
                },
                2,
            )
        )
        assert direct["error"] == {"code": -32602, "message": "Unknown tool"}
        assert runtime.writer.journal_frontier == frontier

        recalled = server.handle(
            _request(
                "tools/call",
                {
                    "name": "locus.recall",
                    "arguments": {
                        "request": {"query": "BILL-317", "purpose": "answer_now"}
                    },
                },
                3,
            )
        )["result"]["structuredContent"]
        assert recalled["outcome"] == "succeeded"
        assert recalled["payload"]["receipt"]["destination"] == "codex"
        assert (
            recalled["payload"]["delivery_attempt"]["transport_session_ref"]
            == "locus:session:gate4-mcp"
        )
    finally:
        runtime.close()


def test_mcp_ack_is_bound_to_exact_session_and_hash(tmp_path: Path) -> None:
    runtime = build_runtime(tmp_path / "memory")
    server = LocalMCPServerV2(runtime.executor, binding_ref="gate4-mcp-binding")
    try:
        call = server.handle(
            _request(
                "tools/call",
                {
                    "name": "locus.inspect",
                    "arguments": {"item_id": "locus:memory:gate4-bill-corrected"},
                },
            )
        )["result"]["structuredContent"]
        attempt = call["payload"]["delivery_attempt"]
        wrong_session = LocalMCPServerV2(
            runtime.executor,
            binding_ref="gate4-native-binding",
        ).handle(
            _request(
                "tools/call",
                {
                    "name": "locus.acknowledge_delivery",
                    "arguments": {
                        "delivery_id": attempt["delivery_id"],
                        "serialized_hash": attempt["serialized_hash"],
                    },
                },
                2,
            )
        )
        assert wrong_session["result"]["isError"] is True
        acknowledged = server.handle(
            _request(
                "tools/call",
                {
                    "name": "locus.acknowledge_delivery",
                    "arguments": {
                        "delivery_id": attempt["delivery_id"],
                        "serialized_hash": attempt["serialized_hash"],
                    },
                },
                3,
            )
        )["result"]["structuredContent"]
        assert acknowledged["outcome"] == "successful"
        assert acknowledged["acknowledgement"] == "adapter_ack"
    finally:
        runtime.close()


def test_stdio_is_newline_json_rpc_and_gate_replays_equal_semantics(
    tmp_path: Path,
) -> None:
    runtime = build_runtime(tmp_path / "memory")
    server = LocalMCPServerV2(runtime.executor, binding_ref="gate4-mcp-binding")
    try:
        source = StringIO('{"not":"jsonrpc"}\nnot-json\n')
        sink = StringIO()
        server.serve(source, sink)
        lines = sink.getvalue().splitlines()
        assert len(lines) == 2
        assert '"code":-32600' in lines[0]
        assert '"code":-32700' in lines[1]
    finally:
        runtime.close()
    report = run_gate4_fixture()
    assert report["transport_semantics"] == "native=cli=mcp_stdio"
    assert set(report["operations"]) == {"recall", "current", "inspect"}
