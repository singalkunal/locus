from __future__ import annotations

from datetime import timedelta

import pytest

from locus.contracts.models_v2 import OperationV2
from locus.data_plane.correctness.plane import PersistentMemoryCorrectnessPlane
from locus.data_plane.storage.testing import OneShotFailurePlan

from .conftest import BASE, MEMORY_ID, dependencies, principal, seed
from .test_lifecycle import corrected_objects


def test_correction_group_rolls_back_as_one_transaction(tmp_path) -> None:
    plan = OneShotFailurePlan()
    writer, _, _, _, _ = dependencies(tmp_path / "memory", failpoint=plan)
    seed(writer)
    plane = PersistentMemoryCorrectnessPlane(
        writer, lambda: BASE + timedelta(minutes=30)
    )
    proposer = principal("fixture-binding-codex-v2", OperationV2.PROPOSE_CORRECTION, 30)
    confirmer = principal("fixture-binding-confirmation-v2", OperationV2.COMMIT_PROPOSAL, 31)
    replacement, relation = corrected_objects()
    preview = plane.propose_correction(
        proposer,
        target_memory_id=MEMORY_ID,
        replacement=replacement,
        relation=relation,
        visible_target="BILL-317 retry decision",
        visible_effect="Replace current retry decision",
    )
    grant = plane.authority.issue_grant(
        confirmer,
        proposal_id=preview.proposal_id,
        proposal_hash=preview.proposal_hash,
    )
    plan.point = "before_canonical_commit"
    with pytest.raises(RuntimeError, match="synthetic crash"):
        plane.commit_correction(
            confirmer,
            proposal_id=preview.proposal_id,
            proposal_hash=preview.proposal_hash,
            grant=grant,
        )
    assert writer.journal_frontier == 3
    assert writer.health().correction_epoch == 0
    assert [item.memory_id for item in plane.current_memories()] == [MEMORY_ID]
    assert writer.replay_relations()[0][0].relation_type == "derived_from"
    writer.close()
