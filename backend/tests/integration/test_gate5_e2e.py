from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from locus.contracts.canonical import canonical_bytes
from locus.integration.fixture import load_gate5_fixture, run_gate5_e2e_fixture
from locus.integration.models import (
    MAX_REQUEST_LINE_BYTES,
    NativeGate5RequestV2,
)
from locus.integration.service import Gate5E2EService
from locus.transports.native_gate5_v2 import NativeGate5JSONLServerV2


def _fixture() -> dict[str, object]:
    return load_gate5_fixture()


def _confirmation(disclosure: dict[str, object]) -> dict[str, object]:
    return {
        "confirmed": True,
        "preview_id": disclosure["preview_id"],
        "preview_hash": disclosure["preview_hash"],
        "destination_id": disclosure["destination_id"],
        "session_ref": disclosure["session_ref"],
        "workspace_ref": disclosure["workspace_ref"],
    }


def test_gate5_fixture_is_byte_stable_and_closes_the_vertical_slice(tmp_path: Path) -> None:
    first = run_gate5_e2e_fixture(root=tmp_path / "first")
    second = run_gate5_e2e_fixture(root=tmp_path / "second")
    assert canonical_bytes(first) == canonical_bytes(second)
    assert first["dispatch"] == {
        "successful_delivery_count": 2,
        "cancelled_delivery_state": "indeterminate",
        "ordered_stream": True,
        "exact_acknowledgement": True,
        "bounded_expansion_new_receipt": True,
    }
    assert first["correction"]["changed_later_recall"] is True
    assert first["contradiction"]["status"] == "disputed"
    assert first["deletion"]["race_bytes_written"] == 0
    assert set(first["deletion"]["restart_rebuild"].values()) >= {0}
    assert all(
        first["deletion"]["restart_rebuild"][key] == 0
        for key in (
            "exact_hits",
            "fts_hits",
            "relation_hits",
            "model_input_hits",
            "memory_view_hits",
        )
    )
    inventory = first["deletion"]["external_copy_inventory"]
    assert inventory["scope"] == "delivery_level_only"
    assert len(inventory["confirmed_delivery_ids"]) == 2
    assert len(inventory["possible_delivery_ids"]) == 1
    assert len(inventory["not_sent_delivery_ids"]) == 1


def test_excluded_native_source_is_rejected_before_payload_access_or_persistence(
    tmp_path: Path,
) -> None:
    fixture = _fixture()
    ingress = json.loads(json.dumps(fixture["ingress"]))
    canary = "EXCLUDED-CODEX-CANARY-MUST-NOT-PERSIST"
    ingress["checkpoint"]["application_bundle_id"] = "com.openai.codex"
    ingress["checkpoint"]["content"] = canary
    ingress["checkpoint"]["content_encoding"] = "plain_utf8"
    # Deliberately leave the old integrity hash: exclusion must run before decoding/integrity access.
    root = tmp_path / "excluded"
    service = Gate5E2EService(
        root,
        clock_start=datetime.fromisoformat(str(fixture["clock_start"])),
    )
    try:
        with pytest.raises(ValueError, match="excluded before persistence") as captured:
            service.handle(
                NativeGate5RequestV2(
                    request_id="locus:request:gate5-excluded",
                    operation="prepare",
                    payload={"ingress": ingress},
                )
            )
        assert canary not in str(captured.value)
        assert service.runtime.writer.journal_frontier == 0
    finally:
        service.close()
    assert all(canary.encode() not in path.read_bytes() for path in root.rglob("*") if path.is_file())


def test_unpreviewed_target_change_writes_no_delivery_attempt(tmp_path: Path) -> None:
    fixture = _fixture()
    service = Gate5E2EService(
        tmp_path / "target-change",
        clock_start=datetime.fromisoformat(str(fixture["clock_start"])),
    )
    try:
        prepared = service.handle(
            NativeGate5RequestV2(
                request_id="locus:request:gate5-prepare-change",
                operation="prepare",
                payload={"ingress": fixture["ingress"]},
            )
        )
        evidence_ids = tuple(prepared.payload["admitted_evidence_ids"])
        stored = service.runtime.writer.evidence_lookup(
            evidence_ids,
            expected_deletion_epoch=0,
        )
        native_items = [fixture["ingress"]["checkpoint"], *fixture["ingress"]["referents"]]
        assert tuple(item.source_ref for item in stored) == tuple(
            item["source_ref"] for item in native_items
        )
        assert tuple(item.source_locator for item in stored) == tuple(
            item["source_locator"] for item in native_items
        )
        assert tuple(item.occurred_at for item in stored) == tuple(
            item["occurred_at"] for item in native_items
        )
        assert tuple(item.author_origin for item in stored) == (
            "acquisition",
            "source",
            "source",
        )
        assert all(item.integrity_hash.startswith("sha256:") for item in stored)
        payload = _confirmation(prepared.payload["disclosure"])
        payload["workspace_ref"] = "locus:workspace:unpreviewed"
        with pytest.raises(ValueError, match="does not match"):
            service.handle(
                NativeGate5RequestV2(
                    request_id="locus:request:gate5-target-change",
                    operation="confirm_dispatch",
                    payload=payload,
                )
            )
        assert service.runtime.writer.latest_delivery_states() == ()
    finally:
        service.close()


def test_jsonl_boundary_rejects_spoofing_and_oversize_content_free(tmp_path: Path) -> None:
    fixture = _fixture()
    service = Gate5E2EService(
        tmp_path / "jsonl",
        clock_start=datetime.fromisoformat(str(fixture["clock_start"])),
    )
    server = NativeGate5JSONLServerV2(service)
    try:
        spoof = canonical_bytes(
            {
                "protocol_version": "locus.native_gate5.v2",
                "request_id": "locus:request:gate5-spoof",
                "operation": "prepare",
                "payload": {
                    "principal_id": "locus:principal:spoofed",
                    "ingress": fixture["ingress"],
                },
            }
        ) + b"\n"
        denied = server._handle_line(spoof)
        assert denied["outcome"] == "denied"
        assert denied["error"]["code"] == "operation_denied"
        assert "principal" not in denied["error"]["message"]

        oversized = b"{" + b"x" * MAX_REQUEST_LINE_BYTES + b"}\n"
        bounded = server._handle_line(oversized)
        assert bounded["outcome"] == "denied"
        assert bounded["error"]["code"] == "request_bound"
        assert service.runtime.writer.journal_frontier == 0
    finally:
        service.close()
