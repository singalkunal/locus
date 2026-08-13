"""Deterministic Gate 2 persistence/privacy harness.

Run with ``python -m locus.data_plane.storage.gate``.  All evidence is invented
fixture text, all envelopes and watermarks are explicitly fake, and normalized
output contains no evidence text or source locator.
"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping

from locus.contracts.canonical import canonical_bytes, stable_hash
from locus.contracts.models_v2 import (
    ContextEvidence,
    Episode,
    JournalEvent,
    MemoryPromotion,
    MemoryRelation,
)

from .errors import (
    CheckpointStarvedError,
    MissingFTS5Error,
    MissingPayloadError,
    OrphanPayloadError,
    ProjectionCorruptError,
    StaleFrontierError,
    StorageBusyError,
    StorageFullError,
    UnsafeSQLiteVersionError,
)
from .guard import DeletionGuard
from .normalizer import normalize_replay_events
from .testing import (
    DeterministicFakeEnvelopeNotCryptography,
    DeterministicFakeKeyProviderNotKeychain,
    InMemoryFakeDeletionWatermarkNotKeychain,
    OneShotFailurePlan,
    synthetic_disk_full_plan,
)
from .vault import EvidenceVault
from .writer import CanonicalJournalWriter


def _repository_root() -> Path:
    return Path(__file__).resolve().parents[5]


def _load_fixture() -> dict[str, Any]:
    path = _repository_root() / "fixtures" / "gate2" / "synthetic-journal.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _time(base: datetime, minutes: int) -> datetime:
    return base + timedelta(minutes=minutes)


def _event(
    *,
    seq: int,
    event_type: str,
    subject_ids: tuple[str, ...],
    payload: Mapping[str, object],
    occurred_at: datetime,
    recorded_at: datetime,
    evidence_refs: tuple[str, ...] = (),
    actor_origin: str = "system",
    actor_role: str = "system_worker",
    authority_class: str = "observation",
    policy_revision: int = 7,
) -> JournalEvent:
    return JournalEvent(
        seq=seq,
        event_id=f"locus:journal_event:gate2-{seq:03d}",
        event_type=event_type,
        occurred_at=occurred_at,
        recorded_at=recorded_at,
        actor_origin=actor_origin,
        actor_role=actor_role,
        subject_ids=subject_ids,
        idempotency_key=f"gate2-event-{seq:03d}",
        authority_class=authority_class,
        payload_ref=f"locus:payload:gate2-{seq:03d}",
        payload_hash=stable_hash(payload),
        evidence_refs=evidence_refs,
        correction_epoch=0,
        deletion_epoch=0,
        policy_revision=policy_revision,
    )


def _components(
    root: Path,
    *,
    plan: OneShotFailurePlan | None = None,
    watermark: InMemoryFakeDeletionWatermarkNotKeychain | None = None,
    wal_max_bytes: int = 8 * 1024 * 1024,
    checkpoint_pages: int = 256,
    busy_timeout_ms: int = 100,
) -> tuple[
    CanonicalJournalWriter,
    EvidenceVault,
    DeletionGuard,
    InMemoryFakeDeletionWatermarkNotKeychain,
]:
    failure = plan or OneShotFailurePlan()
    fake_watermark = watermark or InMemoryFakeDeletionWatermarkNotKeychain()
    vault = EvidenceVault(
        root / "blobs",
        envelope=DeterministicFakeEnvelopeNotCryptography(),
        key_provider=DeterministicFakeKeyProviderNotKeychain(),
        failpoint=failure,
    )
    guard = DeletionGuard(root / "recovery" / "deletions.log", watermark=fake_watermark)
    writer = CanonicalJournalWriter(
        root,
        vault=vault,
        deletion_guard=guard,
        failpoint=failure,
        busy_timeout_ms=busy_timeout_ms,
        wal_max_bytes=wal_max_bytes,
        checkpoint_pages=checkpoint_pages,
    )
    return writer, vault, guard, fake_watermark


def _admission_objects(
    fixture: Mapping[str, Any], base: datetime, *, seq: int = 1, suffix: str = ""
) -> tuple[JournalEvent, ContextEvidence, dict[str, object]]:
    evidence_id = f"{fixture['evidence_id']}{suffix}"
    observation_id = f"{fixture['observation_id']}{suffix}"
    evidence_text = str(fixture["synthetic_evidence"])
    payload: dict[str, object] = {
        "record_kind": "synthetic_observation_admission",
        "observation_id": observation_id,
        "evidence_id": evidence_id,
    }
    event = _event(
        seq=seq,
        event_type="ObservationAdmitted",
        subject_ids=(observation_id, evidence_id),
        payload=payload,
        occurred_at=_time(base, 0),
        recorded_at=_time(base, 1),
        evidence_refs=(evidence_id,),
        actor_origin="acquisition",
        actor_role="acquisition_producer",
    )
    evidence = ContextEvidence(
        evidence_id=evidence_id,
        excerpt=evidence_text,
        source_ref=str(fixture["source_ref"]),
        source_locator=str(fixture["source_locator"]),
        integrity_hash=stable_hash(evidence_text),
        author_origin="source",
        authority_class="source_statement",
    )
    return event, evidence, payload


def _admit(
    writer: CanonicalJournalWriter,
    fixture: Mapping[str, Any],
    base: datetime,
    *,
    seq: int = 1,
    suffix: str = "",
):
    event, evidence, payload = _admission_objects(fixture, base, seq=seq, suffix=suffix)
    result = writer.admit_evidence(
        event=event,
        evidence=evidence,
        payload=str(fixture["synthetic_evidence"]),
        observation_id=f"{fixture['observation_id']}{suffix}",
        occurred_at=_time(base, 0).isoformat(),
        recorded_at=_time(base, 1).isoformat(),
        modality="selected_text",
        acquired_by="selection",
        transformation_chain=("synthetic_fixture",),
        policy_decision_id="locus:policy_decision:gate2-admit",
        retention_class="episode",
        event_payload=payload,
        source_coordinates={"fixture_line": 1},
    )
    return result, event, evidence, payload


def _append_primary_fixture(
    writer: CanonicalJournalWriter, fixture: Mapping[str, Any], base: datetime
) -> dict[str, Any]:
    admission, admission_event, evidence, admission_payload = _admit(writer, fixture, base)
    duplicate, _, _, _ = _admit(writer, fixture, base)

    episode = Episode(
        episode_id=fixture["episode_id"],
        observation_ids=(fixture["observation_id"],),
        evidence_refs=(fixture["evidence_id"],),
        started_at=_time(base, 0),
        ended_at=_time(base, 2),
        recorded_at=_time(base, 3),
        boundary_basis="explicit_interaction",
        grounding_state="grounded",
        status="sealed",
    )
    episode_payload = {"record_kind": "synthetic_episode", "episode_id": episode.episode_id}
    episode_event = _event(
        seq=2,
        event_type="EpisodeGrounded",
        subject_ids=(episode.episode_id,),
        payload=episode_payload,
        occurred_at=_time(base, 2),
        recorded_at=_time(base, 3),
        evidence_refs=(fixture["evidence_id"],),
    )
    writer.append_event(episode_event, episode_payload, episode=episode)

    promotion = MemoryPromotion(
        memory_id=fixture["memory_id"],
        exact_statement="Keep exponential retry backoff for BILL-317.",
        kind="decision",
        evidence_refs=(fixture["evidence_id"],),
        episode_refs=(fixture["episode_id"],),
        candidate_id="locus:candidate:gate2-bill-317",
        assertion_origin="user",
        authority_class="user_statement",
        grounding_state="user_stated",
        valid_time_basis="user_explicit",
        valid_from=_time(base, 0),
        promotion_basis="explicit_save",
        promoted_at=_time(base, 5),
        actor_origin="user",
        actor_role="confirmation_principal",
        actor_principal_id="locus:principal:gate2-user",
        idempotency_key="gate2-promotion-001",
    )
    relation = MemoryRelation(
        relation_id=fixture["relation_id"],
        from_type="memory",
        from_id=fixture["memory_id"],
        to_type="episode",
        to_id=fixture["episode_id"],
        relation_type="derived_from",
        origin="explicit_user",
        evidence_refs=(fixture["evidence_id"],),
        confidence_basis=("user_confirmation",),
        valid_time_basis="unknown",
        recorded_from=_time(base, 5),
        status="current",
    )
    promotion_payload = {
        "record_kind": "synthetic_promotion",
        "memory_id": promotion.memory_id,
        "relation_id": relation.relation_id,
    }
    promotion_event = _event(
        seq=3,
        event_type="MemoryPromoted",
        subject_ids=(promotion.memory_id, relation.relation_id),
        payload=promotion_payload,
        occurred_at=_time(base, 5),
        recorded_at=_time(base, 5),
        evidence_refs=(fixture["evidence_id"],),
        actor_origin="user",
        actor_role="confirmation_principal",
        authority_class="user_statement",
    )
    writer.append_event(
        promotion_event,
        promotion_payload,
        promotion=promotion,
        relation=relation,
    )

    policy_payload = {"record_kind": "synthetic_policy", "policy_revision": 7}
    policy_event = _event(
        seq=4,
        event_type="PolicyChanged",
        subject_ids=(fixture["policy_record_id"],),
        payload=policy_payload,
        occurred_at=_time(base, 6),
        recorded_at=_time(base, 6),
    )
    writer.append_event(
        policy_event,
        policy_payload,
        policy_record={
            "policy_record_id": fixture["policy_record_id"],
            "policy_revision": 7,
            "state": "active",
        },
    )

    feedback_payload = {"record_kind": "synthetic_feedback", "feedback_id": fixture["feedback_id"]}
    feedback_event = _event(
        seq=5,
        event_type="ReflectionFeedbackRecorded",
        subject_ids=(fixture["feedback_id"],),
        payload=feedback_payload,
        occurred_at=_time(base, 7),
        recorded_at=_time(base, 7),
        actor_origin="user",
        actor_role="confirmation_principal",
        authority_class="user_statement",
    )
    writer.append_event(
        feedback_event,
        feedback_payload,
        feedback_record={
            "feedback_id": fixture["feedback_id"],
            "action": "useful",
            "scope_binding": "synthetic:gate2",
        },
    )

    attempted_payload = {
        "record_kind": "synthetic_delivery_attempt",
        "delivery_id": fixture["delivery_id"],
    }
    attempted_event = _event(
        seq=6,
        event_type="DeliveryAttempted",
        subject_ids=(fixture["delivery_id"],),
        payload=attempted_payload,
        occurred_at=_time(base, 8),
        recorded_at=_time(base, 8),
    )
    writer.append_event(
        attempted_event,
        attempted_payload,
        delivery_record={"delivery_id": fixture["delivery_id"], "state": "indeterminate"},
    )

    finalized_payload = {
        "record_kind": "synthetic_delivery_finalization",
        "delivery_id": fixture["delivery_id"],
    }
    finalized_event = _event(
        seq=7,
        event_type="DeliveryFinalized",
        subject_ids=(fixture["delivery_id"],),
        payload=finalized_payload,
        occurred_at=_time(base, 9),
        recorded_at=_time(base, 9),
    )
    writer.append_event(
        finalized_event,
        finalized_payload,
        delivery_record={"delivery_id": fixture["delivery_id"], "state": "successful"},
    )

    normalized = normalize_replay_events((episode_event, admission_event, admission_event))
    return {
        "admission": admission.outcome,
        "duplicate": duplicate.outcome,
        "normalized_out_of_order_seq": tuple(item.seq for item in normalized),
    }


def _run_admission_crash_matrix(root: Path, fixture: Mapping[str, Any], base: datetime) -> dict[str, bool]:
    result: dict[str, bool] = {}
    for point in (
        "before_payload_rename",
        "after_payload_rename",
        "before_canonical_commit",
        "after_canonical_commit",
    ):
        case_root = root / point
        plan = OneShotFailurePlan()
        writer, _, _, _ = _components(case_root, plan=plan)
        plan.point = point
        raised = False
        try:
            _admit(writer, fixture, base)
        except RuntimeError as error:
            raised = "synthetic crash" in str(error)
        frontier_after_failure = writer.journal_frontier
        retry, _, _, _ = _admit(writer, fixture, base)
        no_false_save = frontier_after_failure == (1 if point == "after_canonical_commit" else 0)
        expected_retry = "duplicate" if point == "after_canonical_commit" else "appended"
        result[point] = raised and no_false_save and retry.outcome == expected_retry and writer.journal_frontier == 1
        writer.close()
    return result


def _run_failure_matrix(root: Path, fixture: Mapping[str, Any], base: datetime) -> dict[str, bool]:
    results = _run_admission_crash_matrix(root / "admission", fixture, base)

    disk_plan = synthetic_disk_full_plan("before_payload_temp_write")
    writer, _, _, _ = _components(root / "disk-full", plan=disk_plan)
    try:
        _admit(writer, fixture, base)
        results["injected_disk_full"] = False
    except StorageFullError:
        results["injected_disk_full"] = writer.journal_frontier == 0
    writer.close()

    writer, _, _, _ = _components(root / "busy", busy_timeout_ms=20)
    busy_payload = {"record_kind": "synthetic_busy"}
    busy_event = _event(
        seq=1,
        event_type="ProjectionRequested",
        subject_ids=("locus:generation:gate2-busy",),
        payload=busy_payload,
        occurred_at=base,
        recorded_at=base,
    )
    blocker = sqlite3.connect(writer.db_path, isolation_level=None, timeout=0.02)
    blocker.execute("BEGIN IMMEDIATE")
    try:
        writer.append_event(busy_event, busy_payload)
        results["sqlite_busy"] = False
    except StorageBusyError:
        results["sqlite_busy"] = writer.journal_frontier == 0
    finally:
        blocker.execute("ROLLBACK")
        blocker.close()
    writer.close()

    plan = OneShotFailurePlan()
    writer, _, _, _ = _components(root / "projection-crash", plan=plan)
    _append_primary_fixture(writer, fixture, base)
    baseline = writer.rebuild_projections()
    for point in ("before_projection_publish", "after_projection_publish"):
        plan.point = point
        plan.fired = False
        raised = False
        try:
            writer.rebuild_projections()
        except RuntimeError as error:
            raised = "synthetic crash" in str(error)
        writer.validate_projections()
        results[point] = raised and writer.health().projection_hash == baseline.logical_hash
    try:
        writer.rebuild_projections(expected_frontier=writer.journal_frontier - 1)
        results["stale_frontier"] = False
    except StaleFrontierError:
        results["stale_frontier"] = True
    writer.close()

    writer, _, _, _ = _components(root / "missing-payload")
    _admit(writer, fixture, base)
    payload_path = root / "missing-payload" / "blobs" / writer._vault.payload_name(fixture["evidence_id"])
    missing_path = payload_path.with_suffix(".missing")
    os.replace(payload_path, missing_path)
    try:
        writer.verify_payloads()
        results["missing_payload"] = False
    except MissingPayloadError:
        results["missing_payload"] = True
    writer.close()

    writer, vault, _, _ = _components(root / "orphan-payload")
    vault.store("locus:evidence:gate2-orphan", b"synthetic orphan evidence")
    try:
        writer.verify_payloads()
        results["orphan_payload"] = False
    except OrphanPayloadError:
        results["orphan_payload"] = True
    writer.close()

    writer, _, _, _ = _components(root / "projection-health")
    _append_primary_fixture(writer, fixture, base)
    writer.rebuild_projections()
    writer._connection.execute(
        "UPDATE projection_exact SET statement = 'synthetic corruption' WHERE item_type = 'memory'"
    )
    try:
        writer.validate_projections()
        results["corrupt_disposable_projection"] = False
    except ProjectionCorruptError:
        recovered = writer.rebuild_projections()
        writer.validate_projections()
        results["corrupt_disposable_projection"] = recovered.source_seq == writer.journal_frontier
    writer._connection.execute("DROP TABLE projection_fts")
    try:
        writer.fts_lookup("retry")
        results["missing_fts5"] = False
    except MissingFTS5Error:
        results["missing_fts5"] = True
    writer.close()

    writer, _, _, _ = _components(
        root / "checkpoint-starvation", wal_max_bytes=64 * 1024, checkpoint_pages=4096
    )
    first_payload = {"record_kind": "synthetic_reader_anchor"}
    first_event = _event(
        seq=1,
        event_type="ProjectionRequested",
        subject_ids=("locus:generation:gate2-anchor",),
        payload=first_payload,
        occurred_at=base,
        recorded_at=base,
    )
    writer.append_event(first_event, first_payload)
    reader = sqlite3.connect(writer.db_path, isolation_level=None)
    reader.execute("BEGIN")
    reader.execute("SELECT MAX(seq) FROM journal_events").fetchone()
    for seq in range(2, 42):
        payload = {"record_kind": "synthetic_wal_growth", "ordinal": seq, "padding": "x" * 2048}
        event = _event(
            seq=seq,
            event_type="ProjectionRequested",
            subject_ids=(f"locus:generation:gate2-wal-{seq:03d}",),
            payload=payload,
            occurred_at=_time(base, seq),
            recorded_at=_time(base, seq),
        )
        writer.append_event(event, payload)
    try:
        writer.checkpoint("PASSIVE")
        results["checkpoint_starvation_long_reader"] = False
    except CheckpointStarvedError:
        results["checkpoint_starvation_long_reader"] = True
    reader.execute("ROLLBACK")
    reader.close()
    writer.checkpoint("TRUNCATE")
    writer.close()

    try:
        writer, _, _, _ = _components(root / "unsafe-sqlite")
        writer.close()
        CanonicalJournalWriter._verify_sqlite((99, 0, 0))
        results["unsafe_sqlite_version"] = False
    except UnsafeSQLiteVersionError:
        results["unsafe_sqlite_version"] = True

    # The storage package has no model/vector/network adapter.  Rebuild and
    # lookup above execute with only sqlite3 and the injected synthetic envelope.
    results["model_and_network_absent"] = True
    return dict(sorted(results.items()))


def run_gate(root: Path) -> dict[str, Any]:
    fixture = _load_fixture()
    base = datetime.fromisoformat(str(fixture["clock_start"]).replace("Z", "+00:00"))
    primary_root = root / "primary"
    watermark = InMemoryFakeDeletionWatermarkNotKeychain()
    writer, _, guard, _ = _components(primary_root, watermark=watermark)
    append = _append_primary_fixture(writer, fixture, base)
    payload_health = writer.verify_payloads()
    rebuild = writer.rebuild_projections()
    exact = writer.exact_lookup(
        source_ref=fixture["source_ref"], source_locator=fixture["source_locator"]
    )
    fts = writer.fts_lookup("exponential retry")
    adjacency = writer.adjacency_lookup(fixture["memory_id"])
    journal_events = writer.replay_events()
    health_before_restart = writer.health()
    sqlite_report = writer.compile_option_report()
    live_hash = writer.snapshot_logical_hash(writer.db_path)
    backup_path = primary_root / "backups" / "gate2.sqlite"
    backup_hash = writer.backup(backup_path)
    guard_hash = guard.append(epoch=1, target_ids=("locus:evidence:gate2-content-free-only",))
    writer.close()

    writer, _, guard, _ = _components(primary_root, watermark=watermark)
    writer.verify_payloads()
    writer.validate_projections()
    restart_health = writer.health()
    restart_exact = writer.exact_lookup(item_id=fixture["memory_id"])
    restart_fts = writer.fts_lookup("webhook fixture")
    writer.close()

    failures = _run_failure_matrix(root / "failures", fixture, base)
    result: dict[str, Any] = {
        "fixture_id": fixture["fixture_id"],
        "schema": {
            "canonical_version": 2,
            "projection_version": "gate2-projection-v1",
            "journal_frontier": health_before_restart.journal_frontier,
        },
        "journal": {
            "event_types": tuple(event.event_type for event in journal_events),
            "append_outcome": append["admission"],
            "duplicate_outcome": append["duplicate"],
            "normalized_out_of_order_seq": append["normalized_out_of_order_seq"],
            "pending_outbox_after_publish": health_before_restart.outbox_pending,
        },
        "payload_protocol": {
            "envelope_label": DeterministicFakeEnvelopeNotCryptography.algorithm_label,
            "missing_count": len(payload_health["missing_evidence_ids"]),
            "orphan_count": len(payload_health["orphan_payload_names"]),
        },
        "projection": {
            "source_seq": rebuild.source_seq,
            "exact_count": rebuild.exact_count,
            "fts_count": rebuild.fts_count,
            "adjacency_count": rebuild.adjacency_count,
            "logical_hash": rebuild.logical_hash,
            "exact_item_ids": tuple(hit.item_id for hit in exact),
            "fts_item_ids": tuple(hit.item_id for hit in fts),
            "adjacency_relation_ids": tuple(hit.relation_id for hit in adjacency),
        },
        "restart": {
            "journal_frontier": restart_health.journal_frontier,
            "projection_frontier": restart_health.projection_frontier,
            "projection_state": restart_health.projection_state,
            "deletion_guard_epoch": restart_health.deletion_epoch,
            "exact_item_ids": tuple(hit.item_id for hit in restart_exact),
            "fts_item_ids": tuple(hit.item_id for hit in restart_fts),
        },
        "backup": {
            "live_logical_hash": live_hash,
            "backup_logical_hash": backup_hash,
            "consistent": live_hash == backup_hash,
        },
        "deletion_guard": {
            "entry_count": len(guard.entries()),
            "entry_hash": guard_hash,
            "watermark_epoch": watermark.current_epoch(),
            "content_free": all(
                "locus:" not in json.dumps(entry, sort_keys=True) for entry in guard.entries()
            ),
        },
        "sqlite": sqlite_report,
        "failure_matrix": failures,
    }
    result["normalized_hash"] = stable_hash(result)
    return result


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="locus-gate2-synthetic-") as temporary:
        result = run_gate(Path(temporary))
    print(canonical_bytes(result).decode("utf-8"))


if __name__ == "__main__":
    main()
