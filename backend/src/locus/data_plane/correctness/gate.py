"""Deterministic synthetic Gate 3 fixture runner."""

from __future__ import annotations

import json
import shutil
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping

from locus.contracts.auth_v2 import FixtureTransportIdentityResolverV2
from locus.contracts.canonical import canonical_bytes, stable_hash
from locus.contracts.models_v2 import (
    ContextEvidence,
    Episode,
    JournalEvent,
    MemoryPromotion,
    MemoryRelation,
    OperationV2,
    WireAgentContextRequest,
)
from locus.data_plane.storage import CanonicalJournalWriter, DeletionGuard, EvidenceVault
from locus.data_plane.storage.testing import (
    DeterministicFakeEnvelopeNotCryptography,
    InMemoryFakeDeletionWatermarkNotKeychain,
    OneShotFailurePlan,
)

from .plane import PersistentMemoryCorrectnessPlane
from .recovery import RecoveryCoordinator
from .testing import DeterministicErasableFakeKeyProviderNotKeychain


FIXTURE_PATH = Path(__file__).resolve().parents[5] / "fixtures" / "gate3" / "synthetic-memory-correctness.json"


def _load_fixture() -> dict[str, Any]:
    return json.loads(FIXTURE_PATH.read_text())


def _components(
    root: Path,
    *,
    watermark: InMemoryFakeDeletionWatermarkNotKeychain | None = None,
    keys: DeterministicErasableFakeKeyProviderNotKeychain | None = None,
    failpoint: OneShotFailurePlan | None = None,
):
    watermark = watermark or InMemoryFakeDeletionWatermarkNotKeychain()
    keys = keys or DeterministicErasableFakeKeyProviderNotKeychain()
    vault = EvidenceVault(
        root / "blobs",
        envelope=DeterministicFakeEnvelopeNotCryptography(),
        key_provider=keys,
        failpoint=failpoint,
    )
    guard = DeletionGuard(root / "recovery" / "deletions.log", watermark=watermark)
    writer = CanonicalJournalWriter(
        root,
        vault=vault,
        deletion_guard=guard,
        failpoint=failpoint,
    )
    return writer, vault, guard, watermark, keys


def _event(
    *,
    seq: int,
    event_type: str,
    subjects: tuple[str, ...],
    payload: object,
    at: datetime,
    evidence_refs: tuple[str, ...] = (),
    actor_origin: str = "system",
    actor_role: str = "system_worker",
    authority_class: str = "observation",
    correction_epoch: int = 0,
    deletion_epoch: int = 0,
) -> JournalEvent:
    return JournalEvent(
        seq=seq,
        event_id=f"locus:journal_event:gate3-fixture-{seq:03d}",
        event_type=event_type,
        occurred_at=at,
        recorded_at=at,
        actor_origin=actor_origin,
        actor_role=actor_role,
        subject_ids=subjects,
        idempotency_key=f"gate3-fixture-{seq:03d}",
        authority_class=authority_class,
        payload_ref=f"locus:payload:gate3-fixture-{seq:03d}",
        payload_hash=stable_hash(payload),
        evidence_refs=evidence_refs,
        correction_epoch=correction_epoch,
        deletion_epoch=deletion_epoch,
        policy_revision=1,
    )


