from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from locus.cli.gate4_runtime import build_runtime
from locus.contracts.canonical import stable_hash
from locus.contracts.models_v2 import RecallRequest, WireAgentContextRequest
from locus.control_plane import RetrievalFiltersV2


def _principal(runtime, operation: str = "recall"):
    wire = WireAgentContextRequest(
        operation=operation,
        request_id=f"locus:request:test-{operation}",
        payload={},
    )
    return runtime.executor.identities.authenticate("gate4-native-binding", wire)


def test_exact_fts_fusion_history_and_contradiction_reservations(tmp_path: Path) -> None:
    runtime = build_runtime(tmp_path / "memory")
    try:
        plan = runtime.governance.authorize(
            _principal(runtime),
            RecallRequest(
                query="BILL-317 retry",
                purpose="answer_now",
                requested_item_budget=4,
            ),
            operation="recall",
        )
        result = runtime.governance.adapter.execute(plan)
        assert tuple(item.memory.memory_id for item in result.candidates) == (
            "locus:memory:gate4-bill-corrected",
            "locus:memory:gate4-bill-original",
        )
        assert all(item.pinned is False for item in result.candidates)
        assert all(dict(item.lane_ranks)["fts"] >= 1 for item in result.candidates)
        assert result.candidates[0].memory.status == "current"
        assert result.candidates[1].memory.status == "historical"

        plan = runtime.governance.authorize(
            _principal(runtime),
            RecallRequest(
                query="launch",
                purpose="answer_now",
                requested_item_budget=2,
            ),
            operation="recall",
            filters=RetrievalFiltersV2(
                item_ids=("locus:memory:gate4-launch-tuesday",)
            ),
        )
        result = runtime.governance.adapter.execute(plan)
        assert tuple(item.memory.status for item in result.candidates) == (
            "disputed",
            "disputed",
        )
        assert result.candidates[0].pinned is True
        assert "exact_id" in result.candidates[0].why_included
        assert "reserved_contradiction" in result.candidates[1].why_included
    finally:
        runtime.close()


def test_structured_source_and_bitemporal_filters_are_hard(tmp_path: Path) -> None:
    runtime = build_runtime(tmp_path / "memory")
    try:
        base = datetime.fromisoformat(runtime.fixture["clock_start"])
        principal = _principal(runtime)
        before_correction = runtime.governance.authorize(
            principal,
            RecallRequest(query="BILL-317", purpose="inspect_memory"),
            operation="recall",
            filters=RetrievalFiltersV2(
                source_refs=("locus:source:bill-317",),
                known_at=base + timedelta(minutes=12),
            ),
        )
        before = runtime.governance.adapter.execute(before_correction)
        assert tuple(item.memory.memory_id for item in before.candidates) == (
            "locus:memory:gate4-bill-original",
        )

        at_correction = runtime.governance.authorize(
            principal,
            RecallRequest(query="BILL-317", purpose="inspect_memory"),
            operation="recall",
            filters=RetrievalFiltersV2(
                source_refs=("locus:source:bill-317",),
                known_at=base + timedelta(minutes=13),
                valid_at=base + timedelta(minutes=20),
            ),
        )
        after = runtime.governance.adapter.execute(at_correction)
        assert tuple(item.memory.memory_id for item in after.candidates) == (
            "locus:memory:gate4-bill-corrected",
        )
        assert after.candidates[0].pinned
        assert "exact_source" in after.candidates[0].why_included
    finally:
        runtime.close()


def test_policy_exclusion_happens_before_evidence_payload_access(
    tmp_path: Path, monkeypatch
) -> None:
    runtime = build_runtime(tmp_path / "memory")
    accessed: list[tuple[str, ...]] = []
    original = runtime.writer.evidence_lookup

    def recording_lookup(evidence_ids, *, expected_deletion_epoch):
        accessed.append(evidence_ids)
        return original(
            evidence_ids,
            expected_deletion_epoch=expected_deletion_epoch,
        )

    monkeypatch.setattr(runtime.writer, "evidence_lookup", recording_lookup)
    try:
        plan = runtime.governance.authorize(
            _principal(runtime),
            RecallRequest(query="SYNTHETIC EXCLUDED CANARY", purpose="answer_now"),
            operation="recall",
        )
        result = runtime.governance.adapter.execute(plan)
        assert result.candidates == ()
        assert result.evidence == ()
        assert all("gate4-excluded" not in evidence_id for ids in accessed for evidence_id in ids)
        assert "SYNTHETIC EXCLUDED CANARY" not in result.model_dump_json()
    finally:
        runtime.close()


def test_one_hundred_retrievals_do_not_mutate_memory_or_activation_inputs(
    tmp_path: Path,
) -> None:
    runtime = build_runtime(tmp_path / "memory")
    try:
        plan = runtime.governance.authorize(
            _principal(runtime),
            RecallRequest(query="BILL-317", purpose="answer_now"),
            operation="recall",
        )
        memory_hash = stable_hash(runtime.correctness.memory_views())
        promotion_hash = stable_hash(runtime.writer.replay_promotions())
        activation_input_hash = runtime.correctness.model_input("BILL-317").serialized_hash
        input_hashes = {
            runtime.governance.adapter.execute(plan).input_hash for _ in range(100)
        }
        assert len(input_hashes) == 1
        assert stable_hash(runtime.correctness.memory_views()) == memory_hash
        assert stable_hash(runtime.writer.replay_promotions()) == promotion_hash
        assert (
            runtime.correctness.model_input("BILL-317").serialized_hash
            == activation_input_hash
        )
        assert runtime.writer.journal_frontier == plan.journal_frontier
    finally:
        runtime.close()
