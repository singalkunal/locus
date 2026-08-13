"""Persistent Gate 3 correctness layer over the Gate 2 canonical writer."""

from __future__ import annotations

from datetime import datetime
from typing import Callable

from locus.contracts.auth_v2 import ContractAuthorityDenied
from locus.contracts.canonical import stable_hash
from locus.contracts.models_v2 import (
    ActorOrigin,
    AuthenticatedAgentContextRequest,
    AuthenticatedRole,
    AuthorityClass,
    Grant,
    JournalEvent,
    MemoryPromotion,
    MemoryRelation,
    MemoryView,
)
from locus.data_plane.storage.guard import content_free_id_hash
from locus.data_plane.storage.writer import (
    AtomicAppend,
    CanonicalJournalWriter,
)

from .authority import MutationAuthority
from .models import (
    CorrectionCommit,
    DeletionCommit,
    DeletionReceipt,
    ModelInputView,
    MutationPreview,
    WorkerEpochToken,
)


class PersistentMemoryCorrectnessPlane:
    """Supported correction/deletion reads and writes for the Gate 3 slice."""

    def __init__(
        self,
        writer: CanonicalJournalWriter,
        clock: Callable[[], datetime],
        *,
        policy_revision: int = 1,
        authority: MutationAuthority | None = None,
    ) -> None:
        self.writer = writer
        self._clock = clock
        self._policy_revision = policy_revision
        self.authority = authority or MutationAuthority(clock, policy_revision=policy_revision)
        self._worker_serial = 0
        self._published_generations: dict[str, str] = {}

    @property
    def correction_epoch(self) -> int:
        return self.writer.health().correction_epoch

    @property
    def deletion_epoch(self) -> int:
        return self.writer.health().deletion_epoch

    def _event(
        self,
        *,
        seq: int,
        event_type: str,
        subject_ids: tuple[str, ...],
        payload: object,
        occurred_at: datetime,
        recorded_at: datetime,
        actor_origin: ActorOrigin,
        actor_role: AuthenticatedRole,
        authority_class: AuthorityClass,
        evidence_refs: tuple[str, ...] = (),
        correction_epoch: int | None = None,
        deletion_epoch: int | None = None,
    ) -> JournalEvent:
        return JournalEvent(
            seq=seq,
            event_id=f"locus:journal_event:gate3-{seq:016d}",
            event_type=event_type,
            occurred_at=occurred_at,
            recorded_at=recorded_at,
            actor_origin=actor_origin,
            actor_role=actor_role,
            subject_ids=subject_ids,
            idempotency_key=f"gate3-{event_type.casefold()}-{seq:016d}",
            authority_class=authority_class,
            payload_ref=f"locus:payload:gate3-{seq:016d}",
            payload_hash=stable_hash(payload),
            evidence_refs=evidence_refs,
            correction_epoch=(self.correction_epoch if correction_epoch is None else correction_epoch),
            deletion_epoch=(self.deletion_epoch if deletion_epoch is None else deletion_epoch),
            policy_revision=self._policy_revision,
        )

    def memory_views(self, *, include_history: bool = True) -> tuple[MemoryView, ...]:
        promotions = self.writer.replay_promotions()
        relations = tuple(item[0] for item in self.writer.replay_relations())
        relation_ids: dict[str, list[str]] = {}
        recorded_to: dict[str, datetime] = {}
        disputed: set[str] = set()
        for relation in relations:
            relation_ids.setdefault(relation.from_id, []).append(relation.relation_id)
            relation_ids.setdefault(relation.to_id, []).append(relation.relation_id)
            if relation.relation_type == "supersedes":
                recorded_to[relation.to_id] = relation.recorded_from
            elif relation.relation_type == "contradicts" and relation.status == "disputed":
                disputed.update((relation.from_id, relation.to_id))

        result: list[MemoryView] = []
        for promotion, source_seq in promotions:
            if self.writer.is_deleted(promotion.memory_id):
                continue
            if promotion.memory_id in disputed:
                status = "disputed"
            elif promotion.memory_id in recorded_to:
                status = "historical"
            else:
                status = "current"
            if not include_history and status == "historical":
                continue
            confidence = ["user_confirmation"]
            if status == "disputed":
                confidence.append("conflict_present")
            result.append(
                MemoryView(
                    memory_id=promotion.memory_id,
                    statement=promotion.exact_statement,
                    kind=promotion.kind,
                    assertion_origin=promotion.assertion_origin,
                    authority_class=promotion.authority_class,
                    grounding_state=("disputed" if status == "disputed" else promotion.grounding_state),
                    status=status,
                    valid_time_basis=promotion.valid_time_basis,
                    valid_from=promotion.valid_from,
                    valid_to=promotion.valid_to,
                    recorded_from=promotion.promoted_at,
                    recorded_to=recorded_to.get(promotion.memory_id),
                    evidence_refs=promotion.evidence_refs,
                    episode_refs=promotion.episode_refs,
                    relation_ids=tuple(sorted(relation_ids.get(promotion.memory_id, ()))),
                    confidence_basis=tuple(confidence),
                    promotion_basis=promotion.promotion_basis,
                    promoted_at=promotion.promoted_at,
                    generation_id=f"locus:generation:canonical-{source_seq:016d}",
                    source_seq=source_seq,
                )
            )
        return tuple(sorted(result, key=lambda item: (item.recorded_from, item.memory_id)))

    def current_memories(self) -> tuple[MemoryView, ...]:
        return tuple(
            item
            for item in self.memory_views(include_history=False)
            if item.status in {"current", "disputed"}
        )

    def known_at(self, known_at: datetime) -> tuple[MemoryView, ...]:
        return tuple(
            item
            for item in self.memory_views()
            if item.recorded_from <= known_at
            and (item.recorded_to is None or known_at < item.recorded_to)
        )

    def valid_at(self, valid_at: datetime) -> tuple[MemoryView, ...]:
        return tuple(
            item
            for item in self.memory_views()
            if item.valid_from is not None
            and item.valid_from <= valid_at
            and (item.valid_to is None or valid_at <= item.valid_to)
        )

    def propose_correction(
        self,
        principal: AuthenticatedAgentContextRequest,
        *,
        target_memory_id: str,
        replacement: MemoryPromotion,
        relation: MemoryRelation,
        visible_target: str,
        visible_effect: str,
    ) -> MutationPreview:
        current = {item.memory_id: item for item in self.current_memories()}
        if target_memory_id not in current:
            raise ValueError("correction target is unavailable or not current")
        if (
            relation.relation_type != "supersedes"
            or relation.origin != "explicit_user"
            or relation.from_id != replacement.memory_id
            or relation.to_id != target_memory_id
        ):
            raise ValueError("correction requires an explicit successor supersession relation")
        if replacement.promoted_at <= current[target_memory_id].recorded_from:
            raise ValueError("correction must have a later recorded time")
        if replacement.actor_origin != "user" or replacement.actor_role != "confirmation_principal":
            raise ValueError("correction replacement must retain explicit user authority")
        if relation.recorded_from != replacement.promoted_at:
            raise ValueError("correction relation and replacement recorded time must match")
        for evidence_id in replacement.evidence_refs:
            if self.writer.is_deleted(evidence_id) or not self.writer.exact_lookup(item_id=evidence_id):
                raise ValueError("correction replacement requires admitted, undeleted evidence")
        return self.authority.propose_correction(
            principal,
            target_memory_id=target_memory_id,
            replacement=replacement,
            relation=relation,
            visible_target=visible_target,
            visible_effect=visible_effect,
            correction_epoch=self.correction_epoch,
            deletion_epoch=self.deletion_epoch,
        )

    def commit_correction(
        self,
        principal: AuthenticatedAgentContextRequest,
        *,
        proposal_id: str,
        proposal_hash: str,
        grant: Grant,
    ) -> CorrectionCommit:
        preview = self.authority.authorize_commit(
            principal,
            proposal_id=proposal_id,
            proposal_hash=proposal_hash,
            grant_id=grant.grant_id,
            correction_epoch=self.correction_epoch,
            deletion_epoch=self.deletion_epoch,
        )
        if preview.action != "correct" or preview.replacement is None:
            raise ContractAuthorityDenied("authorized proposal is not a correction")
        replacement = preview.replacement
        relation = preview.relation_changes[0]
        new_epoch = self.correction_epoch + 1
        frontier = self.writer.journal_frontier
        correction_payload = {
            "record_kind": "user_correction",
            "target_memory_id": preview.target_ids[0],
            "successor_memory_id": replacement.memory_id,
            "replacement_hash": stable_hash(replacement.exact_statement),
            "relation_id": relation.relation_id,
        }
        assertion_payload = {
            "record_kind": "corrected_assertion",
            "memory_id": replacement.memory_id,
            "statement_hash": stable_hash(replacement.exact_statement),
        }
        relation_payload = {
            "record_kind": "explicit_supersession",
            "relation_id": relation.relation_id,
            "from_id": relation.from_id,
            "to_id": relation.to_id,
        }
        events = (
            AtomicAppend(
                self._event(
                    seq=frontier + 1,
                    event_type="UserCorrected",
                    subject_ids=(preview.target_ids[0], replacement.memory_id),
                    payload=correction_payload,
                    occurred_at=replacement.promoted_at,
                    recorded_at=replacement.promoted_at,
                    actor_origin=ActorOrigin.USER,
                    actor_role=AuthenticatedRole.CONFIRMATION_PRINCIPAL,
                    authority_class=AuthorityClass.USER_STATEMENT,
                    evidence_refs=replacement.evidence_refs,
                    correction_epoch=new_epoch,
                ),
                correction_payload,
            ),
            AtomicAppend(
                self._event(
                    seq=frontier + 2,
                    event_type="MemoryPromoted",
                    subject_ids=(replacement.memory_id,),
                    payload=assertion_payload,
                    occurred_at=replacement.promoted_at,
                    recorded_at=replacement.promoted_at,
                    actor_origin=ActorOrigin.USER,
                    actor_role=AuthenticatedRole.CONFIRMATION_PRINCIPAL,
                    authority_class=AuthorityClass.USER_STATEMENT,
                    evidence_refs=replacement.evidence_refs,
                    correction_epoch=new_epoch,
                ),
                assertion_payload,
                promotion=replacement,
            ),
            AtomicAppend(
                self._event(
                    seq=frontier + 3,
                    event_type="ProjectionRequested",
                    subject_ids=(relation.relation_id,),
                    payload=relation_payload,
                    occurred_at=relation.recorded_from,
                    recorded_at=relation.recorded_from,
                    actor_origin=ActorOrigin.USER,
                    actor_role=AuthenticatedRole.CONFIRMATION_PRINCIPAL,
                    authority_class=AuthorityClass.USER_STATEMENT,
                    evidence_refs=relation.evidence_refs,
                    correction_epoch=new_epoch,
                ),
                relation_payload,
                relation=relation,
            ),
        )
        results = self.writer.append_atomically(events)
        self.writer.rebuild_projections()
        return CorrectionCommit(
            proposal_id=preview.proposal_id,
            target_memory_id=preview.target_ids[0],
            successor_memory_id=replacement.memory_id,
            relation_id=relation.relation_id,
            correction_epoch=new_epoch,
            journal_seqs=tuple(item.seq for item in results),
        )

    def add_contradiction(
        self,
        principal: AuthenticatedAgentContextRequest,
        relation: MemoryRelation,
    ) -> None:
        if principal.authenticated_role != "confirmation_principal":
            raise ContractAuthorityDenied("contradiction commit requires confirmation principal")
        if (
            relation.relation_type != "contradicts"
            or relation.origin != "explicit_user"
            or relation.status != "disputed"
        ):
            raise ValueError("unresolved contradiction must remain explicit and disputed")
        endpoints = {item.memory_id for item in self.memory_views()}
        if relation.from_id not in endpoints or relation.to_id not in endpoints:
            raise ValueError("contradiction endpoints are unavailable")
        payload = {
            "record_kind": "unresolved_contradiction",
            "relation_id": relation.relation_id,
            "from_id": relation.from_id,
            "to_id": relation.to_id,
        }
        seq = self.writer.journal_frontier + 1
        event = self._event(
            seq=seq,
            event_type="ProjectionRequested",
            subject_ids=(relation.relation_id,),
            payload=payload,
            occurred_at=relation.recorded_from,
            recorded_at=relation.recorded_from,
            actor_origin=ActorOrigin.USER,
            actor_role=AuthenticatedRole.CONFIRMATION_PRINCIPAL,
            authority_class=AuthorityClass.USER_STATEMENT,
            evidence_refs=relation.evidence_refs,
        )
        self.writer.append_event(event, payload, relation=relation)
        self.writer.rebuild_projections()

    def propose_deletion(
        self,
        principal: AuthenticatedAgentContextRequest,
        *,
        target_ids: tuple[str, ...],
        visible_target: str,
        visible_effect: str,
    ) -> MutationPreview:
        if (
            not target_ids
            or any(self.writer.is_deleted(item) for item in target_ids)
            or any(not self.writer.owned_id_exists(item) for item in target_ids)
        ):
            raise ValueError("deletion target is empty or already deleted")
        closure = self.writer.deletion_closure(target_ids)
        return self.authority.propose_deletion(
            principal,
            target_ids=target_ids,
            deletion_closure_ids=closure,
            visible_target=visible_target,
            visible_effect=visible_effect,
            correction_epoch=self.correction_epoch,
            deletion_epoch=self.deletion_epoch,
        )

    def commit_deletion(
        self,
        principal: AuthenticatedAgentContextRequest,
        *,
        proposal_id: str,
        proposal_hash: str,
        grant: Grant,
    ) -> DeletionCommit:
        preview = self.authority.authorize_commit(
            principal,
            proposal_id=proposal_id,
            proposal_hash=proposal_hash,
            grant_id=grant.grant_id,
            correction_epoch=self.correction_epoch,
            deletion_epoch=self.deletion_epoch,
        )
        if preview.action != "delete":
            raise ContractAuthorityDenied("authorized proposal is not a deletion")
        current_closure = self.writer.deletion_closure(preview.target_ids)
        if current_closure != preview.deletion_closure_ids:
            raise ContractAuthorityDenied("deletion closure changed after preview")
        requested_at = self._clock()
        new_epoch = self.deletion_epoch + 1
        guard_hash, closure = self.writer.prepare_deletion(
            epoch=new_epoch, target_ids=preview.target_ids
        )
        if closure != preview.deletion_closure_ids:
            raise ContractAuthorityDenied("durable deletion closure differs from preview")
        deletion_id = f"locus:deletion:gate3-{new_epoch:016d}"
        target_hashes = tuple(sorted(content_free_id_hash(item) for item in preview.target_ids))
        closure_hashes = tuple(sorted(content_free_id_hash(item) for item in closure))
        payload = {
            "record_kind": "deletion_requested",
            "deletion_id": deletion_id,
            "target_hashes": target_hashes,
            "closure_hash": stable_hash(closure_hashes),
            "guard_hash": guard_hash,
            "deletion_epoch": new_epoch,
        }
        event = self._event(
            seq=self.writer.journal_frontier + 1,
            event_type="DeletionRequested",
            subject_ids=(deletion_id,),
            payload=payload,
            occurred_at=requested_at,
            recorded_at=requested_at,
            actor_origin=ActorOrigin.USER,
            actor_role=AuthenticatedRole.CONFIRMATION_PRINCIPAL,
            authority_class=AuthorityClass.USER_INSTRUCTION,
            deletion_epoch=new_epoch,
        )
        _, purge = self.writer.commit_tombstone(event, payload, closure_ids=closure)
        completed_at = self._clock()
        completed_payload = {
            "record_kind": "deletion_completed",
            "deletion_id": deletion_id,
            "closure_hash": stable_hash(closure_hashes),
            "removed_evidence_count": len(purge.removed_evidence_ids),
            "removed_payload_count": len(purge.removed_payload_names),
            "projection_rows_removed": {
                "exact": purge.exact_rows_removed,
                "fts": purge.fts_rows_removed,
                "adjacency": purge.adjacency_rows_removed,
            },
        }
        completed = self._event(
            seq=self.writer.journal_frontier + 1,
            event_type="DeletionCompleted",
            subject_ids=(deletion_id,),
            payload=completed_payload,
            occurred_at=completed_at,
            recorded_at=completed_at,
            actor_origin=ActorOrigin.SYSTEM,
            actor_role=AuthenticatedRole.SYSTEM_WORKER,
            authority_class=AuthorityClass.OBSERVATION,
            deletion_epoch=new_epoch,
        )
        self.writer.append_event(completed, completed_payload)
        self.writer.rebuild_projections()
        receipt = DeletionReceipt(
            deletion_id=deletion_id,
            requested_at=requested_at,
            completed_at=completed_at,
            deletion_epoch=new_epoch,
            target_hashes=target_hashes,
            closure_hash=stable_hash(closure_hashes),
            guard_hash=guard_hash,
            removed_evidence_count=len(purge.removed_evidence_ids),
            removed_payload_count=len(purge.removed_payload_names),
            exact_rows_removed=purge.exact_rows_removed,
            fts_rows_removed=purge.fts_rows_removed,
            adjacency_rows_removed=purge.adjacency_rows_removed,
        )
        return DeletionCommit(
            proposal_id=preview.proposal_id,
            deletion_id=deletion_id,
            deletion_epoch=new_epoch,
            closure_ids=closure,
            receipt=receipt,
        )

    def recall(self, query: str) -> tuple[MemoryView, ...]:
        terms = tuple(term.casefold() for term in query.split() if term)
        return tuple(
            item
            for item in self.current_memories()
            if not terms or any(term in item.statement.casefold() for term in terms)
        )

    def model_input(self, query: str) -> ModelInputView:
        memories = self.recall(query)
        body = {
            "query": query,
            "item_ids": tuple(item.memory_id for item in memories),
            "statements": tuple(item.statement for item in memories),
            "evidence_refs": tuple(
                sorted({ref for item in memories for ref in item.evidence_refs})
            ),
            "correction_epoch": self.correction_epoch,
            "deletion_epoch": self.deletion_epoch,
        }
        return ModelInputView(**body, serialized_hash=stable_hash(body))

    def begin_worker(self, input_ids: tuple[str, ...]) -> WorkerEpochToken:
        if any(self.writer.is_deleted(item) for item in input_ids):
            raise ValueError("deleted input cannot enter a worker")
        self._worker_serial += 1
        now = self._clock()
        body = {
            "correction_epoch": self.correction_epoch,
            "deletion_epoch": self.deletion_epoch,
            "journal_frontier": self.writer.journal_frontier,
            "input_ids": tuple(sorted(set(input_ids))),
        }
        return WorkerEpochToken(
            token_id=f"locus:worker_token:gate3-{self._worker_serial:016d}",
            captured_at=now,
            input_hash=stable_hash(body),
            **body,
        )

    def publish_worker(
        self,
        token: WorkerEpochToken,
        *,
        generation_id: str,
        output_hash: str,
    ) -> None:
        if (
            token.correction_epoch != self.correction_epoch
            or token.deletion_epoch != self.deletion_epoch
            or any(self.writer.is_deleted(item) for item in token.input_ids)
        ):
            raise ValueError("stale worker output cannot publish")
        self._published_generations[generation_id] = output_hash

    @property
    def published_generation_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._published_generations))
