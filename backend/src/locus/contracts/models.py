"""Strict JSON-facing models for contract version v1.

Every security-relevant object forbids unknown fields. The wire request additionally
rejects reserved authentication and authorization names at any payload depth.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

CONTRACT_VERSION = "v1"
OwnedId = Annotated[str, Field(pattern=r"^locus:[a-z_]+:[a-z0-9._-]+$")]
Hash = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
TokenCount = Annotated[int, Field(ge=0, le=8000)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, use_enum_values=True)


class Operation(StrEnum):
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


class Role(StrEnum):
    ORDINARY_CLIENT = "ordinary_client"
    ACQUISITION_PRODUCER = "acquisition_producer"
    CONFIRMATION_PRINCIPAL = "confirmation_principal"
    MAINTAINER = "maintainer"
    HEADLESS_FIXTURE = "headless_fixture"


RESERVED_WIRE_FIELDS = frozenset(
    {
        "client_id",
        "principal_id",
        "authenticated_role",
        "capability_token_ref",
        "allowed_scopes",
        "effective_scopes",
        "transport_session_ref",
    }
)


def _find_reserved(value: Any, path: str = "payload") -> str | None:
    if isinstance(value, dict):
        for key, child in value.items():
            if key in RESERVED_WIRE_FIELDS:
                return f"{path}.{key}"
            found = _find_reserved(child, f"{path}.{key}")
            if found:
                return found
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found = _find_reserved(child, f"{path}[{index}]")
            if found:
                return found
    return None


class WireAgentContextRequest(StrictModel):
    contract_version: Literal["v1"] = CONTRACT_VERSION
    operation: Operation
    request_id: OwnedId
    payload: dict[str, Any]

    @model_validator(mode="before")
    @classmethod
    def reject_auth_claims(cls, value: Any) -> Any:
        if isinstance(value, dict):
            found = _find_reserved(value.get("payload", {}))
            if found:
                raise ValueError(f"reserved wire field: {found}")
        return value

class AuthenticatedAgentContextRequest(StrictModel):
    wire_request: WireAgentContextRequest
    client_id: Literal["locus_app", "codex", "claude_code", "cursor", "hermes", "fixture"]
    principal_id: OwnedId
    authenticated_role: Role
    effective_scopes: tuple[str, ...]
    transport_session_ref: OwnedId


class SafeError(StrictModel):
    code: str
    message: str


class AgentContextResult(StrictModel):
    contract_version: Literal["v1"] = CONTRACT_VERSION
    operation: Operation
    request_id: OwnedId
    outcome: Literal["succeeded", "proposed", "denied", "unavailable", "failed"]
    owned_object_ids: tuple[OwnedId, ...] = ()
    payload: dict[str, Any] | None = None
    policy_decision_id: OwnedId | None = None
    context_receipt_id: OwnedId | None = None
    error: SafeError | None = None


class SourceLocator(StrictModel):
    source_ref: OwnedId
    application: str
    document: str
    locator: str
    occurred_at: AwareDatetime


class Provenance(StrictModel):
    observation_id: OwnedId
    evidence_id: OwnedId
    source: SourceLocator
    author_origin: Literal["user", "named_source", "application", "agent", "model"]
    obtained_by: Literal["selection", "accessibility", "app_api", "screen_crop", "ocr", "transcript"]
    transformation_chain: tuple[str, ...]
    generation_id: OwnedId
    status: Literal["current", "historical", "disputed", "inferred", "forgotten", "deleted"]


class CapturePolicyDecision(StrictModel):
    decision_id: OwnedId
    policy_revision: int = Field(ge=1)
    source_ref: OwnedId
    verdict: Literal["admitted", "redacted", "excluded"]
    rule_id: str
    released_data_classes: tuple[str, ...] = ()


class WorkspaceEvent(StrictModel):
    event_id: OwnedId
    interaction_id: OwnedId
    source: SourceLocator
    event_kind: Literal["application_activated", "document_changed", "selection_changed"]
    content: str


class VisualCheckpoint(StrictModel):
    checkpoint_id: OwnedId
    interaction_id: OwnedId
    source: SourceLocator
    content: str
    mime_type: Literal["text/plain", "image/png"]
    content_hash: Hash


class EvidencePart(StrictModel):
    evidence_id: OwnedId
    modality: Literal[
        "workspace_event",
        "screen_checkpoint",
        "selected_text",
        "ax_text",
        "transcript",
        "ocr",
        "image_crop",
        "user_text",
        "user_speech",
        "gesture",
        "agent_result",
    ]
    content: str
    integrity_hash: Hash
    provenance: Provenance


class AdmitRequest(StrictModel):
    idempotency_key: str
    policy_decision: CapturePolicyDecision
    workspace_event: WorkspaceEvent
    evidence_parts: tuple[EvidencePart, ...] = Field(min_length=1)
    durability_intent: Literal["temporary", "episode", "durable_eligible"]
    retention_policy: Literal["rolling", "preserved"]

    @model_validator(mode="after")
    def require_released_content(self) -> "AdmitRequest":
        if self.policy_decision.verdict == "excluded":
            raise ValueError("excluded source bytes cannot cross the admit boundary")
        if self.workspace_event.source.source_ref != self.policy_decision.source_ref:
            raise ValueError("policy decision is not bound to the event source")
        for part in self.evidence_parts:
            if part.provenance.evidence_id != part.evidence_id:
                raise ValueError("evidence provenance must reference its admitted evidence id")
        return self


class AdmissionAck(StrictModel):
    admission_id: OwnedId
    observation_id: OwnedId
    idempotency_key: str
    outcome: Literal["admitted", "duplicate"]
    content_hash: Hash
    journal_seq: int = Field(ge=1)


class Referent(StrictModel):
    referent_id: OwnedId
    source: SourceLocator
    locator: str
    evidence_ids: tuple[OwnedId, ...]
    state: Literal["resolving", "resolved", "ambiguous", "stale", "deleted"]


class ReferentRelation(StrictModel):
    relation: Literal["compare", "apply_to", "derive_from", "replace"]
    from_referent_id: OwnedId
    to_referent_id: OwnedId


class ReferentGraph(StrictModel):
    graph_id: OwnedId
    referents: tuple[Referent, ...]
    relations: tuple[ReferentRelation, ...]


class AttentionSession(StrictModel):
    attention_session_id: OwnedId
    started_at: AwareDatetime
    state: Literal["active", "dispatched", "cancelled"]
    referent_graph: ReferentGraph


class InteractionEnvelope(StrictModel):
    envelope_id: OwnedId
    envelope_version: Literal["v1"] = CONTRACT_VERSION
    generated_at: AwareDatetime
    expires_at: AwareDatetime
    user_input: str
    referent_graph: ReferentGraph
    recent_steps: tuple[str, ...] = Field(max_length=12)
    memories: tuple[OwnedId, ...] = ()
    attachment_ids: tuple[OwnedId, ...] = Field(default=(), max_length=1)
    policy_receipt_id: OwnedId
    omissions: tuple[str, ...] = ()
    token_count: Annotated[int, Field(ge=0, le=2000)]


class RecallRequest(StrictModel):
    query: str
    purpose: Literal["answer_now", "resume_work", "agent_task", "inspect_memory"]
    source_hints: tuple[OwnedId, ...] = ()
    requested_item_budget: int = Field(default=6, ge=0, le=100)
    requested_token_budget: int = Field(default=4000, ge=1, le=8000)
    include_raw_evidence: bool = False


class CandidateMemory(StrictModel):
    candidate_id: OwnedId
    statement: str
    kind: Literal[
        "fact",
        "constraint",
        "decision",
        "rationale",
        "rejected_option",
        "commitment",
        "completion",
        "work_state",
        "next_action",
        "explanation",
    ]
    assertion_origin: Literal["user_confirmed", "user_stated", "source_stated", "agent_reported", "model_inferred"]
    evidence_refs: tuple[OwnedId, ...]
    extracted_at: AwareDatetime
    extractor_version: str
    input_hash: Hash
    generation_id: OwnedId
    candidate_status: Literal["proposed", "provisional", "rejected", "suppressed", "deleted"]


class MemoryView(StrictModel):
    memory_id: OwnedId
    current_statement: str
    kind: str
    assertion_origin: str
    status: Literal["current", "historical", "disputed", "completed", "rejected", "forgotten", "deleted"]
    evidence_refs: tuple[OwnedId, ...]
    supports: tuple[OwnedId, ...] = ()
    supersedes: tuple[OwnedId, ...] = ()
    contradicts: tuple[OwnedId, ...] = ()
    generation_id: OwnedId


class ActivationView(StrictModel):
    memory_id: OwnedId
    query_or_session_id: OwnedId
    band: Literal["cold", "warm", "hot"]
    computed_at: AwareDatetime
    expires_at: AwareDatetime
    reason_codes: tuple[
        Literal[
            "query_match",
            "source_match",
            "recency",
            "explicit_pin",
            "outcome_accepted",
            "bounded_accepted_outcome_frequency",
        ],
        ...,
    ]
    ranking_adjustment: Literal[0] = 0


class MaturationTransition(StrictModel):
    transition_id: OwnedId
    subject_id: OwnedId
    from_stage: Literal[
        "temporary_rolling_checkpoint",
        "admitted_observation",
        "grounded_episode",
        "derived_candidate_memory",
    ]
    to_stage: Literal[
        "admitted_observation",
        "grounded_episode",
        "derived_candidate_memory",
        "durable_consolidated_memory_view",
    ]
    gate: Literal["policy_admission", "explicit_attention_session", "cited_extraction", "outcome_accepted"]
    occurred_at: AwareDatetime


class DerivedGeneration(StrictModel):
    generation_id: OwnedId
    schema_version: str
    normalizer_version: str
    extractor_provider: str
    extractor_model: str
    source_seq_start: int
    source_seq_end: int
    state: Literal["building", "validating", "active", "retired", "failed"]


class ContextMemory(StrictModel):
    memory_id: OwnedId
    statement: str
    status: str
    origin: str
    evidence_ids: tuple[OwnedId, ...]
    why_included: tuple[str, ...]


class ContextEvidence(StrictModel):
    evidence_id: OwnedId
    excerpt: str
    provenance: Provenance


class ContextBundle(StrictModel):
    bundle_id: OwnedId
    generated_at: AwareDatetime
    expires_at: AwareDatetime
    effective_token_budget: TokenCount
    current_context: InteractionEnvelope | None = None
    memories: tuple[ContextMemory, ...]
    evidence: tuple[ContextEvidence, ...]
    uncertainties: tuple[str, ...]
    omissions: tuple[str, ...]
    token_count: TokenCount

    @model_validator(mode="after")
    def enforce_budget(self) -> "ContextBundle":
        if self.token_count > self.effective_token_budget:
            raise ValueError("bundle token_count exceeds effective budget")
        if self.current_context and self.current_context.token_count > 2000:
            raise ValueError("interaction envelope exceeds 2,000 tokens")
        return self


class IncludedItem(StrictModel):
    item_id: OwnedId
    provenance_class: str
    disclosure_form: str


class ContextReceipt(StrictModel):
    context_receipt_id: OwnedId
    bundle_id: OwnedId
    compiled_at: AwareDatetime
    expires_at: AwareDatetime
    operation: Operation
    request_id: OwnedId
    client_id: str
    destination: str
    policy_decision_id: OwnedId
    grant_id: OwnedId | None = None
    included_item_ids: tuple[IncludedItem, ...]
    redactions: tuple[str, ...]
    omissions: tuple[str, ...]
    serialized_hash: Hash
    action_preview: str | None = None


class PolicyDecision(StrictModel):
    policy_decision_id: OwnedId
    policy_revision: int = Field(ge=1)
    evaluated_at: AwareDatetime
    operation: Operation
    principal_id: OwnedId
    source_scope: str
    destination: str
    data_classes: tuple[str, ...]
    verdict: Literal["allow", "deny", "redact", "require_confirmation"]
    allowed_item_ids: tuple[OwnedId, ...] = ()
    redactions: tuple[str, ...] = ()
    required_capability: str | None = None
    required_grant_kind: str | None = None


class AuthorizedQueryPlan(StrictModel):
    plan_id: OwnedId
    policy_decision_id: OwnedId
    policy_revision: int
    principal_id: OwnedId
    effective_scopes: tuple[str, ...]
    allowed_item_ids: tuple[OwnedId, ...]
    allowed_data_classes: tuple[str, ...]
    redactions: tuple[str, ...]
    source_time_filters: tuple[str, ...]
    retrieval_lanes: tuple[str, ...]
    effective_item_budget: int = Field(ge=0, le=6)
    effective_token_budget: int = Field(ge=1, le=4000)
    observed_correction_epoch: int = Field(ge=0)
    observed_deletion_epoch: int = Field(ge=0)


class ProposalPreview(StrictModel):
    proposal_id: OwnedId
    proposal_version: Literal["v1"] = CONTRACT_VERSION
    proposal_kind: Literal["save", "correction", "deletion", "accept_outcome"]
    created_at: AwareDatetime
    expires_at: AwareDatetime
    proposing_client_id: str
    grantee_principal_id: OwnedId
    target_ids: tuple[OwnedId, ...]
    proposed_value: str | None = None
    assertion_origin: str | None = None
    evidence_ids: tuple[OwnedId, ...] = ()
    affected_derived_ids: tuple[OwnedId, ...] = ()
    prior_delivery_attempt_ids: tuple[OwnedId, ...] = ()
    known_external_copies: tuple[OwnedId, ...] = ()
    possible_external_copies: tuple[OwnedId, ...] = ()
    visible_target: str
    visible_effect: str
    policy_decision_id: OwnedId
    policy_revision: int
    observed_correction_epoch: int
    observed_deletion_epoch: int
    destination: str
    proposal_hash: Hash
    state: Literal["pending", "committed", "expired", "superseded", "rejected"]


class OutcomeAcceptancePreview(ProposalPreview):
    proposal_kind: Literal["accept_outcome"] = "accept_outcome"
    acceptance_id: OwnedId
    accepted_at: AwareDatetime
    idempotency_key: str


class SavePreview(ProposalPreview):
    proposal_kind: Literal["save"] = "save"


class CorrectionPreview(ProposalPreview):
    proposal_kind: Literal["correction"] = "correction"


class DeletionPreview(ProposalPreview):
    proposal_kind: Literal["deletion"] = "deletion"


class Grant(StrictModel):
    grant_id: OwnedId
    issued_at: AwareDatetime
    expires_at: AwareDatetime
    revoked_at: AwareDatetime | None = None
    issuing_principal: OwnedId
    grantee_principal: OwnedId
    proposal_id: OwnedId
    proposal_hash: Hash
    action: Literal["save", "correction", "deletion", "accept_outcome"]
    target_ids: tuple[OwnedId, ...]
    destination: str
    single_use: Literal[True] = True


class OutcomeAccepted(StrictModel):
    acceptance_id: OwnedId
    target_id: OwnedId
    evidence_refs: tuple[OwnedId, ...]
    accepted_at: AwareDatetime
    actor: Literal["confirmation_principal"]
    actor_principal_id: OwnedId
    idempotency_key: str


class DeletionReceipt(StrictModel):
    deletion_id: OwnedId
    target_ids: tuple[OwnedId, ...]
    locus_complete: bool
    backend_cleanup_pending: bool
    external_copies_known: tuple[OwnedId, ...]
    external_copies_possible: tuple[OwnedId, ...]


class ProposalCommitReceipt(StrictModel):
    commit_id: OwnedId
    proposal_id: OwnedId
    grant_id: OwnedId
    committed_at: AwareDatetime
    journal_seq: int
    affected_item_ids: tuple[OwnedId, ...]
    local_outcome: Literal["committed", "denied", "stale", "failed"]
    projection_state: str
    backend_cleanup_state: str
    outcome_accepted: OutcomeAccepted | None = None
    deletion_details: DeletionReceipt | None = None


class DeliveryAttempt(StrictModel):
    delivery_id: OwnedId
    bundle_id: OwnedId
    context_receipt_id: OwnedId
    attempted_at: AwareDatetime
    initial_state: Literal["indeterminate"] = "indeterminate"
    client_id: Literal["locus_app", "codex", "claude_code", "cursor", "hermes"]
    transport: Literal["native_ipc", "mcp_stdio", "mcp_http", "other_local"]
    transport_session_ref: OwnedId
    client_session_ref: str | None = None
    delivered_item_ids: tuple[OwnedId, ...]
    serialized_hash: Hash
    policy_decision_id: OwnedId
    policy_revision: int
    observed_correction_epoch: int
    observed_deletion_epoch: int
    client_persistence: Literal["none_reported", "expected", "unknown"]
    deletion_connector: Literal["none", "preview_only", "supported"]


class DeliveryReceipt(StrictModel):
    delivery_id: OwnedId
    finalized_at: AwareDatetime
    outcome: Literal["successful", "not_sent"]
    acknowledgement: Literal["native_ack", "mcp_ack", "none"]
    final_serialized_hash: Hash
    final_item_ids: tuple[OwnedId, ...]


class HostedEgressRequest(StrictModel):
    egress_id: OwnedId
    provider: str
    model: str
    destination: str
    approved_item_ids: tuple[OwnedId, ...]
    approved_data_classes: tuple[str, ...]
    serialized_hash: Hash
    payload_byte_count: int = Field(gt=0)
    policy_decision_id: OwnedId
    policy_revision: int
    observed_correction_epoch: int
    observed_deletion_epoch: int


class HostedEgressAttempt(StrictModel):
    egress_id: OwnedId
    attempted_at: AwareDatetime
    state: Literal["indeterminate"] = "indeterminate"
    serialized_hash: Hash
    approved_item_ids: tuple[OwnedId, ...]
    policy_revision: int
    observed_correction_epoch: int
    observed_deletion_epoch: int


class HostedEgressReceipt(StrictModel):
    egress_id: OwnedId
    finalized_at: AwareDatetime
    outcome: Literal["successful", "not_sent"]
    provider_acknowledgement: str | None = None


class RebuildRequest(StrictModel):
    generation_id: OwnedId
    source_seq_start: int = Field(ge=1)
    source_seq_end: int = Field(ge=1)
    dry_run: bool
    observed_correction_epoch: int = Field(ge=0)
    observed_deletion_epoch: int = Field(ge=0)


class RebuildProgress(StrictModel):
    rebuild_id: OwnedId
    generation_id: OwnedId
    dry_run: bool
    state: Literal["validated", "stale", "failed"]
    included_item_ids: tuple[OwnedId, ...]
    excluded_deleted_ids: tuple[OwnedId, ...]
    applied_correction_ids: tuple[OwnedId, ...]
    observed_correction_epoch: int
    observed_deletion_epoch: int
    published: Literal[False] = False
    manifest_hash: Hash


class Health(StrictModel):
    contract_version: Literal["v1"] = CONTRACT_VERSION
    contract: Literal["available"]
    data_plane: Literal["available"]
    control_plane: Literal["available"]
    context_plane: Literal["available"]
    storage: Literal["in_memory"]
    backend_mode: Literal["local"]
    backend_network: Literal["denied"]
    hosted_egress: Literal["governance_only"]
    active_generation_id: OwnedId
    correction_epoch: int
    deletion_epoch: int


class FixtureScenario(StrictModel):
    scenario_id: OwnedId
    clock_start: AwareDatetime
    excluded_source_ref: OwnedId
    admitted_source_ref: OwnedId
    clients: tuple[Literal["locus_app", "codex", "claude_code", "cursor", "hermes"], ...]
    expected_context_budget: Literal[4000]
    expected_envelope_budget: Literal[2000]


class FixtureCheck(StrictModel):
    name: str
    passed: bool
    detail: str


class ConformanceReport(StrictModel):
    contract_version: Literal["v1"] = CONTRACT_VERSION
    scenario_id: OwnedId
    checks: tuple[FixtureCheck, ...]
    normalized_result_hash: Hash
    context_bundle_hash: Hash
    normalized_result: dict[str, Any]


EXPORTED_MODELS: tuple[type[StrictModel], ...] = (
    WireAgentContextRequest,
    AuthenticatedAgentContextRequest,
    AgentContextResult,
    CapturePolicyDecision,
    WorkspaceEvent,
    VisualCheckpoint,
    Referent,
    ReferentGraph,
    AttentionSession,
    InteractionEnvelope,
    ContextReceipt,
    AuthorizedQueryPlan,
    AdmitRequest,
    AdmissionAck,
    RecallRequest,
    ContextBundle,
    DeliveryAttempt,
    DeliveryReceipt,
    HostedEgressRequest,
    HostedEgressAttempt,
    HostedEgressReceipt,
    ProposalPreview,
    SavePreview,
    CorrectionPreview,
    DeletionPreview,
    OutcomeAcceptancePreview,
    Grant,
    ProposalCommitReceipt,
    DeletionReceipt,
    RebuildRequest,
    RebuildProgress,
    Health,
    MaturationTransition,
    CandidateMemory,
    MemoryView,
    ActivationView,
    OutcomeAccepted,
    DerivedGeneration,
    PolicyDecision,
    EvidencePart,
    Provenance,
    FixtureScenario,
    ConformanceReport,
)
