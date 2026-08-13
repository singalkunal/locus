from __future__ import annotations

from datetime import timedelta

import pytest

from locus.contracts.auth_v2 import ContractAuthorityDenied
from locus.contracts.canonical import stable_hash
from locus.contracts.models_v2 import MemoryPromotion, MemoryRelation, OperationV2

from .conftest import BASE, EPISODE_ID, EVIDENCE_ID, MEMORY_ID, make_event, principal


def corrected_objects():
    at = BASE + timedelta(minutes=30)
    replacement = MemoryPromotion(
        memory_id="locus:memory:gate3-bill-317-corrected",
        exact_statement="Use bounded linear retry for BILL-317.",
        kind="decision",
        evidence_refs=(EVIDENCE_ID,),
        episode_refs=(EPISODE_ID,),
        candidate_id=None,
        assertion_origin="user",
        authority_class="user_statement",
        grounding_state="user_stated",
        valid_time_basis="user_explicit",
        valid_from=BASE + timedelta(minutes=20),
        promotion_basis="explicit_save",
        promoted_at=at,
        actor_origin="user",
        actor_role="confirmation_principal",
        actor_principal_id="locus:principal:user-confirmation",
        idempotency_key="gate3-correction-successor",
    )
    relation = MemoryRelation(
        relation_id="locus:relation:gate3-bill-317-supersedes",
        from_type="memory",
        from_id=replacement.memory_id,
        to_type="memory",
        to_id=MEMORY_ID,
        relation_type="supersedes",
        origin="explicit_user",
        evidence_refs=(EVIDENCE_ID,),
        confidence_basis=("user_confirmation",),
        valid_time_basis="user_explicit",
        valid_from=BASE + timedelta(minutes=20),
        recorded_from=at,
        status="current",
    )
    return replacement, relation


def commit_correction(plane):
    proposer = principal("fixture-binding-codex-v2", OperationV2.PROPOSE_CORRECTION)
    confirmer = principal("fixture-binding-confirmation-v2", OperationV2.COMMIT_PROPOSAL, 2)
    replacement, relation = corrected_objects()
    preview = plane.propose_correction(
        proposer,
        target_memory_id=MEMORY_ID,
        replacement=replacement,
        relation=relation,
        visible_target="BILL-317 retry decision",
        visible_effect="Replace current retry decision and retain history",
    )
    grant = plane.authority.issue_grant(
        confirmer,
        proposal_id=preview.proposal_id,
        proposal_hash=preview.proposal_hash,
    )
    commit = plane.commit_correction(
        confirmer,
        proposal_id=preview.proposal_id,
        proposal_hash=preview.proposal_hash,
        grant=grant,
    )
    return replacement, relation, commit


def test_append_correction_is_bitemporal_and_recall_is_read_only(correctness) -> None:
    plane, writer, *_ = correctness
    worker = plane.begin_worker((MEMORY_ID,))
    replacement, relation, commit = commit_correction(plane)
    assert commit.correction_epoch == 1
    assert commit.journal_seqs == (4, 5, 6)
    views = {item.memory_id: item for item in plane.memory_views()}
    assert views[MEMORY_ID].status == "historical"
    assert views[MEMORY_ID].recorded_to == replacement.promoted_at
    assert views[replacement.memory_id].status == "current"
    assert relation.relation_id in views[MEMORY_ID].relation_ids
    assert [item.memory_id for item in plane.known_at(BASE + timedelta(minutes=10))] == [MEMORY_ID]
    assert [item.memory_id for item in plane.known_at(BASE + timedelta(minutes=31))] == [
        replacement.memory_id
    ]
    assert {item.memory_id for item in plane.valid_at(BASE + timedelta(minutes=25))} == {
        MEMORY_ID,
        replacement.memory_id,
    }
    before = (writer.journal_frontier, writer.health().projection_hash, writer.health().correction_epoch)
    for _ in range(100):
        assert plane.recall("BILL-317")[0].memory_id == replacement.memory_id
    after = (writer.journal_frontier, writer.health().projection_hash, writer.health().correction_epoch)
    assert after == before
    with pytest.raises(ValueError, match="stale worker"):
        plane.publish_worker(
            worker,
            generation_id="locus:generation:gate3-stale-correction",
            output_hash=stable_hash("stale"),
        )


