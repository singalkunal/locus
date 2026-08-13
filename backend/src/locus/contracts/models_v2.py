"""Strict, transport-neutral first-party memory plane v2 contracts.

The models in this module intentionally coexist with ``models.py``.  Version 1
remains the compatibility surface while Gate 1 proves the v2 authority and
lifecycle rules without persistence, models, scheduling, capture, or a live
agent API.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from .canonical import stable_hash

CONTRACT_VERSION_V2 = "v2"
OwnedId = Annotated[str, Field(pattern=r"^locus:[a-z_]+:[a-z0-9._-]+$")]
Hash = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
NonEmptyText = Annotated[str, Field(min_length=1)]


class StrictModelV2(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, use_enum_values=True)


class ActorOrigin(StrEnum):
    USER = "user"
    SOURCE = "source"
    ACQUISITION = "acquisition"
    AGENT = "agent"
    MODEL = "model"
    SYSTEM = "system"


class AuthorityClass(StrEnum):
    OBSERVATION = "observation"
    USER_STATEMENT = "user_statement"
    USER_INSTRUCTION = "user_instruction"
    SOURCE_STATEMENT = "source_statement"
    AGENT_REPORT = "agent_report"
    MODEL_HYPOTHESIS = "model_hypothesis"


class AuthenticatedRole(StrEnum):
    ORDINARY_CLIENT = "ordinary_client"
    ACQUISITION_PRODUCER = "acquisition_producer"
    CONFIRMATION_PRINCIPAL = "confirmation_principal"
    MAINTAINER = "maintainer"
    SYSTEM_WORKER = "system_worker"


class OperationV2(StrEnum):
    ADMIT = "admit"
    CURRENT_CONTEXT = "current_context"
    RECALL = "recall"
    INSPECT = "inspect"
    PROPOSE_SAVE = "propose_save"
    PROPOSE_CORRECTION = "propose_correction"
    PROPOSE_DELETE = "propose_delete"
    COMMIT_PROPOSAL = "commit_proposal"
    EVALUATE_POLICY = "evaluate_policy"
    ISSUE_GRANT = "issue_grant"
    REVOKE_GRANT = "revoke_grant"
    REBUILD = "rebuild"
    HEALTH = "health"
    GET_CONTEXT_RECEIPT = "get_context_receipt"
    LIST_DELIVERY_RECEIPTS = "list_delivery_receipts"
    GET_REFLECTION_POLICY = "get_reflection_policy"
    PROPOSE_REFLECTION_POLICY = "propose_reflection_policy"
    RUN_REFLECTION = "run_reflection"
    LIST_REFLECTION_BRIEFS = "list_reflection_briefs"
    RECORD_REFLECTION_FEEDBACK = "record_reflection_feedback"


RESERVED_WIRE_FIELDS_V2 = frozenset(
    {
        "client_id",
        "principal_id",
        "authenticated_role",
        "capability_token",
        "capability_token_ref",
        "allowed_scopes",
        "effective_scopes",
        "transport_session_ref",
    }
)


def _find_reserved_wire_field(value: Any, path: str = "payload") -> str | None:
    if isinstance(value, dict):
        for key, child in value.items():
            if key in RESERVED_WIRE_FIELDS_V2:
                return f"{path}.{key}"
            found = _find_reserved_wire_field(child, f"{path}.{key}")
            if found:
                return found
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found = _find_reserved_wire_field(child, f"{path}[{index}]")
            if found:
                return found
    return None


class WireAgentContextRequest(StrictModelV2):
    contract_version: Literal["v2"] = CONTRACT_VERSION_V2
    operation: OperationV2
    request_id: OwnedId
    payload: dict[str, Any]

    @model_validator(mode="before")
    @classmethod
    def reject_caller_authority(cls, value: Any) -> Any:
        if isinstance(value, dict):
            found = _find_reserved_wire_field(value.get("payload", {}))
            if found:
                raise ValueError(f"reserved wire field: {found}")
        return value


class AuthenticatedAgentContextRequest(StrictModelV2):
    wire_request: WireAgentContextRequest
    client_id: Literal["locus_app", "codex", "claude_code", "cursor", "hermes", "fixture"]
    principal_id: OwnedId
    authenticated_role: AuthenticatedRole
    effective_scopes: tuple[str, ...]
    transport_session_ref: OwnedId


JournalEventType = Literal[
    "ObservationAdmitted",
    "EpisodeGrounded",
    "MemoryPromoted",
    "UserCorrected",
    "MemoryForgotten",
    "DeletionRequested",
    "DeletionCompleted",
    "OutcomeAccepted",
    "PolicyChanged",
    "RetentionChanged",
    "ContextCompiled",
    "DeliveryAttempted",
    "DeliveryFinalized",
    "HostedEgressAttempted",
    "HostedEgressFinalized",
    "ProjectionRequested",
    "ProjectionPromoted",
    "ProjectionRetired",
    "ReflectionPolicyVersioned",
    "ReflectionRunStarted",
    "ReflectionRunCompleted",
    "ReflectionRunCancelled",
    "ReflectionBriefQueued",
    "ReflectionBriefPresented",
    "ReflectionFeedbackRecorded",
]


class JournalEvent(StrictModelV2):
    seq: int = Field(ge=1)
    event_id: OwnedId
    event_type: JournalEventType
    schema_version: Literal["v2"] = CONTRACT_VERSION_V2
    occurred_at: AwareDatetime
    recorded_at: AwareDatetime
    actor_origin: ActorOrigin
    actor_role: AuthenticatedRole
    subject_ids: tuple[OwnedId, ...] = Field(min_length=1)
    idempotency_key: NonEmptyText
    authority_class: AuthorityClass
    payload_ref: OwnedId
    payload_hash: Hash
    evidence_refs: tuple[OwnedId, ...] = ()
    correction_epoch: int = Field(ge=0)
    deletion_epoch: int = Field(ge=0)
    policy_revision: int = Field(ge=1)

    @model_validator(mode="after")
    def enforce_authority(self) -> "JournalEvent":
        if self.recorded_at < self.occurred_at:
            raise ValueError("recorded_at cannot precede occurred_at")
        if self.authority_class == AuthorityClass.USER_INSTRUCTION and not (
            self.actor_origin == ActorOrigin.USER
            and self.actor_role == AuthenticatedRole.CONFIRMATION_PRINCIPAL
        ):
            raise ValueError("only the confirmation principal may create user-instruction authority")
        if self.actor_origin == ActorOrigin.AGENT and self.authority_class != AuthorityClass.AGENT_REPORT:
            raise ValueError("agent output must retain agent-report authority")
        if self.actor_origin == ActorOrigin.MODEL and self.authority_class != AuthorityClass.MODEL_HYPOTHESIS:
            raise ValueError("model output must retain model-hypothesis authority")
        confirmation_events = {
            "MemoryPromoted",
            "OutcomeAccepted",
            "UserCorrected",
            "ReflectionPolicyVersioned",
            "ReflectionFeedbackRecorded",
        }
        if self.event_type in confirmation_events and self.actor_role != AuthenticatedRole.CONFIRMATION_PRINCIPAL:
            raise ValueError(f"{self.event_type} requires confirmation-principal authority")
        if self.event_type in {"MemoryPromoted", "OutcomeAccepted", "UserCorrected"} and not self.evidence_refs:
            raise ValueError(f"{self.event_type} requires cited evidence")
        return self


class Episode(StrictModelV2):
    episode_id: OwnedId
    observation_ids: tuple[OwnedId, ...] = Field(min_length=1)
    evidence_refs: tuple[OwnedId, ...] = Field(min_length=1)
    started_at: AwareDatetime
    ended_at: AwareDatetime
    recorded_at: AwareDatetime
    boundary_basis: Literal["explicit_interaction", "source_transition", "idle_gap", "corrected"]
    grounding_state: Literal["grounded", "partially_grounded"]
    status: Literal["open", "sealed", "superseded", "deleted"]

    @model_validator(mode="after")
    def ordered_times(self) -> "Episode":
        if self.ended_at < self.started_at:
            raise ValueError("episode ended_at cannot precede started_at")
        if self.recorded_at < self.ended_at:
            raise ValueError("episode recorded_at cannot precede ended_at")
        return self


MemoryKind = Literal[
    "fact",
    "constraint",
    "decision",
    "rationale",
    "rejected_option",
    "commitment",
    "completion",
    "work_state",
    "next_action",
    "hypothesis",
]
AssertionOrigin = Literal["user", "source", "agent", "model"]
GroundingState = Literal["entailed", "user_stated", "hypothesis", "disputed"]
ConfidenceBasis = Literal[
    "source_directness",
    "distinct_source_count",
    "extractor_score",
    "user_confirmation",
    "conflict_present",
]
ValidTimeBasis = Literal["unknown", "source_explicit", "user_explicit"]


def _validate_bitemporal(
    *,
    valid_from: Any,
    valid_to: Any,
    valid_time_basis: str,
    recorded_from: Any,
    recorded_to: Any,
) -> None:
    if valid_time_basis == "unknown" and (valid_from is not None or valid_to is not None):
        raise ValueError("unknown valid time must remain unknown")
    if valid_time_basis != "unknown" and valid_from is None:
        raise ValueError("known valid time requires an explicit valid_from")
    if valid_from is not None and valid_to is not None and valid_to < valid_from:
        raise ValueError("valid_to cannot precede valid_from")
    if recorded_to is not None and recorded_to < recorded_from:
        raise ValueError("recorded_to cannot precede recorded_from")


def _validate_assertion_authority(origin: str, authority: str) -> None:
    allowed = {
        "user": {AuthorityClass.USER_STATEMENT, AuthorityClass.USER_INSTRUCTION},
        "source": {AuthorityClass.SOURCE_STATEMENT, AuthorityClass.OBSERVATION},
        "agent": {AuthorityClass.AGENT_REPORT},
        "model": {AuthorityClass.MODEL_HYPOTHESIS},
    }
    if authority not in allowed[origin]:
        raise ValueError(f"{origin} assertion cannot claim {authority} authority")


class CandidateMemory(StrictModelV2):
    candidate_id: OwnedId
    statement: NonEmptyText
    kind: MemoryKind
    evidence_refs: tuple[OwnedId, ...] = Field(min_length=1)
    episode_refs: tuple[OwnedId, ...] = Field(min_length=1)
    assertion_origin: AssertionOrigin
    authority_class: AuthorityClass
    grounding_state: GroundingState
    valid_time_basis: ValidTimeBasis
    valid_from: AwareDatetime | None = None
    valid_to: AwareDatetime | None = None
    recorded_from: AwareDatetime
    recorded_to: AwareDatetime | None = None
    confidence_basis: tuple[ConfidenceBasis, ...] = Field(min_length=1)
    run_id: OwnedId
    generator_version: NonEmptyText
    input_hash: Hash
    generation_id: OwnedId
    status: Literal["proposed", "provisional", "rejected", "invalidated", "deleted"]

    @model_validator(mode="after")
    def validate_candidate(self) -> "CandidateMemory":
        _validate_assertion_authority(self.assertion_origin, self.authority_class)
        _validate_bitemporal(
            valid_from=self.valid_from,
            valid_to=self.valid_to,
            valid_time_basis=self.valid_time_basis,
            recorded_from=self.recorded_from,
            recorded_to=self.recorded_to,
        )
        return self


class MemoryPromotion(StrictModelV2):
    memory_id: OwnedId
    exact_statement: NonEmptyText
    kind: MemoryKind
    evidence_refs: tuple[OwnedId, ...] = Field(min_length=1)
    episode_refs: tuple[OwnedId, ...] = Field(min_length=1)
    candidate_id: OwnedId | None = None
    assertion_origin: AssertionOrigin
    authority_class: AuthorityClass
    grounding_state: GroundingState
    valid_time_basis: ValidTimeBasis
    valid_from: AwareDatetime | None = None
    valid_to: AwareDatetime | None = None
    promotion_basis: Literal[
        "explicit_save", "explicit_pin", "outcome_accepted", "validated_deterministic_rule"
    ]
    promoted_at: AwareDatetime
    actor_origin: Literal["user", "system"]
    actor_role: Literal["confirmation_principal", "system_worker"]
    actor_principal_id: OwnedId
    idempotency_key: NonEmptyText
    deterministic_rule_id: str | None = None

    @model_validator(mode="after")
    def validate_promotion(self) -> "MemoryPromotion":
        _validate_assertion_authority(self.assertion_origin, self.authority_class)
        _validate_bitemporal(
            valid_from=self.valid_from,
            valid_to=self.valid_to,
            valid_time_basis=self.valid_time_basis,
            recorded_from=self.promoted_at,
            recorded_to=None,
        )
        if self.promotion_basis == "validated_deterministic_rule":
            if self.actor_origin != "system" or self.actor_role != "system_worker" or not self.deterministic_rule_id:
                raise ValueError("deterministic promotion requires an identified validated system rule")
        elif self.actor_origin != "user" or self.actor_role != "confirmation_principal":
            raise ValueError("explicit promotion requires the confirmation principal")
        return self


class MemoryView(StrictModelV2):
    memory_id: OwnedId
    statement: NonEmptyText
    kind: MemoryKind
    assertion_origin: AssertionOrigin
    authority_class: AuthorityClass
    grounding_state: GroundingState
    status: Literal["current", "historical", "disputed", "completed", "rejected", "forgotten", "deleted"]
    valid_time_basis: ValidTimeBasis
    valid_from: AwareDatetime | None = None
    valid_to: AwareDatetime | None = None
    recorded_from: AwareDatetime
    recorded_to: AwareDatetime | None = None
    evidence_refs: tuple[OwnedId, ...] = Field(min_length=1)
    episode_refs: tuple[OwnedId, ...] = Field(min_length=1)
    relation_ids: tuple[OwnedId, ...] = ()
    confidence_basis: tuple[ConfidenceBasis, ...] = Field(min_length=1)
    promotion_basis: Literal[
        "explicit_save", "explicit_pin", "outcome_accepted", "validated_deterministic_rule"
    ]
    promoted_at: AwareDatetime
    generation_id: OwnedId
    source_seq: int = Field(ge=1)

    @model_validator(mode="after")
    def validate_view(self) -> "MemoryView":
        _validate_assertion_authority(self.assertion_origin, self.authority_class)
        _validate_bitemporal(
            valid_from=self.valid_from,
            valid_to=self.valid_to,
            valid_time_basis=self.valid_time_basis,
            recorded_from=self.recorded_from,
            recorded_to=self.recorded_to,
        )
        return self


class MemoryRelation(StrictModelV2):
    relation_id: OwnedId
    from_type: Literal["observation", "evidence", "episode", "candidate", "memory", "referent", "entity", "topic"]
    from_id: OwnedId
    to_type: Literal["observation", "evidence", "episode", "candidate", "memory", "referent", "entity", "topic"]
    to_id: OwnedId
    relation_type: Literal[
        "evidence_for",
        "about_referent",
        "mentions_entity",
        "same_episode",
        "episode_precedes",
        "same_topic",
        "supports",
        "contradicts",
        "supersedes",
        "rationale_for",
        "rejected_for",
        "derived_from",
    ]
    origin: Literal["explicit_user", "deterministic", "model_hypothesis"]
    evidence_refs: tuple[OwnedId, ...] = Field(min_length=1)
    confidence_basis: tuple[ConfidenceBasis, ...] = Field(min_length=1)
    valid_time_basis: ValidTimeBasis
    valid_from: AwareDatetime | None = None
    valid_to: AwareDatetime | None = None
    recorded_from: AwareDatetime
    recorded_to: AwareDatetime | None = None
    generation_id: OwnedId | None = None
    status: Literal["current", "historical", "disputed", "invalidated", "deleted"]

    @model_validator(mode="after")
    def validate_relation(self) -> "MemoryRelation":
        _validate_bitemporal(
            valid_from=self.valid_from,
            valid_to=self.valid_to,
            valid_time_basis=self.valid_time_basis,
            recorded_from=self.recorded_from,
            recorded_to=self.recorded_to,
        )
        if self.origin == "model_hypothesis" and self.generation_id is None:
            raise ValueError("model-hypothesis relation requires a generation id")
        return self


class ActivationView(StrictModelV2):
    memory_id: OwnedId
    query_or_session_id: OwnedId
    computed_at: AwareDatetime
    expires_at: AwareDatetime
    band: Literal["cold", "warm", "hot"]
    reason_codes: tuple[
        Literal[
            "exact_source",
            "query_match",
            "current_referent",
            "time_match",
            "recency",
            "explicit_pin",
            "outcome_accepted",
        ],
        ...,
    ]
    ranking_adjustment: Literal[0] = 0
    input_hash: Hash

    @model_validator(mode="after")
    def validate_expiry(self) -> "ActivationView":
        if self.expires_at <= self.computed_at:
            raise ValueError("activation must expire after it is computed")
        return self


class DerivedGeneration(StrictModelV2):
    generation_id: OwnedId
    schema_version: NonEmptyText
    normalizer_version: NonEmptyText
    segmenter_version: NonEmptyText
    extractor_version: NonEmptyText
    embedding_model: str | None = None
    embedding_dimension: int | None = Field(default=None, gt=0)
    ranker_version: NonEmptyText
    index_version: NonEmptyText
    source_seq_start: int = Field(ge=1)
    source_seq_end: int = Field(ge=1)
    correction_epoch: int = Field(ge=0)
    deletion_epoch: int = Field(ge=0)
    policy_revision: int = Field(ge=1)
    state: Literal["building", "validating", "active", "retired", "failed"]
    quality_report_ref: OwnedId
    manifest_hash: Hash

    @model_validator(mode="after")
    def validate_generation(self) -> "DerivedGeneration":
        if self.source_seq_end < self.source_seq_start:
            raise ValueError("generation source frontier is reversed")
        if (self.embedding_model is None) != (self.embedding_dimension is None):
            raise ValueError("embedding model and dimension must be declared together")
        return self


class RecallRequest(StrictModelV2):
    query: NonEmptyText
    purpose: Literal["answer_now", "resume_work", "agent_task", "inspect_memory", "reflect"]
    source_hints: tuple[OwnedId, ...] = ()
    requested_item_budget: int = Field(default=6, ge=0, le=6)
    requested_token_budget: int = Field(default=4000, ge=1, le=8000)
    archive_access: Literal["bounded_memory_only"] = "bounded_memory_only"
    delivery_mode: Literal["explicit_turn"] = "explicit_turn"


class ContextMemory(StrictModelV2):
    memory_id: OwnedId
    statement: NonEmptyText
    status: Literal["current", "historical", "disputed", "completed", "rejected"]
    assertion_origin: AssertionOrigin
    authority_class: AuthorityClass
    grounding_state: GroundingState
    valid_time_basis: ValidTimeBasis
    valid_from: AwareDatetime | None = None
    valid_to: AwareDatetime | None = None
    recorded_from: AwareDatetime
    recorded_to: AwareDatetime | None = None
    evidence_refs: tuple[OwnedId, ...] = Field(min_length=1)
    why_included: tuple[str, ...] = Field(min_length=1)


class ContextEvidence(StrictModelV2):
    evidence_id: OwnedId
    excerpt: NonEmptyText
    source_ref: OwnedId
    source_locator: NonEmptyText
    integrity_hash: Hash
    author_origin: ActorOrigin
    authority_class: AuthorityClass


class CurrentContext(StrictModelV2):
    interaction_id: OwnedId
    referent_ids: tuple[OwnedId, ...] = Field(min_length=1)
    evidence_refs: tuple[OwnedId, ...] = Field(min_length=1)
    instruction: NonEmptyText
    token_count: int = Field(ge=1, le=2000)


class ContextBundle(StrictModelV2):
    contract_version: Literal["v2"] = CONTRACT_VERSION_V2
    bundle_id: OwnedId
    generated_at: AwareDatetime
    expires_at: AwareDatetime
    effective_token_budget: int = Field(ge=1, le=8000)
    current_context: CurrentContext | None = None
    memories: tuple[ContextMemory, ...] = Field(default=(), max_length=6)
    evidence: tuple[ContextEvidence, ...] = ()
    uncertainties: tuple[str, ...] = ()
    omissions: tuple[str, ...] = ()
    token_count: int = Field(ge=0, le=8000)

    @model_validator(mode="after")
    def enforce_bounds_and_citations(self) -> "ContextBundle":
        if self.token_count > self.effective_token_budget:
            raise ValueError("bundle token_count exceeds its effective budget")
        if self.expires_at <= self.generated_at:
            raise ValueError("bundle must expire after generation")
        evidence_ids = {item.evidence_id for item in self.evidence}
        for memory in self.memories:
            if not set(memory.evidence_refs).issubset(evidence_ids):
                raise ValueError("every bundled memory must retain its cited evidence")
        if self.current_context and not set(self.current_context.evidence_refs).issubset(evidence_ids):
            raise ValueError("current context must retain its cited evidence")
        return self


class IncludedItem(StrictModelV2):
    item_id: OwnedId
    provenance_class: Literal["current_interaction", "durable_memory", "evidence"]
    disclosure_form: NonEmptyText


class ContextReceipt(StrictModelV2):
    contract_version: Literal["v2"] = CONTRACT_VERSION_V2
    context_receipt_id: OwnedId
    bundle_id: OwnedId
    compiled_at: AwareDatetime
    expires_at: AwareDatetime
    operation: Literal["current_context", "recall"]
    policy_decision_id: OwnedId
    policy_revision: int = Field(ge=1)
    correction_epoch: int = Field(ge=0)
    deletion_epoch: int = Field(ge=0)
    included_items: tuple[IncludedItem, ...]
    redactions: tuple[str, ...]
    omissions: tuple[str, ...]
    serialized_hash: Hash
    destination: NonEmptyText
    workspace_ref: OwnedId | None = None
    action_preview: NonEmptyText | None = None

    def logical_semantics(self) -> dict[str, Any]:
        """Fields that must be identical for pull and explicit spatial push."""

        return {
            "bundle_id": self.bundle_id,
            "policy_decision_id": self.policy_decision_id,
            "policy_revision": self.policy_revision,
            "correction_epoch": self.correction_epoch,
            "deletion_epoch": self.deletion_epoch,
            "included_items": self.included_items,
            "redactions": self.redactions,
            "omissions": self.omissions,
            "serialized_hash": self.serialized_hash,
        }


class PromotionProposalPreview(StrictModelV2):
    proposal_id: OwnedId
    proposal_hash: Hash
    created_at: AwareDatetime
    expires_at: AwareDatetime
    proposing_client_id: NonEmptyText
    grantee_principal_id: OwnedId
    target_candidate_id: OwnedId
    exact_statement: NonEmptyText
    evidence_refs: tuple[OwnedId, ...] = Field(min_length=1)
    visible_target: NonEmptyText
    visible_effect: NonEmptyText
    destination: Literal["local_memory"]
    policy_decision_id: OwnedId
    policy_revision: int = Field(ge=1)
    observed_correction_epoch: int = Field(ge=0)
    observed_deletion_epoch: int = Field(ge=0)
    state: Literal["pending", "committed", "expired", "superseded", "rejected"]


class Grant(StrictModelV2):
    grant_id: OwnedId
    proposal_id: OwnedId
    proposal_hash: Hash
    issued_at: AwareDatetime
    expires_at: AwareDatetime
    issuing_principal: OwnedId
    grantee_principal: OwnedId
    action: Literal["promote", "correct", "delete", "relate", "policy_version"]
    target_ids: tuple[OwnedId, ...] = Field(min_length=1)
    destination: NonEmptyText
    single_use: Literal[True] = True


class DeliveryAttempt(StrictModelV2):
    delivery_id: OwnedId
    bundle_id: OwnedId
    context_receipt_id: OwnedId
    attempted_at: AwareDatetime
    initial_state: Literal["indeterminate"] = "indeterminate"
    transport_session_ref: OwnedId
    delivered_item_ids: tuple[OwnedId, ...]
    serialized_hash: Hash
    policy_revision: int = Field(ge=1)
    correction_epoch: int = Field(ge=0)
    deletion_epoch: int = Field(ge=0)


class DeliveryReceipt(StrictModelV2):
    delivery_id: OwnedId
    finalized_at: AwareDatetime
    outcome: Literal["successful", "not_sent", "indeterminate"]
    acknowledgement: Literal["adapter_ack", "none"]
    final_serialized_hash: Hash
    final_item_ids: tuple[OwnedId, ...]


class ReflectionCadence(StrictModelV2):
    mode: Literal["off", "manual_only", "interval"]
    interval_minutes: int | None = Field(default=None, ge=15, le=10080)
    time_zone: NonEmptyText
    quiet_hours_start: Annotated[str, Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")]
    quiet_hours_end: Annotated[str, Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")]

    @model_validator(mode="after")
    def require_interval(self) -> "ReflectionCadence":
        if (self.mode == "interval") != (self.interval_minutes is not None):
            raise ValueError("interval cadence requires exactly one interval_minutes value")
        return self


class ReflectionConditions(StrictModelV2):
    minimum_idle_seconds: int = Field(ge=0, le=86400)
    battery_allowed: bool
    external_power_required: bool


class ReflectionBudget(StrictModelV2):
    depth: Literal["light", "deep"]
    max_items: int = Field(ge=1, le=200)
    max_input_tokens: int = Field(ge=1, le=16000)
    max_output_items: int = Field(ge=1, le=8)
    max_model_calls: int = Field(ge=0, le=3)
    max_wall_seconds: int = Field(ge=1, le=60)
    max_edges: int = Field(ge=0, le=12)
    max_storage_bytes: int = Field(ge=1, le=2 * 1024 * 1024)


class ReflectionScope(StrictModelV2):
    emphasize_topic_ids: tuple[OwnedId, ...] = ()
    emphasize_topic_labels: tuple[str, ...] = ()
    emphasize_project_ids: tuple[OwnedId, ...] = ()
    emphasize_source_scopes: tuple[str, ...] = ()
    exclude_topic_ids: tuple[OwnedId, ...] = ()
    exclude_topic_labels: tuple[str, ...] = ()
    exclude_project_ids: tuple[OwnedId, ...] = ()
    exclude_source_scopes: tuple[str, ...] = ()


class ReflectionNotification(StrictModelV2):
    style: Literal["off", "count_only", "concise"]
    minimum_material_items: int = Field(ge=1, le=5)
    cooldown_minutes: int = Field(ge=0, le=10080)
    digest_cap_per_24_hours: int = Field(ge=0, le=4)
    lock_screen_content: Literal[False] = False


class ReflectionFeedbackLineage(StrictModelV2):
    frontier_seq: int = Field(ge=0)
    inheritance: Literal["inherit", "reset"]


class ReflectionPolicy(StrictModelV2):
    policy_id: OwnedId
    version: int = Field(ge=1)
    status: Literal["draft", "active", "retired"]
    supersedes_version: int | None = Field(default=None, ge=1)
    created_at: AwareDatetime
    actor: Literal["user_confirmation"]
    actor_principal_id: OwnedId
    policy_hash: Hash
    cadence: ReflectionCadence
    conditions: ReflectionConditions
    budget: ReflectionBudget
    scope: ReflectionScope
    desired_outputs: tuple[
        Literal["unfinished_work", "contradictions", "connections", "summaries"], ...
    ] = Field(min_length=1)
    notification: ReflectionNotification
    guidance: str | None = None
    guidance_hash: Hash | None = None
    feedback_lineage: ReflectionFeedbackLineage

    @model_validator(mode="after")
    def validate_policy(self) -> "ReflectionPolicy":
        if self.version == 1 and self.supersedes_version is not None:
            raise ValueError("first policy version cannot supersede another version")
        if self.version > 1 and self.supersedes_version != self.version - 1:
            raise ValueError("policy versions must explicitly supersede the prior version")
        if (self.guidance is None) != (self.guidance_hash is None):
            raise ValueError("guidance text and hash must be present together")
        if self.guidance is not None and stable_hash(self.guidance) != self.guidance_hash:
            raise ValueError("guidance hash mismatch")
        body = self.model_dump(mode="json", exclude={"policy_hash"}, exclude_none=True)
        if stable_hash(body) != self.policy_hash:
            raise ValueError("reflection policy hash mismatch")
        return self


class ReflectionRun(StrictModelV2):
    run_id: OwnedId
    mode: Literal["cadence_light", "on_demand_light", "idle_deep"]
    trigger: Literal["cadence", "explicit_request", "idle_eligible"]
    state: Literal["started", "completed", "cancelled", "superseded", "unavailable"]
    policy_id: OwnedId
    policy_version: int = Field(ge=1)
    policy_hash: Hash
    feedback_frontier_seq: int = Field(ge=0)
    evidence_ids: tuple[OwnedId, ...]
    evidence_hashes: tuple[Hash, ...]
    source_seq_frontier: int = Field(ge=0)
    prompt_template_version: NonEmptyText
    prompt_template_hash: Hash
    guidance_hash: Hash | None = None
    generator_version: NonEmptyText
    budget: ReflectionBudget
    policy_revision: int = Field(ge=1)
    correction_epoch: int = Field(ge=0)
    deletion_epoch: int = Field(ge=0)
    run_key: Hash
    omissions: tuple[str, ...] = ()

    @model_validator(mode="after")
    def evidence_alignment(self) -> "ReflectionRun":
        if len(self.evidence_ids) != len(self.evidence_hashes):
            raise ValueError("reflection evidence ids and hashes must align")
        return self


class ReflectionBriefItem(StrictModelV2):
    item_id: OwnedId
    output_kind: Literal["unfinished_work", "contradictions", "connections", "summaries"]
    candidate_or_relation_refs: tuple[OwnedId, ...] = Field(min_length=1)
    assertion_origin: Literal["model"] = "model"
    authority_class: Literal["model_hypothesis"] = "model_hypothesis"
    grounding_state: Literal["hypothesis"] = "hypothesis"
    surfaced_or_changed: Literal["surfaced", "changed"]
    matched_user_rule_ids: tuple[str, ...] = Field(min_length=1)
    evidence_reason_codes: tuple[str, ...] = Field(min_length=1)
    citations: tuple[OwnedId, ...] = Field(min_length=1)
    uncertainties: tuple[str, ...]
    needs_review: NonEmptyText
    dedupe_key: Hash


class ReflectionBrief(StrictModelV2):
    brief_id: OwnedId
    run_id: OwnedId
    policy_id: OwnedId
    policy_version: int = Field(ge=1)
    policy_hash: Hash
    serialized_hash: Hash
    summary: NonEmptyText
    items: tuple[ReflectionBriefItem, ...] = Field(min_length=1, max_length=5)
    materiality_decision: Literal["material"]
    dedupe_keys: tuple[Hash, ...] = Field(min_length=1, max_length=5)
    cooldown_until: AwareDatetime
    queued_at: AwareDatetime
    presented_at: AwareDatetime | None = None
    presentation_receipt_id: OwnedId | None = None

    @model_validator(mode="after")
    def validate_brief(self) -> "ReflectionBrief":
        if len(self.summary.split()) > 80:
            raise ValueError("reflection brief summary exceeds 80 words")
        if tuple(item.dedupe_key for item in self.items) != self.dedupe_keys:
            raise ValueError("brief dedupe keys must match ordered items")
        body = self.model_dump(mode="json", exclude={"serialized_hash"}, exclude_none=True)
        if stable_hash(body) != self.serialized_hash:
            raise ValueError("reflection brief serialized hash mismatch")
        return self


class ReflectionFeedbackRecorded(StrictModelV2):
    feedback_id: OwnedId
    brief_id: OwnedId
    item_id: OwnedId
    policy_id: OwnedId
    policy_version: int = Field(ge=1)
    action: Literal[
        "useful",
        "not_useful",
        "correct",
        "save",
        "promote",
        "reject",
        "relate",
        "separate",
        "follow_up",
        "more_like_this",
        "less_like_this",
        "edit_policy",
    ]
    scope_binding: NonEmptyText
    reason: NonEmptyText
    recorded_at: AwareDatetime
    actor: Literal["user_confirmation"]
    actor_principal_id: OwnedId
    idempotency_key: NonEmptyText


class AgentCapability(StrEnum):
    DISCOVER = "discover"
    CONNECT = "connect"
    DISCONNECT = "disconnect"
    START_SESSION = "start_session"
    RESUME_SESSION = "resume_session"
    SELECT_WORKSPACE = "select_workspace"
    DISPATCH = "dispatch"
    STREAM = "stream"
    CANCEL = "cancel"
    REQUEST_BOUNDED_EXPANSION = "request_bounded_expansion"
    ACKNOWLEDGE_RECEIPT = "acknowledge_receipt"
    ACKNOWLEDGE_PROPOSAL = "acknowledge_proposal"


class AgentDestination(StrictModelV2):
    destination_id: OwnedId
    label: NonEmptyText
    adapter_version: NonEmptyText
    capabilities: tuple[AgentCapability, ...] = Field(min_length=1)


class AgentSessionRef(StrictModelV2):
    session_ref: OwnedId
    destination_id: OwnedId
    workspace_ref: OwnedId
    state: Literal["connected", "active", "disconnected"]


class DispatchPreview(StrictModelV2):
    preview_id: OwnedId
    destination_id: OwnedId
    session_ref: OwnedId
    workspace_ref: OwnedId
    bundle_id: OwnedId
    context_receipt_id: OwnedId
    serialized_hash: Hash
    policy_revision: int = Field(ge=1)
    correction_epoch: int = Field(ge=0)
    deletion_epoch: int = Field(ge=0)
    created_at: AwareDatetime
    expires_at: AwareDatetime
    preview_hash: Hash

    @model_validator(mode="after")
    def validate_preview(self) -> "DispatchPreview":
        if self.expires_at <= self.created_at:
            raise ValueError("dispatch preview must expire after creation")
        body = self.model_dump(mode="json", exclude={"preview_hash"})
        if stable_hash(body) != self.preview_hash:
            raise ValueError("dispatch preview hash mismatch")
        return self


class DispatchRequest(StrictModelV2):
    preview_id: OwnedId
    preview_hash: Hash
    destination_id: OwnedId
    session_ref: OwnedId
    workspace_ref: OwnedId
    bundle: ContextBundle
    context_receipt: ContextReceipt


class ExpansionRequest(StrictModelV2):
    request_id: OwnedId
    additional_token_budget: int = Field(ge=1, le=4000)
    requested_memory_ids: tuple[OwnedId, ...] = Field(max_length=6)
    reason: NonEmptyText


class AgentSessionEvent(StrictModelV2):
    event_id: OwnedId
    event_type: Literal[
        "discovered",
        "connected",
        "session_started",
        "session_resumed",
        "workspace_selected",
        "turn_started",
        "answer_delta",
        "proposal",
        "status",
        "cancelled",
        "expansion_requested",
        "expansion_dispatched",
        "receipt_acknowledged",
        "proposal_acknowledged",
        "disconnected",
    ]
    occurred_at: AwareDatetime
    destination_id: OwnedId
    session_ref: OwnedId | None = None
    workspace_ref: OwnedId | None = None
    turn_ref: OwnedId | None = None
    bundle_id: OwnedId | None = None
    context_receipt_id: OwnedId | None = None
    serialized_hash: Hash | None = None
    content: str | None = None
    author_origin: Literal["agent"] | None = None
    authority_class: Literal["agent_report"] | None = None
    outcome: Literal["accepted", "rejected", "cancelled", "indeterminate"] | None = None

    @model_validator(mode="after")
    def preserve_agent_output_authority(self) -> "AgentSessionEvent":
        if self.event_type in {"answer_delta", "proposal"}:
            if self.author_origin != "agent" or self.authority_class != "agent_report":
                raise ValueError("agent answer/proposal events must retain agent-report authority")
        elif self.author_origin is not None or self.authority_class is not None:
            raise ValueError("authority fields apply only to agent answer/proposal events")
        return self


class AgentAcknowledgement(StrictModelV2):
    turn_ref: OwnedId
    serialized_hash: Hash
    outcome: Literal["accepted", "rejected"]


class AgentProposalAcknowledgement(StrictModelV2):
    turn_ref: OwnedId
    proposal_id: OwnedId
    outcome: Literal["accepted", "rejected"]


class LifecycleTransition(StrictModelV2):
    transition_id: OwnedId
    subject_id: OwnedId
    entered_stage: Literal[
        "transient_checkpoint",
        "admitted_observation_evidence",
        "grounded_episode",
        "candidate_memory",
        "durable_memory_view",
    ]
    gate: Literal[
        "checkpoint_created",
        "policy_admission",
        "explicit_attention_session",
        "cited_extraction",
        "user_confirmation",
    ]
    occurred_at: AwareDatetime


class FixtureScenario(StrictModelV2):
    scenario_id: OwnedId
    clock_start: AwareDatetime
    policy_revision: int = Field(ge=1)
    normalized_clock_fields: tuple[str, ...] = Field(min_length=1)
    bill_source_ref: OwnedId
    excluded_source_scope: NonEmptyText
    allowed_source_scope: NonEmptyText
    expected_recall_count: Literal[100]


class FixtureCheck(StrictModelV2):
    name: NonEmptyText
    passed: bool
    detail: NonEmptyText


class ConformanceReport(StrictModelV2):
    contract_version: Literal["v2"] = CONTRACT_VERSION_V2
    scenario_id: OwnedId
    checks: tuple[FixtureCheck, ...]
    normalized_result_hash: Hash
    pull_bundle_hash: Hash
    push_bundle_hash: Hash
    canonical_state_hash: Hash
    activation_input_hash: Hash
    normalized_clock_fields: tuple[str, ...]
    normalized_result: dict[str, Any]


EXPORTED_MODELS_V2: tuple[type[StrictModelV2], ...] = (
    JournalEvent,
    Episode,
    CandidateMemory,
    MemoryPromotion,
    MemoryView,
    MemoryRelation,
    ActivationView,
    DerivedGeneration,
    ReflectionPolicy,
    ReflectionRun,
    ReflectionBrief,
    ReflectionFeedbackRecorded,
    WireAgentContextRequest,
    AuthenticatedAgentContextRequest,
    RecallRequest,
    ContextBundle,
    ContextReceipt,
    PromotionProposalPreview,
    Grant,
    DeliveryAttempt,
    DeliveryReceipt,
    AgentDestination,
    AgentSessionRef,
    DispatchPreview,
    DispatchRequest,
    ExpansionRequest,
    AgentSessionEvent,
    AgentAcknowledgement,
    AgentProposalAcknowledgement,
    LifecycleTransition,
    FixtureScenario,
    ConformanceReport,
)
