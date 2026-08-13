from __future__ import annotations

from pathlib import Path

import pytest

from locus.data_plane.correctness.testing import (
    DeterministicErasableFakeKeyProviderNotKeychain,
)
from locus.data_plane.storage import EvidenceVault
from locus.data_plane.storage.testing import (
    DeterministicFakeEnvelopeNotCryptography,
    DeterministicFakeKeyProviderNotKeychain,
)


def test_vault_refuses_to_claim_deletion_without_key_erasure(tmp_path: Path) -> None:
    vault = EvidenceVault(
        tmp_path / "blobs",
        envelope=DeterministicFakeEnvelopeNotCryptography(),
        key_provider=DeterministicFakeKeyProviderNotKeychain(),
    )
    evidence_id = "locus:evidence:gate3-no-key-erasure"
    vault.store(evidence_id, b"synthetic payload")
    with pytest.raises(RuntimeError, match="does not support content-free key erasure"):
        vault.destroy(evidence_id)
    assert vault.exists(evidence_id)


def test_vault_erases_alias_before_unlinking_payload(tmp_path: Path) -> None:
    keys = DeterministicErasableFakeKeyProviderNotKeychain()
    vault = EvidenceVault(
        tmp_path / "blobs",
        envelope=DeterministicFakeEnvelopeNotCryptography(),
        key_provider=keys,
    )
    evidence_id = "locus:evidence:gate3-erasable"
    vault.store(evidence_id, b"synthetic payload")
    assert vault.destroy(evidence_id) is True
    assert keys.erased_aliases == {vault.key_alias(evidence_id)}
    assert not vault.exists(evidence_id)
