"""Exact/FTS-first deterministic retrieval over Gate 2/3 public interfaces."""

from __future__ import annotations

import re
from collections import defaultdict

from locus.contracts.canonical import stable_hash
from locus.data_plane.correctness import PersistentMemoryCorrectnessPlane
from locus.data_plane.storage.writer import CanonicalJournalWriter

from .models import (
    AuthorizedQueryPlanV2,
    RetrievalCandidateV2,
    RetrievalEvidenceV2,
    RetrievalResultV2,
)


_OWNED_ID = re.compile(r"locus:[a-z_]+:[a-z0-9._-]+")
_RRF_OFFSET = 60


class WriterRetrievalAdapter:
    """Consumes only authorized plans and never exposes storage handles."""

    def __init__(
        self,
        writer: CanonicalJournalWriter,
        correctness: PersistentMemoryCorrectnessPlane,
    ) -> None:
        self.writer = writer
        self.correctness = correctness

    @staticmethod
    def _map_hit_to_memories(hit: object, memories: dict[str, object]) -> tuple[str, ...]:
        item_id = str(getattr(hit, "item_id"))
        item_type = str(getattr(hit, "item_type"))
        if item_type == "memory" and item_id in memories:
            return (item_id,)
        if item_type == "evidence":
            return tuple(
                sorted(
                    memory_id
                    for memory_id, memory in memories.items()
                    if item_id in memory.evidence_refs
                )
            )
        if item_type == "episode":
            return tuple(
                sorted(
                    memory_id
                    for memory_id, memory in memories.items()
                    if item_id in memory.episode_refs
                )
            )
        return ()

    def _exact_lane(
        self,
        plan: AuthorizedQueryPlanV2,
        memories: dict[str, object],
    ) -> tuple[tuple[str, str], ...]:
        ranked: list[tuple[str, str]] = []

        def add_hits(hits: tuple[object, ...], reason: str) -> None:
            for hit in hits:
                for memory_id in self._map_hit_to_memories(hit, memories):
                    ranked.append((memory_id, reason))

        query_ids = tuple(_OWNED_ID.findall(plan.request.query))
        item_ids = tuple(dict.fromkeys((*plan.filters.item_ids, *query_ids)))
        for item_id in item_ids:
            add_hits(self.writer.exact_lookup(item_id=item_id, limit=100), "exact_id")
            if item_id in memories:
                ranked.append((item_id, "exact_id"))

        source_refs = tuple(
            dict.fromkeys(
                (
                    *plan.filters.source_refs,
                    *(item for item in plan.request.source_hints if item.startswith("locus:source:")),
                )
            )
        )
        for source_ref in source_refs:
            add_hits(self.writer.exact_lookup(source_ref=source_ref, limit=100), "exact_source")
        for locator in plan.filters.source_locators:
            add_hits(
                self.writer.exact_lookup(source_locator=locator, limit=100),
                "exact_locator",
            )
        if plan.filters.occurred_from is not None or plan.filters.occurred_to is not None:
            add_hits(
                self.writer.exact_lookup(
                    occurred_from=(
                        plan.filters.occurred_from.isoformat()
                        if plan.filters.occurred_from is not None
                        else None
                    ),
                    occurred_to=(
                        plan.filters.occurred_to.isoformat()
                        if plan.filters.occurred_to is not None
                        else None
                    ),
                    limit=100,
                ),
                "exact_time",
            )
        if plan.filters.valid_at is not None:
            add_hits(
                self.writer.exact_lookup(
                    valid_at=plan.filters.valid_at.isoformat(), limit=100
                ),
                "exact_valid_time",
            )
        if plan.filters.known_at is not None:
            add_hits(
                self.writer.exact_lookup(
                    known_at=plan.filters.known_at.isoformat(), limit=100
                ),
                "exact_recorded_time",
            )

        seen: set[str] = set()
        return tuple(
            (memory_id, reason)
            for memory_id, reason in ranked
            if not (memory_id in seen or seen.add(memory_id))
        )

    def _fts_lane(
        self,
        plan: AuthorizedQueryPlanV2,
        memories: dict[str, object],
    ) -> tuple[str, ...]:
        if not plan.request.query.strip():
            return ()
        ranked: list[str] = []
        for hit in self.writer.fts_lookup(plan.request.query, limit=50):
            ranked.extend(self._map_hit_to_memories(hit, memories))
        seen: set[str] = set()
        return tuple(item for item in ranked if not (item in seen or seen.add(item)))

    def _hard_filter_memories(
        self,
        plan: AuthorizedQueryPlanV2,
        memories: dict[str, object],
    ) -> tuple[dict[str, object], dict[str, object]]:
        """Apply structured scope/time filters before any soft-lane selection."""

        valid_at = plan.filters.valid_at
        known_at = plan.filters.known_at
        filtered = {
            memory_id: memory
            for memory_id, memory in memories.items()
            if (
                valid_at is None
                or (
                    memory.valid_from is not None
                    and memory.valid_from <= valid_at
                    and (memory.valid_to is None or valid_at <= memory.valid_to)
                )
            )
            and (
                known_at is None
                or (
                    memory.recorded_from <= known_at
                    and (memory.recorded_to is None or known_at < memory.recorded_to)
                )
            )
        }
        temporally_eligible = dict(filtered)

        dimensions: list[set[str]] = []

        def mapped(hits: tuple[object, ...]) -> set[str]:
            return {
                memory_id
                for hit in hits
                for memory_id in self._map_hit_to_memories(hit, filtered)
            }

        if plan.filters.item_ids:
            matching: set[str] = set()
            for item_id in plan.filters.item_ids:
                matching.update(mapped(self.writer.exact_lookup(item_id=item_id, limit=100)))
                if item_id in filtered:
                    matching.add(item_id)
            dimensions.append(matching)
        if plan.filters.source_refs:
            matching = set()
            for source_ref in plan.filters.source_refs:
                matching.update(
                    mapped(self.writer.exact_lookup(source_ref=source_ref, limit=100))
                )
            dimensions.append(matching)
        if plan.filters.source_locators:
            matching = set()
            for locator in plan.filters.source_locators:
                matching.update(
                    mapped(self.writer.exact_lookup(source_locator=locator, limit=100))
                )
            dimensions.append(matching)
        if plan.filters.occurred_from is not None or plan.filters.occurred_to is not None:
            dimensions.append(
                mapped(
                    self.writer.exact_lookup(
                        occurred_from=(
                            plan.filters.occurred_from.isoformat()
                            if plan.filters.occurred_from is not None
                            else None
                        ),
                        occurred_to=(
                            plan.filters.occurred_to.isoformat()
                            if plan.filters.occurred_to is not None
                            else None
                        ),
                        limit=100,
                    )
                )
            )
        if dimensions:
            allowed = set.intersection(*dimensions)
            filtered = {
                memory_id: memory
                for memory_id, memory in filtered.items()
                if memory_id in allowed
            }
        return temporally_eligible, filtered

    def _reserve_required_relations(
        self,
        selected: list[str],
        memories: dict[str, object],
        item_budget: int,
    ) -> dict[str, str]:
        reasons: dict[str, str] = {}
        for relation, _ in self.writer.replay_relations():
            if relation.relation_type not in {"contradicts", "supersedes"}:
                continue
            if relation.from_id in selected and relation.to_id in memories:
                counterpart = relation.to_id
            elif relation.to_id in selected and relation.from_id in memories:
                counterpart = relation.from_id
            else:
                continue
            if counterpart in selected or len(selected) >= item_budget:
                continue
            selected.append(counterpart)
            reasons[counterpart] = (
                "reserved_contradiction"
                if relation.relation_type == "contradicts"
                else "reserved_history"
            )
        return reasons

    def execute(self, plan: AuthorizedQueryPlanV2) -> RetrievalResultV2:
        health = self.writer.health()
        if (
            health.correction_epoch != plan.correction_epoch
            or health.deletion_epoch != plan.deletion_epoch
            or health.journal_frontier != plan.journal_frontier
        ):
            raise ValueError("authorized query plan is stale")

        memory_views = self.correctness.memory_views()
        memories = {
            item.memory_id: item
            for item in memory_views
            if item.memory_id not in plan.excluded_item_ids
            and item.authority_class in plan.allowed_authority_classes
            and not self.writer.is_deleted(item.memory_id)
        }
        excluded_source_memory_ids = {
            memory_id
            for source_ref in plan.excluded_source_refs
            for hit in self.writer.exact_lookup(source_ref=source_ref, limit=100)
            for memory_id in self._map_hit_to_memories(hit, memories)
        }
        memories = {
            memory_id: memory
            for memory_id, memory in memories.items()
            if memory_id not in excluded_source_memory_ids
        }
        eligible_memories, lane_memories = self._hard_filter_memories(plan, memories)
        exact = self._exact_lane(plan, lane_memories)
        fts = self._fts_lane(plan, lane_memories)
        ranks: dict[str, dict[str, int]] = defaultdict(dict)
        reasons: dict[str, list[str]] = defaultdict(list)
        for rank, (memory_id, reason) in enumerate(exact, start=1):
            ranks[memory_id]["exact"] = rank
            reasons[memory_id].append(reason)
        for rank, memory_id in enumerate(fts, start=1):
            ranks[memory_id]["fts"] = rank
            reasons[memory_id].append("fts")

        def fusion(memory_id: str) -> float:
            lane = ranks[memory_id]
            return round(
                (2.0 / (_RRF_OFFSET + lane["exact"]) if "exact" in lane else 0.0)
                + (1.0 / (_RRF_OFFSET + lane["fts"]) if "fts" in lane else 0.0),
                12,
            )

        ordered = sorted(
            ranks,
            key=lambda item: (
                0 if "exact" in ranks[item] else 1,
                -fusion(item),
                item,
            ),
        )
        selected = ordered[: plan.effective_item_budget]
        reserved = self._reserve_required_relations(
            selected, eligible_memories, plan.effective_item_budget
        )
        for memory_id, reason in reserved.items():
            ranks[memory_id]["reserved"] = len(selected)
            reasons[memory_id].append(reason)

        evidence_order = list(dict.fromkeys(plan.required_evidence_ids))
        evidence_bounded_selection: list[str] = []
        evidence_bound_dropped = False
        for memory_id in selected:
            new_refs = tuple(
                item
                for item in eligible_memories[memory_id].evidence_refs
                if item not in evidence_order
            )
            if len(evidence_order) + len(new_refs) > 12:
                evidence_bound_dropped = True
                continue
            evidence_order.extend(new_refs)
            evidence_bounded_selection.append(memory_id)
        selected = evidence_bounded_selection
        evidence_ids = tuple(evidence_order)
        evidence_ids = tuple(
            evidence_id
            for evidence_id in evidence_ids
            if evidence_id not in plan.excluded_item_ids
            and not self.writer.is_deleted(evidence_id)
            and all(
                hit.source_ref not in plan.excluded_source_refs
                for hit in self.writer.exact_lookup(item_id=evidence_id, limit=100)
                if hit.item_type == "evidence"
            )
        )
        evidence = ()
        if evidence_ids:
            try:
                stored = self.writer.evidence_lookup(
                    evidence_ids, expected_deletion_epoch=plan.deletion_epoch
                )
            except (ValueError, RuntimeError) as error:
                raise ValueError("authorized evidence expansion failed closed") from error
            evidence = tuple(
                RetrievalEvidenceV2(
                    evidence_id=item.evidence_id,
                    plaintext=item.plaintext,
                    source_ref=item.source_ref,
                    source_locator=item.source_locator,
                    occurred_at=item.occurred_at,
                    recorded_at=item.recorded_at,
                    integrity_hash=item.integrity_hash,
                    author_origin=item.author_origin,
                    authority_class=item.authority_class,
                )
                for item in stored
                if item.source_ref not in plan.excluded_source_refs
                and item.evidence_id not in plan.excluded_item_ids
            )
        admitted_evidence = {item.evidence_id for item in evidence}
        candidates = tuple(
            RetrievalCandidateV2(
                memory=eligible_memories[memory_id],
                lane_ranks=tuple(
                    (lane, rank)
                    for lane, rank in sorted(
                        ranks[memory_id].items(), key=lambda item: item[0]
                    )
                ),
                fusion_score=fusion(memory_id),
                pinned="exact" in ranks[memory_id],
                why_included=tuple(dict.fromkeys(reasons[memory_id])),
            )
            for memory_id in selected
            if set(eligible_memories[memory_id].evidence_refs).issubset(admitted_evidence)
        )
        omissions = [
            "optional_vector_lane_unavailable",
            "optional_relation_expansion_unavailable",
            "optional_rerank_unavailable",
        ]
        if evidence_bound_dropped:
            omissions.append("evidence_id_bound_dropped_candidate")
        if len(candidates) < len(selected):
            omissions.append("policy_excluded_candidate_or_evidence")
        input_hash = stable_hash(
            {
                "plan": plan,
                "candidate_ids": tuple(item.memory.memory_id for item in candidates),
                "evidence_ids": tuple(item.evidence_id for item in evidence),
                "omissions": tuple(omissions),
            }
        )
        health_after = self.writer.health()
        if (
            health_after.correction_epoch != plan.correction_epoch
            or health_after.deletion_epoch != plan.deletion_epoch
            or health_after.journal_frontier != plan.journal_frontier
        ):
            raise ValueError("retrieval epoch changed before publication")
        return RetrievalResultV2(
            plan_id=plan.plan_id,
            candidates=candidates,
            evidence=evidence,
            omissions=tuple(omissions),
            correction_epoch=plan.correction_epoch,
            deletion_epoch=plan.deletion_epoch,
            journal_frontier=plan.journal_frontier,
            input_hash=input_hash,
        )
