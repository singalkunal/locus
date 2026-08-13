"""Strict internal query-plan and retrieval-result records for Gate 4."""

from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, Field, model_validator

from locus.contracts.models_v2 import (
    ActorOrigin,
    AuthorityClass,
    Hash,
    MemoryView,
    OwnedId,
    RecallRequest,
    StrictModelV2,
)


class QueryFiltersV2(StrictModelV2):
    item_ids: tuple[OwnedId, ...] = Field(default=(), max_length=6)
    source_refs: tuple[OwnedId, ...] = Field(default=(), max_length=6)
    source_locators: tuple[str, ...] = Field(default=(), max_length=6)
    occurred_from: AwareDatetime | None = None
    occurred_to: AwareDatetime | None = None
    valid_at: AwareDatetime | None = None
    known_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def ordered_occurrence_interval(self) -> "QueryFiltersV2":
        if (
            self.occurred_from is not None
            and self.occurred_to is not None
            and self.occurred_to < self.occurred_from
        ):
            raise ValueError("occurred_to cannot precede occurred_from")
        return self


class AuthorizedQueryPlanV2(StrictModelV2):
    plan_id: OwnedId
    policy_decision_id: OwnedId
    operation: Literal["current_context", "recall", "inspect"]
    principal_id: OwnedId
    effective_scopes: tuple[str, ...]
    request: RecallRequest
    filters: QueryFiltersV2
    required_evidence_ids: tuple[OwnedId, ...] = Field(default=(), max_length=12)
    excluded_item_ids: tuple[OwnedId, ...] = ()
    excluded_source_refs: tuple[OwnedId, ...] = ()
    allowed_authority_classes: tuple[AuthorityClass, ...]
    effective_item_budget: int = Field(ge=0, le=6)
    effective_token_budget: int = Field(ge=1, le=4000)
    policy_revision: int = Field(ge=1)
    correction_epoch: int = Field(ge=0)
    deletion_epoch: int = Field(ge=0)
    journal_frontier: int = Field(ge=0)


class RetrievalEvidenceV2(StrictModelV2):
    evidence_id: OwnedId
    plaintext: str = Field(min_length=1)
    source_ref: OwnedId
    source_locator: str = Field(min_length=1)
    occurred_at: AwareDatetime
    recorded_at: AwareDatetime
    integrity_hash: Hash
    author_origin: ActorOrigin
    authority_class: AuthorityClass


class RetrievalCandidateV2(StrictModelV2):
    memory: MemoryView
    lane_ranks: tuple[tuple[Literal["exact", "fts", "reserved"], int], ...]
    fusion_score: float = Field(ge=0)
    pinned: bool
    why_included: tuple[str, ...] = Field(min_length=1)


class RetrievalResultV2(StrictModelV2):
    plan_id: OwnedId
    candidates: tuple[RetrievalCandidateV2, ...] = Field(max_length=6)
    evidence: tuple[RetrievalEvidenceV2, ...] = Field(max_length=12)
    omissions: tuple[str, ...]
    correction_epoch: int = Field(ge=0)
    deletion_epoch: int = Field(ge=0)
    journal_frontier: int = Field(ge=0)
    input_hash: Hash
