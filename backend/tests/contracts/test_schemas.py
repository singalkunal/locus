from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from locus.contracts.export import SCHEMA_DIR, export_schemas
from locus.contracts.models import Operation, WireAgentContextRequest

ROOT = Path(__file__).resolve().parents[3]


def test_exported_schemas_are_valid_and_not_stale(tmp_path: Path) -> None:
    generated = export_schemas(tmp_path)
    committed = sorted(SCHEMA_DIR.glob("*.schema.json"))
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
        {"authenticated_role": "maintainer"},
        {"capability_token_ref": "spoof"},
        {"allowed_scopes": ["memory.admin"]},
        {"effective_scopes": ["memory.admin"]},
        {"transport_session_ref": "locus:session:spoof"},
    ],
)
def test_wire_request_rejects_nested_security_claims(claim: dict[str, object]) -> None:
    with pytest.raises(ValidationError, match="reserved wire field"):
        WireAgentContextRequest(
            operation=Operation.HEALTH,
            request_id="locus:request:test-spoof",
            payload={"nested": [{"deeper": claim}]},
        )


def test_wire_request_rejects_unknown_top_level_fields() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        WireAgentContextRequest.model_validate(
            {
                "contract_version": "v1",
                "operation": "health",
                "request_id": "locus:request:test-extra",
                "payload": {},
                "client_id": "spoofed",
            }
        )


def test_exported_wire_schema_rejects_recursive_reserved_fields() -> None:
    schema = json.loads((SCHEMA_DIR / "wire_agent_context_request.schema.json").read_text())
    validator = Draft202012Validator(schema)
    errors = list(
        validator.iter_errors(
            {
                "contract_version": "v1",
                "operation": "health",
                "request_id": "locus:request:schema-spoof",
                "payload": {"nested": [{"effective_scopes": ["memory.admin"]}]},
            }
        )
    )
    assert errors


def test_all_committed_fixture_json_validates_against_exported_schema() -> None:
    examples = {
        ROOT / "fixtures/v1/synthetic-scenario.json": "fixture_scenario.schema.json",
        ROOT / "fixtures/v1/expected-normalized-result.json": "conformance_report.schema.json",
    }
    assert set((ROOT / "fixtures/v1").glob("*.json")) == set(examples)
    for example, schema_name in examples.items():
        schema = json.loads((SCHEMA_DIR / schema_name).read_text())
        Draft202012Validator(schema).validate(json.loads(example.read_text()))