def test_unresolved_contradiction_remains_disputed(correctness) -> None:
    plane, writer, *_ = correctness
    replacement, _, _ = commit_correction(plane)
    at = BASE + timedelta(minutes=40)
    conflicting = MemoryPromotion(
        memory_id="locus:memory:gate3-bill-317-conflict",
        exact_statement="Use exponential retry for BILL-317.",
        kind="decision",
        evidence_refs=(EVIDENCE_ID,),
        episode_refs=(EPISODE_ID,),
        assertion_origin="user",
        authority_class="user_statement",
        grounding_state="user_stated",
        valid_time_basis="unknown",
        promotion_basis="explicit_save",
        promoted_at=at,
        actor_origin="user",
        actor_role="confirmation_principal",
        actor_principal_id="locus:principal:user-confirmation",
        idempotency_key="gate3-conflicting-promotion",
    )
    payload = {
        "record_kind": "gate3_conflicting_assertion",
        "memory_id": conflicting.memory_id,
        "statement_hash": stable_hash(conflicting.exact_statement),
    }
    writer.append_event(
        make_event(
            seq=writer.journal_frontier + 1,
            event_type="MemoryPromoted",
            subject_ids=(conflicting.memory_id,),
            payload=payload,
            at=at,
            evidence_refs=(EVIDENCE_ID,),
            actor_origin="user",
            actor_role="confirmation_principal",
            authority_class="user_statement",
            correction_epoch=plane.correction_epoch,
        ),
        payload,
        promotion=conflicting,
    )
    writer.rebuild_projections()
    contradiction = MemoryRelation(
        relation_id="locus:relation:gate3-bill-317-contradiction",
        from_type="memory",
        from_id=conflicting.memory_id,
        to_type="memory",
        to_id=replacement.memory_id,
        relation_type="contradicts",
        origin="explicit_user",
        evidence_refs=(EVIDENCE_ID,),
        confidence_basis=("user_confirmation", "conflict_present"),
        valid_time_basis="unknown",
        recorded_from=at + timedelta(minutes=1),
        status="disputed",
    )
    confirmer = principal("fixture-binding-confirmation-v2", OperationV2.COMMIT_PROPOSAL, 3)
    plane.add_contradiction(confirmer, contradiction)
    views = {item.memory_id: item for item in plane.current_memories()}
    assert views[conflicting.memory_id].status == "disputed"
    assert views[replacement.memory_id].status == "disputed"
    assert all("conflict_present" in item.confidence_basis for item in views.values())


def test_authority_rejects_missing_evidence_tampering_and_stale_epochs(correctness) -> None:
    plane, *_ = correctness
    proposer = principal("fixture-binding-codex-v2", OperationV2.PROPOSE_CORRECTION)
    confirmer = principal("fixture-binding-confirmation-v2", OperationV2.COMMIT_PROPOSAL, 4)
    replacement, relation = corrected_objects()
    missing = replacement.model_copy(update={"evidence_refs": ("locus:evidence:gate3-missing",)})
    with pytest.raises(ValueError, match="requires admitted"):
        plane.propose_correction(
            proposer,
            target_memory_id=MEMORY_ID,
            replacement=missing,
            relation=relation.model_copy(update={"evidence_refs": missing.evidence_refs}),
            visible_target="BILL-317 retry decision",
            visible_effect="Replace current retry decision",
        )
    preview = plane.propose_correction(
        proposer,
        target_memory_id=MEMORY_ID,
        replacement=replacement,
        relation=relation,
        visible_target="BILL-317 retry decision",
        visible_effect="Replace current retry decision",
    )
    with pytest.raises(ContractAuthorityDenied, match="exact immutable"):
        plane.authority.issue_grant(
            confirmer,
            proposal_id=preview.proposal_id,
            proposal_hash=stable_hash("tampered destination"),
        )
    grant = plane.authority.issue_grant(
        confirmer,
        proposal_id=preview.proposal_id,
        proposal_hash=preview.proposal_hash,
    )
    concurrent_payload = {"record_kind": "concurrent_correction_epoch"}
    plane.writer.append_event(
        make_event(
            seq=plane.writer.journal_frontier + 1,
            event_type="UserCorrected",
            subject_ids=(MEMORY_ID,),
            payload=concurrent_payload,
            at=BASE + timedelta(minutes=29),
            evidence_refs=(EVIDENCE_ID,),
            actor_origin="user",
            actor_role="confirmation_principal",
            authority_class="user_statement",
            correction_epoch=1,
        ),
        concurrent_payload,
    )
    with pytest.raises(ContractAuthorityDenied, match="epoch is stale"):
        plane.commit_correction(
            confirmer,
            proposal_id=preview.proposal_id,
            proposal_hash=preview.proposal_hash,
            grant=grant,
        )
