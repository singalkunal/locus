"""Deterministic fake implementation of the v2 AgentSessionAdapter contract."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable, Iterator, Protocol

from locus.contracts.canonical import stable_hash
from locus.contracts.models_v2 import (
    AgentAcknowledgement,
    AgentCapability,
    AgentDestination,
    AgentProposalAcknowledgement,
    AgentSessionEvent,
    AgentSessionRef,
    ContextBundle,
    ContextReceipt,
    DeliveryAttempt,
    DeliveryReceipt,
    DispatchPreview,
    DispatchRequest,
    ExpansionRequest,
)


class AgentSessionDenied(ValueError):
    """Transport-neutral, safe fake-adapter rejection."""


class AgentSessionAdapter(Protocol):
    """Transport-neutral capability surface; implementations declare honest support."""

    def discover(self) -> tuple[AgentDestination, ...]: ...

    def connect(self, destination_id: str) -> None: ...

    def start_session(self, workspace_ref: str) -> AgentSessionRef: ...

    def resume_session(
        self, session_ref: str, workspace_ref: str
    ) -> AgentSessionRef: ...

    def select_workspace(self, workspace_ref: str) -> AgentSessionRef: ...

    def preview_dispatch(
        self, bundle: ContextBundle, receipt: ContextReceipt
    ) -> DispatchPreview: ...

    def dispatch(
        self,
        request: DispatchRequest,
        *,
        current_policy_revision: int,
        current_correction_epoch: int,
        current_deletion_epoch: int,
    ) -> tuple[str | None, DeliveryAttempt, DeliveryReceipt | None]: ...

    def stream(self, turn_ref: str) -> Iterator[AgentSessionEvent]: ...

    def cancel(self, turn_ref: str) -> AgentSessionEvent: ...

    def request_bounded_expansion(
        self,
        turn_ref: str,
        request: ExpansionRequest,
        expanded_bundle: ContextBundle,
        expanded_receipt: ContextReceipt,
    ) -> tuple[AgentSessionEvent, AgentSessionEvent]: ...

    def acknowledge(
        self, acknowledgement: AgentAcknowledgement
    ) -> tuple[AgentSessionEvent, DeliveryReceipt]: ...

    def acknowledge_proposal(
        self, acknowledgement: AgentProposalAcknowledgement
    ) -> AgentSessionEvent: ...

    def disconnect(self) -> AgentSessionEvent: ...


class FakeAgentSessionAdapter:
    """One-turn conformance adapter with only explicitly declared capabilities."""

    def __init__(
        self,
        clock: Callable[[], datetime],
        *,
        capabilities: tuple[AgentCapability, ...] | None = None,
    ) -> None:
        self._clock = clock
        self._capabilities = capabilities or tuple(AgentCapability)
        self._destination = AgentDestination(
            destination_id="locus:agent_destination:fake-v2",
            label="Deterministic fake agent",
            adapter_version="fixture-v2",
            capabilities=self._capabilities,
        )
        self._session: AgentSessionRef | None = None
        self._previews: dict[str, DispatchPreview] = {}
        self._consumed_previews: set[str] = set()
        self._turns: dict[str, dict[str, object]] = {}
        self._attempts: dict[str, DeliveryAttempt] = {}
        self._events: list[AgentSessionEvent] = []
        self._serials: dict[str, int] = {}

    def _id(self, kind: str) -> str:
        self._serials[kind] = self._serials.get(kind, 0) + 1
        return f"locus:{kind}:v2-{self._serials[kind]:03d}"

    def _require(self, capability: AgentCapability) -> None:
        if capability not in self._capabilities:
            raise AgentSessionDenied(f"unsupported agent-session capability: {capability}")

    def _event(self, event_type: str, **updates: object) -> AgentSessionEvent:
        event = AgentSessionEvent(
            event_id=self._id("agent_session_event"),
            event_type=event_type,
            occurred_at=self._clock(),
            destination_id=self._destination.destination_id,
            **updates,
        )
        self._events.append(event)
        return event

    @property
    def events(self) -> tuple[AgentSessionEvent, ...]:
        return tuple(self._events)

    def discover(self) -> tuple[AgentDestination, ...]:
        self._require(AgentCapability.DISCOVER)
        self._event("discovered")
        return (self._destination,)

    def connect(self, destination_id: str) -> None:
        self._require(AgentCapability.CONNECT)
        if destination_id != self._destination.destination_id:
            raise AgentSessionDenied("unknown agent destination")
        self._event("connected")

    def start_session(self, workspace_ref: str) -> AgentSessionRef:
        self._require(AgentCapability.START_SESSION)
        self._session = AgentSessionRef(
            session_ref=self._id("agent_session"),
            destination_id=self._destination.destination_id,
            workspace_ref=workspace_ref,
            state="active",
        )
        self._event(
            "session_started",
            session_ref=self._session.session_ref,
            workspace_ref=workspace_ref,
        )
        return self._session

    def resume_session(self, session_ref: str, workspace_ref: str) -> AgentSessionRef:
        self._require(AgentCapability.RESUME_SESSION)
        self._session = AgentSessionRef(
            session_ref=session_ref,
            destination_id=self._destination.destination_id,
            workspace_ref=workspace_ref,
            state="active",
        )
        self._event(
            "session_resumed",
            session_ref=session_ref,
            workspace_ref=workspace_ref,
        )
        return self._session

    def select_workspace(self, workspace_ref: str) -> AgentSessionRef:
        self._require(AgentCapability.SELECT_WORKSPACE)
        if self._session is None:
            raise AgentSessionDenied("agent session is not active")
        self._session = self._session.model_copy(update={"workspace_ref": workspace_ref})
        self._event(
            "workspace_selected",
            session_ref=self._session.session_ref,
            workspace_ref=workspace_ref,
        )
        return self._session

    def preview_dispatch(
        self, bundle: ContextBundle, receipt: ContextReceipt
    ) -> DispatchPreview:
        self._require(AgentCapability.DISPATCH)
        if self._session is None:
            raise AgentSessionDenied("agent session is not active")
        if stable_hash(bundle) != receipt.serialized_hash:
            raise AgentSessionDenied("bundle and receipt hash mismatch")
        now = self._clock()
        body = {
            "preview_id": self._id("dispatch_preview"),
            "destination_id": self._destination.destination_id,
            "session_ref": self._session.session_ref,
            "workspace_ref": self._session.workspace_ref,
            "bundle_id": bundle.bundle_id,
            "context_receipt_id": receipt.context_receipt_id,
            "serialized_hash": receipt.serialized_hash,
            "policy_revision": receipt.policy_revision,
            "correction_epoch": receipt.correction_epoch,
            "deletion_epoch": receipt.deletion_epoch,
            "created_at": now,
            "expires_at": now + timedelta(minutes=2),
        }
        preview = DispatchPreview(**body, preview_hash=stable_hash(body))
        self._previews[preview.preview_id] = preview
        return preview

    def dispatch(
        self,
        request: DispatchRequest,
        *,
        current_policy_revision: int,
        current_correction_epoch: int,
        current_deletion_epoch: int,
    ) -> tuple[str | None, DeliveryAttempt, DeliveryReceipt | None]:
        self._require(AgentCapability.DISPATCH)
        if self._session is None:
            raise AgentSessionDenied("agent session is not active")
        preview = self._previews.get(request.preview_id)
        if preview is None or preview.preview_hash != request.preview_hash:
            raise AgentSessionDenied("dispatch requires the exact preview hash")
        if preview.preview_id in self._consumed_previews:
            raise AgentSessionDenied("dispatch preview is already consumed")
        if self._clock() >= preview.expires_at:
            raise AgentSessionDenied("dispatch preview expired")
        if (
            request.destination_id != preview.destination_id
            or request.session_ref != preview.session_ref
            or request.workspace_ref != preview.workspace_ref
            or self._session.workspace_ref != preview.workspace_ref
        ):
            raise AgentSessionDenied("destination/session/workspace changed after preview")
        if request.bundle.bundle_id != preview.bundle_id:
            raise AgentSessionDenied("dispatch bundle changed after preview")
        if request.context_receipt.context_receipt_id != preview.context_receipt_id:
            raise AgentSessionDenied("dispatch receipt changed after preview")
        if stable_hash(request.bundle) != preview.serialized_hash:
            raise AgentSessionDenied("dispatch serialized hash changed after preview")
        attempt = DeliveryAttempt(
            delivery_id=self._id("delivery"),
            bundle_id=request.bundle.bundle_id,
            context_receipt_id=request.context_receipt.context_receipt_id,
            attempted_at=self._clock(),
            transport_session_ref=request.session_ref,
            delivered_item_ids=tuple(
                item.item_id for item in request.context_receipt.included_items
            ),
            serialized_hash=preview.serialized_hash,
            policy_revision=preview.policy_revision,
            correction_epoch=preview.correction_epoch,
            deletion_epoch=preview.deletion_epoch,
        )
        self._consumed_previews.add(preview.preview_id)
        if (
            current_policy_revision != preview.policy_revision
            or current_correction_epoch != preview.correction_epoch
            or current_deletion_epoch != preview.deletion_epoch
        ):
            not_sent = DeliveryReceipt(
                delivery_id=attempt.delivery_id,
                finalized_at=self._clock(),
                outcome="not_sent",
                acknowledgement="none",
                final_serialized_hash=attempt.serialized_hash,
                final_item_ids=(),
            )
            return None, attempt, not_sent
        turn_ref = self._id("turn")
        self._attempts[turn_ref] = attempt
        self._turns[turn_ref] = {
            "state": "active",
            "bundle": request.bundle,
            "receipt": request.context_receipt,
            "hashes": [preview.serialized_hash],
        }
        self._event(
            "turn_started",
            session_ref=request.session_ref,
            workspace_ref=request.workspace_ref,
            turn_ref=turn_ref,
            bundle_id=request.bundle.bundle_id,
            context_receipt_id=request.context_receipt.context_receipt_id,
            serialized_hash=preview.serialized_hash,
        )
        return turn_ref, attempt, None

    def stream(self, turn_ref: str) -> Iterator[AgentSessionEvent]:
        self._require(AgentCapability.STREAM)
        turn = self._turns.get(turn_ref)
        if turn is None:
            raise AgentSessionDenied("unknown turn")
        if turn["state"] == "cancelled":
            raise AgentSessionDenied("cancelled turn cannot stream")
        bundle = turn["bundle"]
        assert isinstance(bundle, ContextBundle)
        yield self._event(
            "answer_delta",
            session_ref=self._session.session_ref if self._session else None,
            workspace_ref=self._session.workspace_ref if self._session else None,
            turn_ref=turn_ref,
            bundle_id=bundle.bundle_id,
            content="Deterministic bounded answer.",
            author_origin="agent",
            authority_class="agent_report",
        )
        yield self._event(
            "status",
            session_ref=self._session.session_ref if self._session else None,
            workspace_ref=self._session.workspace_ref if self._session else None,
            turn_ref=turn_ref,
            content="completed",
        )

    def cancel(self, turn_ref: str) -> AgentSessionEvent:
        self._require(AgentCapability.CANCEL)
        turn = self._turns.get(turn_ref)
        if turn is None:
            raise AgentSessionDenied("unknown turn")
        turn["state"] = "cancelled"
        return self._event(
            "cancelled",
            session_ref=self._session.session_ref if self._session else None,
            workspace_ref=self._session.workspace_ref if self._session else None,
            turn_ref=turn_ref,
            outcome="cancelled",
        )

    def request_bounded_expansion(
        self,
        turn_ref: str,
        request: ExpansionRequest,
        expanded_bundle: ContextBundle,
        expanded_receipt: ContextReceipt,
    ) -> tuple[AgentSessionEvent, AgentSessionEvent]:
        self._require(AgentCapability.REQUEST_BOUNDED_EXPANSION)
        turn = self._turns.get(turn_ref)
        if turn is None:
            raise AgentSessionDenied("unknown turn")
        original = turn["bundle"]
        assert isinstance(original, ContextBundle)
        if request.additional_token_budget + original.effective_token_budget > 8000:
            raise AgentSessionDenied("expansion exceeds the 8,000-token hard ceiling")
        if expanded_bundle.effective_token_budget > 8000:
            raise AgentSessionDenied("expanded bundle exceeds the hard ceiling")
        if stable_hash(expanded_bundle) != expanded_receipt.serialized_hash:
            raise AgentSessionDenied("expanded bundle and receipt hash mismatch")
        requested = self._event(
            "expansion_requested",
            session_ref=self._session.session_ref if self._session else None,
            workspace_ref=self._session.workspace_ref if self._session else None,
            turn_ref=turn_ref,
            content=request.reason,
        )
        dispatched = self._event(
            "expansion_dispatched",
            session_ref=self._session.session_ref if self._session else None,
            workspace_ref=self._session.workspace_ref if self._session else None,
            turn_ref=turn_ref,
            bundle_id=expanded_bundle.bundle_id,
            context_receipt_id=expanded_receipt.context_receipt_id,
            serialized_hash=expanded_receipt.serialized_hash,
        )
        hashes = turn["hashes"]
        assert isinstance(hashes, list)
        hashes.append(expanded_receipt.serialized_hash)
        return requested, dispatched

    def acknowledge(
        self, acknowledgement: AgentAcknowledgement
    ) -> tuple[AgentSessionEvent, DeliveryReceipt]:
        self._require(AgentCapability.ACKNOWLEDGE_RECEIPT)
        turn = self._turns.get(acknowledgement.turn_ref)
        attempt = self._attempts.get(acknowledgement.turn_ref)
        if turn is None or attempt is None:
            raise AgentSessionDenied("unknown turn acknowledgement")
        hashes = turn["hashes"]
        assert isinstance(hashes, list)
        if acknowledgement.serialized_hash not in hashes:
            raise AgentSessionDenied("acknowledgement hash was not dispatched")
        event = self._event(
            "receipt_acknowledged",
            session_ref=self._session.session_ref if self._session else None,
            workspace_ref=self._session.workspace_ref if self._session else None,
            turn_ref=acknowledgement.turn_ref,
            serialized_hash=acknowledgement.serialized_hash,
            outcome=acknowledgement.outcome,
        )
        receipt = DeliveryReceipt(
            delivery_id=attempt.delivery_id,
            finalized_at=self._clock(),
            outcome="successful" if acknowledgement.outcome == "accepted" else "not_sent",
            acknowledgement="adapter_ack",
            final_serialized_hash=acknowledgement.serialized_hash,
            final_item_ids=attempt.delivered_item_ids,
        )
        return event, receipt

    def acknowledge_proposal(
        self, acknowledgement: AgentProposalAcknowledgement
    ) -> AgentSessionEvent:
        self._require(AgentCapability.ACKNOWLEDGE_PROPOSAL)
        if acknowledgement.turn_ref not in self._turns:
            raise AgentSessionDenied("unknown turn proposal acknowledgement")
        return self._event(
            "proposal_acknowledged",
            session_ref=self._session.session_ref if self._session else None,
            workspace_ref=self._session.workspace_ref if self._session else None,
            turn_ref=acknowledgement.turn_ref,
            content=acknowledgement.proposal_id,
            outcome=acknowledgement.outcome,
        )

    def disconnect(self) -> AgentSessionEvent:
        self._require(AgentCapability.DISCONNECT)
        session = self._session
        if session is not None:
            self._session = session.model_copy(update={"state": "disconnected"})
        return self._event(
            "disconnected",
            session_ref=session.session_ref if session else None,
            workspace_ref=session.workspace_ref if session else None,
        )
