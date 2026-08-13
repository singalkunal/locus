from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest

from locus.contracts.canonical import stable_hash
from locus.data_plane.storage import DeletionGuard, EvidenceVault
from locus.data_plane.storage.errors import (
    PayloadIntegrityError,
    StaleDeletionGuardError,
    StorageFullError,
)
from locus.data_plane.storage.testing import (
    DeterministicFakeEnvelopeNotCryptography,
    DeterministicFakeKeyProviderNotKeychain,
    InMemoryFakeDeletionWatermarkNotKeychain,
    synthetic_disk_full_plan,
)


def test_payload_first_publish_orders_file_and_directory_durability(tmp_path: Path) -> None:
    trace: list[str] = []
    vault = EvidenceVault(
        tmp_path / "blobs",
        envelope=DeterministicFakeEnvelopeNotCryptography(),
        key_provider=DeterministicFakeKeyProviderNotKeychain(),
        failpoint=trace.append,
    )
    evidence_id = "locus:evidence:gate2-vault-order"
    plaintext = "synthetic payload order"
    payload_name = vault.store(evidence_id, plaintext.encode())
    assert trace == [
        "before_payload_temp_write",
        "before_payload_fsync",
        "after_payload_fsync",
        "before_payload_rename",
        "after_payload_rename",
        "after_payload_directory_fsync",
    ]
    path = tmp_path / "blobs" / payload_name
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert vault.read(evidence_id, stable_hash(plaintext)) == plaintext.encode()
    assert DeterministicFakeEnvelopeNotCryptography.algorithm_label.endswith("NOT_CRYPTOGRAPHY")


def test_fake_envelope_makes_no_integrity_claim(tmp_path: Path) -> None:
    vault = EvidenceVault(
        tmp_path / "blobs",
        envelope=DeterministicFakeEnvelopeNotCryptography(),
        key_provider=DeterministicFakeKeyProviderNotKeychain(),
    )
    evidence_id = "locus:evidence:gate2-fake-integrity"
    vault.store(evidence_id, b"synthetic plaintext")
    with pytest.raises(PayloadIntegrityError, match="integrity hash"):
        vault.read(evidence_id, stable_hash("different synthetic plaintext"))


def test_injected_disk_full_fails_before_payload_or_canonical_ack(tmp_path: Path) -> None:
    vault = EvidenceVault(
        tmp_path / "blobs",
        envelope=DeterministicFakeEnvelopeNotCryptography(),
        key_provider=DeterministicFakeKeyProviderNotKeychain(),
        failpoint=synthetic_disk_full_plan("before_payload_temp_write"),
    )
    with pytest.raises(StorageFullError):
        vault.store("locus:evidence:gate2-disk-full", b"synthetic")
    assert vault.payload_names() == ()


def test_deletion_guard_is_content_free_durable_and_watermarked(tmp_path: Path) -> None:
    watermark = InMemoryFakeDeletionWatermarkNotKeychain()
    path = tmp_path / "recovery" / "deletions.log"
    guard = DeletionGuard(path, watermark=watermark)
    owned_id = "locus:evidence:synthetic-delete-target"
    entry_hash = guard.append(epoch=1, target_ids=(owned_id,))
    raw = path.read_text(encoding="utf-8")
    parsed = json.loads(raw)
    assert owned_id not in raw
    assert "synthetic-delete-target" not in raw
    assert parsed["entry_hash"] == entry_hash
    assert guard.contains(owned_id)
    assert watermark.current_epoch() == 1
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_stale_deletion_guard_refuses_an_external_watermark_rollback(tmp_path: Path) -> None:
    watermark = InMemoryFakeDeletionWatermarkNotKeychain()
    watermark.advance(epoch=2, guard_hash=stable_hash({"synthetic": "watermark"}))
    with pytest.raises(StaleDeletionGuardError, match="older than the external watermark"):
        DeletionGuard(tmp_path / "recovery" / "deletions.log", watermark=watermark)
