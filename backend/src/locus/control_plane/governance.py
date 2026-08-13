"""Deterministic control/governance implementation over a data-plane port."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from locus.contracts.canonical import canonical_bytes, stable_hash
from locus.contracts.models import (
    ActivationView,
    AdmitRequest,
    AdmissionAck,
    AuthenticatedAgentContextRequest,
    AuthorizedQueryPlan,
    CapturePolicyDecision,
    ContextBundle,
    ContextMemory,
    ContextReceipt,
    CorrectionPreview,
    DeletionPreview,
    DeletionReceipt,
    DeliveryAttempt,
    DeliveryReceipt,
    Grant,
    Health,
    HostedEgressAttempt,
    HostedEgressReceipt,
    HostedEgressRequest,
    IncludedItem,
    InteractionEnvelope,
    MemoryView,
    Operation,
    OutcomeAcceptancePreview,
    OutcomeAccepted,
    PolicyDecision,
    ProposalCommitReceipt,
    ProposalPreview,
    RecallRequest,
    RebuildProgress,
    RebuildRequest,
    Role,
    SavePreview,
)
from locus.data_plane.ports import DataPlane


class GovernanceDenied(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class DeliveryStart:
    attempt: DeliveryAttempt
    send_allowed: bool
    receipt: DeliveryReceipt | None


class GovernanceService:
    DEFAULT_TOKEN_BUDGET = 4000
    DEFAULT_ITEM_BUDGET = 6

    def __init__(
        self,
        data: DataPlane,
        now: Callable[[], datetime],
        *,
        hosted_egress_enabled: bool = False,
    ) -> None:
        self.data = data
        self._now = now
        self._hosted_egress_enabled = hosted_egress_enabled
        self.policy_revision = 1
        self._counter = 0
        self._policy_decisions: dict[str, PolicyDecision] = {}
        self._proposals: dict[str, ProposalPreview] = {}
        self._grants: dict[str, Grant] = {}
        self._used_grants: set[str] = set()
        self._receipts: dict[str, ContextReceipt] = {}
        self._receipt_epochs: dict[str, tuple[int, int, int]] = {}
        self._bundles: dict[str, ContextBundle] = {}
        self._delivery_attempts: dict[str, DeliveryAttempt] = {}
        self._delivery_receipts: dict[str, DeliveryReceipt] = {}
        self._egress_attempts: dict[str, HostedEgressAttempt] = {}
        self._egress_receipts: dict[str, HostedEgressReceipt] = {}
        self._accepted_targets: set[str] = set()

    def _id(self, kind: str) -> str:
        self._counter += 1
        return f"locus:{kind}:{self._counter:04d}"

    def advance_policy_revision(self) -> None:
        self.policy_revision += 1
        self.data.append_governance_event("policy_changed", f"locus:policy:{self.policy_revision:04d}")

    def evaluate_capture(self, source_ref: str) -> CapturePolicyDecision:
        excluded = source_ref == "locus:source:excluded-001"
        return CapturePolicyDecision(
            decision_id=self._id("capture_policy"),
            policy_revision=self.policy_revision,
            source_ref=source_ref,
            verdict="excluded" if excluded else "admitted",
            rule_id="fixture.exclude" if excluded else "fixture.allow",
            released_data_classes=() if excluded else ("synthetic_text",),
        )

    def screen_and_admit(
        self,
        source_ref: str,
        request_factory: Callable[[CapturePolicyDecision], AdmitRequest],
        principal: AuthenticatedAgentContextRequest,
    ) -> CapturePolicyDecision | AdmissionAck:
        self._require(principal, "observation.admit")
        decision = self.evaluate_capture(source_ref)
        if decision.verdict == "excluded":
            return decision
        request = request_factory(decision)
        return self.data.admit(request)

    def evaluate_policy(
        self,
        principal: AuthenticatedAgentContextRequest,
        operation: Operation,
        *,
        destination: str,
        item_ids: tuple[str, ...] = (),
        data_classes: tuple[str, ...] = ("synthetic_text",),
    ) -> PolicyDecision:
        self._require(principal, "policy.evaluate")
        confirmation_required = operation in {
            Operation.PROPOSE_SAVE,
            Operation.PROPOSE_CORRECTION,
            Operation.PROPOSE_DELETE,
        }
        decision = PolicyDecision(
            policy_decision_id=self._id("policy"),
            policy_revision=self.policy_revision,
            evaluated_at=self._now(),
            operation=operation,
            principal_id=principal.principal_id,
            source_scope="owned_items",
            destination=destination,
            data_classes=data_classes,
            verdict="require_confirmation" if confirmation_required else "allow",
            allowed_item_ids=item_ids,
            required_capability=("proposal.commit" if confirmation_required else None),
            required_grant_kind=("exact_single_use" if confirmation_required else None),
        )
        self._policy_decisions[decision.policy_decision_id] = decision
        return decision

    def authorize_recall(
        self,
        principal: AuthenticatedAgentContextRequest,
        request: RecallRequest,
        *,
        destination: str,
        operation: Operation = Operation.RECALL,
    ) -> AuthorizedQueryPlan:
        if operation == Operation.CURRENT_CONTEXT:
            self._require(principal, "current.read")
        else:
            self._require(principal, "memory.search")
        decision = self.evaluate_policy(
            principal, operation, destination=destination
        )
        all_owned = (
            ()
            if operation == Operation.CURRENT_CONTEXT
            else tuple(memory.memory_id for memory in self.data.recall_candidates("", 100))
        )
        return AuthorizedQueryPlan(
            plan_id=self._id("query_plan"),
            policy_decision_id=decision.policy_decision_id,
            policy_revision=self.policy_revision,
            principal_id=principal.principal_id,
            effective_scopes=principal.effective_scopes,
            allowed_item_ids=all_owned,
            allowed_data_classes=("memory_statement", "source_excerpt"),
            redactions=(),
            source_time_filters=(),
            retrieval_lanes=("exact", "source", "synthetic_fts"),
            effective_item_budget=(
                0
                if operation == Operation.CURRENT_CONTEXT
                else min(request.requested_item_budget, self.DEFAULT_ITEM_BUDGET)
            ),
            effective_token_budget=min(request.requested_token_budget, self.DEFAULT_TOKEN_BUDGET),
            observed_correction_epoch=self.data.correction_epoch,
            observed_deletion_epoch=self.data.deletion_epoch,
        )

    @staticmethod
    def _token_count_value(value: object) -> int:
        """Conservative language-neutral fallback over every serialized text field."""

        if hasattr(value, "model_dump"):
            value = value.model_dump(mode="json", exclude_none=True)
        if isinstance(value, dict):
            return sum(
                len(str(key).split()) + GovernanceService._token_count_value(child)
                for key, child in value.items()
            )
        if isinstance(value, (list, tuple)):
            return sum(GovernanceService._token_count_value(child) for child in value)
        if isinstance(value, str):
            return len(value.split())
        if value is None or isinstance(value, bool):
            return 0
        return 1

    def compile_context(
        self,
        principal: AuthenticatedAgentContextRequest,
        request: RecallRequest,
        interaction: InteractionEnvelope | None,
        *,
        destination: str,
        operation: Operation = Operation.RECALL,
    ) -> tuple[ContextBundle, ContextReceipt, AuthorizedQueryPlan]:
        plan = self.authorize_recall(
            principal, request, destination=destination, operation=operation
        )
        candidates = self.data.recall_candidates(request.query, plan.effective_item_budget)
        context_memories: list[ContextMemory] = []
        for memory in candidates:
            reasons = ["deterministic_rank"]
            if any(term.casefold() in memory.current_statement.casefold() for term in request.query.split()):
                reasons.insert(0, "query_match")
            context_memories.append(
                ContextMemory(
                    memory_id=memory.memory_id,
                    statement=memory.current_statement,
                    status=memory.status,
                    origin=memory.assertion_origin,
                    evidence_ids=memory.evidence_refs,
                    why_included=tuple(reasons),
                )
            )
        evidence = self.data.evidence_for(tuple(memory.memory_id for memory in candidates))

        if interaction is not None:
            current_tokens = self._token_count_value(
                interaction.model_copy(update={"token_count": 0})
            )
            if current_tokens > 2000:
                raise GovernanceDenied(
                    "interaction_budget_exceeded",
                    "current InteractionEnvelope exceeds the 2,000-token ceiling",
                )
            # Governance does not trust the producer's declared count.
            interaction = interaction.model_copy(update={"token_count": current_tokens})

        bundle_id = self._id("bundle")
        generated_at = self._now()
        expires_at = self._now() + timedelta(minutes=5)
        base = {
            "bundle_id": bundle_id,
            "generated_at": generated_at.isoformat(),
            "expires_at": expires_at.isoformat(),
            "effective_token_budget": plan.effective_token_budget,
            "current_context": interaction,
            "memories": (),
            "evidence": (),
            "uncertainties": (),
            "omissions": (),
        }
        used = self._token_count_value(base)
        kept_memories: list[ContextMemory] = []
        kept_evidence = []
        omissions: list[str] = []
        for memory in context_memories:
            cost = self._token_count_value(memory)
            if used + cost <= plan.effective_token_budget:
                kept_memories.append(memory)
                used += cost
            else:
                omissions.append(f"budget_truncated:{memory.memory_id}")
        kept_ids = {memory.memory_id for memory in kept_memories}
        evidence_ids = {eid for memory in kept_memories for eid in memory.evidence_ids}
        for item in evidence:
            if item.evidence_id not in evidence_ids:
                continue
            cost = self._token_count_value(item)
            if used + cost <= plan.effective_token_budget:
                kept_evidence.append(item)
                used += cost
            else:
                omissions.append(f"budget_truncated:{item.evidence_id}")

        def packed_bundle(token_count: int) -> ContextBundle:
            return ContextBundle(
                bundle_id=bundle_id,
                generated_at=generated_at,
                expires_at=expires_at,
                effective_token_budget=plan.effective_token_budget,
                current_context=interaction,
                memories=tuple(kept_memories),
                evidence=tuple(kept_evidence),
                uncertainties=(),
                omissions=tuple(omissions),
                token_count=token_count,
            )

        bundle = packed_bundle(0)
        used = self._token_count_value(
            bundle
        )
        while used > plan.effective_token_budget and kept_evidence:
            removed = kept_evidence.pop()
            omissions.append(f"budget_truncated:{removed.evidence_id}")
            bundle = packed_bundle(0)
            used = self._token_count_value(
                bundle
            )
        while used > plan.effective_token_budget and kept_memories:
            removed = kept_memories.pop()
            kept_evidence[:] = [
                item
                for item in kept_evidence
                if item.evidence_id not in set(removed.evidence_ids)
            ]
            omissions.append(f"budget_truncated:{removed.memory_id}")
            bundle = packed_bundle(0)
            used = self._token_count_value(
                bundle
            )
        if used > plan.effective_token_budget:
            raise GovernanceDenied(
                "context_budget_exceeded",
                "required current/control context exceeds the effective token budget",
            )
        bundle = packed_bundle(used)
        kept_ids = {memory.memory_id for memory in kept_memories}
        bundle_hash = stable_hash(bundle)
        included = []
        if interaction is not None:
            included.append(
                IncludedItem(
                    item_id=interaction.envelope_id,
                    provenance_class="current_interaction",
                    disclosure_form="bounded_envelope",
                )
            )
        included.extend(
            IncludedItem(
                item_id=item_id,
                provenance_class="durable_memory",
                disclosure_form="statement_with_citations",
            )
            for item_id in sorted(kept_ids)
        )
        receipt = ContextReceipt(
            context_receipt_id=self._id("context_receipt"),
            bundle_id=bundle.bundle_id,
            compiled_at=self._now(),
            expires_at=bundle.expires_at,
            operation=operation,
            request_id=principal.wire_request.request_id,
            client_id=principal.client_id,
            destination=destination,
            policy_decision_id=plan.policy_decision_id,
            included_item_ids=tuple(included),
            redactions=plan.redactions,
            omissions=bundle.omissions,
            serialized_hash=bundle_hash,
        )
        self._bundles[bundle.bundle_id] = bundle
        self._receipts[receipt.context_receipt_id] = receipt
        self._receipt_epochs[receipt.context_receipt_id] = (
            plan.policy_revision,
            plan.observed_correction_epoch,
            plan.observed_deletion_epoch,
        )
        self.data.append_governance_event("context_compiled", receipt.context_receipt_id)
        return bundle, receipt, plan

    def inspect(
        self, principal: AuthenticatedAgentContextRequest, item_id: str
    ) -> dict[str, object]:
        self._require(principal, "memory.inspect")
        result = self.data.inspect(item_id)
        if result is None:
            raise GovernanceDenied("item_unavailable", "the owned item is unavailable")
        return result

    def propose(
        self,
        principal: AuthenticatedAgentContextRequest,
        *,
        kind: Literal["save", "correction", "deletion", "accept_outcome"],
        target_ids: tuple[str, ...],
        proposed_value: str | None,
        evidence_ids: tuple[str, ...],
        visible_target: str,
        visible_effect: str,
        idempotency_key: str | None = None,
    ) -> ProposalPreview:
        scope = {
            "save": "memory.assert",
            "accept_outcome": "memory.assert",
            "correction": "memory.propose_correction",
            "deletion": "memory.propose_deletion",
        }[kind]
        self._require(principal, scope)
        decision = self.evaluate_policy(
            principal,
            {
                "save": Operation.PROPOSE_SAVE,
                "accept_outcome": Operation.PROPOSE_SAVE,
                "correction": Operation.PROPOSE_CORRECTION,
                "deletion": Operation.PROPOSE_DELETE,
            }[kind],
            destination="local_memory",
            item_ids=target_ids,
        )
        proposal_id = self._id("proposal")
        created_at = self._now()
        base = {
            "proposal_id": proposal_id,
            "proposal_version": "v1",
            "proposal_kind": kind,
            "created_at": created_at,
            "expires_at": created_at + timedelta(minutes=2),
            "proposing_client_id": principal.client_id,
            "grantee_principal_id": principal.principal_id,
            "target_ids": target_ids,
            "proposed_value": proposed_value,
            "assertion_origin": "agent_reported",
            "evidence_ids": evidence_ids,
            "affected_derived_ids": (),
            "prior_delivery_attempt_ids": (),
            "known_external_copies": (),
            "possible_external_copies": (),
            "visible_target": visible_target,
            "visible_effect": visible_effect,
            "policy_decision_id": decision.policy_decision_id,
            "policy_revision": decision.policy_revision,
            "observed_correction_epoch": self.data.correction_epoch,
            "observed_deletion_epoch": self.data.deletion_epoch,
            "destination": "local_memory",
            "state": "pending",
        }
        if kind == "accept_outcome":
            acceptance_fields = {
                "acceptance_id": self._id("acceptance"),
                "accepted_at": created_at,
                "idempotency_key": idempotency_key or proposal_id,
            }
            proposal_hash = stable_hash({**base, **acceptance_fields})
            proposal: ProposalPreview = OutcomeAcceptancePreview(
                **base,
                proposal_hash=proposal_hash,
                **acceptance_fields,
            )
        else:
            proposal_hash = stable_hash(base)
            preview_type = {
                "save": SavePreview,
                "correction": CorrectionPreview,
                "deletion": DeletionPreview,
            }[kind]
            proposal = preview_type(**base, proposal_hash=proposal_hash)
        self._proposals[proposal.proposal_id] = proposal
        self.data.append_governance_event("proposal_created", proposal.proposal_id)
        return proposal

    def issue_grant(
        self,
        principal: AuthenticatedAgentContextRequest,
        proposal_id: str,
        proposal_hash: str,
    ) -> Grant:
        self._require_role(principal, Role.CONFIRMATION_PRINCIPAL)
        self._require(principal, "grant.issue")
        proposal = self._proposals.get(proposal_id)
        if proposal is None or proposal.proposal_hash != proposal_hash:
            raise GovernanceDenied("proposal_mismatch", "grant requires the exact proposal hash")
        issued_at = self._now()
        grant = Grant(
            grant_id=self._id("grant"),
            issued_at=issued_at,
            expires_at=issued_at + timedelta(minutes=1),
            issuing_principal=principal.principal_id,
            grantee_principal=proposal.grantee_principal_id,
            proposal_id=proposal.proposal_id,
            proposal_hash=proposal.proposal_hash,
            action=proposal.proposal_kind,
            target_ids=proposal.target_ids,
            destination=proposal.destination,
            single_use=True,
        )
        self._grants[grant.grant_id] = grant
        self.data.append_governance_event("grant_issued", grant.grant_id)
        return grant

    def commit(
        self,
        principal: AuthenticatedAgentContextRequest,
        proposal_id: str,
        proposal_hash: str,
        grant_id: str | None,
    ) -> ProposalCommitReceipt:
        proposal = self._proposals.get(proposal_id)
        attempted_grant_id = grant_id or "locus:grant:none"
        if principal.authenticated_role != Role.CONFIRMATION_PRINCIPAL:
            return self._commit_failure(proposal_id, attempted_grant_id, "denied")
        grant = self._grants.get(grant_id or "")
        if proposal is None or grant is None:
            return self._commit_failure(proposal_id, attempted_grant_id, "denied")
        stale = any(
            (
                proposal.proposal_hash != proposal_hash,
                grant.proposal_hash != proposal_hash,
                grant.proposal_id != proposal.proposal_id,
                grant.grant_id in self._used_grants,
                grant.revoked_at is not None,
                grant.expires_at <= self._now(),
                proposal.expires_at <= self._now(),
                proposal.policy_revision != self.policy_revision,
                proposal.observed_correction_epoch != self.data.correction_epoch,
                proposal.observed_deletion_epoch != self.data.deletion_epoch,
                grant.target_ids != proposal.target_ids,
                grant.action != proposal.proposal_kind,
                grant.destination != proposal.destination,
            )
        )
        if stale:
            return self._commit_failure(proposal_id, grant.grant_id, "stale")

        accepted = None
        deletion = None
        if proposal.proposal_kind == "accept_outcome":
            typed = proposal
            if not isinstance(typed, OutcomeAcceptancePreview):
                return self._commit_failure(proposal_id, grant.grant_id, "failed")
            if len(typed.target_ids) != 1 or not typed.evidence_ids:
                return self._commit_failure(proposal_id, grant.grant_id, "failed")
            accepted = OutcomeAccepted(
                acceptance_id=typed.acceptance_id,
                target_id=typed.target_ids[0],
                evidence_refs=typed.evidence_ids,
                accepted_at=typed.accepted_at,
                actor="confirmation_principal",
                actor_principal_id=principal.principal_id,
                idempotency_key=typed.idempotency_key,
            )
            memory = MemoryView(
                memory_id="locus:memory:accepted-001",
                current_statement=typed.proposed_value or "",
                kind="work_state",
                assertion_origin="user_confirmed",
                status="current",
                evidence_refs=typed.evidence_ids,
                generation_id="locus:generation:synthetic-v1",
            )
            self.data.mature(accepted, memory)
            self._accepted_targets.add(memory.memory_id)
        elif proposal.proposal_kind == "correction":
            self.data.correct(
                proposal.target_ids[0],
                proposal.proposed_value or "",
                self._id("correction"),
            )
        elif proposal.proposal_kind == "deletion":
            self.data.delete(proposal.target_ids)
            known, possible = self.external_copy_inventory(proposal.target_ids)
            deletion = DeletionReceipt(
                deletion_id=self._id("deletion"),
                target_ids=proposal.target_ids,
                locus_complete=True,
                backend_cleanup_pending=False,
                external_copies_known=known,
                external_copies_possible=possible,
            )
        elif proposal.proposal_kind == "save":
            raise GovernanceDenied("phase1_save_commit_unavailable", "save commit requires a grounded candidate")

        self._used_grants.add(grant.grant_id)
        self._proposals[proposal.proposal_id] = proposal.model_copy(update={"state": "committed"})
        seq = self.data.append_governance_event("proposal_committed", proposal.proposal_id)
        return ProposalCommitReceipt(
            commit_id=self._id("commit"),
            proposal_id=proposal.proposal_id,
            grant_id=grant.grant_id,
            committed_at=self._now(),
            journal_seq=seq,
            affected_item_ids=proposal.target_ids,
            local_outcome="committed",
            projection_state="updated",
            backend_cleanup_state="not_applicable_in_memory",
            outcome_accepted=accepted,
            deletion_details=deletion,
        )

    def _commit_failure(
        self,
        proposal_id: str,
        grant_id: str,
        outcome: Literal["denied", "stale", "failed"],
    ) -> ProposalCommitReceipt:
        return ProposalCommitReceipt(
            commit_id=self._id("commit"),
            proposal_id=proposal_id,
            grant_id=grant_id,
            committed_at=self._now(),
            journal_seq=self.data.journal_seq,
            affected_item_ids=(),
            local_outcome=outcome,
            projection_state="unchanged",
            backend_cleanup_state="not_started",
        )

    def revoke_grant(
        self, principal: AuthenticatedAgentContextRequest, grant_id: str
    ) -> Grant:
        self._require_role(principal, Role.CONFIRMATION_PRINCIPAL)
        self._require(principal, "grant.issue")
        grant = self._grants.get(grant_id)
        if grant is None:
            raise GovernanceDenied("grant_unavailable", "the exact grant is unavailable")
        revoked = grant.model_copy(update={"revoked_at": self._now()})
        self._grants[grant_id] = revoked
        self.data.append_governance_event("grant_revoked", grant_id)
        return revoked

    def get_context_receipt(
        self,
        principal: AuthenticatedAgentContextRequest,
        context_receipt_id: str,
    ) -> ContextReceipt:
        self._require(principal, "memory.inspect")
        receipt = self._receipts.get(context_receipt_id)
        if receipt is None or receipt.client_id != principal.client_id:
            raise GovernanceDenied("receipt_unavailable", "the owned context receipt is unavailable")
        return receipt

    def list_delivery_receipts(
        self,
        principal: AuthenticatedAgentContextRequest,
        item_ids: tuple[str, ...],
    ) -> tuple[dict[str, object], ...]:
        self._require(principal, "memory.inspect")
        targets = set(item_ids)
        rows: list[dict[str, object]] = []
        for delivery_id, attempt in sorted(self._delivery_attempts.items()):
            if not targets.intersection(attempt.delivered_item_ids):
                continue
            final = self._delivery_receipts.get(delivery_id)
            rows.append(
                {
                    "delivery_id": delivery_id,
                    "client_id": attempt.client_id,
                    "transport": attempt.transport,
                    "item_ids": attempt.delivered_item_ids,
                    "state": final.outcome if final else "indeterminate",
                    "client_persistence": attempt.client_persistence,
                    "deletion_connector": attempt.deletion_connector,
                }
            )
        return tuple(rows)

    def activation(self, memory: MemoryView, query_id: str, query: str) -> ActivationView:
        reasons: list[str] = []
        if any(term.casefold() in memory.current_statement.casefold() for term in query.split()):
            reasons.append("query_match")
        if memory.memory_id in self._accepted_targets:
            reasons.append("outcome_accepted")
        band = "hot" if "query_match" in reasons and "outcome_accepted" in reasons else "warm" if reasons else "cold"
        return ActivationView(
            memory_id=memory.memory_id,
            query_or_session_id=query_id,
            band=band,
            computed_at=self._now(),
            expires_at=self._now() + timedelta(minutes=5),
            reason_codes=tuple(reasons),
            ranking_adjustment=0,
        )

    def begin_delivery(
        self,
        principal: AuthenticatedAgentContextRequest,
        bundle: ContextBundle,
        receipt: ContextReceipt,
        *,
        transport: Literal["native_ipc", "mcp_stdio", "mcp_http", "other_local"],
        client_persistence: Literal["none_reported", "expected", "unknown"],
        deletion_connector: Literal["none", "preview_only", "supported"],
    ) -> DeliveryStart:
        if principal.client_id not in {"locus_app", "codex", "claude_code", "cursor", "hermes"}:
            raise GovernanceDenied("invalid_destination", "delivery requires a registered client")
        compiled_policy, compiled_correction, compiled_deletion = self._receipt_epochs[
            receipt.context_receipt_id
        ]
        attempt = DeliveryAttempt(
            delivery_id=self._id("delivery"),
            bundle_id=bundle.bundle_id,
            context_receipt_id=receipt.context_receipt_id,
            attempted_at=self._now(),
            client_id=principal.client_id,
            transport=transport,
            transport_session_ref=principal.transport_session_ref,
            delivered_item_ids=tuple(item.item_id for item in receipt.included_item_ids),
            serialized_hash=receipt.serialized_hash,
            policy_decision_id=receipt.policy_decision_id,
            policy_revision=compiled_policy,
            observed_correction_epoch=compiled_correction,
            observed_deletion_epoch=compiled_deletion,
            client_persistence=client_persistence,
            deletion_connector=deletion_connector,
        )
        # The attempt is recorded before every pre-send revalidation below.
        self._delivery_attempts[attempt.delivery_id] = attempt
        self.data.append_governance_event("delivery_attempted", attempt.delivery_id)
        valid = all(
            (
                canonical_bytes(bundle) == canonical_bytes(self._bundles.get(bundle.bundle_id)),
                stable_hash(bundle) == receipt.serialized_hash,
                receipt == self._receipts.get(receipt.context_receipt_id),
                attempt.policy_revision == self.policy_revision,
                attempt.observed_correction_epoch == self.data.correction_epoch,
                attempt.observed_deletion_epoch == self.data.deletion_epoch,
            )
        )
        if not valid:
            finalized = self._finalize_not_sent(attempt)
            return DeliveryStart(attempt=attempt, send_allowed=False, receipt=finalized)
        return DeliveryStart(attempt=attempt, send_allowed=True, receipt=None)

    def finalize_delivery(
        self,
        delivery_id: str,
        acknowledgement: Literal["native_ack", "mcp_ack"] | None,
    ) -> DeliveryReceipt | None:
        attempt = self._delivery_attempts[delivery_id]
        if acknowledgement is None:
            return None
        receipt = DeliveryReceipt(
            delivery_id=delivery_id,
            finalized_at=self._now(),
            outcome="successful",
            acknowledgement=acknowledgement,
            final_serialized_hash=attempt.serialized_hash,
            final_item_ids=attempt.delivered_item_ids,
        )
        self._delivery_receipts[delivery_id] = receipt
        self.data.append_governance_event("delivery_finalized", delivery_id)
        return receipt

    def _finalize_not_sent(self, attempt: DeliveryAttempt) -> DeliveryReceipt:
        receipt = DeliveryReceipt(
            delivery_id=attempt.delivery_id,
            finalized_at=self._now(),
            outcome="not_sent",
            acknowledgement="none",
            final_serialized_hash=attempt.serialized_hash,
            final_item_ids=attempt.delivered_item_ids,
        )
        self._delivery_receipts[attempt.delivery_id] = receipt
        self.data.append_governance_event("delivery_finalized", attempt.delivery_id)
        return receipt

    def external_copy_inventory(
        self, item_ids: tuple[str, ...]
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        targets = set(item_ids)
        known: list[str] = []
        possible: list[str] = []
        for delivery_id, attempt in sorted(self._delivery_attempts.items()):
            if not targets.intersection(attempt.delivered_item_ids):
                continue
            final = self._delivery_receipts.get(delivery_id)
            if final and final.outcome == "successful":
                known.append(delivery_id)
            elif final is None:
                possible.append(delivery_id)
        return tuple(known), tuple(possible)

    def begin_hosted_egress(self, request: HostedEgressRequest) -> HostedEgressAttempt:
        if not self._hosted_egress_enabled:
            raise GovernanceDenied("hosted_egress_disabled", "hosted egress is disabled by governance")
        if not request.provider or not request.model or not request.approved_item_ids or not request.approved_data_classes:
            raise GovernanceDenied("incomplete_egress_request", "hosted egress requires exact approved metadata")
        decision = self._policy_decisions.get(request.policy_decision_id)
        if (
            decision is None
            or decision.verdict != "allow"
            or decision.policy_revision != request.policy_revision
            or decision.destination != f"{request.provider}/{request.model}"
            or request.destination != f"hosted://{request.provider}/{request.model}"
            or not set(request.approved_item_ids).issubset(decision.allowed_item_ids)
            or not set(request.approved_data_classes).issubset(decision.data_classes)
            or any(self.data.inspect(item_id) is None for item_id in request.approved_item_ids)
        ):
            raise GovernanceDenied(
                "egress_policy_mismatch",
                "hosted egress metadata does not match its exact policy decision",
            )
        attempt = HostedEgressAttempt(
            egress_id=request.egress_id,
            attempted_at=self._now(),
            serialized_hash=request.serialized_hash,
            approved_item_ids=request.approved_item_ids,
            policy_revision=request.policy_revision,
            observed_correction_epoch=request.observed_correction_epoch,
            observed_deletion_epoch=request.observed_deletion_epoch,
        )
        self._egress_attempts[attempt.egress_id] = attempt
        self.data.append_governance_event("hosted_egress_attempted", attempt.egress_id)
        if (
            request.policy_revision != self.policy_revision
            or request.observed_correction_epoch != self.data.correction_epoch
            or request.observed_deletion_epoch != self.data.deletion_epoch
        ):
            self._egress_receipts[attempt.egress_id] = HostedEgressReceipt(
                egress_id=attempt.egress_id,
                finalized_at=self._now(),
                outcome="not_sent",
            )
        return attempt

    def finalize_hosted_egress(
        self, egress_id: str, provider_acknowledgement: str | None
    ) -> HostedEgressReceipt | None:
        if provider_acknowledgement is None:
            return None
        receipt = HostedEgressReceipt(
            egress_id=egress_id,
            finalized_at=self._now(),
            outcome="successful",
            provider_acknowledgement=provider_acknowledgement,
        )
        self._egress_receipts[egress_id] = receipt
        self.data.append_governance_event("hosted_egress_finalized", egress_id)
        return receipt

    def rebuild(
        self, principal: AuthenticatedAgentContextRequest, request: RebuildRequest
    ) -> RebuildProgress:
        self._require(principal, "memory.admin")
        if not request.dry_run:
            raise GovernanceDenied("phase1_dry_run_only", "Phase 1 rebuild cannot publish")
        return self.data.dry_run_rebuild(request)

    def health(self) -> Health:
        return Health(
            contract="available",
            data_plane="available",
            control_plane="available",
            context_plane="available",
            storage="in_memory",
            backend_mode="local",
            backend_network="denied",
            hosted_egress="governance_only",
            active_generation_id="locus:generation:synthetic-v1",
            correction_epoch=self.data.correction_epoch,
            deletion_epoch=self.data.deletion_epoch,
        )

    @staticmethod
    def _require_role(
        principal: AuthenticatedAgentContextRequest, required: Role
    ) -> None:
        if principal.authenticated_role != required:
            raise GovernanceDenied("role_denied", "authenticated role is not authorized")

    @staticmethod
    def _require(principal: AuthenticatedAgentContextRequest, scope: str) -> None:
        if scope not in principal.effective_scopes:
            raise GovernanceDenied("scope_denied", "effective scope is not authorized")
