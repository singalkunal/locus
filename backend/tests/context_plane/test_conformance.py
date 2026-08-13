from __future__ import annotations

import json
from pathlib import Path

from locus.cli.fixture import SCENARIO_PATH, run_conformance

ROOT = Path(__file__).resolve().parents[3]


def test_full_phase1_conformance_passes() -> None:
    report = run_conformance(SCENARIO_PATH)
    assert all(check.passed for check in report.checks)
    assert report.context_bundle_hash == (
        "sha256:d826f22a948b0a630d971d3fec6d4070a2a0b6dbb3c5d57e227fd5c3f6ee55c8"
    )


def test_normalized_result_matches_committed_corpus() -> None:
    report = run_conformance(SCENARIO_PATH)
    expected = json.loads((ROOT / "fixtures/v1/expected-normalized-result.json").read_text())
    assert report.model_dump(mode="json", exclude_none=True) == expected
