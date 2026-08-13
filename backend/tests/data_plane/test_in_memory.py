from __future__ import annotations

import pytest
from pydantic import ValidationError

from locus.contracts.models import AdmitRequest, RebuildRequest
from locus.data_plane.memory import InMemoryDataPlane


def test_admission_is_idempotent_without_counting_bytes_twice(admitted_request: AdmitRequest) -> None:
    data = InMemoryDataPlane()
    first = data.admit(admitted_request)
    byte_count = data.content_bytes_received
    second = data.admit(admitted_request)
    assert first.outcome == "admitted"
    assert second.outcome == "duplicate"
    assert second.observation_id == first.observation_id
    assert data.content_bytes_received == byte_count
    assert [entry.event_type for entry in data.journal] == ["observation_admitted"]


def test_excluded_bytes_are_invalid_at_data_plane_boundary(admitted_request: AdmitRequest) -> None:
    payload = admitted_request.model_dump(mode="json")
    payload["policy_decision"]["verdict"] = "excluded"
    with pytest.raises(ValidationError, match="excluded source bytes"):
        AdmitRequest.model_validate(payload)


def test_dry_run_rebuild_rejects_stale_epoch_and_never_publishes(
    admitted_request: AdmitRequest,
) -> None:
    data = InMemoryDataPlane()
    data.admit(admitted_request)
    data.delete(("locus:observation:test-001",))
    progress = data.dry_run_rebuild(
        RebuildRequest(
            generation_id="locus:generation:test-v2",
            source_seq_start=1,
            source_seq_end=data.journal_seq,
            dry_run=True,
            observed_correction_epoch=0,
            observed_deletion_epoch=0,
        )
    )
    assert progress.state == "stale"
    assert progress.published is False
    assert "locus:observation:test-001" in progress.excluded_deleted_ids
