from __future__ import annotations

from datetime import datetime, timezone

import pytest

from locus.contracts.canonical import stable_hash
from locus.contracts.models import (
    AdmitRequest,
    CapturePolicyDecision,
    EvidencePart,
    Provenance,
    SourceLocator,
    WorkspaceEvent,
)


@pytest.fixture
def admitted_request() -> AdmitRequest:
    occurred_at = datetime(2026, 8, 13, tzinfo=timezone.utc)
    source = SourceLocator(
        source_ref="locus:source:test-001",
        application="SyntheticTest",
        document="fixture://test",
        locator="synthetic-line:1",
        occurred_at=occurred_at,
    )
    provenance = Provenance(
        observation_id="locus:observation:test-001",
        evidence_id="locus:evidence:test-001",
        source=source,
        author_origin="application",
        obtained_by="app_api",
        transformation_chain=("fixture",),
        generation_id="locus:generation:test-v1",
        status="current",
    )
    return AdmitRequest(
        idempotency_key="test-admission-001",
        policy_decision=CapturePolicyDecision(
            decision_id="locus:capture_policy:test-001",
            policy_revision=1,
            source_ref=source.source_ref,
            verdict="admitted",
            rule_id="test.allow",
            released_data_classes=("synthetic_text",),
        ),
        workspace_event=WorkspaceEvent(
            event_id="locus:workspace_event:test-001",
            interaction_id="locus:interaction:test-001",
            source=source,
            event_kind="document_changed",
            content="Synthetic test event.",
        ),
        evidence_parts=(
            EvidencePart(
                evidence_id=provenance.evidence_id,
                modality="workspace_event",
                content="Synthetic test evidence.",
                integrity_hash=stable_hash("test-evidence"),
                provenance=provenance,
            ),
        ),
        durability_intent="durable_eligible",
        retention_policy="preserved",
    )
