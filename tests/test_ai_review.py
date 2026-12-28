from copy import deepcopy

import pytest

from nsysu_program_api.ai_review import (
    AI_REVIEW_POLICY_VERSION,
    AIReviewAuditError,
    apply_ai_review_audit,
    candidate_set_sha256,
    manual_review_reasons,
    review_reason_details,
    simple_logic_candidate_ids,
    simple_logic_disqualifiers,
    snapshot_sha256,
)
from nsysu_program_api.core import write_json
from nsysu_program_api.requirements import finalize_completion_summary


def simple_program(index: int) -> dict:
    return {
        "program_id": f"prog_{index:016x}",
        "name_zh": f"普通學程 {index}",
        "type": "micro_program",
        "status": "active",
        "warnings": [],
        "review_status": "needs_review",
        "rules": {"kind": "manual_review", "reason": "pending"},
        "selected_pdf_academic_version": "114-1",
        "source": {
            "pdf_binary_sha256": f"{index:064x}",
            "normalized_text_sha256": f"{index + 10:064x}",
        },
        "course_catalog": [
            {
                "catalog_entry_id": f"entry_{index:016x}",
                "requirement_group": "core",
                "notes": "",
            }
        ],
        "structured_requirements": {
            "minimum_total_credits": 9,
            "minimum_core_credits": 3,
            "credit_constraints": [
                {
                    "kind": "minimum_credits",
                    "scope": {"kind": "program"},
                    "minimum_credits": 9,
                },
                {
                    "kind": "minimum_credits",
                    "scope": {
                        "kind": "catalog_filter",
                        "requirement_groups": ["core"],
                    },
                    "minimum_credits": 3,
                },
            ],
        },
    }


def test_special_rules_are_not_ai_approval_candidates() -> None:
    program = simple_program(1)
    assert simple_logic_disqualifiers(program) == []

    program["structured_requirements"]["entry_selection_constraints"] = [
        {"min_entries": 1}
    ]
    assert "entry_selection_constraints" in simple_logic_disqualifiers(program)

    program = simple_program(1)
    program["course_catalog"][0]["notes"] = "三選一，其餘計入總學分"
    assert "special_rule_text_in_course_note" in simple_logic_disqualifiers(program)


def test_pinned_three_sample_audit_marks_exact_candidate_set(tmp_path) -> None:
    programs = [simple_program(index) for index in (1, 2, 3)]
    candidate_ids = simple_logic_candidate_ids(programs)
    sample = []
    for program in programs:
        sample.append(
            {
                "program_id": program["program_id"],
                "pdf_binary_sha256": program["source"]["pdf_binary_sha256"],
                "normalized_text_sha256": program["source"][
                    "normalized_text_sha256"
                ],
                "selected_pdf_academic_version": "114-1",
                "result": "passed",
            }
        )
    write_json(
        tmp_path / "data" / "ai-review" / "115-1.json",
        {
            "academic_version": "115-1",
            "policy_version": AI_REVIEW_POLICY_VERSION,
            "audit_status": "passed",
            "candidate_count": 3,
            "candidate_set_sha256": candidate_set_sha256(candidate_ids),
            "sample": sample,
        },
    )

    assert apply_ai_review_audit(tmp_path, "115-1", programs) == 3
    assert {program["review_status"] for program in programs} == {"ai_approved"}
    assert all(program["review"]["sample_size"] == 3 for program in programs)


def test_human_override_is_never_replaced_by_ai_approval() -> None:
    program = simple_program(1)
    program["review"] = {"override_path": "data/reviewed/115-1/prog.json"}
    assert "human_review_override" in simple_logic_disqualifiers(program)

    approved = deepcopy(program)
    approved["review_status"] = "approved"
    assert simple_logic_candidate_ids([approved]) == []


@pytest.fixture
def prior_cohort(tmp_path):
    programs = [simple_program(i) for i in range(1, 5)]
    for program in programs:
        program["academic_version"] = "115-1"
        program["source"]["parser_version"] = "0.4.0"
        program["source_pdf"] = program["source"]["pdf_url"] = "https://example.org/rules.pdf"
        finalize_completion_summary(program["structured_requirements"])
    ids = simple_logic_candidate_ids(programs)
    audit = {
        "academic_version": "115-1",
        "policy_version": AI_REVIEW_POLICY_VERSION,
        "audit_status": "passed",
        "candidate_count": len(ids),
        "candidate_set_sha256": candidate_set_sha256(ids),
        "sample": [
            {
                "program_id": p["program_id"],
                "pdf_binary_sha256": p["source"]["pdf_binary_sha256"],
                "normalized_text_sha256": p["source"]["normalized_text_sha256"],
                "selected_pdf_academic_version": p["selected_pdf_academic_version"],
                "result": "passed",
            }
            for p in programs[:3]
        ],
    }
    config = tmp_path / "data/ai-review/115-1.json"
    write_json(config, audit)
    original = deepcopy(programs)
    assert apply_ai_review_audit(tmp_path, "115-1", original) == len(ids)
    for program in original:
        finalize_completion_summary(program["structured_requirements"], approved=True)
    snapshot = {"academic_version": "115-1", "data_revision": 7, "programs": original}
    snapshot_path = tmp_path / "api/v1/semesters/115-1/revisions/7/programs.json"
    write_json(snapshot_path, snapshot)
    audit["carry_forward"] = {
        "academic_version": "115-1",
        "data_revision": 7,
        "snapshot_sha256": snapshot_sha256(snapshot),
    }
    write_json(config, audit)
    return programs, config, audit, snapshot_path, snapshot


