"""Deterministic synthetic Phase 1 conformance checkpoint."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from locus.context_plane import AgentContextExecutor
from locus.contracts.canonical import canonical_bytes, stable_hash
from locus.contracts.models import (
    AdmitRequest,
    AttentionSession,
    CandidateMemory,
    ConformanceReport,
    ContextBundle,
    ContextReceipt,
    DerivedGeneration,
    EvidencePart,
    FixtureCheck,
    FixtureScenario,
    HostedEgressRequest,
    InteractionEnvelope,
    MaturationTransition,
    Operation,
    Provenance,
    RecallRequest,
    Referent,
    ReferentGraph,
    ReferentRelation,
    RebuildRequest,
    SourceLocator,
    WireAgentContextRequest,
    WorkspaceEvent,
)
from locus.control_plane import GovernanceDenied, GovernanceService, TransportIdentityResolver
from locus.data_plane.memory import InMemoryDataPlane

ROOT = Path(__file__).resolve().parents[4]
SCENARIO_PATH = ROOT / "fixtures" / "v1" / "synthetic-scenario.json"


@dataclass
class FixtureClock:
    current: datetime

    def __call__(self) -> datetime:
        value = self.current
        self.current += timedelta(seconds=1)
        return value

    def advance(self, **delta: int) -> None:
        self.current += timedelta(**delta)


def _wire(operation: Operation, serial: int, payload: dict[str, Any] | None = None) -> WireAgentContextRequest:
    return WireAgentContextRequest(
        operation=operation,
        request_id=f"locus:request:{serial:04d}",
        payload=payload or {},
    )


def _source(source_ref: str, occurred_at: datetime) -> SourceLocator:
    return SourceLocator(
        source_ref=source_ref,
        application="SyntheticEditor",
        document="fixture://phase-1/task-alpha",
        locator="synthetic-line:1-2",
        occurred_at=occurred_at,
    )


def _admit_factory(
    scenario: FixtureScenario,
    occurred_at: datetime,
    calls: dict[str, int],
):
    def factory(decision):
        calls["factory"] += 1
        source = _source(scenario.admitted_source_ref, occurred_at)
        provenance = Provenance(
            observation_id="locus:observation:synthetic-001",
            evidence_id="locus:evidence:synthetic-001",
            source=source,
            author_origin="application",
            obtained_by="app_api",
            transformation_chain=("synthetic_fixture", "identity_normalizer_v1"),
            generation_id="locus:generation:synthetic-v1",
            status="current",
        )
        event = WorkspaceEvent(
            event_id="locus:workspace_event:synthetic-001",
            interaction_id="locus:interaction:synthetic-001",
            source=source,
            event_kind="document_changed",
            content="Synthetic task alpha links a source component to a target component.",
        )
        evidence = EvidencePart(
            evidence_id=provenance.evidence_id,
            modality="workspace_event",
            content="Synthetic decision: use bounded deterministic context for task alpha.",
            integrity_hash=stable_hash("synthetic-evidence-v1"),
            provenance=provenance,
        )
        return AdmitRequest(
            idempotency_key="fixture-admit-001",
            policy_decision=decision,
            workspace_event=event,
            evidence_parts=(evidence,),
            durability_intent="durable_eligible",
            retention_policy="preserved",
        )

    return factory


def _interaction(clock: FixtureClock) -> InteractionEnvelope:
    source = _source("locus:source:allowed-001", clock())
    graph = ReferentGraph(
        graph_id="locus:referent_graph:synthetic-001",
        referents=(
            Referent(
                referent_id="locus:referent:source-001",
                source=source,
                locator="synthetic-component:source",
                evidence_ids=("locus:evidence:synthetic-001",),
                state="resolved",
            ),
            Referent(
                referent_id="locus:referent:target-001",
                source=source.model_copy(update={"locator": "synthetic-line:8-9"}),
                locator="synthetic-component:target",
                evidence_ids=("locus:evidence:synthetic-001",),
                state="resolved",
            ),
        ),
        relations=(
            ReferentRelation(
                relation="apply_to",
                from_referent_id="locus:referent:source-001",
                to_referent_id="locus:referent:target-001",
            ),
        ),
    )
    AttentionSession(
        attention_session_id="locus:attention_session:synthetic-001",
        started_at=clock(),
        state="dispatched",
        referent_graph=graph,
    )
    return InteractionEnvelope(
        envelope_id="locus:envelope:synthetic-001",
        generated_at=clock(),
        expires_at=clock() + timedelta(minutes=5),
        user_input="Apply the bounded source pattern to the synthetic target.",
        referent_graph=graph,
        recent_steps=("opened synthetic source", "selected synthetic target"),
        policy_receipt_id="locus:policy_receipt:synthetic-001",
        omissions=("raw_history_not_requested",),
        token_count=32,
    )


def _normalize(value: Any) -> Any:
    """Remove only documented clock fields; retain semantic accepted_at timestamps."""

    clock_fields = {
        "attempted_at",
        "committed_at",
        "compiled_at",
        "computed_at",
        "created_at",
        "evaluated_at",
        "expires_at",
        "finalized_at",
        "generated_at",
        "issued_at",
        "occurred_at",
        "recorded_at",
        "started_at",
    }
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json", exclude_none=True)
    if isinstance(value, dict):
        return {
            key: _normalize(child)
            for key, child in sorted(value.items())
            if key not in clock_fields
        }
    if isinstance(value, (list, tuple)):
        return [_normalize(child) for child in value]
    return value


def _check(name: str, condition: bool, detail: str) -> FixtureCheck:
    return FixtureCheck(name=name, passed=condition, detail=detail)


def run_once(scenario: FixtureScenario) -> tuple[list[FixtureCheck], dict[str, Any], str]:
    clock = FixtureClock(scenario.clock_start.astimezone(timezone.utc))
    data = InMemoryDataPlane()
    identities = TransportIdentityResolver()
    governance = GovernanceService(data, clock)
    executor = AgentContextExecutor(identities, governance)
    checks: list[FixtureCheck] = []

    producer = executor.authenticate(
        "fixture-binding-locus-producer", _wire(Operation.ADMIT, 1)
    )
    factory_calls = {"factory": 0}
    excluded = governance.screen_and_admit(
        scenario.excluded_source_ref,
        _admit_factory(scenario, clock(), factory_calls),
        producer,
    )
    checks.append(
        _check(
            "exclusion_before_bytes",
            excluded.verdict == "excluded"
            and factory_calls["factory"] == 0
            and data.content_bytes_received == 0,
            "excluded source rejected before request construction or content-byte admission",
        )
    )

    factory = _admit_factory(scenario, clock(), factory_calls)
    admitted = governance.screen_and_admit(
        scenario.admitted_source_ref, factory, producer
    )
    first_byte_count = data.content_bytes_received
    duplicate = governance.screen_and_admit(
        scenario.admitted_source_ref, factory, producer
    )
    checks.append(
        _check(
            "idempotent_admission",
            admitted.outcome == "admitted"
            and duplicate.outcome == "duplicate"
            and admitted.observation_id == duplicate.observation_id
            and data.content_bytes_received == first_byte_count,
            "replay returns the same observation without another write",
        )
    )

    transitions = [
        MaturationTransition(
            transition_id="locus:transition:001",
            subject_id="locus:observation:synthetic-001",
            from_stage="temporary_rolling_checkpoint",
            to_stage="admitted_observation",
            gate="policy_admission",
            occurred_at=clock(),
        ),
        MaturationTransition(
            transition_id="locus:transition:002",
            subject_id="locus:observation:synthetic-001",
            from_stage="admitted_observation",
            to_stage="grounded_episode",
            gate="explicit_attention_session",
            occurred_at=clock(),
        ),
        MaturationTransition(
            transition_id="locus:transition:003",
            subject_id="locus:candidate:synthetic-001",
            from_stage="grounded_episode",
            to_stage="derived_candidate_memory",
            gate="cited_extraction",
            occurred_at=clock(),
        ),
    ]
    candidate = CandidateMemory(
        candidate_id="locus:candidate:synthetic-001",
        statement="Use bounded deterministic context for task alpha.",
        kind="decision",
        assertion_origin="source_stated",
        evidence_refs=("locus:evidence:synthetic-001",),
        extracted_at=clock(),
        extractor_version="synthetic-extractor-v1",
        input_hash=stable_hash("synthetic-candidate-input"),
        generation_id="locus:generation:synthetic-v1",
        candidate_status="provisional",
    )
    data.add_candidate(candidate)
    generation = DerivedGeneration(
        generation_id="locus:generation:synthetic-v1",
        schema_version="v1",
        normalizer_version="identity-normalizer-v1",
        extractor_provider="synthetic-local",
        extractor_model="deterministic-fixture",
        source_seq_start=1,
        source_seq_end=data.journal_seq,
        state="active",
    )
    deleted_candidate = candidate.model_copy(
        update={
            "candidate_id": "locus:candidate:delete-001",
            "statement": "Synthetic disposable candidate.",
            "input_hash": stable_hash("synthetic-delete-input"),
        }
    )
    data.add_candidate(deleted_candidate)

    spoof_claims = (
        {"client_id": "peer-client"},
        {"principal_id": "locus:principal:spoofed"},
        {"authenticated_role": "maintainer"},
        {"authenticated_role": "confirmation_principal"},
        {"capability_token_ref": "spoofed-token"},
        {"effective_scopes": ["memory.admin"]},
        {"allowed_scopes": ["memory.admin"]},
    )
    spoof_rejections: dict[str, bool] = {}
    derived_identities: dict[str, dict[str, Any]] = {}
    for index, client in enumerate(scenario.clients):
        rejected_claims = []
        for claim_index, claim in enumerate(spoof_claims):
            try:
                WireAgentContextRequest(
                    operation=Operation.HEALTH,
                    request_id=f"locus:request:spoof-{index}-{claim_index}",
                    payload={"nested": claim},
                )
                rejected_claims.append(False)
            except ValidationError:
                rejected_claims.append(True)
        spoof_rejections[client] = all(rejected_claims)
        authenticated = executor.authenticate(
            f"fixture-binding-{client}", _wire(Operation.HEALTH, 10 + index)
        )
        derived_identities[client] = {
            "principal_id": authenticated.principal_id,
            "role": authenticated.authenticated_role,
            "effective_scopes": authenticated.effective_scopes,
        }
    checks.append(
        _check(
            "transport_identity_and_spoof_rejection",
            all(spoof_rejections.values())
            and all(value["role"] == "ordinary_client" for value in derived_identities.values())
            and len({value["principal_id"] for value in derived_identities.values()}) == 5,
            "all five clients reject reserved claims and derive distinct principals with governed scopes",
        )
    )

    codex = executor.authenticate("fixture-binding-codex", _wire(Operation.RECALL, 20))
    confirmation = executor.authenticate(
        "fixture-binding-locus-confirmation", _wire(Operation.COMMIT_PROPOSAL, 21)
    )
    maintainer = executor.authenticate(
        "fixture-binding-maintainer", _wire(Operation.REBUILD, 22)
    )
    interaction = _interaction(clock)
    current = executor.current_context(codex, interaction, requested_token_budget=7000)
    current_bundle = ContextBundle.model_validate(current.payload["bundle"])
    checks.append(
        _check(
            "current_context_budget_and_provenance",
            current.outcome == "succeeded"
            and current_bundle.effective_token_budget == 4000
            and current_bundle.current_context is not None
            and current_bundle.current_context.token_count <= 2000
            and len(current_bundle.current_context.referent_graph.referents) == 2,
            "current context is referent-grounded and capped at 4,000/2,000 tokens",
        )
    )

    save_preview = governance.propose(
        codex,
        kind="save",
        target_ids=(candidate.candidate_id,),
        proposed_value=candidate.statement,
        evidence_ids=candidate.evidence_refs,
        visible_target="synthetic candidate",
        visible_effect="save as durable memory",
    )
    correction_preview_stale = governance.propose(
        codex,
        kind="correction",
        target_ids=("locus:memory:accepted-001",),
        proposed_value="Use corrected bounded deterministic context for task alpha.",
        evidence_ids=candidate.evidence_refs,
        visible_target="synthetic memory",
        visible_effect="replace the derived current statement while retaining evidence",
    )
    deletion_preview_initial = governance.propose(
        codex,
        kind="deletion",
        target_ids=(deleted_candidate.candidate_id,),
        proposed_value=None,
        evidence_ids=(),
        visible_target="synthetic disposable candidate",
        visible_effect="delete local candidate and descendants",
    )
    acceptance_preview = governance.propose(
        codex,
        kind="accept_outcome",
        target_ids=(candidate.candidate_id,),
        proposed_value=candidate.statement,
        evidence_ids=candidate.evidence_refs,
        visible_target="grounded synthetic outcome",
        visible_effect="accept outcome and mature its cited memory",
        idempotency_key="fixture-outcome-accepted-001",
    )
    checks.append(
        _check(
            "typed_proposal_previews",
            {save_preview.proposal_kind, correction_preview_stale.proposal_kind, deletion_preview_initial.proposal_kind, acceptance_preview.proposal_kind}
            == {"save", "correction", "deletion", "accept_outcome"}
            and hasattr(acceptance_preview, "acceptance_id"),
            "save/correction/deletion/accept-outcome previews are immutable typed objects",
        )
    )

    direct_commit = governance.commit(
        codex, acceptance_preview.proposal_id, acceptance_preview.proposal_hash, None
    )
    agent_grant_denied = False
    try:
        governance.issue_grant(
            codex, acceptance_preview.proposal_id, acceptance_preview.proposal_hash
        )
    except GovernanceDenied:
        agent_grant_denied = True
    acceptance_grant = governance.issue_grant(
        confirmation, acceptance_preview.proposal_id, acceptance_preview.proposal_hash
    )
    accepted_commit = governance.commit(
        confirmation,
        acceptance_preview.proposal_id,
        acceptance_preview.proposal_hash,
        acceptance_grant.grant_id,
    )
    transitions.append(
        MaturationTransition(
            transition_id="locus:transition:004",
            subject_id="locus:memory:accepted-001",
            from_stage="derived_candidate_memory",
            to_stage="durable_consolidated_memory_view",
            gate="outcome_accepted",
            occurred_at=clock(),
        )
    )
    checks.append(
        _check(
            "confirmation_principal_outcome",
            direct_commit.local_outcome == "denied"
            and agent_grant_denied
            and accepted_commit.local_outcome == "committed"
            and accepted_commit.outcome_accepted is not None
            and accepted_commit.outcome_accepted.actor == "confirmation_principal",
            "only confirmation principal plus exact grant emits typed OutcomeAccepted",
        )
    )

    before_reads = tuple(view.model_dump(mode="json") for view in data.memory_views)
    activation_before = governance.activation(
        data.memory_views[0], "locus:query:activation-001", "bounded task alpha"
    )
    for serial in range(30, 35):
        reader = executor.authenticate(
            "fixture-binding-codex", _wire(Operation.RECALL, serial)
        )
        executor.recall(
            reader,
            RecallRequest(query="bounded task alpha", purpose="agent_task"),
            interaction,
        )
    activation_after = governance.activation(
        data.memory_views[0], "locus:query:activation-001", "bounded task alpha"
    )
    after_reads = tuple(view.model_dump(mode="json") for view in data.memory_views)
    checks.append(
        _check(
            "agent_reads_never_self_promote",
            before_reads == after_reads
            and activation_before.reason_codes == activation_after.reason_codes
            and activation_after.ranking_adjustment == 0,
            "repeated agent recall changes neither maturation/truth nor activation reasons",
        )
    )

    recall_request = RecallRequest(
        query="bounded task alpha",
        purpose="agent_task",
        requested_item_budget=99,
        requested_token_budget=7000,
    )
    recall_result = executor.recall(codex, recall_request, interaction)
    recall_bundle = ContextBundle.model_validate(recall_result.payload["bundle"])
    recall_receipt = ContextReceipt.model_validate(recall_result.payload["receipt"])
    inspect_result = executor.inspect(
        codex,
        "locus:memory:accepted-001",
        requested_item_budget=99,
        requested_token_budget=7000,
    )
    tight_result = executor.recall(
        codex,
        RecallRequest(
            query="bounded task alpha",
            purpose="agent_task",
            requested_item_budget=6,
            requested_token_budget=30,
        ),
        None,
    )
    tight_bundle = ContextBundle.model_validate(tight_result.payload["bundle"])
    checks.append(
        _check(
            "recall_and_inspect_bounded_provenance",
            recall_bundle.effective_token_budget == 4000
            and recall_bundle.token_count <= 4000
            and len(recall_bundle.memories) == 1
            and len(recall_bundle.evidence) == 1
            and inspect_result.payload["effective_item_budget"] == 6
            and inspect_result.payload["effective_token_budget"] == 4000
            and len(inspect_result.payload["provenance"]) == 1,
            "recall and exact inspection retain provenance while governance caps caller preferences",
        )
    )
    checks.append(
        _check(
            "deterministic_budget_truncation",
            tight_bundle.token_count <= 30 and bool(tight_bundle.omissions),
            "a tight governed budget deterministically omits whole items rather than overrunning",
        )
    )
    checks.append(
        _check(
            "context_bundle_hash",
            recall_bundle.current_context.token_count <= 2000
            and recall_bundle.token_count <= 4000
            and stable_hash(recall_bundle) == recall_receipt.serialized_hash,
            "ContextReceipt hashes the exact final ContextBundle",
        )
    )

    success_start = governance.begin_delivery(
        codex,
        recall_bundle,
        recall_receipt,
        transport="mcp_stdio",
        client_persistence="expected",
        deletion_connector="none",
    )
    success_receipt = governance.finalize_delivery(
        success_start.attempt.delivery_id, "mcp_ack"
    )
    crash_start = governance.begin_delivery(
        codex,
        recall_bundle,
        recall_receipt,
        transport="mcp_stdio",
        client_persistence="expected",
        deletion_connector="none",
    )
    crash_receipt = governance.finalize_delivery(crash_start.attempt.delivery_id, None)
    checks.append(
        _check(
            "delivery_success_and_indeterminate",
            success_start.send_allowed
            and success_receipt.outcome == "successful"
            and crash_start.send_allowed
            and crash_receipt is None,
            "pre-byte attempts become acknowledged success or remain conservative indeterminate",
        )
    )

    stale_grant = governance.issue_grant(
        confirmation,
        correction_preview_stale.proposal_id,
        correction_preview_stale.proposal_hash,
    )
    governance.advance_policy_revision()
    stale_commit = governance.commit(
        confirmation,
        correction_preview_stale.proposal_id,
        correction_preview_stale.proposal_hash,
        stale_grant.grant_id,
    )
    fresh_correction = governance.propose(
        codex,
        kind="correction",
        target_ids=("locus:memory:accepted-001",),
        proposed_value="Use corrected bounded deterministic context for task alpha.",
        evidence_ids=candidate.evidence_refs,
        visible_target="synthetic memory",
        visible_effect="replace derived current statement while retaining evidence",
    )
    correction_grant = governance.issue_grant(
        confirmation, fresh_correction.proposal_id, fresh_correction.proposal_hash
    )
    correction_commit = governance.commit(
        confirmation,
        fresh_correction.proposal_id,
        fresh_correction.proposal_hash,
        correction_grant.grant_id,
    )
    fresh_delete = governance.propose(
        codex,
        kind="deletion",
        target_ids=("locus:memory:accepted-001", deleted_candidate.candidate_id),
        proposed_value=None,
        evidence_ids=(),
        visible_target="synthetic disposable candidate",
        visible_effect="delete local candidate and descendants",
    )
    delete_grant = governance.issue_grant(
        confirmation, fresh_delete.proposal_id, fresh_delete.proposal_hash
    )
    deletion_commit = governance.commit(
        confirmation,
        fresh_delete.proposal_id,
        fresh_delete.proposal_hash,
        delete_grant.grant_id,
    )
    expiry_preview = governance.propose(
        codex,
        kind="save",
        target_ids=(candidate.candidate_id,),
        proposed_value=candidate.statement,
        evidence_ids=candidate.evidence_refs,
        visible_target="synthetic candidate",
        visible_effect="save as durable memory",
    )
    expiring_grant = governance.issue_grant(
        confirmation, expiry_preview.proposal_id, expiry_preview.proposal_hash
    )
    clock.advance(minutes=2)
    expired_commit = governance.commit(
        confirmation,
        expiry_preview.proposal_id,
        expiry_preview.proposal_hash,
        expiring_grant.grant_id,
    )
    revoked_preview = governance.propose(
        codex,
        kind="save",
        target_ids=(candidate.candidate_id,),
        proposed_value=candidate.statement,
        evidence_ids=candidate.evidence_refs,
        visible_target="synthetic candidate",
        visible_effect="save as durable memory",
    )
    revocable_grant = governance.issue_grant(
        confirmation, revoked_preview.proposal_id, revoked_preview.proposal_hash
    )
    governance.revoke_grant(confirmation, revocable_grant.grant_id)
    revoked_commit = governance.commit(
        confirmation,
        revoked_preview.proposal_id,
        revoked_preview.proposal_hash,
        revocable_grant.grant_id,
    )
    checks.append(
        _check(
            "grant_binding_and_stale_commit",
            stale_commit.local_outcome == "stale"
            and correction_commit.local_outcome == "committed"
            and deletion_commit.local_outcome == "committed"
            and len(deletion_commit.deletion_details.external_copies_known) == 1
            and len(deletion_commit.deletion_details.external_copies_possible) == 1
            and expired_commit.local_outcome == "stale"
            and revoked_commit.local_outcome == "stale",
            "policy/epoch change, expiry, and revocation stale commits; fresh grants bind exact effects",
        )
    )

    epoch_changed_start = governance.begin_delivery(
        codex,
        recall_bundle,
        recall_receipt,
        transport="mcp_stdio",
        client_persistence="expected",
        deletion_connector="none",
    )
    fetched_receipt = governance.get_context_receipt(
        codex, recall_receipt.context_receipt_id
    )
    delivery_rows = governance.list_delivery_receipts(
        codex, ("locus:memory:accepted-001",)
    )
    checks.append(
        _check(
            "delivery_epoch_change_not_sent",
            not epoch_changed_start.send_allowed
            and epoch_changed_start.receipt is not None
            and epoch_changed_start.receipt.outcome == "not_sent"
            and fetched_receipt == recall_receipt
            and {row["state"] for row in delivery_rows}
            == {"successful", "indeterminate", "not_sent"},
            "attempt is recorded first; changed policy/correction/deletion epochs prevent bytes",
        )
    )

    default_egress_denied = False
    governed_egress = GovernanceService(data, clock, hosted_egress_enabled=True)
    egress_policy = governed_egress.evaluate_policy(
        codex,
        Operation.RECALL,
        destination="fixture-provider/fixture-model",
        item_ids=("locus:observation:synthetic-001",),
        data_classes=("source_excerpt",),
    )
    approved_egress_payload = {
        "item_id": "locus:observation:synthetic-001",
        "excerpt": "Synthetic governed egress excerpt.",
    }
    egress_request = HostedEgressRequest(
        egress_id="locus:egress:synthetic-001",
        provider="fixture-provider",
        model="fixture-model",
        destination="hosted://fixture-provider/fixture-model",
        approved_item_ids=("locus:observation:synthetic-001",),
        approved_data_classes=("source_excerpt",),
        serialized_hash=stable_hash(approved_egress_payload),
        payload_byte_count=len(canonical_bytes(approved_egress_payload)),
        policy_decision_id=egress_policy.policy_decision_id,
        policy_revision=governed_egress.policy_revision,
        observed_correction_epoch=data.correction_epoch,
        observed_deletion_epoch=data.deletion_epoch,
    )
    try:
        governance.begin_hosted_egress(egress_request)
    except GovernanceDenied:
        default_egress_denied = True
    egress_attempt = governed_egress.begin_hosted_egress(egress_request)
    egress_receipt = governed_egress.finalize_hosted_egress(
        egress_attempt.egress_id, "fixture-provider-ack"
    )
    checks.append(
        _check(
            "governance_only_hosted_egress",
            default_egress_denied
            and egress_receipt is not None
            and egress_receipt.outcome == "successful"
            and not hasattr(data, "begin_hosted_egress"),
            "default is denied; enabled governance requires exact metadata/accounting and data plane has no egress API",
        )
    )

    rebuild_request = RebuildRequest(
        generation_id="locus:generation:dry-run-v2",
        source_seq_start=1,
        source_seq_end=data.journal_seq,
        dry_run=True,
        observed_correction_epoch=data.correction_epoch,
        observed_deletion_epoch=data.deletion_epoch,
    )
    rebuild = governance.rebuild(maintainer, rebuild_request)
    checks.append(
        _check(
            "dry_run_rebuild_epochs",
            rebuild.state == "validated"
            and "locus:memory:accepted-001" not in rebuild.included_item_ids
            and "locus:memory:accepted-001" in rebuild.excluded_deleted_ids
            and deleted_candidate.candidate_id in rebuild.excluded_deleted_ids
            and len(rebuild.applied_correction_ids) == 1
            and not rebuild.published,
            "dry-run rebuild applies correction epoch, excludes deletion epoch, and publishes nothing",
        )
    )

    health = governance.health()
    checks.append(
        _check(
            "health_local_network_denied",
            health.storage == "in_memory"
            and health.backend_mode == "local"
            and health.backend_network == "denied"
            and health.hosted_egress == "governance_only",
            "Phase 1 health exposes local in-memory and network-denied backend boundaries",
        )
    )
    checks.append(
        _check(
            "maturation_activation_generation_separate",
            [transition.to_stage for transition in transitions]
            == [
                "admitted_observation",
                "grounded_episode",
                "derived_candidate_memory",
                "durable_consolidated_memory_view",
            ]
            and activation_after.band == "hot"
            and generation.state == "active"
            and generation.generation_id == health.active_generation_id,
            "maturation transitions, ephemeral activation, and DerivedGeneration remain orthogonal",
        )
    )

    known, possible = governance.external_copy_inventory(
        ("locus:memory:accepted-001",)
    )
    result = _normalize(
        {
            "admission": admitted,
            "duplicate": duplicate,
            "identities": derived_identities,
            "current_bundle": current_bundle,
            "proposal_kinds": [
                save_preview.proposal_kind,
                correction_preview_stale.proposal_kind,
                deletion_preview_initial.proposal_kind,
                acceptance_preview.proposal_kind,
            ],
            "accepted_outcome": accepted_commit.outcome_accepted,
            "maturation": transitions,
            "activation": activation_after,
            "derived_generation": generation,
            "recall_bundle": recall_bundle,
            "context_receipt": recall_receipt,
            "inspect": inspect_result.payload,
            "tight_budget_bundle": tight_bundle,
            "deliveries": {
                "successful": success_receipt,
                "indeterminate": crash_start.attempt,
                "not_sent": epoch_changed_start.receipt,
                "known_external_copies": known,
                "possible_external_copies": possible,
            },
            "hosted_egress": {
                "attempt": egress_attempt,
                "receipt": egress_receipt,
            },
            "rebuild": rebuild,
            "health": health,
        }
    )
    return checks, result, recall_receipt.serialized_hash


def run_conformance(scenario_path: Path = SCENARIO_PATH) -> ConformanceReport:
    scenario = FixtureScenario.model_validate_json(scenario_path.read_text())
    first_checks, first_result, first_context_hash = run_once(scenario)
    second_checks, second_result, second_context_hash = run_once(scenario)
    replay_ok = (
        canonical_bytes(first_result) == canonical_bytes(second_result)
        and first_context_hash == second_context_hash
        and [check.passed for check in first_checks] == [check.passed for check in second_checks]
    )
    checks = first_checks + [
        _check(
            "normalized_replay_byte_identical",
            replay_ok,
            "two runs match after documented clock-field normalization",
        )
    ]
    normalized_result_hash = stable_hash(first_result)
    return ConformanceReport(
        scenario_id=scenario.scenario_id,
        checks=tuple(checks),
        normalized_result_hash=normalized_result_hash,
        context_bundle_hash=first_context_hash,
        normalized_result=first_result,
    )


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args:
        if args == ["--contract-version", "v2"]:
            from locus.cli.fixture_v2 import print_conformance_v2

            return print_conformance_v2()
        if args != ["--contract-version", "v1"]:
            print("error: contract version must be v1 or v2", file=sys.stderr)
            return 2
    report = run_conformance()
    for check in report.checks:
        state = "PASS" if check.passed else "FAIL"
        print(f"{state} {check.name}: {check.detail}")
    print(f"HASH context_bundle {report.context_bundle_hash}")
    print(f"HASH normalized_result {report.normalized_result_hash}")
    if all(check.passed for check in report.checks):
        print("PASS phase1_conformance: all deterministic synthetic checks passed")
        return 0
    print("FAIL phase1_conformance: one or more checks failed")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
