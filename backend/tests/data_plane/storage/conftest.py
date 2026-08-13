from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from locus.data_plane.storage import CanonicalJournalWriter, DeletionGuard, EvidenceVault
from locus.data_plane.storage.testing import (
    DeterministicFakeEnvelopeNotCryptography,
    DeterministicFakeKeyProviderNotKeychain,
    InMemoryFakeDeletionWatermarkNotKeychain,
)


@pytest.fixture
def synthetic_writer(tmp_path: Path) -> Iterator[CanonicalJournalWriter]:
    root = tmp_path / "memory"
    vault = EvidenceVault(
        root / "blobs",
        envelope=DeterministicFakeEnvelopeNotCryptography(),
        key_provider=DeterministicFakeKeyProviderNotKeychain(),
    )
    guard = DeletionGuard(
        root / "recovery" / "deletions.log",
        watermark=InMemoryFakeDeletionWatermarkNotKeychain(),
    )
    writer = CanonicalJournalWriter(root, vault=vault, deletion_guard=guard)
    try:
        yield writer
    finally:
        writer.close()
