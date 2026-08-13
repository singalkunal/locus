from __future__ import annotations

from locus.cli.fixture_v2 import run_conformance_v2


def test_v2_lifecycle_bitemporal_conflict_and_deletion_gate() -> None:
    report = run_conformance_v2()
    checks = {check.name: check.passed for check in report.checks}
    assert checks["five_state_lifecycle"]
    assert checks["append_correction_bitemporal"]
    assert checks["contradiction_and_near_name_separation"]
    assert checks["deletion_dominates_recall_rebuild_reflection"]

    trace = report.normalized_result["lifecycle_trace"]
    assert [item["entered_stage"] for item in trace] == [
        "transient_checkpoint",
        "admitted_observation_evidence",
        "grounded_episode",
        "candidate_memory",
        "durable_memory_view",
    ]
    assert not any(report.normalized_result["deletion"]["rebuild"].values())


def test_v2_one_hundred_recalls_do_not_self_reinforce() -> None:
    report = run_conformance_v2()
    stability = report.normalized_result["read_stability"]
    assert stability["count"] == 100
    assert stability["canonical_before"] == stability["canonical_after"]
    assert stability["activation_input_before"] == stability["activation_input_after"]
    assert report.canonical_state_hash == stability["canonical_before"]
    assert report.activation_input_hash == stability["activation_input_before"]
