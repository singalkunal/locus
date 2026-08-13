from __future__ import annotations

import os
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from locus.contracts.canonical import stable_hash
from locus.contracts.models_v2 import JournalEvent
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


def _delivery_event(writer, *, delivery_id: str, state: str) -> None:
    at = datetime.fromisoformat("2026-08-13T09:00:00+00:00")
    payload = {"record_kind": "delivery_state_test", "state": state}
    event_type = "DeliveryAttempted" if state == "indeterminate" else "DeliveryFinalized"
    seq = writer.journal_frontier + 1
    writer.append_event(
        JournalEvent(
            seq=seq,
            event_id=f"locus:journal_event:delivery-state-{seq:04d}",
            event_type=event_type,
            occurred_at=at,
            recorded_at=at,
            actor_origin="system",
            actor_role="system_worker",
            subject_ids=(delivery_id,),
            idempotency_key=f"delivery-state-{seq:04d}",
            authority_class="observation",
            payload_ref=f"locus:payload:delivery-state-{seq:04d}",
            payload_hash=stable_hash(payload),
            correction_epoch=writer.health().correction_epoch,
            deletion_epoch=writer.health().deletion_epoch,
            policy_revision=1,
        ),
        payload,
        delivery_record={"delivery_id": delivery_id, "state": state},
    )


def test_latest_delivery_states_are_bounded_content_free_and_fail_closed(
    tmp_path: Path,
) -> None:
    writer, _, _, _ = _components(tmp_path / "memory")
    successful = "locus:delivery:successful"
    possible = "locus:delivery:possible"
    not_sent = "locus:delivery:not-sent"
    _delivery_event(writer, delivery_id=successful, state="indeterminate")
    _delivery_event(writer, delivery_id=successful, state="successful")
    _delivery_event(writer, delivery_id=possible, state="indeterminate")
    _delivery_event(writer, delivery_id=not_sent, state="indeterminate")
    _delivery_event(writer, delivery_id=not_sent, state="not_sent")

    states = writer.latest_delivery_states(maximum_results=3)
    assert tuple((item.delivery_id, item.state) for item in states) == (
        (not_sent, "not_sent"),
        (possible, "indeterminate"),
        (successful, "successful"),
    )
    assert all(set(item.__dict__) == {"delivery_id", "state"} for item in states)
    with pytest.raises(ValueError, match="bound exceeded"):
        writer.latest_delivery_states(maximum_results=2)
    with pytest.raises(ValueError, match="bound is invalid"):
        writer.latest_delivery_states(maximum_results=257)

    corrupt = "locus:delivery:corrupt"
    _delivery_event(writer, delivery_id=corrupt, state="unknown")
    with pytest.raises(ValueError, match="canonical delivery state is invalid") as captured:
        writer.latest_delivery_states()
    assert corrupt not in str(captured.value)
    writer.close()


def test_latest_delivery_states_reject_duplicate_finalization_and_corruption(
    tmp_path: Path,
) -> None:
    writer, _, _, _ = _components(tmp_path / "duplicate")
    delivery_id = "locus:delivery:duplicate-final"
    _delivery_event(writer, delivery_id=delivery_id, state="indeterminate")
    _delivery_event(writer, delivery_id=delivery_id, state="successful")
    _delivery_event(writer, delivery_id=delivery_id, state="not_sent")
    with pytest.raises(ValueError, match="canonical delivery state is invalid") as duplicate:
        writer.latest_delivery_states()
    assert delivery_id not in str(duplicate.value)
    writer.close()

    root = tmp_path / "corrupt"
    writer, _, _, _ = _components(root)
    _delivery_event(
        writer,
        delivery_id="locus:delivery:corrupt-record",
        state="indeterminate",
    )
    db_path = writer.db_path
    writer.close()
    connection = sqlite3.connect(db_path)
    try:
        connection.execute(
            "UPDATE delivery_records SET record_hash = ?",
            ("sha256:" + "0" * 64,),
        )
        connection.commit()
    finally:
        connection.close()
    writer, _, _, _ = _components(root)
    with pytest.raises(ValueError, match="canonical delivery state is invalid") as corrupt:
        writer.latest_delivery_states()
    assert "corrupt-record" not in str(corrupt.value)
    writer.close()
