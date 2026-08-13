"""Thin contract executor; no transport, storage, or policy implementation lives here."""

from __future__ import annotations

from locus.contracts.models import (
    AgentContextResult,
    AuthenticatedAgentContextRequest,
    InteractionEnvelope,
    Operation,
    RecallRequest,
    SafeError,
    WireAgentContextRequest,
)
from locus.control_plane.governance import GovernanceDenied, GovernanceService
from locus.control_plane.identity import TransportIdentityResolver


class AgentContextExecutor:
    def __init__(
        self,
        identities: TransportIdentityResolver,
        governance: GovernanceService,
    ) -> None:
        self.identities = identities
        self.governance = governance

    def authenticate(
        self, binding_ref: str, wire: WireAgentContextRequest
    ) -> AuthenticatedAgentContextRequest:
        return self.identities.authenticate(binding_ref, wire)

    def current_context(
        self,
        principal: AuthenticatedAgentContextRequest,
        interaction: InteractionEnvelope,
        requested_token_budget: int,
    ) -> AgentContextResult:
        request = RecallRequest(
            query="",
            purpose="answer_now",
            requested_item_budget=0,
            requested_token_budget=requested_token_budget,
        )
        try:
            bundle, receipt, _ = self.governance.compile_context(
                principal,
                request,
                interaction,
                destination=principal.client_id,
                operation=Operation.CURRENT_CONTEXT,
            )
        except GovernanceDenied as exc:
            return self._denied(principal, exc)
        return AgentContextResult(
            operation=Operation.CURRENT_CONTEXT,
            request_id=principal.wire_request.request_id,
            outcome="succeeded",
            owned_object_ids=(bundle.bundle_id, receipt.context_receipt_id),
            payload={
                "bundle": bundle.model_dump(mode="json", exclude_none=True),
                "receipt": receipt.model_dump(mode="json", exclude_none=True),
            },
            policy_decision_id=receipt.policy_decision_id,
            context_receipt_id=receipt.context_receipt_id,
        )

    def recall(
        self,
        principal: AuthenticatedAgentContextRequest,
        request: RecallRequest,
        interaction: InteractionEnvelope | None,
    ) -> AgentContextResult:
        try:
            bundle, receipt, _ = self.governance.compile_context(
                principal,
                request,
                interaction,
                destination=principal.client_id,
            )
        except GovernanceDenied as exc:
            return self._denied(principal, exc)
        return AgentContextResult(
            operation=Operation.RECALL,
            request_id=principal.wire_request.request_id,
            outcome="succeeded",
            owned_object_ids=(bundle.bundle_id, receipt.context_receipt_id),
            payload={
                "bundle": bundle.model_dump(mode="json", exclude_none=True),
                "receipt": receipt.model_dump(mode="json", exclude_none=True),
            },
            policy_decision_id=receipt.policy_decision_id,
            context_receipt_id=receipt.context_receipt_id,
        )

    def inspect(
        self,
        principal: AuthenticatedAgentContextRequest,
        item_id: str,
        *,
        requested_item_budget: int,
        requested_token_budget: int,
    ) -> AgentContextResult:
        # Inspection is exact-id only. The budgets cap returned provenance rather than authorizing
        # arbitrary id enumeration.
        try:
            value = self.governance.inspect(principal, item_id)
        except GovernanceDenied as exc:
            return self._denied(principal, exc)
        provenance = list(value["provenance"])
        capped = provenance[: min(requested_item_budget, 6)]
        omissions = [] if len(capped) == len(provenance) else ["item_budget_truncated:provenance"]
        payload = {
            "item": value["item"],
            "provenance": capped,
            "correction_id": value["correction_id"],
            "deletion_epoch": value["deletion_epoch"],
            "effective_item_budget": min(requested_item_budget, 6),
            "effective_token_budget": min(requested_token_budget, 4000),
            "omissions": omissions,
        }
        return AgentContextResult(
            operation=Operation.INSPECT,
            request_id=principal.wire_request.request_id,
            outcome="succeeded",
            owned_object_ids=(item_id,),
            payload=payload,
        )

    @staticmethod
    def _denied(
        principal: AuthenticatedAgentContextRequest, error: GovernanceDenied
    ) -> AgentContextResult:
        return AgentContextResult(
            operation=principal.wire_request.operation,
            request_id=principal.wire_request.request_id,
            outcome="denied",
            error=SafeError(code=error.code, message=str(error)),
        )
