from __future__ import annotations

import json
from pathlib import Path

from locus.contracts.canonical import canonical_bytes
from locus.data_plane.correctness.gate import FIXTURE_PATH, run_gate


EXPECTED_PATH = FIXTURE_PATH.with_name("expected-normalized-result.json")


def test_gate3_fixture_is_byte_deterministic_and_pinned(tmp_path: Path) -> None:
    first = run_gate(tmp_path / "first")
    second = run_gate(tmp_path / "second")
    expected = json.loads(EXPECTED_PATH.read_text())
    assert first == second
    assert canonical_bytes(first) == canonical_bytes(expected)
    assert canonical_bytes(first) + b"\n" == EXPECTED_PATH.read_bytes()
