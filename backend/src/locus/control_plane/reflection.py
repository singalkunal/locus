"""Bounded, deterministic reflection governance for the v2 contract gate.

This module proves policy ownership, precedence, version pinning, material brief
shape, dedupe, and scoped feedback.  It does not schedule work, call a model,
persist files, notify macOS, or expose a review UI.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable, Iterable

from locus.contracts.canonical import stable_hash
from locus.contracts.models_v2 import (
    ReflectionBrief,
    ReflectionBriefItem,
    ReflectionBudget,
    ReflectionCadence,
    ReflectionConditions,
    ReflectionFeedbackLineage,
    ReflectionFeedbackRecorded,
    ReflectionNotification,
    ReflectionPolicy,
    ReflectionRun,
    ReflectionScope,
)


class ReflectionDenied(ValueError):
    """Safe deterministic rejection at the reflection authority boundary."""


class ReflectionService:
    def __init__(
        self,
        clock: Callable[[], datetime],
        *,
        policy_revision: int = 1,
        correction_epoch: int = 0,
        deletion_epoch: int = 0,
        hard_excluded_source_scopes: Iterable[str] = (),
    ) -> None:
        self._clock = clock
        self._policy_revision = policy_revision
        self._correction_epoch = correction_epoch
        self._deletion_epoch = deletion_epoch
        self._hard_excluded_source_scopes = frozenset(hard_excluded_source_scopes)
        self._policies: dict[tuple[str, int], ReflectionPolicy] = {}
        self._active_version: dict[str, int] = {}
        self._runs: dict[str, ReflectionRun] = {}
        self._run_ids_by_key: dict[str, str] = {}
        self._briefs: dict[str, ReflectionBrief] = {}
        self._dedupe_keys: set[str] = set()
        self._feedback: dict[str, ReflectionFeedbackRecorded] = {}
        self._feedback_ids_by_key: dict[str, str] = {}
        self._priority: dict[tuple[str, int, str], int] = {}
        self._serials: dict[str, int] = {}

    def _id(self, kind: str) -> str:
        self._serials[kind] = self._serials.get(kind, 0) + 1
        return f"locus:{kind}:v2-{self._serials[kind]:03d}"

    @property
    def active_policy(self) -> ReflectionPolicy | None:
        if not self._active_version:
            return None
        policy_id = sorted(self._active_version)[-1]
        return self._policies[(policy_id, self._active_version[policy_id])]

    @property
    def briefs(self) -> tuple[ReflectionBrief, ...]:
        return tuple(self._briefs[key] for key in sorted(self._briefs))

    @property
    def feedback(self) -> tuple[ReflectionFeedbackRecorded, ...]:
        return tuple(self._feedback[key] for key in sorted(self._feedback))

    def version_policy(
        self,
        *,
        policy_id: str,
        version: int,
        actor_origin: str,
        actor_role: str,
        actor_principal_id: str,
        cadence: ReflectionCadence,
        conditions: ReflectionConditions,
        budget: ReflectionBudget,
        scope: ReflectionScope,
        desired_outputs: tuple[str, ...],
        notification: ReflectionNotification,
        guidance: str | None,
        feedback_lineage: ReflectionFeedbackLineage,
    ) -> ReflectionPolicy:
        if actor_origin != "user" or actor_role != "confirmation_principal":
            raise ReflectionDenied(
                "captured, source, agent, and model text cannot version ReflectionPolicy"
            )
        current = self._active_version.get(policy_id)
        if current is None and version != 1:
            raise ReflectionDenied("first reflection policy version must be 1")
        if current is not None and version != current + 1:
            raise ReflectionDenied("reflection policy versions must be sequential")
        guidance_hash = stable_hash(guidance) if guidance is not None else None
        body = {
            "policy_id": policy_id,
            "version": version,
            "status": "active",
            "supersedes_version": current,
            "created_at": self._clock(),
            "actor": "user_confirmation",
            "actor_principal_id": actor_principal_id,
            "cadence": cadence,
            "conditions": conditions,
            "budget": budget,
            "scope": scope,
            "desired_outputs": desired_outputs,
            "notification": notification,
            "guidance": guidance,
            "guidance_hash": guidance_hash,
            "feedback_lineage": feedback_lineage,
        }
        unhashed = ReflectionPolicy.model_construct(
            **body, policy_hash="sha256:" + "0" * 64
        ).model_dump(mode="json", exclude={"policy_hash"}, exclude_none=True)
        policy = ReflectionPolicy(**body, policy_hash=stable_hash(unhashed))
        self._policies[(policy_id, version)] = policy
        self._active_version[policy_id] = version
        return policy

    def get_policy(self, policy_id: str, version: int) -> ReflectionPolicy:
        try:
            return self._policies[(policy_id, version)]
        except KeyError as exc:
            raise ReflectionDenied("reflection policy version is unavailable") from exc

    def evaluate_source_scope(
        self,
        policy: ReflectionPolicy,
        source_scope: str,
        *,
        explicitly_user_excluded: bool = False,
        corrected_out: bool = False,
        requested_by_activity: bool = False,
        requested_by_model: bool = False,
        requested_by_guidance: bool = False,
    ) -> dict[str, object]:
        """Apply the fixed precedence without interpreting text as authority."""

        if source_scope in self._hard_excluded_source_scopes:
            return {"eligible": False, "level": "hard_governance", "reason": "hard_exclusion"}
        if explicitly_user_excluded or corrected_out:
            return {
                "eligible": False,
                "level": "user_exclusion_or_correction",
                "reason": "explicit_user_boundary",
            }
        if source_scope in policy.scope.exclude_source_scopes:
            return {
                "eligible": False,
                "level": "reflection_policy",
                "reason": "structured_source_exclusion",
            }
        emphasized = source_scope in policy.scope.emphasize_source_scopes
        lower_level_signal = requested_by_activity or requested_by_model or requested_by_guidance
        return {
            "eligible": emphasized or lower_level_signal,
            "level": "reflection_policy" if emphasized else "bounded_lower_level_signal",
            "reason": "structured_emphasis" if emphasized else "eligible_signal",
        }

    def start_run(
        self,
        *,
        policy: ReflectionPolicy,
        mode: str,
        trigger: str,
        evidence_ids: tuple[str, ...],
        evidence_hashes: tuple[str, ...],
        source_seq_frontier: int,
        prompt_template_version: str,
        prompt_template_hash: str,
        generator_version: str,
        expected_policy_revision: int,
        expected_correction_epoch: int,
        expected_deletion_epoch: int,
    ) -> ReflectionRun:
        active_version = self._active_version.get(policy.policy_id)
        if active_version != policy.version:
            raise ReflectionDenied("reflection run policy version is superseded")
        if expected_policy_revision != self._policy_revision:
            raise ReflectionDenied("stale reflection policy epoch")
        if expected_correction_epoch != self._correction_epoch:
            raise ReflectionDenied("stale reflection correction epoch")
        if expected_deletion_epoch != self._deletion_epoch:
            raise ReflectionDenied("stale reflection deletion epoch")
        if len(evidence_ids) > policy.budget.max_items:
            raise ReflectionDenied("reflection item budget exceeded")
        run_key = stable_hash(
            {
                "mode": mode,
                "policy_hash": policy.policy_hash,
                "feedback_frontier": policy.feedback_lineage.frontier_seq,
                "evidence": tuple(zip(evidence_ids, evidence_hashes, strict=True)),
                "source_seq_frontier": source_seq_frontier,
                "prompt_template_version": prompt_template_version,
                "generator_version": generator_version,
                "policy_revision": expected_policy_revision,
                "correction_epoch": expected_correction_epoch,
                "deletion_epoch": expected_deletion_epoch,
            }
        )
        duplicate_id = self._run_ids_by_key.get(run_key)
        if duplicate_id is not None:
            return self._runs[duplicate_id]
        run = ReflectionRun(
            run_id=self._id("reflection_run"),
            mode=mode,
            trigger=trigger,
            state="started",
            policy_id=policy.policy_id,
            policy_version=policy.version,
            policy_hash=policy.policy_hash,
            feedback_frontier_seq=policy.feedback_lineage.frontier_seq,
            evidence_ids=evidence_ids,
            evidence_hashes=evidence_hashes,
            source_seq_frontier=source_seq_frontier,
            prompt_template_version=prompt_template_version,
            prompt_template_hash=prompt_template_hash,
            guidance_hash=policy.guidance_hash,
            generator_version=generator_version,
            budget=policy.budget,
            policy_revision=expected_policy_revision,
            correction_epoch=expected_correction_epoch,
            deletion_epoch=expected_deletion_epoch,
            run_key=run_key,
            omissions=(),
        )
        self._runs[run.run_id] = run
        self._run_ids_by_key[run.run_key] = run.run_id
        return run

    def finish_run(self, run_id: str, *, state: str = "completed") -> ReflectionRun:
        if state not in {"completed", "cancelled", "superseded", "unavailable"}:
            raise ReflectionDenied("invalid reflection completion state")
        try:
            run = self._runs[run_id]
        except KeyError as exc:
            raise ReflectionDenied("reflection run is unavailable") from exc
        if run.state != "started":
            return run
        completed = run.model_copy(update={"state": state})
        self._runs[run_id] = completed
        return completed

    @staticmethod
    def make_brief_item(
        *,
        item_id: str,
        output_kind: str,
        candidate_or_relation_refs: tuple[str, ...],
        surfaced_or_changed: str,
        matched_user_rule_ids: tuple[str, ...],
        evidence_reason_codes: tuple[str, ...],
        citations: tuple[str, ...],
        uncertainties: tuple[str, ...],
        needs_review: str,
        normalized_claim: str,
    ) -> ReflectionBriefItem:
        dedupe_key = stable_hash(
            {
                "output_kind": output_kind,
                "normalized_claim": normalized_claim.casefold().strip(),
                "citations": sorted(citations),
            }
        )
        return ReflectionBriefItem(
            item_id=item_id,
            output_kind=output_kind,
            candidate_or_relation_refs=candidate_or_relation_refs,
            assertion_origin="model",
            authority_class="model_hypothesis",
            grounding_state="hypothesis",
            surfaced_or_changed=surfaced_or_changed,
            matched_user_rule_ids=matched_user_rule_ids,
            evidence_reason_codes=evidence_reason_codes,
            citations=citations,
            uncertainties=uncertainties,
            needs_review=needs_review,
            dedupe_key=dedupe_key,
        )

    def queue_material_brief(
        self,
        *,
        run_id: str,
        summary: str,
        items: tuple[ReflectionBriefItem, ...],
    ) -> ReflectionBrief | None:
        try:
            run = self._runs[run_id]
        except KeyError as exc:
            raise ReflectionDenied("reflection run is unavailable") from exc
        active_version = self._active_version.get(run.policy_id)
        if active_version != run.policy_version:
            raise ReflectionDenied("superseded reflection policy cannot queue a brief")
        if run.state != "completed":
            raise ReflectionDenied("only a completed reflection run can queue a brief")
        if not items:
            return None
        policy = self.get_policy(run.policy_id, run.policy_version)
        if any(item.output_kind not in policy.desired_outputs for item in items):
            raise ReflectionDenied("brief output kind is outside the pinned policy")
        if any(not item.citations or not item.matched_user_rule_ids or not item.evidence_reason_codes for item in items):
            raise ReflectionDenied("material brief items require rule reasons, evidence reasons, and citations")
        if any(item.dedupe_key in self._dedupe_keys for item in items):
            return None
        if len(items) < policy.notification.minimum_material_items:
            return None
        queued_at = self._clock()
        body = {
            "brief_id": self._id("reflection_brief"),
            "run_id": run.run_id,
            "policy_id": run.policy_id,
            "policy_version": run.policy_version,
            "policy_hash": run.policy_hash,
            "summary": summary,
            "items": items,
            "materiality_decision": "material",
            "dedupe_keys": tuple(item.dedupe_key for item in items),
            "cooldown_until": queued_at
            + timedelta(minutes=policy.notification.cooldown_minutes),
            "queued_at": queued_at,
            "presented_at": None,
            "presentation_receipt_id": None,
        }
        unhashed = ReflectionBrief.model_construct(
            **body, serialized_hash="sha256:" + "0" * 64
        ).model_dump(mode="json", exclude={"serialized_hash"}, exclude_none=True)
        brief = ReflectionBrief(**body, serialized_hash=stable_hash(unhashed))
        self._briefs[brief.brief_id] = brief
        self._dedupe_keys.update(brief.dedupe_keys)
        return brief

    def record_feedback(
        self,
        *,
        brief_id: str,
        item_id: str,
        policy_id: str,
        policy_version: int,
        action: str,
        scope_binding: str,
        reason: str,
        actor_origin: str,
        actor_role: str,
        actor_principal_id: str,
        idempotency_key: str,
    ) -> ReflectionFeedbackRecorded:
        if actor_origin != "user" or actor_role != "confirmation_principal":
            raise ReflectionDenied("only the confirmation principal may record reflection feedback")
        brief = self._briefs.get(brief_id)
        if brief is None or not any(item.item_id == item_id for item in brief.items):
            raise ReflectionDenied("reflection feedback target is unavailable")
        if brief.policy_id != policy_id or brief.policy_version != policy_version:
            raise ReflectionDenied("reflection feedback must retain its policy lineage")
        policy = self.get_policy(policy_id, policy_version)
        eligible_scopes = set(policy.scope.emphasize_source_scopes)
        eligible_scopes.update(policy.scope.emphasize_topic_labels)
        if scope_binding not in eligible_scopes:
            raise ReflectionDenied("feedback scope is not eligible under the pinned policy")
        if scope_binding in policy.scope.exclude_source_scopes:
            raise ReflectionDenied("feedback cannot widen an excluded scope")
        prior_id = self._feedback_ids_by_key.get(idempotency_key)
        if prior_id is not None:
            return self._feedback[prior_id]
        feedback = ReflectionFeedbackRecorded(
            feedback_id=self._id("reflection_feedback"),
            brief_id=brief_id,
            item_id=item_id,
            policy_id=policy_id,
            policy_version=policy_version,
            action=action,
            scope_binding=scope_binding,
            reason=reason,
            recorded_at=self._clock(),
            actor="user_confirmation",
            actor_principal_id=actor_principal_id,
            idempotency_key=idempotency_key,
        )
        self._feedback[feedback.feedback_id] = feedback
        self._feedback_ids_by_key[idempotency_key] = feedback.feedback_id
        if action in {"more_like_this", "less_like_this"}:
            key = (policy_id, policy_version, scope_binding)
            delta = 1 if action == "more_like_this" else -1
            self._priority[key] = max(-2, min(2, self._priority.get(key, 0) + delta))
        return feedback

    def scoped_priority(self, policy_id: str, policy_version: int, scope_binding: str) -> int:
        return self._priority.get((policy_id, policy_version, scope_binding), 0)

    def set_epochs(
        self, *, policy_revision: int, correction_epoch: int, deletion_epoch: int
    ) -> None:
        self._policy_revision = policy_revision
        self._correction_epoch = correction_epoch
        self._deletion_epoch = deletion_epoch

    def apply_deletion(self, deleted_ids: tuple[str, ...]) -> None:
        deleted = set(deleted_ids)
        for brief_id, brief in tuple(self._briefs.items()):
            if any(deleted.intersection(item.citations) for item in brief.items):
                del self._briefs[brief_id]
                for key in brief.dedupe_keys:
                    self._dedupe_keys.discard(key)
        for feedback_id, feedback in tuple(self._feedback.items()):
            if feedback.brief_id not in self._briefs:
                del self._feedback[feedback_id]
                self._feedback_ids_by_key.pop(feedback.idempotency_key, None)
        self._priority.clear()
        for feedback in self._feedback.values():
            if feedback.action not in {"more_like_this", "less_like_this"}:
                continue
            key = (feedback.policy_id, feedback.policy_version, feedback.scope_binding)
            delta = 1 if feedback.action == "more_like_this" else -1
            self._priority[key] = max(-2, min(2, self._priority.get(key, 0) + delta))
