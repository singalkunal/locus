from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from locus.contracts.export_v2 import SCHEMA_DIR_V2, export_v2_schemas
from locus.cli.fixture_v2 import SCENARIO_PATH_V2, run_conformance_v2
from locus.contracts.models_v2 import (
    CandidateMemory,
    MemoryPromotion,
    OperationV2,
    WireAgentContextRequest,
)

ROOT = Path(__file__).resolve().parents[3]


def test_v2_exported_schemas_are_valid_and_not_stale(tmp_path: Path) -> None:
    generated = export_v2_schemas(tmp_path)
    committed = sorted(SCHEMA_DIR_V2.glob("*.schema.json"))
    assert [path.name for path in generated] == [path.name for path in committed]
    for generated_path, committed_path in zip(generated, committed, strict=True):
        generated_json = json.loads(generated_path.read_text())
        committed_json = json.loads(committed_path.read_text())
        Draft202012Validator.check_schema(committed_json)
        assert generated_json == committed_json


@pytest.mark.parametrize(
    "claim",
    [
        {"client_id": "codex"},
        {"principal_id": "locus:principal:spoof"},
        {"authenticated_role": "confirmation_principal"},
        {"capability_token": "spoof"},
        {"effective_scopes": ["memory.admin"]},
        {"allowed_scopes": ["memory.admin"]},
        {"transport_session_ref": "locus:session:spoof"},
    ],
)
def test_v2_wire_request_rejects_nested_caller_authority(
    claim: dict[str, object],
) -> None:
    with pytest.raises(ValidationError, match="reserved wire field"):
        WireAgentContextRequest(
            operation=OperationV2.RECALL,
            request_id="locus:request:v2-spoof",
            payload={"nested": [{"deeper": claim}]},
        )


def test_candidate_rejects_absent_evidence_and_invented_valid_time() -> None:
    base = {
        "candidate_id": "locus:candidate:test-v2",
        "statement": "A source-grounded statement.",
        "kind": "fact",
        "evidence_refs": ["locus:evidence:test-v2"],
        "episode_refs": ["locus:episode:test-v2"],
        "assertion_origin": "source",
        "authority_class": "source_statement",
        "grounding_state": "entailed",
        "valid_time_basis": "unknown",
        "recorded_from": "2026-08-13T00:00:00Z",
        "confidence_basis": ["source_directness"],
        "run_id": "locus:run:test-v2",
        "generator_version": "test-v2",
        "input_hash": "sha256:" + "0" * 64,
        "generation_id": "locus:generation:test-v2",
        "status": "provisional",
    }
    with pytest.raises(ValidationError, match="at least 1 item"):
        CandidateMemory.model_validate({**base, "evidence_refs": []})
    with pytest.raises(ValidationError, match="unknown valid time must remain unknown"):
        CandidateMemory.model_validate(
            {**base, "valid_from": datetime(2026, 8, 13, tzinfo=timezone.utc)}
        )


def test_model_or_agent_cannot_claim_user_authority_or_direct_promotion() -> None:
    report = run_conformance_v2()
    promotion = report.normalized_result["promotion"]
    with pytest.raises(ValidationError):
        MemoryPromotion.model_validate(
            {
                **promotion,
                "memory_id": "locus:memory:agent-direct-test",
                "actor_origin": "agent",
                "actor_role": "ordinary_client",
            }
        )


def test_v2_fixture_files_validate_and_expected_report_is_exact() -> None:
    examples = {
        SCENARIO_PATH_V2: "fixture_scenario.schema.json",
        ROOT / "fixtures/v2/expected-normalized-result.json": "conformance_report.schema.json",
    }
    assert set((ROOT / "fixtures/v2").glob("*.json")) == set(examples)
    for example, schema_name in examples.items():
        schema = json.loads((SCHEMA_DIR_V2 / schema_name).read_text())
        Draft202012Validator(schema).validate(json.loads(example.read_text()))
    expected = json.loads(
        (ROOT / "fixtures/v2/expected-normalized-result.json").read_text()
    )
    assert run_conformance_v2().model_dump(mode="json", exclude_none=True) == expected