def _seed(writer: CanonicalJournalWriter, fixture: Mapping[str, Any], base: datetime) -> None:
    evidence_id = str(fixture["evidence_id"])
    observation_id = str(fixture["observation_id"])
    episode_id = str(fixture["episode_id"])
    memory_id = str(fixture["memory_id"])
    text = str(fixture["evidence_text"])
    admission_payload = {
        "record_kind": "gate3_fixture_admission",
        "observation_id": observation_id,
        "evidence_id": evidence_id,
    }
    writer.admit_evidence(
        event=_event(
            seq=1,
            event_type="ObservationAdmitted",
            subjects=(observation_id, evidence_id),
            payload=admission_payload,
            at=base,
            evidence_refs=(evidence_id,),
            actor_origin="acquisition",
            actor_role="acquisition_producer",
        ),
        evidence=ContextEvidence(
            evidence_id=evidence_id,
            excerpt=text,
            source_ref=str(fixture["source_ref"]),
            source_locator=str(fixture["source_locator"]),
            integrity_hash=stable_hash(text),
            author_origin="source",
            authority_class="source_statement",
        ),
        payload=text,
        observation_id=observation_id,
        occurred_at=base.isoformat(),
        recorded_at=base.isoformat(),
        modality="selected_text",
        acquired_by="selection",
        transformation_chain=("synthetic_fixture",),
        policy_decision_id="locus:policy_decision:gate3-fixture-admit",
        retention_class="explicit",
        event_payload=admission_payload,
    )
    episode = Episode(
        episode_id=episode_id,
        observation_ids=(observation_id,),
        evidence_refs=(evidence_id,),
        started_at=base,
        ended_at=base + timedelta(minutes=1),
        recorded_at=base + timedelta(minutes=2),
        boundary_basis="explicit_interaction",
        grounding_state="grounded",
        status="sealed",
    )
    episode_payload = {"record_kind": "gate3_fixture_episode", "episode_id": episode_id}
    writer.append_event(
        _event(
            seq=2,
            event_type="EpisodeGrounded",
            subjects=(episode_id,),
            payload=episode_payload,
            at=base + timedelta(minutes=2),
            evidence_refs=(evidence_id,),
        ),
        episode_payload,
        episode=episode,
    )
    promotion = MemoryPromotion(
        memory_id=memory_id,
        exact_statement=str(fixture["original_statement"]),
        kind="decision",
        evidence_refs=(evidence_id,),
        episode_refs=(episode_id,),
        candidate_id="locus:candidate:gate3-fixture-original",
        assertion_origin="user",
        authority_class="user_statement",
        grounding_state="user_stated",
        valid_time_basis="user_explicit",
        valid_from=base,
        promotion_basis="explicit_save",
        promoted_at=base + timedelta(minutes=3),
        actor_origin="user",
        actor_role="confirmation_principal",
        actor_principal_id="locus:principal:user-confirmation",
        idempotency_key="gate3-fixture-original-promotion",
    )
    relation = MemoryRelation(
        relation_id="locus:relation:gate3-fixture-derived",
        from_type="memory",
        from_id=memory_id,
        to_type="episode",
        to_id=episode_id,
        relation_type="derived_from",
        origin="explicit_user",
        evidence_refs=(evidence_id,),
        confidence_basis=("user_confirmation",),
        valid_time_basis="unknown",
        recorded_from=base + timedelta(minutes=3),
        status="current",
    )
    promotion_payload = {
        "record_kind": "gate3_fixture_promotion",
        "memory_id": memory_id,
        "statement_hash": stable_hash(promotion.exact_statement),
    }
    writer.append_event(
        _event(
            seq=3,
            event_type="MemoryPromoted",
            subjects=(memory_id, relation.relation_id),
            payload=promotion_payload,
            at=base + timedelta(minutes=3),
            evidence_refs=(evidence_id,),
            actor_origin="user",
            actor_role="confirmation_principal",
            authority_class="user_statement",
        ),
        promotion_payload,
        promotion=promotion,
        relation=relation,
    )
    writer.rebuild_projections()


def _principal(binding: str, operation: OperationV2, ordinal: int):
    wire = WireAgentContextRequest(
        operation=operation,
        request_id=f"locus:request:gate3-fixture-{ordinal:03d}",
        payload={},
    )
    return FixtureTransportIdentityResolverV2().authenticate(binding, wire)


