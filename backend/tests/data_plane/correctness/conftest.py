from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from locus.contracts.auth_v2 import FixtureTransportIdentityResolverV2
from locus.contracts.canonical import stable_hash
from locus.contracts.models_v2 import (
    ContextEvidence,
    Episode,
    JournalEvent,
    MemoryPromotion,
    MemoryRelation,
    OperationV2,
    WireAgentContextRequest,
)
from locus.data_plane.correctness.plane import PersistentMemoryCorrectnessPlane
from locus.data_plane.correctness.testing import (
    DeterministicErasableFakeKeyProviderNotKeychain,
)
from locus.data_plane.storage import CanonicalJournalWriter, DeletionGuard, EvidenceVault
from locus.data_plane.storage.testing import (
    DeterministicFakeEnvelopeNotCryptography,
    InMemoryFakeDeletionWatermarkNotKeychain,
)


BASE = datetime(2026, 8, 1, 9, 0, tzinfo=timezone.utc)
OBSERVATION_ID = "locus:observation:gate3-bill-317"
EVIDENCE_ID = "locus:evidence:gate3-bill-317"
EPISODE_ID = "locus:episode:gate3-bill-317"
MEMORY_ID = "locus:memory:gate3-bill-317-original"
RELATION_ID = "locus:relation:gate3-bill-317-derived"
EVIDENCE_TEXT = "BILL-317 uses exponential retry backoff."


def make_event(
    *,
    seq: int,
    event_type: str,
    subject_ids: tuple[str, ...],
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
        event_id=f"locus:journal_event:gate3-seed-{seq:03d}",
        event_type=event_type,
        occurred_at=at,
        recorded_at=at,
        actor_origin=actor_origin,
        actor_role=actor_role,
        subject_ids=subject_ids,
        idempotency_key=f"gate3-seed-{seq:03d}",
        authority_class=authority_class,
        payload_ref=f"locus:payload:gate3-seed-{seq:03d}",
        payload_hash=stable_hash(payload),
        evidence_refs=evidence_refs,
        correction_epoch=correction_epoch,
        deletion_epoch=deletion_epoch,
        policy_revision=1,
    )


def dependencies(
    root: Path,
    *,
    watermark: InMemoryFakeDeletionWatermarkNotKeychain | None = None,
    keys: DeterministicErasableFakeKeyProviderNotKeychain | None = None,
    failpoint=None,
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


def seed(writer: CanonicalJournalWriter) -> MemoryPromotion:
    admission_payload = {
        "record_kind": "gate3_synthetic_admission",
        "observation_id": OBSERVATION_ID,
        "evidence_id": EVIDENCE_ID,
    }
    admission = make_event(
        seq=1,
        event_type="ObservationAdmitted",
        subject_ids=(OBSERVATION_ID, EVIDENCE_ID),
        payload=admission_payload,
        at=BASE,
        evidence_refs=(EVIDENCE_ID,),
        actor_origin="acquisition",
        actor_role="acquisition_producer",
    )
    evidence = ContextEvidence(
        evidence_id=EVIDENCE_ID,
        excerpt=EVIDENCE_TEXT,
        source_ref="locus:source:gate3-bill-317",
        source_locator="line:1",
        integrity_hash=stable_hash(EVIDENCE_TEXT),
        author_origin="source",
        authority_class="source_statement",
    )
    writer.admit_evidence(
        event=admission,
        evidence=evidence,
        payload=EVIDENCE_TEXT,
        observation_id=OBSERVATION_ID,
        occurred_at=BASE.isoformat(),
        recorded_at=BASE.isoformat(),
        modality="selected_text",
        acquired_by="selection",
        transformation_chain=("synthetic_fixture",),
        policy_decision_id="locus:policy_decision:gate3-admit",
        retention_class="explicit",
        event_payload=admission_payload,
    )
    episode = Episode(
        episode_id=EPISODE_ID,
        observation_ids=(OBSERVATION_ID,),
        evidence_refs=(EVIDENCE_ID,),
        started_at=BASE,
        ended_at=BASE + timedelta(minutes=1),
        recorded_at=BASE + timedelta(minutes=2),
        boundary_basis="explicit_interaction",
        grounding_state="grounded",
        status="sealed",
    )
    episode_payload = {"record_kind": "gate3_synthetic_episode", "episode_id": EPISODE_ID}
    writer.append_event(
        make_event(
            seq=2,
            event_type="EpisodeGrounded",
            subject_ids=(EPISODE_ID,),
            payload=episode_payload,
            at=BASE + timedelta(minutes=2),
            evidence_refs=(EVIDENCE_ID,),
        ),
        episode_payload,
        episode=episode,
    )
    promotion = MemoryPromotion(
        memory_id=MEMORY_ID,
        exact_statement="Keep exponential retry backoff for BILL-317.",
        kind="decision",
        evidence_refs=(EVIDENCE_ID,),
        episode_refs=(EPISODE_ID,),
        candidate_id="locus:candidate:gate3-bill-317-original",
        assertion_origin="user",
        authority_class="user_statement",
        grounding_state="user_stated",
        valid_time_basis="user_explicit",
        valid_from=BASE,
        promotion_basis="explicit_save",
        promoted_at=BASE + timedelta(minutes=3),
        actor_origin="user",
        actor_role="confirmation_principal",
        actor_principal_id="locus:principal:user-confirmation",
        idempotency_key="gate3-seed-promotion",
    )
    relation = MemoryRelation(
        relation_id=RELATION_ID,
        from_type="memory",
        from_id=MEMORY_ID,
        to_type="episode",
        to_id=EPISODE_ID,
        relation_type="derived_from",
        origin="explicit_user",
        evidence_refs=(EVIDENCE_ID,),
        confidence_basis=("user_confirmation",),
        valid_time_basis="unknown",
        recorded_from=BASE + timedelta(minutes=3),
        status="current",
    )
    promotion_payload = {
        "record_kind": "gate3_synthetic_promotion",
        "memory_id": MEMORY_ID,
        "statement_hash": stable_hash(promotion.exact_statement),
    }
    writer.append_event(
        make_event(
            seq=3,
            event_type="MemoryPromoted",
            subject_ids=(MEMORY_ID, RELATION_ID),
            payload=promotion_payload,
            at=BASE + timedelta(minutes=3),
            evidence_refs=(EVIDENCE_ID,),
            actor_origin="user",
            actor_role="confirmation_principal",
            authority_class="user_statement",
        ),
        promotion_payload,
        promotion=promotion,
        relation=relation,
    )
    writer.rebuild_projections()
    return promotion


def principal(binding: str, operation: OperationV2, ordinal: int = 1):
    wire = WireAgentContextRequest(
        operation=operation,
        request_id=f"locus:request:gate3-{ordinal:03d}",
        payload={},
    )
    return FixtureTransportIdentityResolverV2().authenticate(binding, wire)


@pytest.fixture
def correctness(tmp_path: Path):
    root = tmp_path / "memory"
    writer, vault, guard, watermark, keys = dependencies(root)
    seed(writer)
    plane = PersistentMemoryCorrectnessPlane(
        writer,
        lambda: BASE + timedelta(minutes=30),
        policy_revision=1,
    )
    try:
        yield plane, writer, vault, guard, watermark, keys, root
    finally:
        writer.close()
