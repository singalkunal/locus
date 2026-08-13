"""Governance-owned admission and explicit synthetic promotion for Gate 5."""

from __future__ import annotations

from datetime import timedelta

from locus.contracts.auth_v2 import PromotionAuthorityV2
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

from .models import NativeEvidenceV2, NativeIngressV2
from .runtime import Gate5Runtime


_FORBIDDEN_BUNDLES = {
    "com.openai.codex",
    "com.openai.codex-app",
    "com.openai.chat",
    "com.locus.app",
    "dev.codex.app",
    "dev.locus.app",
    "local.locus.app",
}


class Gate5AdmissionGovernance:
    """Rejects excluded sources before payload access and calls only writer APIs."""

    def __init__(self, runtime: Gate5Runtime) -> None:
        self.runtime = runtime

    def _principal(self, binding: str, operation: OperationV2):
        return self.runtime.identities.authenticate(
            binding,
            WireAgentContextRequest(
                operation=operation,
                request_id=f"locus:request:gate5-{operation}-{self.runtime.writer.journal_frontier + 1}",
                payload={},
            ),
        )

    def _event(
        self,
        *,
        event_type: str,
        subject_ids: tuple[str, ...],
        payload: object,
        occurred_at,
        actor_origin: str = "system",
        actor_role: str = "system_worker",
        authority_class: str = "observation",
        evidence_refs: tuple[str, ...] = (),
    ) -> JournalEvent:
        health = self.runtime.writer.health()
        seq = health.journal_frontier + 1
        return JournalEvent(
            seq=seq,
            event_id=f"locus:journal_event:gate5-{seq:016d}",
            event_type=event_type,
            occurred_at=occurred_at,
            recorded_at=self.runtime.clock(),
            actor_origin=actor_origin,
            actor_role=actor_role,
            subject_ids=subject_ids,
            idempotency_key=f"gate5-{event_type.casefold()}-{seq:016d}",
            authority_class=authority_class,
            payload_ref=f"locus:payload:gate5-{seq:016d}",
            payload_hash=stable_hash(payload),
            evidence_refs=evidence_refs,
            correction_epoch=health.correction_epoch,
            deletion_epoch=health.deletion_epoch,
            policy_revision=1,
        )

    def _admit(self, item: NativeEvidenceV2) -> None:
        producer = self._principal("gate5-native-producer-binding", OperationV2.ADMIT)
        if producer.authenticated_role != "acquisition_producer" or "observation.admit" not in producer.effective_scopes:
            raise ValueError("native admission authority is unavailable")
        if item.application_bundle_id.casefold() in _FORBIDDEN_BUNDLES:
            raise ValueError("source is excluded before persistence")
        plaintext = item.plaintext()
        payload = {
            "record_kind": "gate5_native_admission",
            "observation_id": item.observation_id,
            "evidence_id": item.evidence_id,
            "source_policy": "eligible",
        }
        event = self._event(
            event_type="ObservationAdmitted",
            subject_ids=(item.observation_id, item.evidence_id),
            payload=payload,
            occurred_at=item.occurred_at,
            actor_origin="acquisition",
            actor_role="acquisition_producer",
            authority_class=item.authority_class,
            evidence_refs=(item.evidence_id,),
        )
        self.runtime.writer.admit_evidence(
            event=event,
            evidence=ContextEvidence(
                evidence_id=item.evidence_id,
                excerpt=plaintext,
                source_ref=item.source_ref,
                source_locator=item.source_locator,
                integrity_hash=stable_hash(plaintext),
                author_origin=item.author_origin,
                authority_class=item.authority_class,
            ),
            payload=plaintext,
            observation_id=item.observation_id,
            occurred_at=item.occurred_at.isoformat(),
            recorded_at=self.runtime.clock().isoformat(),
            modality=item.modality,
            acquired_by="native_gate5_v2",
            transformation_chain=item.transformation_chain,
            policy_decision_id="locus:policy_decision:gate5-native-source-eligible",
            retention_class="episode",
            event_payload=payload,
            source_coordinates={
                "application_bundle_id": item.application_bundle_id,
                "native_content_sha256": item.content_sha256,
            },
        )

    def _episode(self, ingress: NativeIngressV2, evidence: tuple[NativeEvidenceV2, ...], suffix: str) -> Episode:
        started = min(item.occurred_at for item in evidence)
        ended = max(item.occurred_at for item in evidence)
        episode = Episode(
            episode_id=f"locus:episode:gate5-{suffix}",
            observation_ids=tuple(item.observation_id for item in evidence),
            evidence_refs=tuple(item.evidence_id for item in evidence),
            started_at=started,
            ended_at=ended,
            recorded_at=self.runtime.clock(),
            boundary_basis="explicit_interaction",
            grounding_state="grounded",
            status="sealed",
        )
        payload = {"record_kind": "gate5_grounded_episode", "episode_id": episode.episode_id}
        self.runtime.writer.append_event(
            self._event(
                event_type="EpisodeGrounded",
                subject_ids=(episode.episode_id,),
                payload=payload,
                occurred_at=ended,
                evidence_refs=episode.evidence_refs,
            ),
            payload,
            episode=episode,
        )
        return episode

    def _promote(
        self,
        *,
        authority: PromotionAuthorityV2,
        episode: Episode,
        evidence: NativeEvidenceV2,
        memory_id: str,
        statement: str,
        slug: str,
    ) -> MemoryPromotion:
        ordinary = self._principal("gate5-native-destination-binding", OperationV2.PROPOSE_SAVE)
        confirmation = self._principal(
            "gate5-native-confirmation-binding", OperationV2.ISSUE_GRANT
        )
        proposal = authority.propose(
            ordinary,
            target_candidate_id=f"locus:candidate:gate5-{slug}",
            exact_statement=statement,
            evidence_refs=(evidence.evidence_id,),
            visible_target="Local Locus memory",
            visible_effect="Save one cited synthetic assertion",
        )
        grant = authority.issue_grant(
            confirmation, proposal.proposal_id, proposal.proposal_hash
        )
        authority.authorize_commit(
            confirmation,
            proposal_id=proposal.proposal_id,
            proposal_hash=proposal.proposal_hash,
            grant_id=grant.grant_id,
            correction_epoch=self.runtime.correctness.correction_epoch,
            deletion_epoch=self.runtime.correctness.deletion_epoch,
        )
        promotion = MemoryPromotion(
            memory_id=memory_id,
            exact_statement=statement,
            kind="decision",
            evidence_refs=(evidence.evidence_id,),
            episode_refs=(episode.episode_id,),
            candidate_id=proposal.target_candidate_id,
            assertion_origin="source",
            authority_class="source_statement",
            grounding_state="entailed",
            valid_time_basis="source_explicit",
            valid_from=evidence.occurred_at - timedelta(days=2),
            promotion_basis="explicit_save",
            promoted_at=self.runtime.clock(),
            actor_origin="user",
            actor_role="confirmation_principal",
            actor_principal_id=confirmation.principal_id,
            idempotency_key=f"gate5-promotion-{slug}",
        )
        payload = {"record_kind": "gate5_explicit_promotion", "memory_id": memory_id}
        self.runtime.writer.append_event(
            self._event(
                event_type="MemoryPromoted",
                subject_ids=(memory_id,),
                payload=payload,
                occurred_at=self.runtime.clock(),
                actor_origin="user",
                actor_role="confirmation_principal",
                authority_class="source_statement",
                evidence_refs=promotion.evidence_refs,
            ),
            payload,
            promotion=promotion,
        )
        return promotion

    def admit_and_seed(self, ingress: NativeIngressV2) -> dict[str, object]:
        items = (ingress.checkpoint, *ingress.referents)
        if any(item.application_bundle_id.casefold() in _FORBIDDEN_BUNDLES for item in items):
            raise ValueError("source is excluded before persistence")
        for item in items:
            self._admit(item)
        historical_episode = self._episode(ingress, (ingress.checkpoint,), "historical")
        current_episode = self._episode(ingress, ingress.referents, "current-two-app")
        authority = PromotionAuthorityV2(
            self.runtime.clock,
            policy_revision=1,
            correction_epoch=0,
            deletion_epoch=0,
        )
        original = self._promote(
            authority=authority,
            episode=historical_episode,
            evidence=ingress.checkpoint,
            memory_id="locus:memory:gate5-rate-limit-original",
            statement="The earlier rate-limit decision used a fixed retry window.",
            slug="rate-limit-original",
        )
        conflict_a = self._promote(
            authority=authority,
            episode=current_episode,
            evidence=ingress.referents[0],
            memory_id="locus:memory:gate5-conflict-a",
            statement="The disputed batch window is fifteen seconds.",
            slug="conflict-a",
        )
        conflict_b = self._promote(
            authority=authority,
            episode=current_episode,
            evidence=ingress.referents[1],
            memory_id="locus:memory:gate5-conflict-b",
            statement="The disputed batch window is thirty seconds.",
            slug="conflict-b",
        )
        relation = MemoryRelation(
            relation_id="locus:relation:gate5-unresolved-contradiction",
            from_type="memory",
            from_id=conflict_a.memory_id,
            to_type="memory",
            to_id=conflict_b.memory_id,
            relation_type="contradicts",
            origin="explicit_user",
            evidence_refs=(ingress.referents[0].evidence_id, ingress.referents[1].evidence_id),
            confidence_basis=("conflict_present",),
            valid_time_basis="unknown",
            recorded_from=self.runtime.clock(),
            status="disputed",
        )
        confirmation = self._principal(
            "gate5-native-confirmation-binding", OperationV2.PROPOSE_CORRECTION
        )
        self.runtime.correctness.add_contradiction(confirmation, relation)
        self.runtime.writer.rebuild_projections()
        return {
            "evidence_ids": tuple(item.evidence_id for item in items),
            "episode_ids": (historical_episode.episode_id, current_episode.episode_id),
            "memory_ids": (original.memory_id, conflict_a.memory_id, conflict_b.memory_id),
            "relation_id": relation.relation_id,
        }