def _correction_objects(fixture: Mapping[str, Any], base: datetime):
    at = base + timedelta(minutes=30)
    successor = MemoryPromotion(
        memory_id=str(fixture["corrected_memory_id"]),
        exact_statement=str(fixture["corrected_statement"]),
        kind="decision",
        evidence_refs=(str(fixture["evidence_id"]),),
        episode_refs=(str(fixture["episode_id"]),),
        assertion_origin="user",
        authority_class="user_statement",
        grounding_state="user_stated",
        valid_time_basis="user_explicit",
        valid_from=base + timedelta(minutes=20),
        promotion_basis="explicit_save",
        promoted_at=at,
        actor_origin="user",
        actor_role="confirmation_principal",
        actor_principal_id="locus:principal:user-confirmation",
        idempotency_key="gate3-fixture-correction",
    )
    relation = MemoryRelation(
        relation_id="locus:relation:gate3-fixture-supersedes",
        from_type="memory",
        from_id=successor.memory_id,
        to_type="memory",
        to_id=str(fixture["memory_id"]),
        relation_type="supersedes",
        origin="explicit_user",
        evidence_refs=successor.evidence_refs,
        confidence_basis=("user_confirmation",),
        valid_time_basis="user_explicit",
        valid_from=base + timedelta(minutes=20),
        recorded_from=at,
        status="current",
    )
    return successor, relation


def _commit_correction(
    plane: PersistentMemoryCorrectnessPlane,
    fixture: Mapping[str, Any],
    base: datetime,
) -> None:
    proposer = _principal("fixture-binding-codex-v2", OperationV2.PROPOSE_CORRECTION, 1)
    confirmer = _principal("fixture-binding-confirmation-v2", OperationV2.COMMIT_PROPOSAL, 2)
    successor, relation = _correction_objects(fixture, base)
    preview = plane.propose_correction(
        proposer,
        target_memory_id=str(fixture["memory_id"]),
        replacement=successor,
        relation=relation,
        visible_target="Synthetic BILL-317 retry decision",
        visible_effect="Replace the current view and retain its history",
    )
    grant = plane.authority.issue_grant(
        confirmer,
        proposal_id=preview.proposal_id,
        proposal_hash=preview.proposal_hash,
    )
    plane.commit_correction(
        confirmer,
        proposal_id=preview.proposal_id,
        proposal_hash=preview.proposal_hash,
        grant=grant,
    )


def _add_contradiction(
    plane: PersistentMemoryCorrectnessPlane,
    fixture: Mapping[str, Any],
    base: datetime,
) -> None:
    at = base + timedelta(minutes=40)
    promotion = MemoryPromotion(
        memory_id=str(fixture["conflicting_memory_id"]),
        exact_statement=str(fixture["conflicting_statement"]),
        kind="decision",
        evidence_refs=(str(fixture["evidence_id"]),),
        episode_refs=(str(fixture["episode_id"]),),
        assertion_origin="user",
        authority_class="user_statement",
        grounding_state="user_stated",
        valid_time_basis="unknown",
        promotion_basis="explicit_save",
        promoted_at=at,
        actor_origin="user",
        actor_role="confirmation_principal",
        actor_principal_id="locus:principal:user-confirmation",
        idempotency_key="gate3-fixture-conflict",
    )
    payload = {
        "record_kind": "gate3_fixture_conflict",
        "memory_id": promotion.memory_id,
        "statement_hash": stable_hash(promotion.exact_statement),
    }
    plane.writer.append_event(
        _event(
            seq=plane.writer.journal_frontier + 1,
            event_type="MemoryPromoted",
            subjects=(promotion.memory_id,),
            payload=payload,
            at=at,
            evidence_refs=promotion.evidence_refs,
            actor_origin="user",
            actor_role="confirmation_principal",
            authority_class="user_statement",
            correction_epoch=plane.correction_epoch,
        ),
        payload,
        promotion=promotion,
    )
    plane.writer.rebuild_projections()
    relation = MemoryRelation(
        relation_id="locus:relation:gate3-fixture-contradiction",
        from_type="memory",
        from_id=promotion.memory_id,
        to_type="memory",
        to_id=str(fixture["corrected_memory_id"]),
        relation_type="contradicts",
        origin="explicit_user",
        evidence_refs=promotion.evidence_refs,
        confidence_basis=("user_confirmation", "conflict_present"),
        valid_time_basis="unknown",
        recorded_from=at + timedelta(minutes=1),
        status="disputed",
    )
    plane.add_contradiction(
        _principal("fixture-binding-confirmation-v2", OperationV2.COMMIT_PROPOSAL, 3),
        relation,
    )


