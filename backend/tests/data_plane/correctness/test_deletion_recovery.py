from __future__ import annotations

import json
import shutil
from datetime import timedelta
from pathlib import Path

import pytest

from locus.contracts.canonical import stable_hash
from locus.contracts.models_v2 import OperationV2
from locus.data_plane.correctness.plane import PersistentMemoryCorrectnessPlane
from locus.data_plane.correctness.recovery import RecoveryCoordinator
from locus.data_plane.storage import CanonicalJournalWriter, DeletionGuard, EvidenceVault
from locus.data_plane.storage.errors import StaleDeletionGuardError
from locus.data_plane.storage.testing import (
    DeterministicFakeEnvelopeNotCryptography,
    OneShotFailurePlan,
)

from .conftest import (
    BASE,
    EVIDENCE_ID,
    MEMORY_ID,
    OBSERVATION_ID,
    dependencies,
    make_event,
    principal,
    seed,
)


def deletion_parties(plane):
    proposer = principal("fixture-binding-codex-v2", OperationV2.PROPOSE_DELETE, 20)
    confirmer = principal("fixture-binding-confirmation-v2", OperationV2.COMMIT_PROPOSAL, 21)
    preview = plane.propose_deletion(
        proposer,
        target_ids=(OBSERVATION_ID,),
        visible_target="Synthetic BILL-317 observation and descendants",
        visible_effect="Erase local evidence and every dependent memory view",
    )
    grant = plane.authority.issue_grant(
        confirmer,
        proposal_id=preview.proposal_id,
        proposal_hash=preview.proposal_hash,
    )
    return confirmer, preview, grant


def assert_zero_exposure(plane, writer) -> None:
    assert plane.current_memories() == ()
    assert plane.recall("BILL-317") == ()
    model_input = plane.model_input("BILL-317")
    assert model_input.item_ids == ()
    assert model_input.statements == ()
    assert model_input.evidence_refs == ()
    assert writer.exact_lookup() == ()
    assert writer.fts_lookup("BILL-317") == ()
    assert writer.adjacency_lookup(MEMORY_ID) == ()


def test_tombstone_first_deletion_purges_every_supported_view(correctness) -> None:
    plane, writer, vault, guard, _, keys, _ = correctness
    stale_worker = plane.begin_worker((MEMORY_ID, EVIDENCE_ID))
    confirmer, preview, grant = deletion_parties(plane)
    commit = plane.commit_deletion(
        confirmer,
        proposal_id=preview.proposal_id,
        proposal_hash=preview.proposal_hash,
        grant=grant,
    )
    assert commit.deletion_epoch == 1
    assert set((OBSERVATION_ID, EVIDENCE_ID, MEMORY_ID)).issubset(commit.closure_ids)
    assert commit.receipt.removed_evidence_count == 1
    assert commit.receipt.removed_payload_count == 1
    assert vault.payload_names() == ()
    assert keys.erased_aliases
    assert all("locus:" not in json.dumps(item, sort_keys=True) for item in guard.entries())
    assert_zero_exposure(plane, writer)
    with pytest.raises(ValueError, match="stale worker"):
        plane.publish_worker(
            stale_worker,
            generation_id="locus:generation:gate3-stale-deletion",
            output_hash=stable_hash("stale deleted output"),
        )
    with pytest.raises(ValueError, match="deleted input"):
        plane.begin_worker((MEMORY_ID,))


def test_durable_guard_denies_indirect_fts_before_tombstone_commit(correctness) -> None:
    plane, writer, *_ = correctness
    payload = {
        "record_kind": "synthetic_indirect_fts",
        "fts_items": (
            {
                "item_id": "locus:journal_item:gate3-indirect-fts",
                "item_type": "journal",
                "content": "private canary phrase",
            },
        ),
    }
    writer.append_event(
        make_event(
            seq=writer.journal_frontier + 1,
            event_type="ProjectionRequested",
            subject_ids=(EVIDENCE_ID,),
            payload=payload,
            at=BASE + timedelta(minutes=20),
            evidence_refs=(EVIDENCE_ID,),
        ),
        payload,
    )
    writer.rebuild_projections()
    assert writer.fts_lookup("private canary phrase")
    writer.prepare_deletion(epoch=1, target_ids=(OBSERVATION_ID,))
    assert writer.fts_lookup("private canary phrase") == ()
    assert plane.model_input("private canary phrase").item_ids == ()


