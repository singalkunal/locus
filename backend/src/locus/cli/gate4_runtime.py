"""Deterministic synthetic composition root for Gate 4 replay only."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping

from locus.context_plane import ContextCompilerV2, GovernedPullExecutorV2
from locus.contracts.canonical import stable_hash
from locus.contracts.models_v2 import (
    ContextEvidence,
    Episode,
    JournalEvent,
    MemoryPromotion,
    MemoryRelation,
)
from locus.control_plane import (
    GovernedRetrievalServiceV2,
    LocalTransportBindingV2,
    RetrievalPolicyV2,
    TransportIdentityResolverV2,
)
from locus.data_plane.correctness import PersistentMemoryCorrectnessPlane
from locus.data_plane.correctness.testing import DeterministicErasableFakeKeyProviderNotKeychain
from locus.data_plane.retrieval import WriterRetrievalAdapter
from locus.data_plane.storage import CanonicalJournalWriter, DeletionGuard, EvidenceVault
from locus.data_plane.storage.testing import (
    DeterministicFakeEnvelopeNotCryptography,
    InMemoryFakeDeletionWatermarkNotKeychain,
)


FIXTURE_PATH = (
    Path(__file__).resolve().parents[4]
    / "fixtures"
    / "gate4"
    / "synthetic-governed-retrieval.json"
)


@dataclass
class Gate4Runtime:
    writer: CanonicalJournalWriter
    correctness: PersistentMemoryCorrectnessPlane
    governance: GovernedRetrievalServiceV2
    executor: GovernedPullExecutorV2
    fixture: dict[str, Any]

    def close(self) -> None:
        self.writer.close()


def load_fixture(path: Path = FIXTURE_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _event(
    writer: CanonicalJournalWriter,
    *,
    event_type: str,
    subject_ids: tuple[str, ...],
    payload: Mapping[str, object],
    occurred_at: datetime,
    recorded_at: datetime,
    evidence_refs: tuple[str, ...] = (),
    actor_origin: str = "system",
    actor_role: str = "system_worker",
    authority_class: str = "observation",
) -> JournalEvent:
    health = writer.health()
    seq = health.journal_frontier + 1
    return JournalEvent(
        seq=seq,
        event_id=f"locus:journal_event:gate4-seed-{seq:03d}",
        event_type=event_type,
        occurred_at=occurred_at,
        recorded_at=recorded_at,
        actor_origin=actor_origin,
        actor_role=actor_role,
        subject_ids=subject_ids,
        idempotency_key=f"gate4-seed-{seq:03d}",
        authority_class=authority_class,
        payload_ref=f"locus:payload:gate4-seed-{seq:03d}",
        payload_hash=stable_hash(payload),
        evidence_refs=evidence_refs,
        correction_epoch=health.correction_epoch,
        deletion_epoch=health.deletion_epoch,
        policy_revision=1,
    )


def _seed_record(
    writer: CanonicalJournalWriter,
    record: Mapping[str, Any],
    *,
    base: datetime,
    ordinal: int,
) -> None:
    evidence_id = str(record["evidence_id"])
    observation_id = str(record["observation_id"])
    episode_id = str(record["episode_id"])
    memory_id = str(record["memory_id"])
    occurred_at = base + timedelta(minutes=ordinal * 10)
    admitted_at = occurred_at + timedelta(minutes=1)
    episode_at = occurred_at + timedelta(minutes=2)
    promoted_at = occurred_at + timedelta(minutes=3)
    evidence_text = str(record["evidence_text"])

    admission_payload = {
        "record_kind": "gate4_synthetic_admission",
        "observation_id": observation_id,
        "evidence_id": evidence_id,
    }
    writer.admit_evidence(
        event=_event(
            writer,
            event_type="ObservationAdmitted",
            subject_ids=(observation_id, evidence_id),
            payload=admission_payload,
            occurred_at=occurred_at,
            recorded_at=admitted_at,
            evidence_refs=(evidence_id,),
            actor_origin="acquisition",
            actor_role="acquisition_producer",
        ),
        evidence=ContextEvidence(
            evidence_id=evidence_id,
            excerpt=evidence_text,
            source_ref=str(record["source_ref"]),
            source_locator=str(record["source_locator"]),
            integrity_hash=stable_hash(evidence_text),
            author_origin="source",
            authority_class="source_statement",
        ),
        payload=evidence_text,
        observation_id=observation_id,
        occurred_at=occurred_at.isoformat(),
        recorded_at=admitted_at.isoformat(),
        modality="selected_text",
        acquired_by="synthetic_gate4_fixture",
        transformation_chain=("synthetic_fixture",),
        policy_decision_id="locus:policy_decision:gate4-seed",
        retention_class="explicit",
        event_payload=admission_payload,
    )

    episode = Episode(
        episode_id=episode_id,
        observation_ids=(observation_id,),
        evidence_refs=(evidence_id,),
        started_at=occurred_at,
        ended_at=episode_at,
        recorded_at=episode_at,
        boundary_basis="explicit_interaction",
        grounding_state="grounded",
        status="sealed",
    )
    episode_payload = {"record_kind": "gate4_synthetic_episode", "episode_id": episode_id}
    writer.append_event(
        _event(
            writer,
            event_type="EpisodeGrounded",
            subject_ids=(episode_id,),
            payload=episode_payload,
            occurred_at=episode_at,
            recorded_at=episode_at,
            evidence_refs=(evidence_id,),
        ),
        episode_payload,
        episode=episode,
    )

    promotion = MemoryPromotion(
        memory_id=memory_id,
        exact_statement=str(record["statement"]),
        kind="decision",
        evidence_refs=(evidence_id,),
        episode_refs=(episode_id,),
        candidate_id=f"locus:candidate:gate4-{record['slug']}",
        assertion_origin="source",
        authority_class="source_statement",
        grounding_state="entailed",
        valid_time_basis="source_explicit",
        valid_from=base + timedelta(minutes=int(record["valid_minute"])),
        promotion_basis="explicit_save",
        promoted_at=promoted_at,
        actor_origin="user",
        actor_role="confirmation_principal",
        actor_principal_id="locus:principal:gate4-user",
        idempotency_key=f"gate4-promotion-{record['slug']}",
    )
    relation_type = str(record["relation_type"])
    target = str(record.get("relation_target", episode_id))
    relation = MemoryRelation(
        relation_id=f"locus:relation:gate4-{record['slug']}",
        from_type="memory",
        from_id=memory_id,
        to_type="memory" if "relation_target" in record else "episode",
        to_id=target,
        relation_type=relation_type,
        origin="explicit_user",
        evidence_refs=(evidence_id,),
        confidence_basis=(
            ("conflict_present",)
            if relation_type == "contradicts"
            else ("user_confirmation",)
        ),
        valid_time_basis="unknown",
        recorded_from=promoted_at,
        status="disputed" if relation_type == "contradicts" else "current",
    )
    promotion_payload = {
        "record_kind": "gate4_synthetic_promotion",
        "memory_id": memory_id,
        "relation_id": relation.relation_id,
    }
    writer.append_event(
        _event(
            writer,
            event_type="MemoryPromoted",
            subject_ids=(memory_id, relation.relation_id),
            payload=promotion_payload,
            occurred_at=promoted_at,
            recorded_at=promoted_at,
            evidence_refs=(evidence_id,),
            actor_origin="user",
            actor_role="confirmation_principal",
            authority_class="source_statement",
        ),
        promotion_payload,
        promotion=promotion,
        relation=relation,
    )


def build_runtime(root: Path, fixture: Mapping[str, Any] | None = None) -> Gate4Runtime:
    loaded = dict(fixture or load_fixture())
    base = datetime.fromisoformat(str(loaded["clock_start"]))
    root.mkdir(parents=True, exist_ok=True)
    vault = EvidenceVault(
        root / "blobs",
        envelope=DeterministicFakeEnvelopeNotCryptography(),
        key_provider=DeterministicErasableFakeKeyProviderNotKeychain(),
    )
    guard = DeletionGuard(
        root / "recovery" / "deletions.log",
        watermark=InMemoryFakeDeletionWatermarkNotKeychain(),
    )
    writer = CanonicalJournalWriter(root, vault=vault, deletion_guard=guard)
    for ordinal, record in enumerate(loaded["records"]):
        _seed_record(writer, record, base=base, ordinal=ordinal)
    writer.rebuild_projections()

    correctness = PersistentMemoryCorrectnessPlane(writer, lambda: base + timedelta(hours=2))
    adapter = WriterRetrievalAdapter(writer, correctness)
    compiler = ContextCompilerV2(lambda: base + timedelta(hours=3))
    policy = RetrievalPolicyV2(
        policy_revision=1,
        excluded_source_refs=(str(loaded["excluded_source_ref"]),),
    )
    identities = TransportIdentityResolverV2(
        (
            LocalTransportBindingV2(
                binding_ref="gate4-native-binding",
                client_id="codex",
                principal_id="locus:principal:gate4-codex",
                authenticated_role="ordinary_client",
                transport_session_ref="locus:session:gate4-native",
            ),
            LocalTransportBindingV2(
                binding_ref="gate4-cli-binding",
                client_id="codex",
                principal_id="locus:principal:gate4-codex",
                authenticated_role="ordinary_client",
                transport_session_ref="locus:session:gate4-cli",
            ),
            LocalTransportBindingV2(
                binding_ref="gate4-mcp-binding",
                client_id="codex",
                principal_id="locus:principal:gate4-codex",
                authenticated_role="ordinary_client",
                transport_session_ref="locus:session:gate4-mcp",
            ),
        )
    )
    governance = GovernedRetrievalServiceV2(
        writer,
        adapter,
        compiler,
        lambda: base + timedelta(hours=3),
        policy=policy,
    )
    return Gate4Runtime(
        writer=writer,
        correctness=correctness,
        governance=governance,
        executor=GovernedPullExecutorV2(identities, governance),
        fixture=loaded,
    )