def _commit_deletion(
    plane: PersistentMemoryCorrectnessPlane, fixture: Mapping[str, Any]
):
    proposer = _principal("fixture-binding-codex-v2", OperationV2.PROPOSE_DELETE, 4)
    confirmer = _principal("fixture-binding-confirmation-v2", OperationV2.COMMIT_PROPOSAL, 5)
    preview = plane.propose_deletion(
        proposer,
        target_ids=(str(fixture["observation_id"]),),
        visible_target="Synthetic BILL-317 observation and descendants",
        visible_effect="Erase evidence, assertions, relations, and model inputs",
    )
    grant = plane.authority.issue_grant(
        confirmer,
        proposal_id=preview.proposal_id,
        proposal_hash=preview.proposal_hash,
    )
    return plane.commit_deletion(
        confirmer,
        proposal_id=preview.proposal_id,
        proposal_hash=preview.proposal_hash,
        grant=grant,
    )


def _zero_views(plane: PersistentMemoryCorrectnessPlane) -> dict[str, int]:
    return {
        "exact": len(plane.writer.exact_lookup()),
        "fts": len(plane.writer.fts_lookup("BILL-317")),
        "relations": len(
            plane.writer.adjacency_lookup("locus:memory:gate3-bill-317-original")
        ),
        "memories": len(plane.current_memories()),
        "model_input": len(plane.model_input("BILL-317").item_ids),
    }


def _pending_guard_failure(root: Path, fixture: Mapping[str, Any], base: datetime) -> bool:
    plan = OneShotFailurePlan(point="after_deletion_guard_durable")
    writer, _, _, watermark, keys = _components(root, failpoint=plan)
    _seed(writer, fixture, base)
    plane = PersistentMemoryCorrectnessPlane(writer, lambda: base + timedelta(minutes=50))
    failed = False
    try:
        _commit_deletion(plane, fixture)
    except RuntimeError as error:
        failed = "synthetic crash" in str(error)
    writer.close()
    recovered, _, _, _, _ = _components(root, watermark=watermark, keys=keys)
    recovered.rebuild_projections()
    recovered_plane = PersistentMemoryCorrectnessPlane(
        recovered, lambda: base + timedelta(minutes=51)
    )
    safe = not any(_zero_views(recovered_plane).values())
    recovered.close()
    return failed and safe