def test_restart_old_snapshot_clean_rebuild_and_stale_guard(correctness, tmp_path: Path) -> None:
    plane, writer, vault, guard, watermark, keys, root = correctness
    snapshot_dir = tmp_path / "old-snapshot"
    snapshot_dir.mkdir()
    snapshot_db = snapshot_dir / "journal.sqlite"
    writer.backup(snapshot_db)
    snapshot_blobs = snapshot_dir / "blobs"
    shutil.copytree(vault.root, snapshot_blobs)

    confirmer, preview, grant = deletion_parties(plane)
    plane.commit_deletion(
        confirmer,
        proposal_id=preview.proposal_id,
        proposal_hash=preview.proposal_hash,
        grant=grant,
    )
    live_frontier = writer.journal_frontier
    writer.close()

    restarted, _, _, _, _ = dependencies(root, watermark=watermark, keys=keys)
    restarted_plane = PersistentMemoryCorrectnessPlane(
        restarted, lambda: BASE + timedelta(minutes=31)
    )
    assert restarted.journal_frontier == live_frontier
    assert_zero_exposure(restarted_plane, restarted)
    clean = RecoveryCoordinator().rebuild(restarted)
    assert (clean.exact_count, clean.fts_count, clean.adjacency_count) == (0, 0, 0)
    restarted.close()

    restore_root = tmp_path / "restored"
    restore_root.mkdir()
    shutil.copy2(snapshot_db, restore_root / "journal.sqlite")
    shutil.copytree(snapshot_blobs, restore_root / "blobs")
    (restore_root / "recovery").mkdir()
    shutil.copy2(guard.path, restore_root / "recovery" / "deletions.log")
    restored, restored_vault, _, _, _ = dependencies(
        restore_root, watermark=watermark, keys=keys
    )
    restored_plane = PersistentMemoryCorrectnessPlane(
        restored, lambda: BASE + timedelta(minutes=32)
    )
    RecoveryCoordinator().rebuild(restored)
    assert restored_vault.payload_names() == ()
    assert_zero_exposure(restored_plane, restored)
    restored.close()

    stale_root = tmp_path / "stale-guard-restore"
    stale_root.mkdir()
    shutil.copy2(snapshot_db, stale_root / "journal.sqlite")
    shutil.copytree(snapshot_blobs, stale_root / "blobs")
    stale_vault = EvidenceVault(
        stale_root / "blobs",
        envelope=DeterministicFakeEnvelopeNotCryptography(),
        key_provider=keys,
    )
    with pytest.raises(StaleDeletionGuardError, match="older than the external watermark"):
        DeletionGuard(stale_root / "recovery" / "deletions.log", watermark=watermark)
    assert stale_vault.payload_names()


@pytest.mark.parametrize(
    "point",
    (
        "after_deletion_guard_durable",
        "after_tombstone_commit_before_payload_destroy",
        "after_evidence_key_erasure",
    ),
)
def test_deterministic_deletion_failures_recover_without_resurrection(
    tmp_path: Path, point: str
) -> None:
    root = tmp_path / point
    plan = OneShotFailurePlan(point=point)
    writer, vault, guard, watermark, keys = dependencies(root, failpoint=plan)
    seed(writer)
    plane = PersistentMemoryCorrectnessPlane(
        writer, lambda: BASE + timedelta(minutes=30)
    )
    confirmer, preview, grant = deletion_parties(plane)
    with pytest.raises(RuntimeError, match="synthetic crash"):
        plane.commit_deletion(
            confirmer,
            proposal_id=preview.proposal_id,
            proposal_hash=preview.proposal_hash,
            grant=grant,
        )
    if point != "after_deletion_guard_durable":
        assert writer.exact_lookup() == ()
    assert guard.contains(EVIDENCE_ID)
    writer.close()

    recovered, recovered_vault, _, _, _ = dependencies(
        root, watermark=watermark, keys=keys
    )
    recovered.rebuild_projections()
    recovered_plane = PersistentMemoryCorrectnessPlane(
        recovered, lambda: BASE + timedelta(minutes=31)
    )
    assert recovered_vault.payload_names() == ()
    assert_zero_exposure(recovered_plane, recovered)
    recovered.close()
