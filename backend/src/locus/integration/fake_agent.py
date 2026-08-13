"""Transport-neutral deterministic fake AgentSessionAdapter for Gate 5."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal, Protocol

from pydantic import Field

from locus.contracts.canonical import stable_hash
from locus.contracts.models_v2 import (
    AgentAcknowledgement,
    AgentCapability,
    AgentDestination,
    AgentSessionEvent,
    AgentSessionRef,
    DispatchRequest,
    ExpansionRequest,
    Hash,
    OwnedId,
    StrictModelV2,
)


class ExactReceiptAcknowledgementV2(StrictModelV2):
    session_ref: OwnedId
    context_receipt_id: OwnedId
    turn_ref: OwnedId
    serialized_hash: Hash
    outcome: Literal["accepted"] = "accepted"


class FakeTurnResultV2(StrictModelV2):
    events: tuple[AgentSessionEvent, ...] = Field(max_length=16)
    acknowledgement: ExactReceiptAcknowledgementV2 | None = None
    expansion_request: ExpansionRequest | None = None
    bytes_written: int = Field(ge=0, le=16_384)
    cancelled: bool


class AgentSessionAdapterPort(Protocol):
    @property
    def destination(self) -> AgentDestination: ...

    @property
    def session(self) -> AgentSessionRef: ...

    def dispatch(
        self,
        request: DispatchRequest,
        *,
        mode: Literal["initial", "expansion", "cancel"],
    ) -> FakeTurnResultV2: ...

    def cancel(self, *, turn_ref: str, common: dict[str, object]) -> AgentSessionEvent: ...

    def request_bounded_expansion(self) -> ExpansionRequest: ...

    def acknowledge_receipt(
        self, request: DispatchRequest, *, turn_ref: str
    ) -> ExactReceiptAcknowledgementV2: ...


class DeterministicFakeAgentSessionAdapter:
    """One synthetic turn; never opens a client, network, prompt file, or memory."""

    def __init__(self, clock) -> None:
        self._clock = clock
        self._destination = AgentDestination(
            destination_id="locus:agent_destination:gate5-fake-codex",
            label="Codex deterministic fake (not connected)",
            adapter_version="gate5-fake-v2",
            capabilities=tuple(AgentCapability),
        )
        self._session = AgentSessionRef(
            session_ref="locus:agent_session:gate5-fake",
            destination_id=self._destination.destination_id,
            workspace_ref="locus:workspace:gate5-synthetic",
            state="active",
        )
        self._dispatch_serial = 0

    @property
    def destination(self) -> AgentDestination:
        return self._destination

    @property
    def session(self) -> AgentSessionRef:
        return self._session

    def _event(self, ordinal: int, event_type: str, **changes: object) -> AgentSessionEvent:
        return AgentSessionEvent(
            event_id=(
                f"locus:agent_event:gate5-{self._dispatch_serial:03d}-"
                f"{ordinal:03d}-{event_type}"
            ),
            event_type=event_type,
            occurred_at=self._clock() + timedelta(milliseconds=ordinal),
            destination_id=self.destination.destination_id,
            session_ref=self.session.session_ref,
            workspace_ref=self.session.workspace_ref,
            **changes,
        )

    def cancel(self, *, turn_ref: str, common: dict[str, object]) -> AgentSessionEvent:
        if turn_ref != common.get("turn_ref"):
            raise ValueError("fake cancel turn mismatch")
        return self._event(7, "cancelled", **common, outcome="cancelled")

    def request_bounded_expansion(self) -> ExpansionRequest:
        return ExpansionRequest(
            request_id="locus:expansion_request:gate5-001",
            additional_token_budget=512,
            requested_memory_ids=("locus:memory:gate5-conflict-a",),
            reason="Inspect the cited disputed history without widening scope.",
        )

    def acknowledge_receipt(
        self, request: DispatchRequest, *, turn_ref: str
    ) -> ExactReceiptAcknowledgementV2:
        return ExactReceiptAcknowledgementV2(
            session_ref=self.session.session_ref,
            context_receipt_id=request.context_receipt.context_receipt_id,
            turn_ref=turn_ref,
            serialized_hash=request.context_receipt.serialized_hash,
        )

    def dispatch(
        self,
        request: DispatchRequest,
        *,
        mode: Literal["initial", "expansion", "cancel"],
    ) -> FakeTurnResultV2:
        if (
            request.destination_id != self.destination.destination_id
            or request.session_ref != self.session.session_ref
            or request.workspace_ref != self.session.workspace_ref
            or request.bundle.bundle_id != request.context_receipt.bundle_id
            or stable_hash(request.bundle) != request.context_receipt.serialized_hash
        ):
            raise ValueError("fake dispatch does not match the approved target and bundle")
        self._dispatch_serial += 1
        turn_ref = f"locus:agent_turn:gate5-{mode}"
        common = {
            "turn_ref": turn_ref,
            "bundle_id": request.bundle.bundle_id,
            "context_receipt_id": request.context_receipt.context_receipt_id,
            "serialized_hash": request.context_receipt.serialized_hash,
        }
        if mode == "initial":
            events = [
                self._event(1, "discovered"),
                self._event(2, "connected"),
                self._event(3, "session_started"),
                self._event(4, "workspace_selected"),
                self._event(5, "turn_started", **common),
            ]
        elif mode == "expansion":
            events = [
                self._event(1, "expansion_dispatched", **common),
                self._event(2, "turn_started", **common),
            ]
        else:
            events = [self._event(1, "turn_started", **common)]
        chunks = (
            ("Grounded synthetic response: ", False),
            ("bounded context received.", True),
        )
        if mode == "cancel":
            text = chunks[0][0]
            events.append(
                self._event(
                    6,
                    "answer_delta",
                    **common,
                    content=text,
                    author_origin="agent",
                    authority_class="agent_report",
                )
            )
            events.append(self.cancel(turn_ref=turn_ref, common=common))
            return FakeTurnResultV2(
                events=tuple(events),
                bytes_written=len(text.encode("utf-8")),
                cancelled=True,
            )

        start = 6 if mode == "initial" else 3
        for index, (text, _) in enumerate(chunks, start=start):
            events.append(
                self._event(
                    index,
                    "answer_delta",
                    **common,
                    content=text,
                    author_origin="agent",
                    authority_class="agent_report",
                )
            )
        events.append(
            self._event(
                start + len(chunks),
                "proposal",
                **common,
                content="Synthetic proposal only; no write performed.",
                author_origin="agent",
                authority_class="agent_report",
            )
        )
        expansion = None
        if mode == "initial":
            expansion = self.request_bounded_expansion()
            events.append(self._event(start + len(chunks) + 1, "expansion_requested", **common))
        acknowledgement = self.acknowledge_receipt(request, turn_ref=turn_ref)
        AgentAcknowledgement(
            turn_ref=turn_ref,
            serialized_hash=acknowledgement.serialized_hash,
            outcome="accepted",
        )
        events.append(
            self._event(start + len(chunks) + 2, "receipt_acknowledged", **common, outcome="accepted")
        )
        return FakeTurnResultV2(
            events=tuple(events),
            acknowledgement=acknowledgement,
            expansion_request=expansion,
            bytes_written=sum(len(item[0].encode("utf-8")) for item in chunks),
            cancelled=False,
        )
