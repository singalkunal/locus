from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from locus.cli.gate4_runtime import build_runtime
from locus.contracts.canonical import stable_hash
from locus.contracts.models_v2 import (
    AuthenticatedAgentContextRequest,
    JournalEvent,
    RecallRequest,
    WireAgentContextRequest,
)
from locus.control_plane import RetrievalPolicyV2
from locus.control_plane.errors_v2 import RetrievalDenied


def _wire(operation: str = "recall") -> WireAgentContextRequest:
    return WireAgentContextRequest(
        operation=operation,
        request_id=f"locus:request:control-{operation}",
        payload={},
    )


def _principal(runtime):
    return runtime.executor.identities.authenticate("gate4-native-binding", _wire())


def _confirmation_principal() -> AuthenticatedAgentContextRequest:
    wire = _wire()
    return AuthenticatedAgentContextRequest(
        wire_request=wire,
        client_id="locus_app",
        principal_id="locus:principal:gate4-confirmation",
        authenticated_role="confirmation_principal",
        effective_scopes=("reflection.policy.version",),
        transport_session_ref="locus:session:gate4-confirmation",
    )


def _compile(runtime):
    principal = _principal(runtime)
    return principal, runtime.governance.compile(
        principal,
        RecallRequest(query="BILL-317", purpose="answer_now"),
        operation="recall",
    )


def test_authorization_clamps_budgets_and_rejects_raw_archive(tmp_path: Path) -> None:
    runtime = build_runtime(tmp_path / "memory")
    try:
        principal = _principal(runtime)
        plan = runtime.governance.authorize(
            principal,
            RecallRequest(
                query="BILL-317",
                purpose="answer_now",
                requested_token_budget=8000,
                requested_item_budget=6,
            ),
            operation="recall",
        )
        assert plan.effective_token_budget == 4000
        assert plan.effective_item_budget == 6
        with pytest.raises(ValueError, match="archive_access"):
            RecallRequest.model_validate(
                {
                    "query": "BILL-317",
                    "purpose": "answer_now",
                    "archive_access": "raw_archive",
                }
            )
    finally:
        runtime.close()


def test_attempt_is_durable_before_bytes_and_ack_is_exact(tmp_path: Path) -> None:
    runtime = build_runtime(tmp_path / "memory")
    try:
        principal, compiled = _compile(runtime)
        prepared = runtime.governance.prepare_delivery(
            principal,
            compiled,
            transport="native_pull",
        )
        assert prepared.send_allowed
        assert runtime.writer.replay_events()[-1].event_type == "DeliveryAttempted"
        assert runtime.governance.delivery_state(prepared.attempt.delivery_id) == "indeterminate"
        with pytest.raises(RetrievalDenied, match="mismatch") as captured:
            runtime.governance.acknowledge_delivery(
                principal,
                delivery_id=prepared.attempt.delivery_id,
                serialized_hash="sha256:" + "0" * 64,
            )
        assert "BILL-317" not in str(captured.value)
        receipt = runtime.governance.acknowledge_delivery(
            principal,
            delivery_id=prepared.attempt.delivery_id,
            serialized_hash=prepared.attempt.serialized_hash,
        )
        assert receipt.outcome == "successful"
        assert receipt.acknowledgement == "adapter_ack"
        assert runtime.governance.delivery_state(prepared.attempt.delivery_id) == "successful"
    finally:
        runtime.close()


def test_native_push_is_persisted_as_a_distinct_exact_transport(tmp_path: Path) -> None:
    runtime = build_runtime(tmp_path / "memory")
    db_path = runtime.writer.db_path
    try:
        principal, compiled = _compile(runtime)
        pushed = runtime.governance.prepare_delivery(
            principal,
            compiled,
            transport="native_push",
        )
        assert pushed.send_allowed
        assert runtime.governance.delivery_state(pushed.attempt.delivery_id) == "indeterminate"
        principal, compiled = _compile(runtime)
        pulled = runtime.governance.prepare_delivery(
            principal,
            compiled,
            transport="native_pull",
        )
        assert pulled.send_allowed
    finally:
        runtime.close()

    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "SELECT delivery_id, record_json FROM delivery_records WHERE state_ordinal = 0",
        ).fetchall()
        transports = {
            delivery_id: json.loads(raw)["transport"] for delivery_id, raw in rows
        }
        assert transports[pushed.attempt.delivery_id] == "native_push"
        assert transports[pulled.attempt.delivery_id] == "native_pull"
        assert pushed.attempt.delivery_id != pulled.attempt.delivery_id
    finally:
        connection.close()


@pytest.mark.parametrize("race", ("policy", "correction", "deletion", "hash"))
def test_pre_byte_revalidation_fails_closed(
    tmp_path: Path,
    race: str,
) -> None:
    runtime = build_runtime(tmp_path / race)
    try:
        principal, compiled = _compile(runtime)
        if race == "policy":
            runtime.governance.activate_policy(
                _confirmation_principal(),
                RetrievalPolicyV2(policy_revision=2),
            )
        elif race == "correction":
            payload = {"record_kind": "gate4_test_correction_epoch"}
            health = runtime.writer.health()
            at = datetime.fromisoformat(runtime.fixture["clock_start"]) + timedelta(hours=4)
            event = JournalEvent(
                seq=health.journal_frontier + 1,
                event_id="locus:journal_event:gate4-test-correction",
                event_type="UserCorrected",
                occurred_at=at,
                recorded_at=at,
                actor_origin="user",
                actor_role="confirmation_principal",
                subject_ids=("locus:memory:gate4-bill-original",),
                idempotency_key="gate4-test-correction",
                authority_class="user_statement",
                payload_ref="locus:payload:gate4-test-correction",
                payload_hash=stable_hash(payload),
                evidence_refs=("locus:evidence:gate4-bill-corrected",),
                correction_epoch=1,
                deletion_epoch=health.deletion_epoch,
                policy_revision=1,
            )
            runtime.writer.append_event(event, payload)
        elif race == "deletion":
            runtime.writer.prepare_deletion(
                epoch=1,
                target_ids=("locus:evidence:gate4-bill-corrected",),
            )
        else:
            compiled = replace(
                compiled,
                bundle=compiled.bundle.model_copy(
                    update={"omissions": (*compiled.bundle.omissions, "tampered")}
                ),
            )
        prepared = runtime.governance.prepare_delivery(
            principal,
            compiled,
            transport="native_pull",
        )
        assert prepared.send_allowed is False
        assert prepared.final_receipt is not None
        assert prepared.final_receipt.outcome == "not_sent"
        assert runtime.governance.delivery_state(prepared.attempt.delivery_id) == "not_sent"
    finally:
        runtime.close()


def test_unpreviewed_transport_session_change_is_attempted_then_not_sent(
    tmp_path: Path,
) -> None:
    runtime = build_runtime(tmp_path / "memory")
    try:
        _, compiled = _compile(runtime)
        other_session = runtime.executor.identities.authenticate(
            "gate4-cli-binding",
            _wire(),
        )
        prepared = runtime.governance.prepare_delivery(
            other_session,
            compiled,
            transport="cli",
        )
        assert prepared.send_allowed is False
        assert prepared.final_receipt is not None
        assert prepared.final_receipt.outcome == "not_sent"
        assert runtime.writer.replay_events()[-2].event_type == "DeliveryAttempted"
        assert runtime.writer.replay_events()[-1].event_type == "DeliveryFinalized"
    finally:
        runtime.close()
