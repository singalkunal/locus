from __future__ import annotations

import sqlite3
import stat
from pathlib import Path

import pytest

from locus.data_plane.storage import CanonicalJournalWriter, DeletionGuard, EvidenceVault
from locus.data_plane.storage.errors import (
    UnsafeSQLiteVersionError,
    WriterAlreadyActiveError,
)
from locus.data_plane.storage.testing import (
    DeterministicFakeEnvelopeNotCryptography,
    DeterministicFakeKeyProviderNotKeychain,
    InMemoryFakeDeletionWatermarkNotKeychain,
)


def _dependencies(root: Path):
    vault = EvidenceVault(
        root / "blobs",
        envelope=DeterministicFakeEnvelopeNotCryptography(),
        key_provider=DeterministicFakeKeyProviderNotKeychain(),
    )
    guard = DeletionGuard(
        root / "recovery" / "deletions.log",
        watermark=InMemoryFakeDeletionWatermarkNotKeychain(),
    )
    return vault, guard


def test_sqlite_is_wal_full_sync_defensive_bounded_and_pinned(
    synthetic_writer: CanonicalJournalWriter,
) -> None:
    connection = synthetic_writer._connection
    assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert connection.execute("PRAGMA synchronous").fetchone()[0] == 2
    assert connection.execute("PRAGMA wal_autocheckpoint").fetchone()[0] == 0
    assert connection.execute("PRAGMA trusted_schema").fetchone()[0] == 0
    assert connection.execute("PRAGMA mmap_size").fetchone()[0] == 0
    assert connection.execute("PRAGMA user_version").fetchone()[0] == 2
    assert connection.getconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE)
    assert not connection.getconfig(sqlite3.SQLITE_DBCONFIG_DQS_DDL)
    assert not connection.getconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML)
    assert not connection.getconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_LOAD_EXTENSION)
    assert connection.getconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_QPSG)
    assert synthetic_writer.sqlite_evidence.wal_reset_fix is True
    assert synthetic_writer.sqlite_evidence.version_number >= 3_051_003
    assert "ENABLE_FTS5" in synthetic_writer.sqlite_evidence.compile_options
    assert stat.S_IMODE(synthetic_writer.db_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(synthetic_writer.root.stat().st_mode) == 0o700


def test_loaded_sqlite_below_fixed_version_fails_visibly() -> None:
    with pytest.raises(UnsafeSQLiteVersionError, match="WAL-reset-safe"):
        CanonicalJournalWriter._verify_sqlite((99, 0, 0))


def test_only_one_application_writer_can_lease_a_journal(tmp_path: Path) -> None:
    root = tmp_path / "memory"
    vault, guard = _dependencies(root)
    first = CanonicalJournalWriter(root, vault=vault, deletion_guard=guard)
    try:
        second_vault, second_guard = _dependencies(root)
        with pytest.raises(WriterAlreadyActiveError):
            CanonicalJournalWriter(root, vault=second_vault, deletion_guard=second_guard)
    finally:
        first.close()

    third_vault, third_guard = _dependencies(root)
    third = CanonicalJournalWriter(root, vault=third_vault, deletion_guard=third_guard)
    third.close()


def test_content_free_health_contains_no_source_content(
    synthetic_writer: CanonicalJournalWriter,
) -> None:
    report = synthetic_writer.compile_option_report()
    health = synthetic_writer.health()
    serialized = repr((report, health))
    assert "fixture://" not in serialized
    assert "BILL-317" not in serialized


def test_foreign_keys_and_checkpoint_metrics_are_live(
    synthetic_writer: CanonicalJournalWriter,
) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        synthetic_writer._connection.execute(
            "INSERT INTO event_subjects(event_seq, ordinal, subject_id) VALUES (999, 0, ?)",
            ("locus:memory:missing-parent",),
        )
    checkpoint = synthetic_writer.checkpoint("PASSIVE")
    assert checkpoint.wal_frames >= checkpoint.checkpointed_frames >= 0
    assert checkpoint.wal_bytes >= 0
    assert checkpoint.threshold_bytes >= 64 * 1024
