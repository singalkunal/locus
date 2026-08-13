"""Strict transport-neutral v2 governed pull executor."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, ValidationError

from locus.contracts.models_v2 import (
    CurrentContext,
    DeliveryReceipt,
    OperationV2,
    OwnedId,
    RecallRequest,
    StrictModelV2,
    WireAgentContextRequest,
)
from locus.control_plane.errors_v2 import RetrievalDenied
from locus.control_plane.retrieval_v2 import RetrievalFiltersV2


class RecallPayloadV2(StrictModelV2):
    request: RecallRequest
    filters: RetrievalFiltersV2 = Field(default_factory=RetrievalFiltersV2)


class CurrentContextPayloadV2(StrictModelV2):
    current_context: CurrentContext
    filters: RetrievalFiltersV2 = Field(default_factory=RetrievalFiltersV2)
    requested_item_budget: int = Field(default=6, ge=0, le=6)
    requested_token_budget: int = Field(default=4000, ge=1, le=8000)


class InspectPayloadV2(StrictModelV2):
    item_id: OwnedId
    requested_token_budget: int = Field(default=4000, ge=1, le=8000)


class PullSafeErrorV2(StrictModelV2):
    code: str
    message: str


class PullResponseV2(StrictModelV2):
    contract_version: Literal["v2"] = "v2"
    operation: OperationV2
    request_id: OwnedId
    outcome: Literal["succeeded", "not_sent", "denied"]
    owned_object_ids: tuple[OwnedId, ...] = ()
    payload: dict[str, Any] = Field(default_factory=dict)
    error: PullSafeErrorV2 | None = None


class GovernedPullExecutorV2:
    """Authenticates the server-owned binding and exposes read-only operations."""

    def __init__(self, identities, governance) -> None:
        self.identities = identities
        self.governance = governance

    def execute(
        self,
        binding_ref: str,
        wire: WireAgentContextRequest,
        *,
        transport: Literal["native_pull", "cli", "mcp_stdio"],
    ) -> PullResponseV2:
        try:
            principal = self.identities.authenticate(binding_ref, wire)
            if wire.operation == OperationV2.RECALL:
                payload = RecallPayloadV2.model_validate(wire.payload)
                compiled = self.governance.compile(
                    principal,
                    payload.request,
                    operation="recall",
                    filters=payload.filters,
                )
            elif wire.operation == OperationV2.CURRENT_CONTEXT:
                payload = CurrentContextPayloadV2.model_validate(wire.payload)
                request = RecallRequest(
                    query=payload.current_context.instruction,
                    purpose="answer_now",
                    requested_item_budget=payload.requested_item_budget,
                    requested_token_budget=payload.requested_token_budget,
                )
                compiled = self.governance.compile(
                    principal,
                    request,
                    operation="current_context",
                    filters=payload.filters,
                    current_context=payload.current_context,
                    required_evidence_ids=payload.current_context.evidence_refs,
                )
            elif wire.operation == OperationV2.INSPECT:
                payload = InspectPayloadV2.model_validate(wire.payload)
                request = RecallRequest(
                    query=payload.item_id,
                    purpose="inspect_memory",
                    requested_item_budget=1,
                    requested_token_budget=payload.requested_token_budget,
                )
                compiled = self.governance.compile(
                    principal,
                    request,
                    operation="inspect",
                    filters=RetrievalFiltersV2(item_ids=(payload.item_id,)),
                    required_evidence_ids=(payload.item_id,)
                    if payload.item_id.startswith("locus:evidence:")
                    else (),
                )
            else:
                raise RetrievalDenied(
                    "operation_denied",
                    "transport exposes recall, current_context, and inspect only",
                )
            prepared = self.governance.prepare_delivery(
                principal,
                compiled,
                transport=transport,
            )
            if not prepared.send_allowed:
                return PullResponseV2(
                    operation=wire.operation,
                    request_id=wire.request_id,
                    outcome="not_sent",
                    owned_object_ids=(prepared.attempt.delivery_id,),
                    payload={
                        "delivery_attempt": prepared.attempt.model_dump(
                            mode="json", exclude_none=True
                        ),
                        "delivery_receipt": prepared.final_receipt.model_dump(
                            mode="json", exclude_none=True
                        ),
                    },
                )
            return PullResponseV2(
                operation=wire.operation,
                request_id=wire.request_id,
                outcome="succeeded",
                owned_object_ids=(
                    prepared.bundle.bundle_id,
                    prepared.receipt.context_receipt_id,
                    prepared.attempt.delivery_id,
                ),
                payload={
                    "bundle": prepared.bundle.model_dump(mode="json", exclude_none=True),
                    "receipt": prepared.receipt.model_dump(mode="json", exclude_none=True),
                    "delivery_attempt": prepared.attempt.model_dump(
                        mode="json", exclude_none=True
                    ),
                },
            )
        except ValidationError:
            return self._denied(wire, "invalid_request", "invalid v2 retrieval request")
        except RetrievalDenied as error:
            return self._denied(wire, error.code, str(error))
        except ValueError:
            return self._denied(wire, "authority_denied", "request authority is invalid")

    def acknowledge(
        self,
        binding_ref: str,
        *,
        delivery_id: str,
        serialized_hash: str,
    ) -> DeliveryReceipt:
        wire = WireAgentContextRequest(
            operation=OperationV2.GET_CONTEXT_RECEIPT,
            request_id=f"locus:request:ack-{delivery_id.rsplit(':', 1)[-1]}",
            payload={},
        )
        principal = self.identities.authenticate(binding_ref, wire)
        return self.governance.acknowledge_delivery(
            principal,
            delivery_id=delivery_id,
            serialized_hash=serialized_hash,
        )

    @staticmethod
    def _denied(
        wire: WireAgentContextRequest,
        code: str,
        message: str,
    ) -> PullResponseV2:
        return PullResponseV2(
            operation=wire.operation,
            request_id=wire.request_id,
            outcome="denied",
            error=PullSafeErrorV2(code=code, message=message),
        )
