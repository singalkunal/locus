"""Governance-owned v2 query authorization, receipts, and delivery accounting."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from pydantic import AwareDatetime, Field, model_validator

from locus.contracts.canonical import stable_hash
from locus.contracts.models_v2 import (
    ActorOrigin,
    AuthenticatedAgentContextRequest,
    AuthenticatedRole,
    AuthorityClass,
    ContextBundle,
    ContextReceipt,
    CurrentContext,
    DeliveryAttempt,
    DeliveryReceipt,
    JournalEvent,
    OwnedId,
    RecallRequest,
    StrictModelV2,
)
from locus.data_plane.retrieval import (
    AuthorizedQueryPlanV2,
    QueryFiltersV2,
    RetrievalResultV2,
    WriterRetrievalAdapter,
)
from locus.data_plane.storage.writer import CanonicalJournalWriter

from .errors_v2 import RetrievalDenied


class RetrievalPolicyV2(StrictModelV2):
    policy_revision: int = Field(ge=1)
    excluded_item_ids: tuple[OwnedId, ...] = ()
    excluded_source_refs: tuple[OwnedId, ...] = ()
    allowed_authority_classes: tuple[AuthorityClass, ...] = (
        AuthorityClass.OBSERVATION,
        AuthorityClass.USER_STATEMENT,
        AuthorityClass.USER_INSTRUCTION,
        AuthorityClass.SOURCE_STATEMENT,
        AuthorityClass.AGENT_REPORT,
        AuthorityClass.MODEL_HYPOTHESIS,
    )
    max_item_budget: int = Field(default=6, ge=0, le=6)
    max_token_budget: int = Field(default=4000, ge=1, le=4000)


class RetrievalFiltersV2(StrictModelV2):
    """Caller-visible filter request; authorization converts it to a data-plane plan."""

    item_ids: tuple[OwnedId, ...] = Field(default=(), max_length=6)
    source_refs: tuple[OwnedId, ...] = Field(default=(), max_length=6)
    source_locators: tuple[str, ...] = Field(default=(), max_length=6)
    occurred_from: AwareDatetime | None = None
    occurred_to: AwareDatetime | None = None
    valid_at: AwareDatetime | None = None
    known_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def ordered_occurrence_interval(self) -> "RetrievalFiltersV2":
        if (
            self.occurred_from is not None
            and self.occurred_to is not None
            and self.occurred_to < self.occurred_from
        ):
            raise ValueError("occurred_to cannot precede occurred_from")
        return self


class CompiledContextPortV2(Protocol):
    bundle: ContextBundle
    receipt: ContextReceipt


class ContextCompilerPortV2(Protocol):
    def compile(
        self,
        plan: AuthorizedQueryPlanV2,
        result: RetrievalResultV2,
        *,
        destination: str,
        current_context: CurrentContext | None = None,
    ) -> CompiledContextPortV2: ...


@dataclass(frozen=True)
class PreparedDeliveryV2:
    bundle: ContextBundle
    receipt: ContextReceipt
    attempt: DeliveryAttempt
    send_allowed: bool
    final_receipt: DeliveryReceipt | None


@dataclass(frozen=True)
class ExternalCopyInventoryV2:
    """Content-free delivery-level recovery classification.

    It intentionally makes no item- or destination-level claim because the
    canonical recovery seam supplies only delivery ids and states.
    """

    confirmed_delivery_ids: tuple[str, ...]
    possible_delivery_ids: tuple[str, ...]
    not_sent_delivery_ids: tuple[str, ...]


@dataclass(frozen=True)
class _DeliveryOwner:
    principal_id: str
    transport_session_ref: str
    receipt_id: str


class GovernedRetrievalServiceV2:
    """The sole route from a v2 client operation to retrieval primitives."""

    def __init__(
        self,
        writer: CanonicalJournalWriter,
        adapter: WriterRetrievalAdapter,
        compiler: ContextCompilerPortV2,
        clock,
        *,
        policy: RetrievalPolicyV2 | None = None,
    ) -> None:
        self.writer = writer
        self.adapter = adapter
        self.compiler = compiler
        self._clock = clock
        self._policy = policy or RetrievalPolicyV2(policy_revision=1)
        self._bundles: dict[str, ContextBundle] = {}
        self._receipts: dict[str, ContextReceipt] = {}
        self._context_owners: dict[str, _DeliveryOwner] = {}
        self._attempts: dict[str, DeliveryAttempt] = {}
        self._delivery_owners: dict[str, _DeliveryOwner] = {}
        self._delivery_receipts: dict[str, DeliveryReceipt] = {}
        self._recovered_delivery_states = {
            item.delivery_id: item.state for item in writer.latest_delivery_states()
        }

    @property
    def policy(self) -> RetrievalPolicyV2:
        return self._policy

    @staticmethod
    def _require_scope(
        principal: AuthenticatedAgentContextRequest, scope: str
    ) -> None:
        if scope not in principal.effective_scopes:
            raise RetrievalDenied("scope_denied", f"missing effective scope: {scope}")

    def activate_policy(
        self,
        principal: AuthenticatedAgentContextRequest,
        policy: RetrievalPolicyV2,
    ) -> None:
        if principal.authenticated_role != AuthenticatedRole.CONFIRMATION_PRINCIPAL:
            raise RetrievalDenied("role_denied", "policy activation requires confirmation principal")
        self._require_scope(principal, "reflection.policy.version")
        if policy.policy_revision != self._policy.policy_revision + 1:
            raise RetrievalDenied("policy_order", "policy revision must advance by one")
        self._policy = policy

    def authorize(
        self,
        principal: AuthenticatedAgentContextRequest,
        request: RecallRequest,
        *,
        operation: Literal["current_context", "recall", "inspect"],
        filters: RetrievalFiltersV2 | None = None,
        required_evidence_ids: tuple[str, ...] = (),
    ) -> AuthorizedQueryPlanV2:
        required_scope = {
            "current_context": "current.read",
            "recall": "memory.search",
            "inspect": "memory.inspect",
        }[operation]
        self._require_scope(principal, required_scope)
        if request.archive_access != "bounded_memory_only":
            raise RetrievalDenied("raw_archive_denied", "raw archive access is unavailable")
        requested_filters = filters or RetrievalFiltersV2()
        filters = QueryFiltersV2.model_validate(requested_filters.model_dump())
        health = self.writer.health()
        body = {
            "operation": operation,
            "principal_id": principal.principal_id,
            "request": request,
            "filters": filters,
            "required_evidence_ids": required_evidence_ids,
            "policy_revision": self._policy.policy_revision,
            "correction_epoch": health.correction_epoch,
            "deletion_epoch": health.deletion_epoch,
            "journal_frontier": health.journal_frontier,
        }
        digest = stable_hash(body).split(":", 1)[1][:24]
        return AuthorizedQueryPlanV2(
            plan_id=f"locus:query_plan:{digest}",
            policy_decision_id=f"locus:policy_decision:{digest}",
            operation=operation,
            principal_id=principal.principal_id,
            effective_scopes=principal.effective_scopes,
            request=request,
            filters=filters,
            required_evidence_ids=required_evidence_ids,
            excluded_item_ids=self._policy.excluded_item_ids,
            excluded_source_refs=self._policy.excluded_source_refs,
            allowed_authority_classes=self._policy.allowed_authority_classes,
            effective_item_budget=min(
                request.requested_item_budget, self._policy.max_item_budget
            ),
            effective_token_budget=min(
                request.requested_token_budget, self._policy.max_token_budget, 4000
            ),
            policy_revision=self._policy.policy_revision,
            correction_epoch=health.correction_epoch,
            deletion_epoch=health.deletion_epoch,
            journal_frontier=health.journal_frontier,
        )

    def compile(
        self,
        principal: AuthenticatedAgentContextRequest,
        request: RecallRequest,
        *,
        operation: Literal["current_context", "recall", "inspect"],
        filters: RetrievalFiltersV2 | None = None,
        current_context: CurrentContext | None = None,
        required_evidence_ids: tuple[str, ...] = (),
    ) -> CompiledContextPortV2:
        plan = self.authorize(
            principal,
            request,
            operation=operation,
            filters=filters,
            required_evidence_ids=required_evidence_ids,
        )
        try:
            retrieval = self.adapter.execute(plan)
            compiled = self.compiler.compile(
                plan,
                retrieval,
                destination=principal.client_id,
                current_context=current_context,
            )
        except (ValueError, RuntimeError) as error:
            raise RetrievalDenied("retrieval_failed_closed", "governed retrieval failed closed") from error
        self._persist_context(compiled, operation=operation)
        self._bundles[compiled.bundle.bundle_id] = compiled.bundle
        self._receipts[compiled.receipt.context_receipt_id] = compiled.receipt
        self._context_owners[compiled.bundle.bundle_id] = _DeliveryOwner(
            principal_id=principal.principal_id,
            transport_session_ref=principal.transport_session_ref,
            receipt_id=compiled.receipt.context_receipt_id,
        )
        return compiled

    def _event(
        self,
        *,
        event_type: str,
        subject_ids: tuple[str, ...],
        payload: object,
        actor_origin: ActorOrigin = ActorOrigin.SYSTEM,
        actor_role: AuthenticatedRole = AuthenticatedRole.SYSTEM_WORKER,
        authority_class: AuthorityClass = AuthorityClass.OBSERVATION,
    ) -> JournalEvent:
        now: datetime = self._clock()
        health = self.writer.health()
        seq = health.journal_frontier + 1
        return JournalEvent(
            seq=seq,
            event_id=f"locus:journal_event:gate4-{seq:016d}",
            event_type=event_type,
            occurred_at=now,
            recorded_at=now,
            actor_origin=actor_origin,
            actor_role=actor_role,
            subject_ids=subject_ids,
            idempotency_key=f"gate4-{event_type.casefold()}-{seq:016d}",
            authority_class=authority_class,
            payload_ref=f"locus:payload:gate4-{seq:016d}",
            payload_hash=stable_hash(payload),
            correction_epoch=health.correction_epoch,
            deletion_epoch=health.deletion_epoch,
            policy_revision=self._policy.policy_revision,
        )

    def _append_and_refresh(
        self,
        event: JournalEvent,
        payload: dict[str, object],
        *,
        delivery_record: dict[str, object] | None = None,
    ) -> None:
        self.writer.append_event(
            event,
            payload,
            delivery_record=delivery_record,
            outbox_topic="projection_replay",
        )
        self.writer.rebuild_projections()

    def _persist_context(
        self,
        compiled: CompiledContextPortV2,
        *,
        operation: Literal["current_context", "recall", "inspect"],
    ) -> None:
        receipt = compiled.receipt
        payload: dict[str, object] = {
            "record_kind": "context_compiled",
            "requested_operation": operation,
            "receipt": receipt.model_dump(mode="json", exclude_none=True),
        }
        event = self._event(
            event_type="ContextCompiled",
            subject_ids=(compiled.bundle.bundle_id, receipt.context_receipt_id),
            payload=payload,
        )
        self._append_and_refresh(event, payload)

    def prepare_delivery(
        self,
        principal: AuthenticatedAgentContextRequest,
        compiled: CompiledContextPortV2,
        *,
        transport: Literal["native_pull", "native_push", "cli", "mcp_stdio"],
    ) -> PreparedDeliveryV2:
        bundle, receipt = compiled.bundle, compiled.receipt
        now: datetime = self._clock()
        seed = {
            "bundle_id": bundle.bundle_id,
            "receipt_id": receipt.context_receipt_id,
            "transport_session_ref": principal.transport_session_ref,
            "transport": transport,
            "journal_frontier": self.writer.journal_frontier,
        }
        delivery_id = f"locus:delivery:{stable_hash(seed).split(':', 1)[1][:24]}"
        attempt = DeliveryAttempt(
            delivery_id=delivery_id,
            bundle_id=bundle.bundle_id,
            context_receipt_id=receipt.context_receipt_id,
            attempted_at=now,
            transport_session_ref=principal.transport_session_ref,
            delivered_item_ids=tuple(item.item_id for item in receipt.included_items),
            serialized_hash=receipt.serialized_hash,
            policy_revision=receipt.policy_revision,
            correction_epoch=receipt.correction_epoch,
            deletion_epoch=receipt.deletion_epoch,
        )
        payload: dict[str, object] = {
            "record_kind": "delivery_attempted",
            "attempt": attempt.model_dump(mode="json"),
            "transport": transport,
        }
        event = self._event(
            event_type="DeliveryAttempted",
            subject_ids=(delivery_id,),
            payload=payload,
        )
        self._append_and_refresh(
            event,
            payload,
            delivery_record={
                "delivery_id": delivery_id,
                "state": "indeterminate",
                "transport": transport,
            },
        )
        self._attempts[delivery_id] = attempt
        self._delivery_owners[delivery_id] = _DeliveryOwner(
            principal_id=principal.principal_id,
            transport_session_ref=principal.transport_session_ref,
            receipt_id=receipt.context_receipt_id,
        )

        send_allowed = self._revalidate_before_bytes(principal, bundle, receipt)
        if not send_allowed:
            final = self._finalize_delivery(
                delivery_id,
                outcome="not_sent",
                acknowledgement="none",
            )
            return PreparedDeliveryV2(bundle, receipt, attempt, False, final)
        return PreparedDeliveryV2(bundle, receipt, attempt, True, None)

    def _revalidate_before_bytes(
        self,
        principal: AuthenticatedAgentContextRequest,
        bundle: ContextBundle,
        receipt: ContextReceipt,
    ) -> bool:
        health = self.writer.health()
        owner = self._context_owners.get(bundle.bundle_id)
        if any(
            (
                owner is None,
                owner is not None and owner.principal_id != principal.principal_id,
                owner is not None
                and owner.transport_session_ref != principal.transport_session_ref,
                owner is not None and owner.receipt_id != receipt.context_receipt_id,
                stable_hash(bundle) != receipt.serialized_hash,
                self._policy.policy_revision != receipt.policy_revision,
                health.correction_epoch != receipt.correction_epoch,
                health.deletion_epoch != receipt.deletion_epoch,
                receipt.destination != principal.client_id,
                receipt.expires_at <= self._clock(),
                any(self.writer.is_deleted(item.item_id) for item in receipt.included_items),
            )
        ):
            return False
        evidence_ids = tuple(
            item.item_id
            for item in receipt.included_items
            if item.provenance_class == "evidence"
        )
        if evidence_ids:
            try:
                self.writer.evidence_lookup(
                    evidence_ids,
                    expected_deletion_epoch=receipt.deletion_epoch,
                )
            except (ValueError, RuntimeError):
                return False
        return True

    def acknowledge_delivery(
        self,
        principal: AuthenticatedAgentContextRequest,
        *,
        delivery_id: str,
        serialized_hash: str,
    ) -> DeliveryReceipt:
        attempt = self._attempts.get(delivery_id)
        owner = self._delivery_owners.get(delivery_id)
        if attempt is None or owner is None:
            raise RetrievalDenied("delivery_unavailable", "delivery is unavailable")
        if (
            owner.principal_id != principal.principal_id
            or owner.transport_session_ref != principal.transport_session_ref
            or serialized_hash != attempt.serialized_hash
        ):
            raise RetrievalDenied("delivery_mismatch", "delivery acknowledgement mismatch")
        prior = self._delivery_receipts.get(delivery_id)
        if prior is not None:
            if prior.outcome != "successful":
                raise RetrievalDenied("delivery_final", "delivery is already finalized")
            return prior
        return self._finalize_delivery(
            delivery_id,
            outcome="successful",
            acknowledgement="adapter_ack",
        )

    def _finalize_delivery(
        self,
        delivery_id: str,
        *,
        outcome: Literal["successful", "not_sent", "indeterminate"],
        acknowledgement: Literal["adapter_ack", "none"],
    ) -> DeliveryReceipt:
        attempt = self._attempts[delivery_id]
        final = DeliveryReceipt(
            delivery_id=delivery_id,
            finalized_at=self._clock(),
            outcome=outcome,
            acknowledgement=acknowledgement,
            final_serialized_hash=attempt.serialized_hash,
            final_item_ids=attempt.delivered_item_ids,
        )
        payload: dict[str, object] = {
            "record_kind": "delivery_finalized",
            "receipt": final.model_dump(mode="json"),
        }
        event = self._event(
            event_type="DeliveryFinalized",
            subject_ids=(delivery_id,),
            payload=payload,
        )
        self._append_and_refresh(
            event,
            payload,
            delivery_record={"delivery_id": delivery_id, "state": outcome},
        )
        self._delivery_receipts[delivery_id] = final
        return final

    def get_context_receipt(
        self,
        principal: AuthenticatedAgentContextRequest,
        receipt_id: str,
    ) -> ContextReceipt:
        self._require_scope(principal, "memory.inspect")
        receipt = self._receipts.get(receipt_id)
        if receipt is None or receipt.destination != principal.client_id:
            raise RetrievalDenied("receipt_unavailable", "context receipt is unavailable")
        return receipt

    def delivery_state(self, delivery_id: str) -> str:
        final = self._delivery_receipts.get(delivery_id)
        if final is not None:
            return final.outcome
        attempt = self._attempts.get(delivery_id)
        if attempt is not None:
            return "indeterminate"
        try:
            return self._recovered_delivery_states[delivery_id]
        except KeyError as error:
            raise RetrievalDenied(
                "delivery_unavailable", "delivery is unavailable"
            ) from error

    def external_copy_inventory(self) -> ExternalCopyInventoryV2:
        states = dict(self._recovered_delivery_states)
        states.update({delivery_id: "indeterminate" for delivery_id in self._attempts})
        states.update(
            {
                delivery_id: receipt.outcome
                for delivery_id, receipt in self._delivery_receipts.items()
            }
        )
        return ExternalCopyInventoryV2(
            confirmed_delivery_ids=tuple(
                sorted(item for item, state in states.items() if state == "successful")
            ),
            possible_delivery_ids=tuple(
                sorted(item for item, state in states.items() if state == "indeterminate")
            ),
            not_sent_delivery_ids=tuple(
                sorted(item for item, state in states.items() if state == "not_sent")
            ),
        )