def test_carry_forward_uses_original_sample_even_if_current_sample_changes(tmp_path, prior_cohort):
    programs, config, audit, _, snapshot = prior_cohort
    for program in programs:
        program["academic_version"] = "115-2"
        program["source"]["retrieved_at"] = "2027-02-01T00:00:00Z"
        program["coordinator"] = "Updated"
    audit["academic_version"] = "115-2"
    write_json(config.with_name("115-2.json"), audit)
    programs[0]["source"]["pdf_binary_sha256"] = "b" * 64  # stale sampled PDF
    programs[1]["review"] = {"override_path": "manual.json"}
    programs[3]["source"]["normalized_text_sha256"] = "c" * 64  # unsampled PDF
    programs.append(simple_program(5))  # newly simple is not an inherited approval
    assert apply_ai_review_audit(tmp_path, "115-2", programs) == 1
    assert [p["review_status"] for p in programs] == [
        "needs_review", "needs_review", "ai_approved", "needs_review", "needs_review",
    ]
    assert programs[2]["review"]["candidate_count"] == 4
    assert programs[2]["review"]["audit_path"] == "data/ai-review/115-2.json"
    assert programs[2]["rules"] == snapshot["programs"][2]["rules"]
    assert programs[1]["review"] == {"override_path": "manual.json"}
    assert manual_review_reasons(programs[0]) == ["historical_evidence_changed"]
    assert review_reason_details(programs[3])[0]["title"].startswith("學程或規則證據已更新")
    assert simple_logic_disqualifiers(programs[3]) == []
    assert manual_review_reasons(programs[1]) == ["human_review_override"]
    assert manual_review_reasons(programs[2]) == []
    assert manual_review_reasons(programs[4]) == ["outside_audit_sample"]


@pytest.mark.parametrize("field", [
    "name_zh", "type", "status", "source_pdf", "parser_version", "selected_pdf_academic_version",
    "course_catalog", "structured_requirements", "rules", "warnings", "institutional_policy_ids",
])
def test_unsampled_evidence_and_eligibility_are_checked(tmp_path, prior_cohort, field):
    programs = prior_cohort[0]
    row = programs[-1]
    if field == "course_catalog":
        row[field][0]["credits_snapshot"] = 6
    elif field == "structured_requirements":
        row[field]["minimum_core_credits"] = 4
    elif field == "parser_version":
        row["source"][field] = "0.5.0"
    elif field == "rules":
        row[field] = {"kind": "course_set"}
    elif field in ("warnings", "institutional_policy_ids"):
        row[field] = ["changed"]
    else:
        row[field] = "changed"
    assert apply_ai_review_audit(tmp_path, "115-1", programs) == 3
    assert row["review_status"] == "needs_review"


@pytest.mark.parametrize("problem", [
    "missing_archive", "mutated_archive", "wrong_revision", "lost_approval", "bad_sample",
    "cohort", "future_term", "missing_pin", "stale_input", "duplicate_current",
])
def test_invalid_history_never_grants_approvals(tmp_path, prior_cohort, problem):
    programs, config, audit, archive, snapshot = prior_cohort
    if problem == "missing_archive":
        audit["carry_forward"]["data_revision"] = 6
    elif problem == "mutated_archive":
        snapshot["programs"][3]["course_catalog"][0]["notes"] = "changed"
        write_json(archive, snapshot)
    elif problem in ("wrong_revision", "lost_approval"):
        if problem == "wrong_revision":
            snapshot["data_revision"] = 8
        else:
            snapshot["programs"][3]["review_status"] = "needs_review"
        audit["carry_forward"]["snapshot_sha256"] = snapshot_sha256(snapshot)
        write_json(archive, snapshot)
    elif problem == "bad_sample":
        audit["sample"][2]["normalized_text_sha256"] = "9" * 64
    elif problem == "cohort":
        audit["candidate_set_sha256"] = "0" * 64
    elif problem == "future_term":
        audit["carry_forward"]["academic_version"] = "115-2"
    elif problem == "missing_pin":
        audit["carry_forward"] = None
    elif problem == "stale_input":
        programs[0]["review_status"] = "ai_approved"
    else:
        programs.append(deepcopy(programs[1]))
    write_json(config, audit)
    before = deepcopy(programs)
    with pytest.raises(AIReviewAuditError):
        apply_ai_review_audit(tmp_path, "115-1", programs)
    assert programs == before
