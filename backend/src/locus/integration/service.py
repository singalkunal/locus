"""Deterministic Gate 5 vertical-slice orchestration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from locus.contracts.canonical import stable_hash
from locus.contracts.models_v2 import (
    CurrentContext,
    DispatchPreview,
    DispatchRequest,
    MemoryPromotion,
    MemoryRelation,
    OperationV2,
    RecallRequest,
    WireAgentContextRequest,
)
from locus.control_plane import RetrievalFiltersV2
from locus.data_plane.correctness import RecoveryCoordinator

from .admission import Gate5AdmissionGovernance
from .models import DisclosureDTO, NativeGate5RequestV2, NativeGate5ResponseV2, NativeIngressV2
from .runtime import DeterministicGate5Clock, Gate5Runtime


@dataclass(frozen=True)
class _PendingDispatch:
    preview: DispatchPreview
    compiled: Any
    mode: Literal["initial", "expansion", "cancel"]


class Gate5E2EService:
    """Stateful bounded service behind the local JSONL transport."""

    def __init__(self, root: Path, *, clock_start: datetime) -> None:
        self.root = root
        self.base = clock_start
        self.clock = DeterministicGate5Clock(clock_start + timedelta(hours=6))
        self.runtime = Gate5Runtime.open(root, self.clock)
        self.admission = Gate5AdmissionGovernance(self.runtime)
        self._ingress: NativeIngressV2 | None = None
        self._seed: dict[str, object] | None = None
        self._pending: dict[str, _PendingDispatch] = {}
        self._successful_deliveries: list[str] = []
        self._cancelled_delivery: str | None = None
        self._not_sent_delivery: str | None = None
        self._initial_memory_ids: tuple[str, ...] = ()
        self._model_free_recall = {"exact_hits": 0, "fts_hits": 0}
        self._closed = False

    def close(self) -> None:
        if not self._closed:
            self.runtime.close()
            self._closed = True

    def _principal(self, binding: str, operation: OperationV2):
        return self.runtime.identities.authenticate(
            binding,
            WireAgentContextRequest(
                operation=operation,
                request_id=f"locus:request:gate5-{operation}-{self.runtime.writer.journal_frontier + 1}",
                payload={},
            ),
        )

    def _destination_principal(self, operation: OperationV2 = OperationV2.CURRENT_CONTEXT):
        return self._principal("gate5-native-destination-binding", operation)

    def _confirmation_principal(self, operation: OperationV2):
        return self._principal("gate5-native-confirmation-binding", operation)

    def _preview(self, compiled: Any, *, mode: Literal["initial", "expansion", "cancel"]):
        destination = self.runtime.fake_agent.destination
        session = self.runtime.fake_agent.session
        now = self.clock()
        body = {
            "preview_id": f"locus:dispatch_preview:gate5-{mode}",
            "destination_id": destination.destination_id,
            "session_ref": session.session_ref,
            "workspace_ref": session.workspace_ref,
            "bundle_id": compiled.bundle.bundle_id,
            "context_receipt_id": compiled.receipt.context_receipt_id,
            "serialized_hash": compiled.receipt.serialized_hash,
            "policy_revision": compiled.receipt.policy_revision,
            "correction_epoch": compiled.receipt.correction_epoch,
            "deletion_epoch": compiled.receipt.deletion_epoch,
            "created_at": now,
            "expires_at": now + timedelta(minutes=2),
        }
        preview = DispatchPreview(**body, preview_hash=stable_hash(body))
        self._pending[preview.preview_id] = _PendingDispatch(preview, compiled, mode)
        return preview

    def _disclosure(self, pending: _PendingDispatch) -> DisclosureDTO:
        bundle = pending.compiled.bundle
        receipt = pending.compiled.receipt
        current_ids = bundle.current_context.referent_ids if bundle.current_context else ()
        memory_ids = tuple(item.memory_id for item in bundle.memories)
        evidence_ids = tuple(item.evidence_id for item in bundle.evidence)
        labels = tuple(
            [*(f"Current referent {index + 1}" for index in range(len(current_ids)))]
            + [f"Memory ({item.status})" for item in bundle.memories]
            + [f"Cited evidence {index + 1}" for index in range(len(evidence_ids))]
        )
        return DisclosureDTO(
            preview_id=pending.preview.preview_id,
            preview_hash=pending.preview.preview_hash,
            destination_id=pending.preview.destination_id,
            destination_label=self.runtime.fake_agent.destination.label,
            session_ref=pending.preview.session_ref,
            workspace_ref=pending.preview.workspace_ref,
            action_preview="Send one immutable bounded context turn; perform no write",
            bundle_id=bundle.bundle_id,
            context_receipt_id=receipt.context_receipt_id,
            serialized_hash=receipt.serialized_hash,
            compiled_at=receipt.compiled_at,
            token_count=bundle.token_count,
            current_item_ids=current_ids,
            memory_item_ids=memory_ids,
            evidence_item_ids=evidence_ids,
            included_labels=labels,
            omissions=bundle.omissions,
            confirmed=False,
        )

    def _current_context(self) -> CurrentContext:
        if self._ingress is None:
            raise ValueError("native ingress has not been prepared")
        return CurrentContext(
            interaction_id=self._ingress.interaction_id,
            referent_ids=tuple(item.observation_id for item in self._ingress.referents),
            evidence_refs=tuple(item.evidence_id for item in self._ingress.referents),
            instruction=self._ingress.instruction,
            token_count=1,
        )

    def _compile_current(self, query: str) -> Any:
        current = self._current_context()
        return self.runtime.governance.compile(
            self._destination_principal(),
            RecallRequest(
                query=query,
                purpose="agent_task",
                requested_item_budget=6,
                requested_token_budget=4000,
            ),
            operation="current_context",
            current_context=current,
            required_evidence_ids=current.evidence_refs,
        )

    def _prepare(self, request: NativeGate5RequestV2) -> dict[str, object]:
        if self._ingress is not None or self.runtime.writer.journal_frontier != 0:
            raise ValueError("Gate 5 ingress was already prepared")
        ingress = NativeIngressV2.model_validate(request.payload.get("ingress"))
        self._ingress = ingress
        self._seed = self.admission.admit_and_seed(ingress)
        exact_hits = len(
            self.runtime.writer.exact_lookup(
                item_id=ingress.checkpoint.evidence_id,
                limit=100,
            )
        )
        fts_hits = len(self.runtime.writer.fts_lookup("rate limit", limit=50))
        if exact_hits < 1 or fts_hits < 1:
            raise ValueError("admitted native evidence is not model-free recallable")
        self._model_free_recall = {"exact_hits": exact_hits, "fts_hits": fts_hits}
        compiled = self._compile_current("rate-limit disputed batch window")
        self._initial_memory_ids = tuple(item.memory_id for item in compiled.bundle.memories)
        pending = self._pending[self._preview(compiled, mode="initial").preview_id]
        return {
            "admitted_evidence_ids": self._seed["evidence_ids"],
            "two_applications": tuple(item.application_bundle_id for item in ingress.referents),
            "disclosure": self._disclosure(pending).model_dump(mode="json"),
        }

    @staticmethod
    def _require_confirmation(payload: dict[str, Any], pending: _PendingDispatch) -> None:
        expected = pending.preview
        if payload.get("confirmed") is not True or any(
            (
                payload.get("preview_id") != expected.preview_id,
                payload.get("preview_hash") != expected.preview_hash,
                payload.get("destination_id") != expected.destination_id,
                payload.get("session_ref") != expected.session_ref,
                payload.get("workspace_ref") != expected.workspace_ref,
            )
        ):
            raise ValueError("explicit confirmation does not match the immutable preview")

    def _dispatch(self, request: NativeGate5RequestV2, *, expected_mode: str) -> dict[str, object]:
        preview_id = request.payload.get("preview_id")
        pending = self._pending.get(str(preview_id))
        if pending is None or pending.mode != expected_mode:
            raise ValueError("dispatch preview is unavailable")
        self._require_confirmation(request.payload, pending)
        principal = self._destination_principal()
        prepared = self.runtime.governance.prepare_delivery(
            principal,
            pending.compiled,
            transport="native_push",
        )
        if not prepared.send_allowed:
            raise ValueError("approved dispatch failed pre-byte revalidation")
        dispatch = DispatchRequest(
            preview_id=pending.preview.preview_id,
            preview_hash=pending.preview.preview_hash,
            destination_id=pending.preview.destination_id,
            session_ref=pending.preview.session_ref,
            workspace_ref=pending.preview.workspace_ref,
            bundle=prepared.bundle,
            context_receipt=prepared.receipt,
        )
        result = self.runtime.fake_agent.dispatch(dispatch, mode=pending.mode)
        del self._pending[pending.preview.preview_id]

        if pending.mode == "cancel":
            if not result.cancelled or result.acknowledgement is not None:
                raise ValueError("cancelled fake turn acknowledged an incomplete delivery")
            if result.events[-1].event_type != "cancelled":
                raise ValueError("fake cancel did not stop ordered streaming")
            self._cancelled_delivery = prepared.attempt.delivery_id
        else:
            ack = result.acknowledgement
            if ack is None or any(
                (
                    ack.session_ref != pending.preview.session_ref,
                    ack.context_receipt_id != pending.preview.context_receipt_id,
                    ack.serialized_hash != pending.preview.serialized_hash,
                )
            ):
                raise ValueError("fake receipt acknowledgement does not exactly match")
            receipt = self.runtime.governance.acknowledge_delivery(
                principal,
                delivery_id=prepared.attempt.delivery_id,
                serialized_hash=ack.serialized_hash,
            )
            if receipt.outcome != "successful":
                raise ValueError("exact fake acknowledgement was not finalized")
            self._successful_deliveries.append(prepared.attempt.delivery_id)

        payload: dict[str, object] = {
            "delivery_id": prepared.attempt.delivery_id,
            "delivery_state": self.runtime.governance.delivery_state(prepared.attempt.delivery_id),
            "bundle_id": prepared.bundle.bundle_id,
            "serialized_hash": prepared.receipt.serialized_hash,
            "event_types": tuple(item.event_type for item in result.events),
            "stream_chunks": tuple(
                item.content for item in result.events if item.event_type == "answer_delta"
            ),
            "bytes_written": result.bytes_written,
        }
        if result.expansion_request is not None:
            expansion = result.expansion_request
            compiled = self.runtime.governance.compile(
                principal,
                RecallRequest(
                    query=" ".join(expansion.requested_memory_ids),
                    purpose="agent_task",
                    requested_item_budget=len(expansion.requested_memory_ids),
                    requested_token_budget=expansion.additional_token_budget,
                ),
                operation="recall",
                filters=RetrievalFiltersV2(item_ids=expansion.requested_memory_ids),
            )
            expansion_pending = self._pending[
                self._preview(compiled, mode="expansion").preview_id
            ]
            payload["expansion_disclosure"] = self._disclosure(
                expansion_pending
            ).model_dump(mode="json")
        return payload

    def _prepare_cancel(self) -> dict[str, object]:
        compiled = self._compile_current("cancel the bounded synthetic turn")
        pending = self._pending[self._preview(compiled, mode="cancel").preview_id]
        return {"disclosure": self._disclosure(pending).model_dump(mode="json")}

    def _correct(self) -> tuple[str, tuple[str, ...]]:
        if self._ingress is None:
            raise ValueError("native ingress has not been prepared")
        self.clock.set(self.base + timedelta(hours=7))
        target = "locus:memory:gate5-rate-limit-original"
        evidence_id = self._ingress.checkpoint.evidence_id
        replacement = MemoryPromotion(
            memory_id="locus:memory:gate5-rate-limit-corrected",
            exact_statement="The rate-limit retry uses bounded jitter rather than a fixed window.",
            kind="decision",
            evidence_refs=(evidence_id,),
            episode_refs=("locus:episode:gate5-historical",),
            candidate_id="locus:candidate:gate5-rate-limit-corrected",
            assertion_origin="user",
            authority_class="user_statement",
            grounding_state="entailed",
            valid_time_basis="user_explicit",
            valid_from=self.base - timedelta(days=2),
            promotion_basis="explicit_save",
            promoted_at=self.clock(),
            actor_origin="user",
            actor_role="confirmation_principal",
            actor_principal_id="locus:principal:gate5-confirmation",
            idempotency_key="gate5-rate-limit-correction",
        )
        relation = MemoryRelation(
            relation_id="locus:relation:gate5-rate-limit-supersedes",
            from_type="memory",
            from_id=replacement.memory_id,
            to_type="memory",
            to_id=target,
            relation_type="supersedes",
            origin="explicit_user",
            evidence_refs=(evidence_id,),
            confidence_basis=("user_confirmation",),
            valid_time_basis="unknown",
            recorded_from=self.clock(),
            status="current",
        )
        ordinary = self._destination_principal(OperationV2.PROPOSE_CORRECTION)
        confirmation = self._confirmation_principal(OperationV2.ISSUE_GRANT)
        preview = self.runtime.correctness.propose_correction(
            ordinary,
            target_memory_id=target,
            replacement=replacement,
            relation=relation,
            visible_target="Rate-limit decision",
            visible_effect="Append a cited successor and supersession relation",
        )
        grant = self.runtime.correctness.authority.issue_grant(
            confirmation,
            proposal_id=preview.proposal_id,
            proposal_hash=preview.proposal_hash,
        )
        self.runtime.correctness.commit_correction(
            confirmation,
            proposal_id=preview.proposal_id,
            proposal_hash=preview.proposal_hash,
            grant=grant,
        )
        later = self.runtime.governance.compile(
            ordinary,
            RecallRequest(
                query="rate-limit retry",
                purpose="resume_work",
                requested_item_budget=6,
                requested_token_budget=4000,
            ),
            operation="recall",
        )
        ids = tuple(item.memory_id for item in later.bundle.memories)
        if replacement.memory_id not in ids or ids == self._initial_memory_ids:
            raise ValueError("correction did not change later governed recall")
        return later.receipt.serialized_hash, ids

    def _delete_and_recover(self) -> dict[str, object]:
        if self._ingress is None:
            raise ValueError("native ingress has not been prepared")
        disputed = tuple(
            item.memory_id
            for item in self.runtime.correctness.memory_views()
            if item.status == "disputed"
        )
        expected_disputed = {
            "locus:memory:gate5-conflict-a",
            "locus:memory:gate5-conflict-b",
        }
        if set(disputed) != expected_disputed:
            raise ValueError("unresolved contradiction did not remain disputed")

        race_compiled = self._compile_current("rate-limit deletion race")
        self.clock.set(self.base + timedelta(hours=8))
        targets = tuple(
            item.evidence_id
            for item in (self._ingress.checkpoint, *self._ingress.referents)
        )
        ordinary = self._destination_principal(OperationV2.PROPOSE_DELETE)
        confirmation = self._confirmation_principal(OperationV2.ISSUE_GRANT)
        preview = self.runtime.correctness.propose_deletion(
            ordinary,
            target_ids=targets,
            visible_target="Three synthetic Gate 5 evidence records",
            visible_effect="Delete evidence and every unsupported descendant",
        )
        grant = self.runtime.correctness.authority.issue_grant(
            confirmation,
            proposal_id=preview.proposal_id,
            proposal_hash=preview.proposal_hash,
        )
        deletion = self.runtime.correctness.commit_deletion(
            confirmation,
            proposal_id=preview.proposal_id,
            proposal_hash=preview.proposal_hash,
            grant=grant,
        )

        raced = self.runtime.governance.prepare_delivery(
            self._destination_principal(),
            race_compiled,
            transport="native_push",
        )
        if raced.send_allowed or raced.final_receipt is None or raced.final_receipt.outcome != "not_sent":
            raise ValueError("deletion race wrote a client byte")
        self._not_sent_delivery = raced.attempt.delivery_id
        before = self.runtime.governance.external_copy_inventory()
        self.runtime.close()
        self._closed = True

        self.clock.set(self.base + timedelta(hours=9))
        self.runtime = Gate5Runtime.open(self.root, self.clock)
        self._closed = False
        recovered = RecoveryCoordinator().rebuild(self.runtime.writer)
        after = self.runtime.governance.external_copy_inventory()
        if before != after:
            raise ValueError("delivery-level external-copy inventory changed on restart")
        if (
            set(after.confirmed_delivery_ids) != set(self._successful_deliveries)
            or after.possible_delivery_ids != (self._cancelled_delivery,)
            or after.not_sent_delivery_ids != (self._not_sent_delivery,)
        ):
            raise ValueError("delivery-level external-copy inventory is inaccurate")

        closure = deletion.closure_ids
        exact_hits = sum(
            len(self.runtime.writer.exact_lookup(item_id=item, limit=100)) for item in closure
        )
        fts_hits = len(self.runtime.writer.fts_lookup("rate limit disputed batch window", limit=50))
        relation_hits = sum(
            len(self.runtime.writer.adjacency_lookup(item, limit=100)) for item in closure
        )
        model_input = self.runtime.correctness.model_input("rate limit disputed batch window")
        view_count = len(self.runtime.correctness.memory_views())
        if any((exact_hits, fts_hits, relation_hits, len(model_input.item_ids), view_count)):
            raise ValueError("deleted Gate 5 content survived restart or rebuild")
        return {
            "deletion_epoch": deletion.deletion_epoch,
            "deleted_closure_count": len(closure),
            "race_delivery_state": "not_sent",
            "race_bytes_written": 0,
            "restart_rebuild": {
                "journal_frontier": recovered.journal_frontier,
                "exact_hits": exact_hits,
                "fts_hits": fts_hits,
                "relation_hits": relation_hits,
                "model_input_hits": len(model_input.item_ids),
                "memory_view_hits": view_count,
            },
            "external_copy_inventory": {
                "scope": "delivery_level_only",
                "confirmed_delivery_ids": after.confirmed_delivery_ids,
                "possible_delivery_ids": after.possible_delivery_ids,
                "not_sent_delivery_ids": after.not_sent_delivery_ids,
            },
        }

    def _finish(self) -> dict[str, object]:
        if len(self._successful_deliveries) != 2 or self._cancelled_delivery is None:
            raise ValueError("success, expansion, and cancel fixtures must run before correctness")
        later_hash, later_ids = self._correct()
        deletion = self._delete_and_recover()
        report: dict[str, object] = {
            "contract_version": "v2",
            "gate": "5_e2e_fake_agent",
            "boundary": {
                "transport": "bounded_local_stdio_jsonl",
                "network_or_socket": False,
                "raw_archive": False,
                "model_or_live_agent": False,
                "native_memory_or_agents_write": False,
            },
            "admission": {
                "evidence_count": 3,
                "referent_application_count": 2,
                "transport_identity_derived": True,
                "model_free_recall": self._model_free_recall,
            },
            "dispatch": {
                "successful_delivery_count": len(self._successful_deliveries),
                "cancelled_delivery_state": "indeterminate",
                "ordered_stream": True,
                "exact_acknowledgement": True,
                "bounded_expansion_new_receipt": True,
            },
            "correction": {
                "later_receipt_hash": later_hash,
                "later_memory_ids": later_ids,
                "changed_later_recall": True,
            },
            "contradiction": {
                "memory_ids": (
                    "locus:memory:gate5-conflict-a",
                    "locus:memory:gate5-conflict-b",
                ),
                "status": "disputed",
            },
            "deletion": deletion,
        }
        report["report_hash"] = stable_hash(report)
        return report

    def handle(self, request: NativeGate5RequestV2) -> NativeGate5ResponseV2:
        operations = {
            "prepare": lambda: self._prepare(request),
            "confirm_dispatch": lambda: self._dispatch(request, expected_mode="initial"),
            "confirm_expansion": lambda: self._dispatch(request, expected_mode="expansion"),
            "prepare_cancel": self._prepare_cancel,
            "confirm_cancel": lambda: self._dispatch(request, expected_mode="cancel"),
            "finish_correctness": self._finish,
        }
        payload = operations[request.operation]()
        return NativeGate5ResponseV2(
            request_id=request.request_id,
            operation=request.operation,
            outcome="succeeded",
            payload=payload,
        )

    def handle_json(self, value: object) -> dict[str, Any]:
        request = NativeGate5RequestV2.model_validate(value)
        return self.handle(request).model_dump(mode="json", exclude_none=True)
