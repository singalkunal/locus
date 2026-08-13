from __future__ import annotations

from pathlib import Path

from locus.cli.gate4_runtime import build_runtime
from locus.contracts.models_v2 import WireAgentContextRequest
from locus.transports import NativePullTransportV2


def _request(payload: dict[str, object], ordinal: str = "context") -> WireAgentContextRequest:
    return WireAgentContextRequest(
        operation="current_context",
        request_id=f"locus:request:{ordinal}",
        payload=payload,
    )


def test_compiler_bounds_current_context_and_keeps_full_fact_provenance(
    tmp_path: Path,
) -> None:
    runtime = build_runtime(tmp_path / "memory")
    try:
        response = NativePullTransportV2(
            runtime.executor, binding_ref="gate4-native-binding"
        ).request(
            _request(
                {
                    "current_context": {
                        "interaction_id": "locus:interaction:compiler-bound",
                        "referent_ids": ("locus:referent:bill-317",),
                        "evidence_refs": ("locus:evidence:gate4-bill-corrected",),
                        "instruction": "word " * 2200,
                        "token_count": 2000,
                    },
                    "filters": {"source_refs": ("locus:source:bill-317",)},
                    "requested_token_budget": 4000,
                }
            )
        )
        assert response.outcome == "succeeded"
        bundle = response.payload["bundle"]
        receipt = response.payload["receipt"]
        assert bundle["token_count"] <= 4000
        assert bundle["current_context"]["token_count"] <= 2000
        assert "current_instruction_truncated" in bundle["omissions"]
        assert receipt["serialized_hash"].startswith("sha256:")
        disclosures = tuple(item["disclosure_form"] for item in receipt["included_items"])
        memory_disclosure = next(item for item in disclosures if item.startswith("statement_with"))
        evidence_disclosure = next(item for item in disclosures if item.startswith("bounded_excerpt"))
        for field in ("origin=", "authority=", "valid_from=", "recorded_from=", "why="):
            assert field in memory_disclosure
        for field in ("occurred_at=", "recorded_at=", "origin=", "authority=", "why="):
            assert field in evidence_disclosure
    finally:
        runtime.close()


def test_inspect_evidence_expands_only_the_explicit_evidence_and_citing_memory(
    tmp_path: Path,
) -> None:
    runtime = build_runtime(tmp_path / "memory")
    try:
        wire = WireAgentContextRequest(
            operation="inspect",
            request_id="locus:request:inspect-evidence",
            payload={"item_id": "locus:evidence:gate4-bill-corrected"},
        )
        response = NativePullTransportV2(
            runtime.executor, binding_ref="gate4-native-binding"
        ).request(wire)
        assert response.outcome == "succeeded"
        assert tuple(
            item["memory_id"] for item in response.payload["bundle"]["memories"]
        ) == ("locus:memory:gate4-bill-corrected",)
        assert tuple(
            item["evidence_id"] for item in response.payload["bundle"]["evidence"]
        ) == ("locus:evidence:gate4-bill-corrected",)
        included = response.payload["receipt"]["included_items"]
        assert included[0]["item_id"] == "locus:evidence:gate4-bill-corrected"
        assert "why=explicit_inspection" in included[0]["disclosure_form"]
    finally:
        runtime.close()