def run_gate(root: Path) -> dict[str, Any]:
    fixture = _load_fixture()
    base = datetime.fromisoformat(str(fixture["clock_start"]).replace("Z", "+00:00"))
    primary = root / "primary"
    writer, vault, guard, watermark, keys = _components(primary)
    _seed(writer, fixture, base)
    _commit_correction(
        PersistentMemoryCorrectnessPlane(writer, lambda: base + timedelta(minutes=30)),
        fixture,
        base,
    )
    plane = PersistentMemoryCorrectnessPlane(writer, lambda: base + timedelta(minutes=45))
    _add_contradiction(plane, fixture, base)
    before_delete_views = plane.memory_views()
    before_read_hash = stable_hash(
        (writer.journal_frontier, writer.health().projection_hash, plane.model_input("BILL-317"))
    )
    for _ in range(100):
        plane.recall("BILL-317")
    after_read_hash = stable_hash(
        (writer.journal_frontier, writer.health().projection_hash, plane.model_input("BILL-317"))
    )

    snapshot_root = root / "old-snapshot"
    snapshot_root.mkdir()
    snapshot_db = snapshot_root / "journal.sqlite"
    writer.backup(snapshot_db)
    shutil.copytree(vault.root, snapshot_root / "blobs")
    stale_worker = plane.begin_worker((str(fixture["memory_id"]),))
    deletion = _commit_deletion(plane, fixture)
    stale_publish_rejected = False
    try:
        plane.publish_worker(
            stale_worker,
            generation_id="locus:generation:gate3-fixture-stale",
            output_hash=stable_hash("stale output"),
        )
    except ValueError:
        stale_publish_rejected = True
    live_zero = _zero_views(plane)
    live_frontier = writer.journal_frontier
    writer.close()

    restarted, _, _, _, _ = _components(primary, watermark=watermark, keys=keys)
    restarted_plane = PersistentMemoryCorrectnessPlane(
        restarted, lambda: base + timedelta(minutes=46)
    )
    restart_zero = _zero_views(restarted_plane)
    rebuild = RecoveryCoordinator().rebuild(restarted)
    rebuild_zero = _zero_views(restarted_plane)
    restarted.close()

    restored_root = root / "restored"
    restored_root.mkdir()
    shutil.copy2(snapshot_db, restored_root / "journal.sqlite")
    shutil.copytree(snapshot_root / "blobs", restored_root / "blobs")
    (restored_root / "recovery").mkdir()
    shutil.copy2(guard.path, restored_root / "recovery" / "deletions.log")
    restored, restored_vault, _, _, _ = _components(
        restored_root, watermark=watermark, keys=keys
    )
    restored_plane = PersistentMemoryCorrectnessPlane(
        restored, lambda: base + timedelta(minutes=47)
    )
    RecoveryCoordinator().rebuild(restored)
    restore_zero = _zero_views(restored_plane)
    restored_payload_count = len(restored_vault.payload_names())
    restored.close()

    result: dict[str, Any] = {
        "fixture_id": fixture["fixture_id"],
        "correction": {
            "correction_epoch": 1,
            "current_ids": tuple(
                item.memory_id for item in before_delete_views if item.status != "historical"
            ),
            "historical_ids": tuple(
                item.memory_id for item in before_delete_views if item.status == "historical"
            ),
            "recorded_intervals_closed": all(
                item.recorded_to is not None
                for item in before_delete_views
                if item.status == "historical"
            ),
        },
        "contradiction": {
            "disputed_ids": tuple(
                item.memory_id for item in before_delete_views if item.status == "disputed"
            ),
            "remains_unresolved": sum(
                item.status == "disputed" for item in before_delete_views
            ) == 2,
        },
        "read_only": {
            "replay_count": 100,
            "hash_unchanged": before_read_hash == after_read_hash,
        },
        "deletion": {
            "deletion_epoch": deletion.deletion_epoch,
            "closure_count": len(deletion.closure_ids),
            "closure_hash": deletion.receipt.closure_hash,
            "payloads_removed": deletion.receipt.removed_payload_count,
            "guard_content_free": all(
                "locus:" not in json.dumps(item, sort_keys=True) for item in guard.entries()
            ),
            "stale_worker_rejected": stale_publish_rejected,
            "live_zero": live_zero,
            "restart_zero": restart_zero,
            "rebuild_zero": rebuild_zero,
            "restore_zero": restore_zero,
            "restored_payload_count": restored_payload_count,
        },
        "recovery": {
            "live_frontier": live_frontier,
            "rebuild_frontier": rebuild.journal_frontier,
            "rebuild_logical_hash": rebuild.logical_hash,
        },
        "failure_injection": {
            "pending_guard_imported": _pending_guard_failure(
                root / "pending-guard-failure", fixture, base
            )
        },
    }
    result["normalized_hash"] = stable_hash(result)
    return result


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="locus-gate3-synthetic-") as temporary:
        result = run_gate(Path(temporary))
    print(canonical_bytes(result).decode("utf-8"))


if __name__ == "__main__":
    main()
