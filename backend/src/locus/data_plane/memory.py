"""Deterministic, non-persistent Phase 1 data plane.

This module intentionally has no filesystem, database, network, packing, policy, or
authentication behavior. Governance is the only caller allowed to expose its bounded results.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable

from locus.contracts.canonical import stable_hash
from locus.contracts.models import (
    AdmissionAck,
    AdmitRequest,
    CandidateMemory,
    ContextEvidence,
    MemoryView,
    OutcomeAccepted,
    RebuildProgress,
    RebuildRequest,
)
from locus.contracts.models_v2 import (
    ActivationView as ActivationViewV2,
    ActorOrigin,
    AuthenticatedRole,
    AuthorityClass,
    CandidateMemory as CandidateMemoryV2,
    ContextEvidence as ContextEvidenceV2,
    DerivedGeneration as DerivedGenerationV2,
    Episode as EpisodeV2,
    JournalEvent as JournalEventV2,
    LifecycleTransition,
    MemoryPromotion,
    MemoryRelation,
    MemoryView as MemoryViewV2,
    RecallRequest as RecallRequestV2,
)


@dataclass(frozen=True)
class JournalEntry:
    seq: int
    event_type: str
    object_id: str


class InMemoryDataPlane:
    """Canonical state for deterministic headless conformance only."""

    def __init__(self) -> None:
        self._journal: list[JournalEntry] = []
        self._admissions_by_key: dict[str, AdmissionAck] = {}
        self._admissions: dict[str, AdmitRequest] = {}
        self._evidence: dict[str, Any] = {}
        self._candidates: dict[str, CandidateMemory] = {}
        self._memories: dict[str, MemoryView] = {}
        self._outcomes_by_key: dict[str, OutcomeAccepted] = {}
        self._deleted: set[str] = set()
        self._corrections: dict[str, str] = {}
        self._correction_epoch = 0
        self._deletion_epoch = 0
        self.content_bytes_received = 0

    @property
    def correction_epoch(self) -> int:
        return self._correction_epoch

    @property
    def deletion_epoch(self) -> int:
        return self._deletion_epoch

    @property
    def journal_seq(self) -> int:
        return len(self._journal)

    @property
    def journal(self) -> tuple[JournalEntry, ...]:
        return tuple(self._journal)

    @property
    def memory_views(self) -> tuple[MemoryView, ...]:
        return tuple(self._memories[key] for key in sorted(self._memories))

    def _append(self, event_type: str, object_id: str) -> int:
        seq = len(self._journal) + 1
        self._journal.append(JournalEntry(seq=seq, event_type=event_type, object_id=object_id))
        return seq

    def append_governance_event(self, event_type: str, object_id: str) -> int:
        return self._append(event_type, object_id)

    def admit(self, request: AdmitRequest) -> AdmissionAck:
        prior = self._admissions_by_key.get(request.idempotency_key)
        if prior is not None:
            return prior.model_copy(update={"outcome": "duplicate"})

        observation_id = request.evidence_parts[0].provenance.observation_id
        content_hash = stable_hash(
            {
                "workspace_event": request.workspace_event,
                "evidence_parts": request.evidence_parts,
            }
        )
        self.content_bytes_received += len(request.workspace_event.content.encode("utf-8"))
        self.content_bytes_received += sum(
            len(part.content.encode("utf-8")) for part in request.evidence_parts
        )
        seq = self._append("observation_admitted", observation_id)
        ack = AdmissionAck(
            admission_id="locus:admission:synthetic-001",
            observation_id=observation_id,
            idempotency_key=request.idempotency_key,
            outcome="admitted",
            content_hash=content_hash,
            journal_seq=seq,
        )
        self._admissions_by_key[request.idempotency_key] = ack
        self._admissions[observation_id] = request
        for part in request.evidence_parts:
            self._evidence[part.evidence_id] = part
        return ack

    def add_candidate(self, candidate: CandidateMemory) -> None:
        if candidate.candidate_id in self._deleted:
            raise ValueError("deleted candidate cannot be republished")
        self._candidates[candidate.candidate_id] = candidate
        self._append("candidate_derived", candidate.candidate_id)

    def mature(self, outcome: OutcomeAccepted, memory: MemoryView) -> None:
        prior = self._outcomes_by_key.get(outcome.idempotency_key)
        if prior is not None:
            if prior != outcome:
                raise ValueError("outcome idempotency conflict")
            return
        if not outcome.evidence_refs or any(ref not in self._evidence for ref in outcome.evidence_refs):
            raise ValueError("OutcomeAccepted must cite admitted evidence")
        if memory.memory_id in self._deleted:
            raise ValueError("deleted memory cannot mature")
        self._outcomes_by_key[outcome.idempotency_key] = outcome
        self._memories[memory.memory_id] = memory
        self._append("outcome_accepted", outcome.acceptance_id)
        self._append("memory_matured", memory.memory_id)

    def recall_candidates(self, query: str, item_budget: int) -> tuple[MemoryView, ...]:
        terms = tuple(term.casefold() for term in query.split() if term)
        ranked: list[tuple[int, str, MemoryView]] = []
        for memory_id, memory in self._memories.items():
            if memory_id in self._deleted or memory.status in {"forgotten", "deleted"}:
                continue
            text = memory.current_statement.casefold()
            score = sum(1 for term in terms if term in text)
            ranked.append((-score, memory_id, memory))
        ranked.sort(key=lambda item: (item[0], item[1]))
        return tuple(item[2] for item in ranked[:item_budget])

    def evidence_for(self, item_ids: tuple[str, ...]) -> tuple[ContextEvidence, ...]:
        evidence_ids: set[str] = set()
        for item_id in item_ids:
            memory = self._memories.get(item_id)
            if memory is not None:
                evidence_ids.update(memory.evidence_refs)
            if item_id in self._evidence:
                evidence_ids.add(item_id)
        result: list[ContextEvidence] = []
        for evidence_id in sorted(evidence_ids):
            if evidence_id in self._deleted:
                continue
            part = self._evidence[evidence_id]
            result.append(
                ContextEvidence(
                    evidence_id=evidence_id,
                    excerpt=part.content,
                    provenance=part.provenance,
                )
            )
        return tuple(result)

    def inspect(self, item_id: str) -> dict[str, object] | None:
        if item_id in self._deleted:
            return None
        if item_id in self._memories:
            memory = self._memories[item_id]
            return {
                "item": memory.model_dump(mode="json"),
                "provenance": [
                    evidence.provenance.model_dump(mode="json")
                    for evidence in self.evidence_for((item_id,))
                ],
                "correction_id": self._corrections.get(item_id),
                "deletion_epoch": self._deletion_epoch,
            }
        if item_id in self._admissions:
            request = self._admissions[item_id]
            return {
                "item": {"observation_id": item_id, "content_hash": self._admissions_by_key[request.idempotency_key].content_hash},
                "provenance": [part.provenance.model_dump(mode="json") for part in request.evidence_parts],
                "correction_id": None,
                "deletion_epoch": self._deletion_epoch,
            }
        return None

    def correct(self, memory_id: str, statement: str, correction_id: str) -> None:
        current = self._memories.get(memory_id)
        if current is None or memory_id in self._deleted:
            raise ValueError("correction target is unavailable")
        self._memories[memory_id] = current.model_copy(update={"current_statement": statement})
        self._corrections[memory_id] = correction_id
        self._correction_epoch += 1
        self._append("corrected", correction_id)

    def delete(self, target_ids: tuple[str, ...]) -> None:
        self._deleted.update(target_ids)
        self._deletion_epoch += 1
        for target_id in target_ids:
            self._append("deletion_requested", target_id)
            self._append("deletion_completed", target_id)

    def dry_run_rebuild(self, request: RebuildRequest) -> RebuildProgress:
        stale = (
            request.observed_correction_epoch != self._correction_epoch
            or request.observed_deletion_epoch != self._deletion_epoch
        )
        included = tuple(
            memory_id
            for memory_id in sorted(self._memories)
            if memory_id not in self._deleted
        )
        deleted = tuple(sorted(self._deleted))
        corrected = tuple(sorted(self._corrections.values()))
        body = {
            "generation_id": request.generation_id,
            "included_item_ids": included,
            "excluded_deleted_ids": deleted,
            "applied_correction_ids": corrected,
            "correction_epoch": self._correction_epoch,
            "deletion_epoch": self._deletion_epoch,
            "published": False,
        }
        return RebuildProgress(
            rebuild_id="locus:rebuild:synthetic-001",
            generation_id=request.generation_id,
            dry_run=request.dry_run,
            state="stale" if stale else "validated",
            included_item_ids=included,
            excluded_deleted_ids=deleted,
            applied_correction_ids=corrected,
            observed_correction_epoch=self._correction_epoch,
            observed_deletion_epoch=self._deletion_epoch,
            published=False,
            manifest_hash=stable_hash(body),
        )


class InMemoryMemoryPlaneV2:
    """Deterministic Gate-1 executor for the first-party v2 memory contract.

    It deliberately stores only process-local Python objects.  Query methods are
    side-effect free, projection generations are independent from canonical
    promotion, and deletion filters every public lookup before returning data.
    """

    def __init__(
        self, clock: Callable[[], datetime], *, policy_revision: int = 1
    ) -> None:
        self._clock = clock
        self._journal: list[JournalEventV2] = []
        self._checkpoints: set[str] = set()
        self._observations: dict[str, tuple[str, ...]] = {}
        self._evidence: dict[str, ContextEvidenceV2] = {}
        self._episodes: dict[str, EpisodeV2] = {}
        self._candidates: dict[str, CandidateMemoryV2] = {}
        self._promotions: dict[str, MemoryPromotion] = {}
        self._memory_views: dict[str, MemoryViewV2] = {}
        self._relations: dict[str, MemoryRelation] = {}
        self._generations: dict[str, DerivedGenerationV2] = {}
        self._deleted: set[str] = set()
        self._transitions: list[LifecycleTransition] = []
        self._correction_epoch = 0
        self._deletion_epoch = 0
        self._policy_revision = policy_revision
        self._transition_serial = 0

    @property
    def correction_epoch_v2(self) -> int:
        return self._correction_epoch

    @property
    def deletion_epoch_v2(self) -> int:
        return self._deletion_epoch

    @property
    def journal_v2(self) -> tuple[JournalEventV2, ...]:
        return tuple(self._journal)

    @property
    def lifecycle_trace_v2(self) -> tuple[LifecycleTransition, ...]:
        return tuple(self._transitions)

    @property
    def memory_views_v2(self) -> tuple[MemoryViewV2, ...]:
        return tuple(
            self._memory_views[item_id]
            for item_id in sorted(self._memory_views)
            if item_id not in self._deleted
            and self._memory_views[item_id].status not in {"forgotten", "deleted"}
        )

    @property
    def relations_v2(self) -> tuple[MemoryRelation, ...]:
        return tuple(
            relation
            for relation_id, relation in sorted(self._relations.items())
            if relation_id not in self._deleted
            and relation.from_id not in self._deleted
            and relation.to_id not in self._deleted
            and not set(relation.evidence_refs).intersection(self._deleted)
        )

    @property
    def active_generation_v2(self) -> DerivedGenerationV2 | None:
        active = [item for item in self._generations.values() if item.state == "active"]
        return sorted(active, key=lambda item: item.generation_id)[-1] if active else None

    def _transition(
        self,
        subject_id: str,
        entered_stage: str,
        gate: str,
    ) -> LifecycleTransition:
        self._transition_serial += 1
        transition = LifecycleTransition(
            transition_id=f"locus:transition:v2-{self._transition_serial:03d}",
            subject_id=subject_id,
            entered_stage=entered_stage,
            gate=gate,
            occurred_at=self._clock(),
        )
        self._transitions.append(transition)
        return transition

    def _append_event(
        self,
        *,
        event_type: str,
        subject_ids: tuple[str, ...],
        actor_origin: ActorOrigin,
        actor_role: AuthenticatedRole,
        authority_class: AuthorityClass,
        payload: object,
        evidence_refs: tuple[str, ...] = (),
        occurred_at: datetime | None = None,
        idempotency_key: str | None = None,
    ) -> JournalEventV2:
        now = self._clock()
        event = JournalEventV2(
            seq=len(self._journal) + 1,
            event_id=f"locus:journal_event:v2-{len(self._journal) + 1:04d}",
            event_type=event_type,
            occurred_at=occurred_at or now,
            recorded_at=now,
            actor_origin=actor_origin,
            actor_role=actor_role,
            subject_ids=subject_ids,
            idempotency_key=idempotency_key or f"v2-{event_type}-{len(self._journal) + 1:04d}",
            authority_class=authority_class,
            payload_ref=f"locus:payload:v2-{len(self._journal) + 1:04d}",
            payload_hash=stable_hash(payload),
            evidence_refs=evidence_refs,
            correction_epoch=self._correction_epoch,
            deletion_epoch=self._deletion_epoch,
            policy_revision=self._policy_revision,
        )
        self._journal.append(event)
        return event

    def _require_epochs(self, correction_epoch: int, deletion_epoch: int) -> None:
        if correction_epoch != self._correction_epoch:
            raise ValueError("stale correction epoch")
        if deletion_epoch != self._deletion_epoch:
            raise ValueError("stale deletion epoch")

    @staticmethod
    def normalize_replay_events_v2(
        events: tuple[JournalEventV2, ...],
    ) -> tuple[JournalEventV2, ...]:
        """Deduplicate exact retries and order a supplied canonical replay frontier."""

        by_seq: dict[int, JournalEventV2] = {}
        by_idempotency: dict[str, JournalEventV2] = {}
        for event in events:
            prior_seq = by_seq.get(event.seq)
            if prior_seq is not None and prior_seq != event:
                raise ValueError("journal sequence conflict")
            prior_key = by_idempotency.get(event.idempotency_key)
            if prior_key is not None and prior_key != event:
                raise ValueError("journal idempotency conflict")
            by_seq[event.seq] = event
            by_idempotency[event.idempotency_key] = event
        ordered = tuple(by_seq[seq] for seq in sorted(by_seq))
        if ordered and tuple(event.seq for event in ordered) != tuple(
            range(ordered[0].seq, ordered[-1].seq + 1)
        ):
            raise ValueError("journal replay frontier contains a sequence gap")
        return ordered

    def register_checkpoint_v2(self, checkpoint_id: str) -> LifecycleTransition:
        if checkpoint_id in self._deleted:
            raise ValueError("deleted checkpoint cannot be recreated")
        self._checkpoints.add(checkpoint_id)
        return self._transition(checkpoint_id, "transient_checkpoint", "checkpoint_created")

    def admit_observation_v2(
        self,
        observation_id: str,
        evidence: tuple[ContextEvidenceV2, ...],
        *,
        checkpoint_id: str | None = None,
    ) -> LifecycleTransition:
        if not evidence:
            raise ValueError("admission requires evidence")
        if checkpoint_id is not None and checkpoint_id not in self._checkpoints:
            raise ValueError("admission checkpoint is unavailable")
        if observation_id in self._deleted or any(item.evidence_id in self._deleted for item in evidence):
            raise ValueError("deleted observation/evidence cannot be readmitted")
        evidence_ids = tuple(item.evidence_id for item in evidence)
        if len(set(evidence_ids)) != len(evidence_ids):
            raise ValueError("duplicate evidence id in admission")
        self._observations[observation_id] = evidence_ids
        self._evidence.update({item.evidence_id: item for item in evidence})
        self._append_event(
            event_type="ObservationAdmitted",
            subject_ids=(observation_id, *evidence_ids),
            actor_origin=ActorOrigin.ACQUISITION,
            actor_role=AuthenticatedRole.ACQUISITION_PRODUCER,
            authority_class=AuthorityClass.OBSERVATION,
            payload={"observation_id": observation_id, "evidence": evidence},
        )
        return self._transition(
            observation_id,
            "admitted_observation_evidence",
            "policy_admission",
        )

    def ground_episode_v2(self, episode: EpisodeV2) -> LifecycleTransition:
        if episode.episode_id in self._deleted:
            raise ValueError("deleted episode cannot be grounded")
        if any(observation_id not in self._observations for observation_id in episode.observation_ids):
            raise ValueError("episode requires admitted observations")
        if any(evidence_id not in self._evidence for evidence_id in episode.evidence_refs):
            raise ValueError("episode requires admitted evidence")
        self._episodes[episode.episode_id] = episode
        self._append_event(
            event_type="EpisodeGrounded",
            subject_ids=(episode.episode_id,),
            actor_origin=ActorOrigin.USER,
            actor_role=AuthenticatedRole.ORDINARY_CLIENT,
            authority_class=AuthorityClass.OBSERVATION,
            payload=episode,
            evidence_refs=episode.evidence_refs,
            occurred_at=episode.ended_at,
        )
        return self._transition(
            episode.episode_id,
            "grounded_episode",
            "explicit_attention_session",
        )

    def add_candidate_v2(self, candidate: CandidateMemoryV2) -> LifecycleTransition:
        if candidate.candidate_id in self._deleted:
            raise ValueError("deleted candidate cannot be republished")
        if any(evidence_id not in self._evidence for evidence_id in candidate.evidence_refs):
            raise ValueError("candidate requires admitted evidence")
        if any(episode_id not in self._episodes for episode_id in candidate.episode_refs):
            raise ValueError("candidate requires a grounded episode")
        self._candidates[candidate.candidate_id] = candidate
        return self._transition(candidate.candidate_id, "candidate_memory", "cited_extraction")

    def promote_v2(
        self,
        promotion: MemoryPromotion,
        generation: DerivedGenerationV2,
    ) -> tuple[MemoryViewV2, LifecycleTransition]:
        if promotion.memory_id in self._deleted:
            raise ValueError("deleted memory cannot be promoted")
        if promotion.candidate_id is None or promotion.candidate_id not in self._candidates:
            raise ValueError("promotion requires an existing candidate")
        candidate = self._candidates[promotion.candidate_id]
        if candidate.status not in {"proposed", "provisional"}:
            raise ValueError("candidate is not promotion eligible")
        if promotion.exact_statement != candidate.statement:
            raise ValueError("promotion must bind the exact previewed candidate statement")
        if set(promotion.evidence_refs) != set(candidate.evidence_refs):
            raise ValueError("promotion must retain the candidate evidence")
        if any(evidence_id not in self._evidence for evidence_id in promotion.evidence_refs):
            raise ValueError("promotion requires admitted evidence")
        if generation.correction_epoch != self._correction_epoch or generation.deletion_epoch != self._deletion_epoch:
            raise ValueError("generation epoch is stale")
        self._generations[generation.generation_id] = generation
        self._promotions[promotion.memory_id] = promotion
        self._append_event(
            event_type="MemoryPromoted",
            subject_ids=(promotion.memory_id, promotion.candidate_id),
            actor_origin=ActorOrigin(promotion.actor_origin),
            actor_role=AuthenticatedRole(promotion.actor_role),
            authority_class=AuthorityClass(promotion.authority_class),
            payload=promotion,
            evidence_refs=promotion.evidence_refs,
            occurred_at=promotion.promoted_at,
            idempotency_key=promotion.idempotency_key,
        )
        memory = MemoryViewV2(
            memory_id=promotion.memory_id,
            statement=promotion.exact_statement,
            kind=promotion.kind,
            assertion_origin=promotion.assertion_origin,
            authority_class=promotion.authority_class,
            grounding_state=promotion.grounding_state,
            status="current",
            valid_time_basis=promotion.valid_time_basis,
            valid_from=promotion.valid_from,
            valid_to=promotion.valid_to,
            recorded_from=promotion.promoted_at,
            evidence_refs=promotion.evidence_refs,
            episode_refs=promotion.episode_refs,
            confidence_basis=tuple(
                dict.fromkeys((*candidate.confidence_basis, "user_confirmation"))
            ),
            promotion_basis=promotion.promotion_basis,
            promoted_at=promotion.promoted_at,
            generation_id=generation.generation_id,
            source_seq=len(self._journal),
        )
        self._memory_views[memory.memory_id] = memory
        transition = self._transition(
            memory.memory_id,
            "durable_memory_view",
            "user_confirmation",
        )
        return memory, transition

    def add_promoted_memory_view_v2(
        self, memory: MemoryViewV2, promotion: MemoryPromotion
    ) -> None:
        """Materialize a direct explicit-save promotion with canonical evidence."""

        if any(evidence_id not in self._evidence for evidence_id in memory.evidence_refs):
            raise ValueError("memory view requires admitted evidence")
        if memory.memory_id in self._deleted:
            raise ValueError("deleted memory cannot be added")
        if (
            promotion.memory_id != memory.memory_id
            or promotion.exact_statement != memory.statement
            or set(promotion.evidence_refs) != set(memory.evidence_refs)
            or promotion.promotion_basis != memory.promotion_basis
        ):
            raise ValueError("memory view must exactly match its canonical promotion")
        self._promotions[memory.memory_id] = promotion
        self._memory_views[memory.memory_id] = memory
        self._append_event(
            event_type="MemoryPromoted",
            subject_ids=(memory.memory_id,),
            actor_origin=ActorOrigin(promotion.actor_origin),
            actor_role=AuthenticatedRole(promotion.actor_role),
            authority_class=AuthorityClass(promotion.authority_class),
            payload=promotion,
            evidence_refs=promotion.evidence_refs,
            occurred_at=promotion.promoted_at,
            idempotency_key=promotion.idempotency_key,
        )

    def recall_v2(self, request: RecallRequestV2) -> tuple[MemoryViewV2, ...]:
        terms = tuple(term.casefold() for term in request.query.split() if term)
        ranked: list[tuple[int, str, MemoryViewV2]] = []
        for memory in self.memory_views_v2:
            if memory.status not in {"current", "historical", "disputed", "completed", "rejected"}:
                continue
            score = sum(term in memory.statement.casefold() for term in terms)
            source_bonus = any(
                hint == evidence.source_ref
                for hint in request.source_hints
                for evidence in self.evidence_for_v2(memory.evidence_refs)
            )
            ranked.append((-int(source_bonus), -score, memory.memory_id, memory))
        ranked.sort(key=lambda item: (item[0], item[1], item[2]))
        return tuple(item[3] for item in ranked[: request.requested_item_budget])

    def evidence_for_v2(self, evidence_ids: tuple[str, ...]) -> tuple[ContextEvidenceV2, ...]:
        return tuple(
            self._evidence[evidence_id]
            for evidence_id in sorted(set(evidence_ids))
            if evidence_id not in self._deleted and evidence_id in self._evidence
        )

    def activation_v2(
        self,
        memory_id: str,
        query_or_session_id: str,
        reason_codes: tuple[str, ...],
    ) -> ActivationViewV2:
        if memory_id in self._deleted or memory_id not in self._memory_views:
            raise ValueError("activation target is unavailable")
        input_hash = self.activation_input_hash_v2()
        now = self._clock()
        band = "hot" if "outcome_accepted" in reason_codes else "warm" if reason_codes else "cold"
        return ActivationViewV2(
            memory_id=memory_id,
            query_or_session_id=query_or_session_id,
            computed_at=now,
            expires_at=now + timedelta(minutes=5),
            band=band,
            reason_codes=reason_codes,
            ranking_adjustment=0,
            input_hash=input_hash,
        )

    def correct_v2(
        self,
        target_memory_id: str,
        successor: MemoryViewV2,
        relation: MemoryRelation,
        *,
        expected_correction_epoch: int,
        expected_deletion_epoch: int,
    ) -> None:
        self._require_epochs(expected_correction_epoch, expected_deletion_epoch)
        target = self._memory_views.get(target_memory_id)
        if target is None or target_memory_id in self._deleted:
            raise ValueError("correction target is unavailable")
        if relation.relation_type != "supersedes" or relation.from_id != successor.memory_id or relation.to_id != target_memory_id:
            raise ValueError("correction requires an explicit successor supersession relation")
        if relation.origin != "explicit_user":
            raise ValueError("correction supersession requires explicit user origin")
        if not set(successor.evidence_refs).issubset(self._evidence):
            raise ValueError("correction successor requires evidence")
        if successor.recorded_from <= target.recorded_from:
            raise ValueError("correction successor must have a later recorded time")
        self._correction_epoch += 1
        historical = target.model_copy(
            update={
                "status": "historical",
                "recorded_to": successor.recorded_from,
                "relation_ids": tuple(dict.fromkeys((*target.relation_ids, relation.relation_id))),
            }
        )
        successor = successor.model_copy(
            update={"relation_ids": tuple(dict.fromkeys((*successor.relation_ids, relation.relation_id)))}
        )
        self._memory_views[target_memory_id] = historical
        self._memory_views[successor.memory_id] = successor
        self._relations[relation.relation_id] = relation
        self._append_event(
            event_type="UserCorrected",
            subject_ids=(target_memory_id, successor.memory_id),
            actor_origin=ActorOrigin.USER,
            actor_role=AuthenticatedRole.CONFIRMATION_PRINCIPAL,
            authority_class=AuthorityClass.USER_STATEMENT,
            payload={"successor": successor, "relation": relation},
            evidence_refs=successor.evidence_refs,
            occurred_at=successor.recorded_from,
        )

    def add_contradiction_v2(self, relation: MemoryRelation) -> None:
        if relation.relation_type != "contradicts":
            raise ValueError("contradiction requires a contradicts relation")
        left = self._memory_views.get(relation.from_id)
        right = self._memory_views.get(relation.to_id)
        if left is None or right is None:
            raise ValueError("contradiction endpoints must exist")
        if relation.from_id in self._deleted or relation.to_id in self._deleted:
            raise ValueError("deleted contradiction endpoint is unavailable")
        self._relations[relation.relation_id] = relation
        self._memory_views[left.memory_id] = left.model_copy(
            update={
                "status": "disputed",
                "relation_ids": tuple(dict.fromkeys((*left.relation_ids, relation.relation_id))),
                "confidence_basis": tuple(dict.fromkeys((*left.confidence_basis, "conflict_present"))),
            }
        )
        self._memory_views[right.memory_id] = right.model_copy(
            update={
                "status": "disputed",
                "relation_ids": tuple(dict.fromkeys((*right.relation_ids, relation.relation_id))),
                "confidence_basis": tuple(dict.fromkeys((*right.confidence_basis, "conflict_present"))),
            }
        )

    def inspect_v2(self, item_id: str) -> dict[str, object] | None:
        if item_id in self._deleted:
            return None
        item = (
            self._memory_views.get(item_id)
            or self._candidates.get(item_id)
            or self._episodes.get(item_id)
            or self._evidence.get(item_id)
            or self._relations.get(item_id)
        )
        if item is None:
            return None
        return {
            "item": item.model_dump(mode="json", exclude_none=True),
            "correction_epoch": self._correction_epoch,
            "deletion_epoch": self._deletion_epoch,
        }

    def delete_v2(
        self,
        target_ids: tuple[str, ...],
        *,
        expected_correction_epoch: int,
        expected_deletion_epoch: int,
    ) -> tuple[str, ...]:
        self._require_epochs(expected_correction_epoch, expected_deletion_epoch)
        if not target_ids:
            raise ValueError("deletion requires a target")
        closure = set(target_ids)
        for observation_id, evidence_ids in self._observations.items():
            if observation_id in closure or closure.intersection(evidence_ids):
                closure.add(observation_id)
                closure.update(evidence_ids)
        changed = True
        while changed:
            before = len(closure)
            for episode in self._episodes.values():
                if closure.intersection(episode.observation_ids) or closure.intersection(episode.evidence_refs):
                    closure.add(episode.episode_id)
            for candidate in self._candidates.values():
                if closure.intersection(candidate.evidence_refs) or closure.intersection(candidate.episode_refs):
                    closure.add(candidate.candidate_id)
            for memory in self._memory_views.values():
                if closure.intersection(memory.evidence_refs) or closure.intersection(memory.episode_refs):
                    closure.add(memory.memory_id)
            for relation in self._relations.values():
                if (
                    relation.from_id in closure
                    or relation.to_id in closure
                    or closure.intersection(relation.evidence_refs)
                ):
                    closure.add(relation.relation_id)
            changed = len(closure) != before
        self._deleted.update(closure)
        self._deletion_epoch += 1
        self._append_event(
            event_type="DeletionRequested",
            subject_ids=tuple(sorted(target_ids)),
            actor_origin=ActorOrigin.USER,
            actor_role=AuthenticatedRole.CONFIRMATION_PRINCIPAL,
            authority_class=AuthorityClass.USER_INSTRUCTION,
            payload={"target_ids": sorted(target_ids), "closure_hash": stable_hash(sorted(closure))},
        )
        self._append_event(
            event_type="DeletionCompleted",
            subject_ids=tuple(sorted(target_ids)),
            actor_origin=ActorOrigin.SYSTEM,
            actor_role=AuthenticatedRole.SYSTEM_WORKER,
            authority_class=AuthorityClass.OBSERVATION,
            payload={"deleted_ids": sorted(closure)},
        )
        return tuple(sorted(closure))

    def rebuild_v2(self) -> dict[str, tuple[str, ...]]:
        """Return the deterministic logical projection after applying tombstones."""

        return {
            "memory_ids": tuple(item.memory_id for item in self.memory_views_v2),
            "relation_ids": tuple(item.relation_id for item in self.relations_v2),
            "candidate_ids": tuple(
                item_id for item_id in sorted(self._candidates) if item_id not in self._deleted
            ),
            "evidence_ids": tuple(
                item_id for item_id in sorted(self._evidence) if item_id not in self._deleted
            ),
        }

    def canonical_state_hash_v2(self) -> str:
        return stable_hash(
            {
                "journal": self._journal,
                "observations": self._observations,
                "evidence": self._evidence,
                "episodes": self._episodes,
                "promotions": self._promotions,
                "deleted": sorted(self._deleted),
                "correction_epoch": self._correction_epoch,
                "deletion_epoch": self._deletion_epoch,
            }
        )

    def activation_input_hash_v2(self) -> str:
        return stable_hash(
            {
                "eligible_memories": [
                    {
                        "memory_id": item.memory_id,
                        "statement": item.statement,
                        "status": item.status,
                        "valid_from": item.valid_from,
                        "valid_to": item.valid_to,
                        "promoted_at": item.promoted_at,
                        "promotion_basis": item.promotion_basis,
                    }
                    for item in self.memory_views_v2
                ],
                "outcome_accepted_ids": sorted(
                    promotion.memory_id
                    for promotion in self._promotions.values()
                    if promotion.promotion_basis == "outcome_accepted"
                    and promotion.memory_id not in self._deleted
                ),
            }
        )
