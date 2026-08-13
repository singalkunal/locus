from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from locus.contracts.canonical import stable_hash
from locus.data_plane.storage.errors import (
    IdempotencyConflictError,
    JournalOrderError,
    StaleFrontierError,
)
from locus.data_plane.storage.gate import (
    _admit,
    _append_primary_fixture,
    _components,
    _event,
    _load_fixture,
)


def _base(fixture: dict[str, object]) -> datetime:
    return datetime.fromisoformat(str(fixture["clock_start"]).replace("Z", "+00:00"))


def test_canonical_journal_outbox_projection_restart_and_backup(tmp_path: Path) -> None:
    fixture = _load_fixture()
    base = _base(fixture)
    writer, _, _, watermark = _components(tmp_path / "memory")
    append = _append_primary_fixture(writer, fixture, base)
    assert append == {
        "admission": "appended",
        "duplicate": "duplicate",
        "normalized_out_of_order_seq": (1, 2),
    }
    assert [event.seq for event in writer.replay_events()] == list(range(1, 8))
    assert writer.health().outbox_pending == 7
    writer.verify_payloads()
    assert writer._connection.execute("SELECT count(*) FROM policy_records").fetchone()[0] == 1
    assert writer._connection.execute("SELECT count(*) FROM feedback_records").fetchone()[0] == 1
    assert [
        row[0]
        for row in writer._connection.execute(
            "SELECT state FROM delivery_records ORDER BY state_ordinal"
        )
    ] == ["indeterminate", "successful"]
    writer.close()

    writer, _, _, _ = _components(tmp_path / "memory", watermark=watermark)
    assert writer.health().outbox_pending == 7

    rebuild = writer.rebuild_projections()
    assert rebuild.source_seq == 7
    assert rebuild.exact_count == 3
    assert rebuild.fts_count == 3
    assert rebuild.adjacency_count == 1
    assert writer.health().outbox_pending == 0

    exact = writer.exact_lookup(
        source_ref=fixture["source_ref"], source_locator=fixture["source_locator"]
    )
    assert [hit.item_id for hit in exact] == [fixture["evidence_id"]]
    assert [hit.item_id for hit in writer.fts_lookup("exponential retry")] == [
        fixture["memory_id"],
        fixture["evidence_id"],
    ]
    assert [hit.relation_id for hit in writer.adjacency_lookup(fixture["memory_id"])] == [
        fixture["relation_id"]
    ]
    assert [hit.item_id for hit in writer.exact_lookup(valid_at=base.isoformat())] == [
        fixture["episode_id"],
        fixture["memory_id"],
    ]

    live_hash = writer.snapshot_logical_hash(writer.db_path)
    backup_path = tmp_path / "backup" / "journal.sqlite"
    assert writer.backup(backup_path) == live_hash
    writer.close()

    writer, _, _, _ = _components(tmp_path / "memory", watermark=watermark)
    assert writer.journal_frontier == 7
    writer.verify_payloads()
    writer.validate_projections()
    assert writer.exact_lookup(item_id=fixture["memory_id"])
    writer.close()


def test_writer_rejects_a_gap_while_normalizer_orders_replay(tmp_path: Path) -> None:
    fixture = _load_fixture()
    base = _base(fixture)
    writer, _, _, _ = _components(tmp_path / "memory")
    payload = {"record_kind": "synthetic_out_of_order"}
    second = _event(
        seq=2,
        event_type="ProjectionRequested",
        subject_ids=("locus:generation:gate2-out-of-order",),
        payload=payload,
        occurred_at=base,
        recorded_at=base,
    )
    with pytest.raises(JournalOrderError, match="does not extend frontier"):
        writer.append_event(second, payload)
    assert writer.journal_frontier == 0
    writer.close()


def test_projection_rebuild_rejects_a_stale_frontier(tmp_path: Path) -> None:
    fixture = _load_fixture()
    writer, _, _, _ = _components(tmp_path / "memory")
    _append_primary_fixture(writer, fixture, _base(fixture))
    with pytest.raises(StaleFrontierError):
        writer.rebuild_projections(expected_frontier=6)
    assert writer.health().projection_state == "empty"
    writer.close()


def test_duplicate_admission_cannot_change_evidence_metadata_or_payload(tmp_path: Path) -> None:
    fixture = _load_fixture()
    base = _base(fixture)
    writer, _, _, _ = _components(tmp_path / "memory")
    _, event, evidence, event_payload = _admit(writer, fixture, base)
    changed_text = "different synthetic evidence"
    changed = evidence.model_copy(update={"integrity_hash": stable_hash(changed_text)})
    with pytest.raises(IdempotencyConflictError, match="canonical evidence metadata"):
        writer.admit_evidence(
            event=event,
            evidence=changed,
            payload=changed_text,
            observation_id=fixture["observation_id"],
            occurred_at=base.isoformat(),
            recorded_at=(base.replace(minute=1)).isoformat(),
            modality="selected_text",
            acquired_by="selection",
            transformation_chain=("synthetic_fixture",),
            policy_decision_id="locus:policy_decision:gate2-admit",
            retention_class="episode",
            event_payload=event_payload,
            source_coordinates={"fixture_line": 1},
        )
    writer.close()
