"""Deletion-first recovery and clean-rebuild validation for Gate 3."""

from __future__ import annotations

from dataclasses import dataclass

from locus.data_plane.storage.writer import CanonicalJournalWriter


@dataclass(frozen=True)
class RecoveryResult:
    journal_frontier: int
    deletion_epoch: int
    exact_count: int
    fts_count: int
    adjacency_count: int
    logical_hash: str


class RecoveryCoordinator:
    """Rebuilds only after writer startup has imported its deletion guard."""

    def rebuild(self, writer: CanonicalJournalWriter) -> RecoveryResult:
        before = writer.health()
        rebuilt = writer.rebuild_projections(expected_frontier=before.journal_frontier)
        after = writer.health()
        if (
            after.journal_frontier != before.journal_frontier
            or after.deletion_epoch != before.deletion_epoch
        ):
            raise ValueError("recovery frontier advanced during rebuild")
        writer.validate_projections()
        return RecoveryResult(
            journal_frontier=after.journal_frontier,
            deletion_epoch=after.deletion_epoch,
            exact_count=rebuilt.exact_count,
            fts_count=rebuilt.fts_count,
            adjacency_count=rebuilt.adjacency_count,
            logical_hash=rebuilt.logical_hash,
        )
