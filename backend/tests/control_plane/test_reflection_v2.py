from __future__ import annotations

from locus.cli.fixture_v2 import run_conformance_v2


def test_reflection_policy_is_versioned_structured_and_precedence_bound() -> None:
    report = run_conformance_v2()
    reflection = report.normalized_result["reflection"]
    policy1 = reflection["policy_v1"]
    policy2 = reflection["policy_v2"]
    assert policy1["version"] == 1
    assert policy2["version"] == 2
    assert policy1["policy_hash"] != policy2["policy_hash"]
    assert policy2["cadence"]["quiet_hours_start"] == "22:00"
    assert policy2["conditions"]["external_power_required"] is True
    assert policy2["budget"]["max_input_tokens"] == 4000
    assert policy2["notification"]["lock_screen_content"] is False
    assert reflection["excluded_scope_decision"] == {
        "eligible": False,
        "level": "reflection_policy",
        "reason": "structured_source_exclusion",
    }
    assert reflection["hard_scope_decision"]["level"] == "hard_governance"
    assert reflection["corrected_scope_decision"]["level"] == (
        "user_exclusion_or_correction"
    )
    assert reflection["allowed_scope_decision"]["reason"] == "structured_emphasis"


def test_material_brief_and_feedback_remain_review_only() -> None:
    report = run_conformance_v2()
    reflection = report.normalized_result["reflection"]
    brief = reflection["brief"]
    item = brief["items"][0]
    assert brief["policy_version"] == 2
    assert brief["serialized_hash"].startswith("sha256:")
    assert item["matched_user_rule_ids"]
    assert item["evidence_reason_codes"]
    assert item["citations"]
    assert item["uncertainties"]
    assert item["needs_review"]
    assert item["assertion_origin"] == "model"
    assert item["authority_class"] == "model_hypothesis"
    assert item["grounding_state"] == "hypothesis"
    assert reflection["empty_queued"] is False
    assert reflection["duplicate_queued"] is False
    assert reflection["capped_priority_after_more"] == 2
    assert reflection["priority_after_less"] == 1
