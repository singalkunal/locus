"""Deterministic Gate 4 native/CLI/MCP governed-retrieval replay."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any, Callable

from locus.contracts.canonical import canonical_bytes, stable_hash
from locus.contracts.models_v2 import WireAgentContextRequest
from locus.transports import LocalMCPServerV2, MCP_PROTOCOL_VERSION, NativePullTransportV2

from .gate4_runtime import build_runtime
from .retrieval_v2 import CLIPullTransportV2


_META = {
    "io.modelcontextprotocol/protocolVersion": MCP_PROTOCOL_VERSION,
    "io.modelcontextprotocol/clientInfo": {"name": "locus-gate4-fixture", "version": "1.0.0"},
    "io.modelcontextprotocol/clientCapabilities": {},
}


def _requests() -> dict[str, WireAgentContextRequest]:
    return {
        "recall": WireAgentContextRequest(
            operation="recall",
            request_id="locus:request:gate4-recall",
            payload={
                "request": {
                    "query": "BILL-317 retry",
                    "purpose": "answer_now",
                    "requested_item_budget": 4,
                    "requested_token_budget": 4000,
                }
            },
        ),
        "current": WireAgentContextRequest(
            operation="current_context",
            request_id="locus:request:gate4-current",
            payload={
                "current_context": {
                    "interaction_id": "locus:interaction:gate4-current",
                    "referent_ids": ("locus:referent:bill-317",),
                    "evidence_refs": ("locus:evidence:gate4-bill-corrected",),
                    "instruction": "Summarize the confirmed BILL-317 retry decision.",
                    "token_count": 12,
                },
                "filters": {"source_refs": ("locus:source:bill-317",)},
            },
        ),
        "inspect": WireAgentContextRequest(
            operation="inspect",
            request_id="locus:request:gate4-inspect",
            payload={"item_id": "locus:memory:gate4-bill-corrected"},
        ),
    }


def _summary(response: dict[str, Any]) -> dict[str, Any]:
    payload = response["payload"]
    bundle = payload["bundle"]
    receipt = payload["receipt"]
    return {
        "outcome": response["outcome"],
        "bundle_hash": stable_hash(bundle),
        "receipt_hash": receipt["serialized_hash"],
        "memory_ids": tuple(item["memory_id"] for item in bundle["memories"]),
        "evidence_ids": tuple(item["evidence_id"] for item in bundle["evidence"]),
        "omissions": tuple(bundle["omissions"]),
        "token_count": bundle["token_count"],
        "delivery_initial_state": payload["delivery_attempt"]["initial_state"],
    }


def _run_fresh(
    directory: Path,
    ordinal: int,
    callback: Callable[[Any], dict[str, Any]],
) -> dict[str, Any]:
    runtime = build_runtime(directory / f"memory-{ordinal:02d}")
    try:
        return callback(runtime)
    finally:
        runtime.close()


def run_gate4_fixture() -> dict[str, Any]:
    reports: dict[str, Any] = {}
    ordinal = 0
    with tempfile.TemporaryDirectory(prefix="locus-gate4-fixture-") as temporary:
        directory = Path(temporary)
        for operation, wire in _requests().items():
            ordinal += 1
            native = _run_fresh(
                directory,
                ordinal,
                lambda runtime, wire=wire: NativePullTransportV2(
                    runtime.executor, binding_ref="gate4-native-binding"
                )
                .request(wire)
                .model_dump(mode="json", exclude_none=True),
            )
            ordinal += 1
            cli = _run_fresh(
                directory,
                ordinal,
                lambda runtime, wire=wire: CLIPullTransportV2(runtime.executor)
                .request(wire)
                .model_dump(mode="json", exclude_none=True),
            )
            ordinal += 1

            def mcp_call(runtime, wire=wire, operation=operation):
                name = {
                    "recall": "locus.recall",
                    "current": "locus.current",
                    "inspect": "locus.inspect",
                }[operation]
                response = LocalMCPServerV2(
                    runtime.executor,
                    binding_ref="gate4-mcp-binding",
                ).handle(
                    {
                        "jsonrpc": "2.0",
                        "id": f"gate4-{operation}",
                        "method": "tools/call",
                        "params": {
                            "name": name,
                            "arguments": wire.payload,
                            "_meta": _META,
                        },
                    }
                )
                return response["result"]["structuredContent"]

            mcp = _run_fresh(directory, ordinal, mcp_call)
            native_summary = _summary(native)
            cli_summary = _summary(cli)
            mcp_summary = _summary(mcp)
            if not native_summary == cli_summary == mcp_summary:
                raise RuntimeError("Gate 4 transports changed bundle/receipt semantics")
            if any(
                "gate4-excluded" in item
                for item in (
                    *native_summary["memory_ids"],
                    *native_summary["evidence_ids"],
                )
            ):
                raise RuntimeError("Gate 4 policy exclusion failed")
            reports[operation] = native_summary
    report = {
        "contract_version": "v2",
        "gate": 4,
        "transport_semantics": "native=cli=mcp_stdio",
        "operations": reports,
    }
    report["report_hash"] = stable_hash(report)
    return report


def main() -> int:
    print(canonical_bytes(run_gate4_fixture()).decode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
