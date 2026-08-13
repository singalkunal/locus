"""Deterministic v2 context packing over governed retrieval results."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from locus.contracts.canonical import stable_hash
from locus.contracts.models_v2 import (
    ContextBundle,
    ContextEvidence,
    ContextMemory,
    ContextReceipt,
    CurrentContext,
    IncludedItem,
    MemoryView,
)


class _EvidencePortV2(Protocol):
    evidence_id: str
    plaintext: str
    source_ref: str
    source_locator: str
    occurred_at: datetime
    recorded_at: datetime
    integrity_hash: str
    author_origin: str
    authority_class: str


class _CandidatePortV2(Protocol):
    memory: MemoryView
    fusion_score: float
    pinned: bool
    why_included: tuple[str, ...]


class _CompilationPlanPortV2(Protocol):
    plan_id: str
    policy_decision_id: str
    principal_id: str
    required_evidence_ids: tuple[str, ...]
    effective_token_budget: int
    policy_revision: int
    correction_epoch: int
    deletion_epoch: int
    journal_frontier: int


class _RetrievalResultPortV2(Protocol):
    plan_id: str
    candidates: tuple[_CandidatePortV2, ...]
    evidence: tuple[_EvidencePortV2, ...]
    omissions: tuple[str, ...]
    correction_epoch: int
    deletion_epoch: int
    journal_frontier: int
    input_hash: str
def _text_tokens(value: str) -> int:
    """Conservative deterministic text estimate; never used as model billing."""

    return max(1, (len(value.encode("utf-8")) + 3) // 4)


def _truncate_tokens(value: str, token_budget: int) -> str:
    if token_budget < 1:
        raise ValueError("text token budget must be positive")
    byte_budget = token_budget * 4
    encoded = value.encode("utf-8")
    if len(encoded) <= byte_budget:
        return value
    decoded = encoded[:byte_budget].decode("utf-8", errors="ignore").rstrip()
    boundary = decoded.rfind(" ")
    if boundary > 0:
        decoded = decoded[:boundary].rstrip()
    if not decoded:
        raise ValueError("budget cannot retain required provenance")
    return decoded


@dataclass(frozen=True)
class CompiledContextV2:
    bundle: ContextBundle
    receipt: ContextReceipt


class ContextCompilerV2:
    """Packs current context first and drops optional evidence before controls."""

    def __init__(self, clock) -> None:
        self._clock = clock

    def compile(
        self,
        plan: _CompilationPlanPortV2,
        result: _RetrievalResultPortV2,
        *,
        destination: str,
        current_context: CurrentContext | None = None,
    ) -> CompiledContextV2:
        if result.plan_id != plan.plan_id:
            raise ValueError("retrieval result does not match its authorized plan")
        if (
            result.correction_epoch != plan.correction_epoch
            or result.deletion_epoch != plan.deletion_epoch
            or result.journal_frontier != plan.journal_frontier
        ):
            raise ValueError("retrieval result epoch is stale")

        now: datetime = self._clock()
        budget = min(plan.effective_token_budget, 4000)
        omissions = list(result.omissions)
        token_count = 0
        packed_current = None
        if current_context is not None:
            instruction_tokens = _text_tokens(current_context.instruction)
            instruction = current_context.instruction
            if instruction_tokens > 2000:
                instruction = _truncate_tokens(instruction, 2000)
                instruction_tokens = _text_tokens(instruction)
                omissions.append("current_instruction_truncated")
            if instruction_tokens > budget:
                raise ValueError("budget cannot retain current context")
            packed_current = current_context.model_copy(
                update={"instruction": instruction, "token_count": instruction_tokens}
            )
            token_count += instruction_tokens

        evidence_by_id = {item.evidence_id: item for item in result.evidence}
        packed_evidence: dict[str, ContextEvidence] = {}
        included_items: list[IncludedItem] = []
        if packed_current is not None:
            included_items.append(
                IncludedItem(
                    item_id=packed_current.interaction_id,
                    provenance_class="current_interaction",
                    disclosure_form="bounded_current_context;why=explicit_current_interaction",
                )
            )

        def pack_evidence(evidence_id: str, *, required: bool, why: str) -> bool:
            nonlocal token_count
            if evidence_id in packed_evidence:
                return True
            evidence = evidence_by_id.get(evidence_id)
            if evidence is None:
                if required:
                    raise ValueError("required evidence is unavailable")
                return False
            remaining = budget - token_count
            if remaining <= 0:
                if required:
                    raise ValueError("budget cannot retain required evidence")
                return False
            excerpt = evidence.plaintext
            excerpt_tokens = _text_tokens(excerpt)
            if excerpt_tokens > remaining:
                if not required:
                    return False
                excerpt = _truncate_tokens(excerpt, remaining)
                excerpt_tokens = _text_tokens(excerpt)
                omissions.append(f"evidence_excerpt_truncated:{evidence_id}")
            packed_evidence[evidence_id] = ContextEvidence(
                evidence_id=evidence.evidence_id,
                excerpt=excerpt,
                source_ref=evidence.source_ref,
                source_locator=evidence.source_locator,
                integrity_hash=evidence.integrity_hash,
                author_origin=evidence.author_origin,
                authority_class=evidence.authority_class,
            )
            token_count += excerpt_tokens
            included_items.append(
                IncludedItem(
                    item_id=evidence.evidence_id,
                    provenance_class="evidence",
                    disclosure_form=(
                        "bounded_excerpt"
                        f";occurred_at={evidence.occurred_at.isoformat()}"
                        f";recorded_at={evidence.recorded_at.isoformat()}"
                        f";origin={evidence.author_origin}"
                        f";authority={evidence.authority_class}"
                        f";why={why}"
                    ),
                )
            )
            return True

        if packed_current is not None:
            for evidence_id in packed_current.evidence_refs:
                pack_evidence(
                    evidence_id,
                    required=True,
                    why="explicit_current_interaction",
                )
        for evidence_id in plan.required_evidence_ids:
            pack_evidence(
                evidence_id,
                required=True,
                why="explicit_inspection",
            )

        status_order = {
            "current": 0,
            "disputed": 1,
            "completed": 2,
            "rejected": 3,
            "historical": 4,
        }
        candidates = sorted(
            result.candidates,
            key=lambda item: (
                status_order[item.memory.status],
                0 if item.pinned else 1,
                -item.fusion_score,
                item.memory.memory_id,
            ),
        )
        memories: list[ContextMemory] = []
        for candidate in candidates:
            memory = candidate.memory
            statement_tokens = _text_tokens(memory.statement)
            why_tokens = sum(_text_tokens(item) for item in candidate.why_included)
            missing_evidence = tuple(
                item for item in memory.evidence_refs if item not in packed_evidence
            )
            evidence_tokens = sum(
                _text_tokens(evidence_by_id[item].plaintext)
                for item in missing_evidence
                if item in evidence_by_id
            )
            if (
                any(item not in evidence_by_id for item in missing_evidence)
                or token_count + statement_tokens + why_tokens + evidence_tokens > budget
            ):
                omissions.append(f"budget_or_policy_dropped_memory:{memory.memory_id}")
                continue
            if not all(
                pack_evidence(item, required=False, why="cited_memory")
                for item in memory.evidence_refs
            ):
                omissions.append(f"budget_or_policy_dropped_memory:{memory.memory_id}")
                continue
            context_memory = ContextMemory(
                memory_id=memory.memory_id,
                statement=memory.statement,
                status=memory.status,
                assertion_origin=memory.assertion_origin,
                authority_class=memory.authority_class,
                grounding_state=memory.grounding_state,
                valid_time_basis=memory.valid_time_basis,
                valid_from=memory.valid_from,
                valid_to=memory.valid_to,
                recorded_from=memory.recorded_from,
                recorded_to=memory.recorded_to,
                evidence_refs=memory.evidence_refs,
                why_included=candidate.why_included,
            )
            memories.append(context_memory)
            token_count += statement_tokens + why_tokens
            if token_count > budget:
                raise ValueError("context token accounting exceeded its budget")
            included_items.append(
                IncludedItem(
                    item_id=memory.memory_id,
                    provenance_class="durable_memory",
                    disclosure_form=(
                        "statement_with_citations"
                        f";origin={memory.assertion_origin}"
                        f";authority={memory.authority_class}"
                        f";valid_from={memory.valid_from.isoformat() if memory.valid_from else 'unknown'}"
                        f";valid_to={memory.valid_to.isoformat() if memory.valid_to else 'open_or_unknown'}"
                        f";recorded_from={memory.recorded_from.isoformat()}"
                        f";recorded_to={memory.recorded_to.isoformat() if memory.recorded_to else 'open'}"
                        f";why={','.join(candidate.why_included)}"
                    ),
                )
            )

        uncertainties = tuple(
            f"unresolved_contradiction:{item.memory_id}"
            for item in memories
            if item.status == "disputed"
        )
        uncertainty_tokens = sum(_text_tokens(item) for item in uncertainties)
        if token_count + uncertainty_tokens > budget:
            uncertainties = ()
            omissions.append("uncertainties_dropped_for_budget")
        else:
            token_count += uncertainty_tokens
        unique_omissions = tuple(dict.fromkeys(omissions))
        bundle_seed = {
            "plan_id": plan.plan_id,
            "principal_id": plan.principal_id,
            "destination": destination,
            "current_id": packed_current.interaction_id if packed_current else None,
            "memory_ids": tuple(item.memory_id for item in memories),
            "evidence_ids": tuple(packed_evidence),
            "omissions": unique_omissions,
            "input_hash": result.input_hash,
        }
        bundle_id = f"locus:bundle:{stable_hash(bundle_seed).split(':', 1)[1][:24]}"
        bundle = ContextBundle(
            bundle_id=bundle_id,
            generated_at=now,
            expires_at=now + timedelta(minutes=5),
            effective_token_budget=budget,
            current_context=packed_current,
            memories=tuple(memories),
            evidence=tuple(packed_evidence.values()),
            uncertainties=uncertainties,
            omissions=unique_omissions,
            token_count=token_count,
        )
        serialized_hash = stable_hash(bundle)
        receipt_id = f"locus:context_receipt:{serialized_hash.split(':', 1)[1][:24]}"
        receipt = ContextReceipt(
            context_receipt_id=receipt_id,
            bundle_id=bundle.bundle_id,
            compiled_at=now,
            expires_at=bundle.expires_at,
            operation="current_context" if packed_current is not None else "recall",
            policy_decision_id=plan.policy_decision_id,
            policy_revision=plan.policy_revision,
            correction_epoch=plan.correction_epoch,
            deletion_epoch=plan.deletion_epoch,
            included_items=tuple(included_items),
            redactions=(),
            omissions=unique_omissions,
            serialized_hash=serialized_hash,
            destination=destination,
        )
        return CompiledContextV2(bundle=bundle, receipt=receipt)
