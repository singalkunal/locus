from __future__ import annotations

import json
from pathlib import Path

from locus.contracts.canonical import canonical_bytes
from locus.data_plane.storage.gate import run_gate


def test_gate2_harness_is_byte_stable_and_all_failures_are_visible(tmp_path: Path) -> None:
    first = run_gate(tmp_path / "first")
    second = run_gate(tmp_path / "second")
    assert canonical_bytes(first) == canonical_bytes(second)
    expected_path = (
        Path(__file__).resolve().parents[4]
        / "fixtures"
        / "gate2"
        / "expected-normalized-result.json"
    )
    expected = json.loads(expected_path.read_text(encoding="utf-8"))
    assert canonical_bytes(first) == canonical_bytes(expected)
    assert first["normalized_hash"] == "sha256:c1ac70b5ad55c95623a76585d6a150d9e594375ab7e765c49b16fbae17f9884f"
    assert all(first["failure_matrix"].values())
    assert first["payload_protocol"]["envelope_label"] == (
        "DETERMINISTIC_FAKE_ENVELOPE_NOT_CRYPTOGRAPHY"
    )
    assert first["backup"]["consistent"] is True
    assert first["deletion_guard"]["content_free"] is True
    assert first["sqlite"]["wal_reset_fix"] is True
    assert "ENABLE_FTS5" in first["sqlite"]["compile_options"]
