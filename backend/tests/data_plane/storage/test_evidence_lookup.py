from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import pytest

from locus.data_plane.storage.errors import PayloadIntegrityError
from locus.data_plane.storage.gate import _admit, _components, _load_fixture


def _base(fixture: dict[str, object]) -> datetime:
    return datetime.fromisoformat(str(fixture["clock_start"]).replace("Z", "+00:00"))


def test_explicit_evidence_lookup_preserves_order_and_canonical_metadata(
    tmp_path: Path,
) -> None:
    fixture = _load_fixture()
    writer, _, _, _ = _components(tmp_path / "memory")
    base = _base(fixture)
    _admit(writer, fixture, base, seq=1)
    _admit(writer, fixture, base, seq=2, suffix="-second")
    ids = (f"{fixture['evidence_id']}-second", str(fixture["evidence_id"]))
    records = writer.evidence_lookup(ids, expected_deletion_epoch=0)
    assert tuple(item.evidence_id for item in records) == ids
    assert all(item.plaintext == fixture["synthetic_evidence"] for item in records)
    assert all(item.source_ref == fixture["source_ref"] for item in records)
    assert all(item.source_locator == fixture["source_locator"] for item in records)
    assert all(item.occurred_at == base.isoformat() for item in records)
    assert all(item.recorded_at.endswith("09:01:00+00:00") for item in records)
    assert all(item.author_origin == "source" for item in records)
    assert all(item.authority_class == "source_statement" for item in records)
    assert all(item.integrity_hash.startswith("sha256:") for item in records)
    writer.close()


def test_evidence_lookup_rejects_enumeration_duplicates_and_payload_overflow(
    tmp_path: Path,
) -> None:
    fixture = _load_fixture()
    writer, _, _, _ = _components(tmp_path / "bounds")
    with pytest.raises(ValueError, match="bounds exceeded"):
        writer.evidence_lookup((), expected_deletion_epoch=0)
    with pytest.raises(ValueError, match="bounds exceeded"):
        writer.evidence_lookup(
            tuple(f"locus:evidence:bound-{index}" for index in range(13)),
            expected_deletion_epoch=0,
        )
    with pytest.raises(ValueError, match="bounds exceeded"):
        writer.evidence_lookup(
            (str(fixture["evidence_id"]), str(fixture["evidence_id"])),
            expected_deletion_epoch=0,
        )
    writer.close()

    large = dict(fixture)
    large["synthetic_evidence"] = "x" * (128 * 1024 + 1)
    writer, _, _, _ = _components(tmp_path / "payload-bound")
    _admit(writer, large, _base(fixture))
    with pytest.raises(ValueError, match="payload bound exceeded"):
        writer.evidence_lookup(
            (str(fixture["evidence_id"]),), expected_deletion_epoch=0
        )
    writer.close()


def test_evidence_lookup_fails_closed_before_and_after_deletion_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = _load_fixture()
    evidence_id = str(fixture["evidence_id"])
    base = _base(fixture)

    writer, _, guard, _ = _components(tmp_path / "before")
    _admit(writer, fixture, base)
    guard.append(epoch=1, target_ids=(evidence_id,))
    with pytest.raises(ValueError, match="unavailable"):
        writer.evidence_lookup((evidence_id,), expected_deletion_epoch=1)
    with pytest.raises(ValueError, match="stale deletion epoch"):
        writer.evidence_lookup((evidence_id,), expected_deletion_epoch=0)
    writer.close()

    writer, vault, guard, _ = _components(tmp_path / "after")
    _admit(writer, fixture, base)
    original_read = vault.read

    def racing_read(owned_id: str, integrity_hash: str) -> bytes:
        plaintext = original_read(owned_id, integrity_hash)
        guard.append(epoch=1, target_ids=(owned_id,))
        return plaintext

    monkeypatch.setattr(vault, "read", racing_read)
    with pytest.raises(ValueError, match="unavailable") as captured:
        writer.evidence_lookup((evidence_id,), expected_deletion_epoch=0)
    assert fixture["synthetic_evidence"] not in str(captured.value)
    writer.close()


def test_evidence_lookup_integrity_failure_and_diagnostics_leak_no_content(
    tmp_path: Path,
) -> None:
    fixture = _load_fixture()
    evidence_id = str(fixture["evidence_id"])
    writer, vault, _, _ = _components(tmp_path / "memory")
    _admit(writer, fixture, _base(fixture))
    payload_path = vault.root / vault.payload_name(evidence_id)
    envelope = payload_path.read_bytes()
    canary = b"PRIVATE-CANARY-NOT-RETURNED"
    payload_path.write_bytes(envelope.rsplit(b"\n", 1)[0] + b"\n" + canary)
    os.chmod(payload_path, 0o600)
    with pytest.raises(PayloadIntegrityError) as captured:
        writer.evidence_lookup((evidence_id,), expected_deletion_epoch=0)
    diagnostics = repr((captured.value, writer.health(), writer.compile_option_report()))
    assert canary.decode() not in diagnostics
    assert evidence_id not in str(captured.value)
    writer.close()
