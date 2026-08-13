"""Strict immutable Gate 3 operation and worker-epoch records."""

from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, Field, model_validator

from locus.contracts.models_v2 import (
    Hash,
    MemoryPromotion,
    MemoryRelation,
    NonEmptyText,
    OwnedId,
    StrictModelV2,
)


class MutationPreview(StrictModelV2):
    proposal_id: OwnedId
    proposal_hash: Hash
    created_at: AwareDatetime
    expires_at: AwareDatetime
    proposing_client_id: NonEmptyText
    grantee_principal_id: OwnedId
    action: Literal["correct", "delete"]
    target_ids: tuple[OwnedId, ...] = Field(min_length=1)
    replacement: MemoryPromotion | None = None
    relation_changes: tuple[MemoryRelation, ...] = ()
    deletion_closure_ids: tuple[OwnedId, ...] = ()
    visible_target: NonEmptyText
    visible_effect: NonEmptyText
    destination: Literal["local_memory"] = "local_memory"
    policy_revision: int = Field(ge=1)
    observed_correction_epoch: int = Field(ge=0)
    observed_deletion_epoch: int = Field(ge=0)
    state: Literal["pending", "committed", "expired", "superseded", "rejected"]

    @model_validator(mode="after")
    def action_shape(self) -> "MutationPreview":
        if self.expires_at <= self.created_at:
            raise ValueError("mutation preview must expire after creation")
        if self.action == "correct":
            if self.replacement is None or len(self.relation_changes) != 1:
                raise ValueError("correction preview requires one replacement and relation")
            relation = self.relation_changes[0]
            if relation.relation_type != "supersedes" or relation.origin != "explicit_user":
                raise ValueError("correction preview requires explicit user supersession")
            if self.deletion_closure_ids:
                raise ValueError("correction preview cannot carry a deletion closure")
        else:
            if self.replacement is not None or self.relation_changes:
                raise ValueError("deletion preview cannot carry replacement content")
            if not self.deletion_closure_ids:
                raise ValueError("deletion preview requires its exact closure")
        return self


class CorrectionCommit(StrictModelV2):
    proposal_id: OwnedId
    target_memory_id: OwnedId
    successor_memory_id: OwnedId
    relation_id: OwnedId
    correction_epoch: int = Field(ge=1)
    journal_seqs: tuple[int, ...] = Field(min_length=3, max_length=3)


class DeletionReceipt(StrictModelV2):
    deletion_id: OwnedId
    requested_at: AwareDatetime
    completed_at: AwareDatetime
    deletion_epoch: int = Field(ge=1)
    target_hashes: tuple[Hash, ...] = Field(min_length=1)
    closure_hash: Hash
    guard_hash: Hash
    removed_evidence_count: int = Field(ge=0)
    removed_payload_count: int = Field(ge=0)
    exact_rows_removed: int = Field(ge=0)
    fts_rows_removed: int = Field(ge=0)
    adjacency_rows_removed: int = Field(ge=0)
    live_store_state: Literal["confirmed_removed"] = "confirmed_removed"
    external_copy_state: Literal["indeterminate"] = "indeterminate"


class DeletionCommit(StrictModelV2):
    proposal_id: OwnedId
    deletion_id: OwnedId
    deletion_epoch: int = Field(ge=1)
    closure_ids: tuple[OwnedId, ...] = Field(min_length=1)
    receipt: DeletionReceipt


class WorkerEpochToken(StrictModelV2):
    token_id: OwnedId
    captured_at: AwareDatetime
    correction_epoch: int = Field(ge=0)
    deletion_epoch: int = Field(ge=0)
    journal_frontier: int = Field(ge=0)
    input_ids: tuple[OwnedId, ...]
    input_hash: Hash


class ModelInputView(StrictModelV2):
    query: NonEmptyText
    item_ids: tuple[OwnedId, ...]
    statements: tuple[NonEmptyText, ...]
    evidence_refs: tuple[OwnedId, ...]
    correction_epoch: int = Field(ge=0)
    deletion_epoch: int = Field(ge=0)
    serialized_hash: Hash

    @model_validator(mode="after")
    def aligned_items(self) -> "ModelInputView":
        if len(self.item_ids) != len(self.statements):
            raise ValueError("model input item ids and statements must align")
        return self
