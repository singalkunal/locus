"""Dependency-inversion boundary exposed by the memory data plane."""

from __future__ import annotations

from typing import Protocol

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
    CandidateMemory as CandidateMemoryV2,
    ContextEvidence as ContextEvidenceV2,
    DerivedGeneration as DerivedGenerationV2,
    Episode as EpisodeV2,
    LifecycleTransition,
    MemoryPromotion,
    MemoryRelation,
    MemoryView as MemoryViewV2,
    RecallRequest as RecallRequestV2,
)


class DataPlane(Protocol):
    @property
    def correction_epoch(self) -> int: ...

    @property
    def deletion_epoch(self) -> int: ...

    @property
    def journal_seq(self) -> int: ...

    def admit(self, request: AdmitRequest) -> AdmissionAck: ...

    def recall_candidates(self, query: str, item_budget: int) -> tuple[MemoryView, ...]: ...

    def evidence_for(self, item_ids: tuple[str, ...]) -> tuple[ContextEvidence, ...]: ...

    def inspect(self, item_id: str) -> dict[str, object] | None: ...

    def append_governance_event(self, event_type: str, object_id: str) -> int: ...

    def add_candidate(self, candidate: CandidateMemory) -> None: ...

    def mature(self, outcome: OutcomeAccepted, memory: MemoryView) -> None: ...

    def correct(self, memory_id: str, statement: str, correction_id: str) -> None: ...

    def delete(self, target_ids: tuple[str, ...]) -> None: ...

    def dry_run_rebuild(self, request: RebuildRequest) -> RebuildProgress: ...


class MemoryPlaneV2(Protocol):
    """Gate-1-only deterministic v2 port; it carries no client authority."""

    @property
    def correction_epoch_v2(self) -> int: ...

    @property
    def deletion_epoch_v2(self) -> int: ...

    @property
    def lifecycle_trace_v2(self) -> tuple[LifecycleTransition, ...]: ...

    def register_checkpoint_v2(self, checkpoint_id: str) -> LifecycleTransition: ...

    def admit_observation_v2(
        self, observation_id: str, evidence: tuple[ContextEvidenceV2, ...]
    ) -> LifecycleTransition: ...

    def ground_episode_v2(self, episode: EpisodeV2) -> LifecycleTransition: ...

    def add_candidate_v2(self, candidate: CandidateMemoryV2) -> LifecycleTransition: ...

    def promote_v2(
        self, promotion: MemoryPromotion, generation: DerivedGenerationV2
    ) -> tuple[MemoryViewV2, LifecycleTransition]: ...

    def recall_v2(self, request: RecallRequestV2) -> tuple[MemoryViewV2, ...]: ...

    def activation_v2(
        self,
        memory_id: str,
        query_or_session_id: str,
        reason_codes: tuple[str, ...],
    ) -> ActivationViewV2: ...

    def correct_v2(
        self,
        target_memory_id: str,
        successor: MemoryViewV2,
        relation: MemoryRelation,
        *,
        expected_correction_epoch: int,
        expected_deletion_epoch: int,
    ) -> None: ...

    def add_contradiction_v2(self, relation: MemoryRelation) -> None: ...

    def delete_v2(
        self,
        target_ids: tuple[str, ...],
        *,
        expected_correction_epoch: int,
        expected_deletion_epoch: int,
    ) -> tuple[str, ...]: ...
