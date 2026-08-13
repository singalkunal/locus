from __future__ import annotations

from locus.cli.fixture import main
from locus.cli.fixture_v2 import run_conformance_v2


def test_v2_full_contract_gate_is_byte_stable() -> None:
    first = run_conformance_v2()
    second = run_conformance_v2()
    assert all(check.passed for check in first.checks)
    assert first == second
    assert first.pull_bundle_hash == first.push_bundle_hash


def test_fake_push_capabilities_and_preview_binding_are_explicit() -> None:
    report = run_conformance_v2()
    checks = {check.name: check.passed for check in report.checks}
    assert checks["transport_identity_preview_grant_promotion"]
    assert checks["pull_push_bundle_receipt_equivalence"]
    assert checks["fake_session_capability_trace"]
    assert [event["event_type"] for event in report.normalized_result["session_trace"]] == [
        "discovered",
        "connected",
        "session_started",
        "workspace_selected",
        "workspace_selected",
        "turn_started",
        "answer_delta",
        "status",
        "expansion_requested",
        "expansion_dispatched",
        "cancelled",
        "receipt_acknowledged",
        "proposal_acknowledged",
    ]


def test_cli_rejects_unsupported_contract_version(capsys) -> None:
    assert main(["--contract-version", "v3"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "error: contract version must be v1 or v2\n"
