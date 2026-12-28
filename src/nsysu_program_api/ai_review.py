from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .core import load_json
from .history import check_identity
from .requirements import academic_version_key, finalize_completion_summary

AI_REVIEW_POLICY_VERSION = "simple-logic-v1"
SPECIAL_REQUIREMENT_COLLECTIONS = (
    "entry_selection_constraints",
    "course_count_constraints",
    "program_course_selection_constraints",
    "named_group_selection_constraints",
    "no_double_count_constraints",
    "manual_requirements",
    "source_conflicts",
)
SPECIAL_NOTE_PATTERN = re.compile(
    r"(?:[一二三四五六七八九十兩0-9]+[擇選][一二三四五六七八九十兩0-9]+|"
    r"任選|至少.{0,12}[一二三四五六七八九十兩0-9]+\s*(?:門|科)|"
    r"必修.{0,12}[一二三四五六七八九十兩0-9]+\s*門|"
    r"不得重複|不可重複|至多|最多|上限|"
    r"其餘.{0,20}(?:計入|列入|納入)|可多修|為相同課程)"
)


class AIReviewAuditError(RuntimeError):
    """Raised when the pinned AI-review audit no longer matches generated data."""


def _is_simple_credit_constraint(constraint: dict) -> bool:
    if constraint.get("kind") != "minimum_credits":
        return False
    scope = constraint.get("scope", {})
    kind = scope.get("kind")
    if kind == "program":
        return set(scope) == {"kind"}
    if kind == "catalog_filter":
        groups = scope.get("requirement_groups", [])
        return (
            bool(groups)
            and set(groups) <= {"core", "elective"}
            and set(scope) == {"kind", "requirement_groups"}
        )
    if kind == "course_eligibility":
        affiliations = scope.get("excluded_affiliations", [])
        return (
            bool(affiliations)
            and set(affiliations) <= {"home_department", "double_major", "minor"}
            and scope.get("excluded_course_roles") == ["all"]
            and set(scope)
            == {"kind", "excluded_affiliations", "excluded_course_roles"}
        )
    return False


def simple_logic_disqualifiers(program: dict) -> list[str]:
    """Return conservative reasons a program still requires targeted review."""
    requirements = program.get("structured_requirements", {})
    reasons = []
    if program.get("status") != "active":
        reasons.append("not_active")
    if program.get("warnings"):
        reasons.append("parser_warning")
    if not program.get("course_catalog"):
        reasons.append("empty_course_catalog")
    if requirements.get("minimum_total_credits") is None:
        reasons.append("missing_total_minimum")
    for field in (
        "maximum_total_credits",
        "maximum_core_credits",
        "maximum_elective_credits",
        "minimum_core_courses",
        "minimum_elective_courses",
    ):
        if requirements.get(field) is not None:
            reasons.append(field)
    for collection in SPECIAL_REQUIREMENT_COLLECTIONS:
        if requirements.get(collection):
            reasons.append(collection)
    if any(
        not _is_simple_credit_constraint(constraint)
        for constraint in requirements.get("credit_constraints", [])
    ):
        reasons.append("non_standard_credit_constraint")
    if any(
        course.get("requirement_group") not in {"core", "elective"}
        for course in program.get("course_catalog", [])
    ):
        reasons.append("unclassified_course")
    if any(
        SPECIAL_NOTE_PATTERN.search(course.get("notes") or "")
        for course in program.get("course_catalog", [])
    ):
        reasons.append("special_rule_text_in_course_note")
    if program.get("review", {}).get("override_path"):
        reasons.append("human_review_override")
    return sorted(set(reasons))


REASON_TITLES = {
    "outside_audit_sample": "此版本尚未納入既有抽樣審核，需確認新版來源",
    "historical_evidence_changed": "學程或規則證據已更新，未沿用歷史抽樣審核結果",
    "not_active": "學程不是啟用狀態",
    "parser_warning": "PDF 解析仍有警告",
    "empty_course_catalog": "未擷取到課程",
    "missing_total_minimum": "缺少總學分下限",
    "entry_selection_constraints": "有任選／至少選課規則",
    "course_count_constraints": "有同名、等價或課程門數限制",
    "program_course_selection_constraints": "有學程科目層級選擇規則",
    "named_group_selection_constraints": "有命名群組選擇規則",
    "no_double_count_constraints": "有不得重複採計規則",
    "manual_requirements": "有需依學生情況或外部證明判斷的條件",
    "source_conflicts": "官方文件內有尚未解決的數量衝突",
    "non_standard_credit_constraint": "有上限、特定範圍或條件式學分規則",
    "unclassified_course": "仍有課程無法歸入核心或選修",
    "special_rule_text_in_course_note": "課程備註含任選、上限或互斥文字",
    "human_review_override": "本筆已套用人工修正版，仍需覆核修正內容",
    "maximum_core_credits": "有核心學分上限",
    "minimum_core_courses": "有核心最低門數",
    "minimum_elective_courses": "有選修最低門數",
}


def manual_review_reasons(program: dict) -> list[str]:
    """Explain an expired approval without changing eligibility for a future review."""
    reasons = simple_logic_disqualifiers(program)
    if (
        program.get("review_status") == "needs_review"
        and program.get("review", {}).get("carry_forward_status") == "evidence_changed"
    ):
        reasons.append("historical_evidence_changed")
    if not reasons and program.get("review_status") == "needs_review":
        reasons.append("outside_audit_sample")
    return reasons


def review_reason_details(program: dict, reasons: list[str] | None = None) -> list[dict]:
    """Return concrete, reviewer-facing explanations instead of opaque codes."""
    reasons = reasons or manual_review_reasons(program)
    requirements = program.get("structured_requirements", {})
    details = []
    collections = {
        "entry_selection_constraints": "entry_selection_constraints",
        "course_count_constraints": "course_count_constraints",
        "program_course_selection_constraints": "program_course_selection_constraints",
        "named_group_selection_constraints": "named_group_selection_constraints",
        "no_double_count_constraints": "no_double_count_constraints",
    }
    for reason in reasons:
        evidence: list[str] = []
        if reason in collections:
            for item in requirements.get(collections[reason], []):
                source = re.sub(r"\s+", " ", item.get("source_text", "")).strip()
                if source:
                    evidence.append(source)
        elif reason == "manual_requirements":
            for item in requirements.get("manual_requirements", []):
                context = item.get("requirement_context", "program_completion")
                description = re.sub(r"\s+", " ", item.get("description", "")).strip()
                if description:
                    evidence.append(f"[{context}] {description}")
        elif reason == "source_conflicts":
            for conflict in requirements.get("source_conflicts", []):
                if conflict.get("resolution_status") != "resolved":
                    values = ", ".join(
                        str(candidate.get("value"))
                        for candidate in conflict.get("candidates", [])
                    )
                    evidence.append(f"{conflict.get('semantic_key')}: 候選值 {values}")
        elif reason == "non_standard_credit_constraint":
            for item in requirements.get("credit_constraints", []):
                if not _is_simple_credit_constraint(item):
                    source = re.sub(r"\s+", " ", item.get("source_text", "")).strip()
                    if source:
                        evidence.append(source)
        elif reason == "special_rule_text_in_course_note":
            evidence.extend(
                re.sub(r"\s+", " ", course.get("notes", "")).strip()
                for course in program.get("course_catalog", [])
                if SPECIAL_NOTE_PATTERN.search(course.get("notes") or "")
            )
        elif reason == "parser_warning":
            evidence.extend(str(value) for value in program.get("warnings", []))
        elif reason == "unclassified_course":
            names = [
                course.get("course_name_snapshot", "")
                for course in program.get("course_catalog", [])
                if course.get("requirement_group") not in {"core", "elective"}
            ]
            if names:
                evidence.append(f"{len(names)} 門：" + "、".join(names[:8]))
        unique_evidence = list(dict.fromkeys(value for value in evidence if value))
        details.append(
            {
                "code": reason,
                "title": REASON_TITLES.get(reason, reason),
                "details": unique_evidence[:8],
                "additional_detail_count": max(0, len(unique_evidence) - 8),
            }
        )
    return details


def simple_logic_candidate_ids(programs: list[dict]) -> list[str]:
    return sorted(
        program["program_id"]
        for program in programs
        if not simple_logic_disqualifiers(program)
    )


def candidate_set_sha256(candidate_ids: list[str]) -> str:
    canonical = json.dumps(
        sorted(candidate_ids), ensure_ascii=False, separators=(",", ":")
    ).encode()
    return hashlib.sha256(canonical).hexdigest()


def snapshot_sha256(envelope: dict) -> str:
    """Pin the complete original release, independent of JSON formatting and line endings."""
    canonical = json.dumps(envelope, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _original_release(root: Path, target: str, pin: dict) -> list[dict]:
    """Validate the old evidence before looking at any current candidate."""
    if not isinstance(pin, dict):
        raise AIReviewAuditError("invalid carry_forward reference")
    term = pin.get("academic_version")
    revision = pin.get("data_revision")
    key = academic_version_key(term) if isinstance(term, str) else None
    target_key = academic_version_key(target)
    if not key or not target_key or key > target_key or type(revision) is not int or revision < 1:
        raise AIReviewAuditError("invalid carry_forward semester or revision")
    base = root / "api/v1/semesters" / term / "revisions" / str(revision)
    path = base / "programs.json"
    try:
        snapshot = load_json(path, None)
        if (
            not isinstance(snapshot, dict)
            or snapshot.get("data_revision") != revision
            or snapshot_sha256(snapshot) != pin.get("snapshot_sha256")
        ):
            raise ValueError("missing or mismatched snapshot")
        check_identity(snapshot, term)
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        raise AIReviewAuditError(f"{path}: invalid carry_forward evidence") from exc
    programs = snapshot["programs"]
    approved = [p for p in programs if p.get("review_status") == "ai_approved"]
    if sorted(p["program_id"] for p in approved) != simple_logic_candidate_ids(programs):
        raise AIReviewAuditError(f"{path}: original approvals do not match simple candidates")
    for row in approved:
        review = row.get("review") or {}
        source = row.get("source") or {}
        if (
            review.get("method") != "random_sampled_simple_logic"
            or review.get("policy_version") != AI_REVIEW_POLICY_VERSION
            or review.get("candidate_count") != len(approved)
            or review.get("sample_size") != 3
            or not source.get("parser_version")
            or not academic_version_key(row.get("selected_pdf_academic_version"))
            or any(
                not re.fullmatch("[a-f0-9]{64}", source.get(field) or "")
                for field in ("pdf_binary_sha256", "normalized_text_sha256")
            )
        ):
            raise AIReviewAuditError(
                f"{path}: incomplete original evidence for {row['program_id']}"
            )
    return programs


def _same_review_evidence(old: dict, current: dict) -> bool:
    # Changes to contact details, retrieval times or the release term are not rule changes.
    fields = (
        "name_zh", "type", "status", "source_pdf", "selected_pdf_academic_version",
        "course_catalog", "institutional_policy_ids", "institutional_policy_applied_rule_ids",
    )
    source_fields = (
        "catalog_url", "pdf_url", "pdf_binary_sha256", "normalized_text_sha256",
        "parser_version", "extractor_versions",
    )
    if any(old.get(key) != current.get(key) for key in fields) or any(
        old["source"].get(key) != current.get("source", {}).get(key) for key in source_fields
    ):
        return False
    # The legacy evaluator's message and summary are outputs of approval, not inputs.
    rules = dict(current.get("rules", {}))
    original_rules = dict(old.get("rules", {}))
    if rules.get("kind") == original_rules.get("kind") == "manual_review":
        rules.pop("reason", None)
        original_rules.pop("reason", None)
    requirements = dict(current["structured_requirements"])
    finalize_completion_summary(requirements, approved=True)
    return rules == original_rules and requirements == old["structured_requirements"]


def apply_ai_review_audit(root: Path, academic_version: str, programs: list[dict]) -> int:
    """Apply a fail-closed, sampled AI approval to the exact simple-rule set."""
    path = root / "data" / "ai-review" / f"{academic_version}.json"
    audit = load_json(path, None)
    if audit is None:
        return 0
    if audit.get("academic_version") != academic_version:
        raise AIReviewAuditError(f"{path}: academic_version does not match")
    if audit.get("policy_version") != AI_REVIEW_POLICY_VERSION:
        raise AIReviewAuditError(f"{path}: unsupported policy_version")
    if audit.get("audit_status") != "passed":
        raise AIReviewAuditError(f"{path}: audit has not passed")

    # A carry-forward is not a new sample. The full original cohort, including all
    # three samples, must still verify against the pinned historical publication.
    carry = "carry_forward" in audit
    cohort = (
        _original_release(root, academic_version, audit["carry_forward"]) if carry else programs
    )
    candidate_ids = simple_logic_candidate_ids(cohort)
    if audit.get("candidate_count") != len(candidate_ids):
        raise AIReviewAuditError(f"{path}: candidate count no longer matches")
    if audit.get("candidate_set_sha256") != candidate_set_sha256(candidate_ids):
        raise AIReviewAuditError(f"{path}: candidate set no longer matches")

    by_id = {program["program_id"]: program for program in cohort}
    sample = audit.get("sample", [])
    if len(sample) != 3 or len({item.get("program_id") for item in sample}) != 3:
        raise AIReviewAuditError(f"{path}: exactly three unique samples are required")
    for item in sample:
        program_id = item.get("program_id")
        if program_id not in candidate_ids or program_id not in by_id:
            raise AIReviewAuditError(f"{path}: sampled program is not a candidate")
        program = by_id[program_id]
        source = program.get("source", {})
        expected = {
            "pdf_binary_sha256": source.get("pdf_binary_sha256"),
            "normalized_text_sha256": source.get("normalized_text_sha256"),
            "selected_pdf_academic_version": program.get(
                "selected_pdf_academic_version"
            ),
        }
        if any(item.get(field) != value for field, value in expected.items()):
            raise AIReviewAuditError(f"{path}: sampled source evidence is stale")
        if item.get("result") != "passed":
            raise AIReviewAuditError(f"{path}: sampled review did not pass")

    audit_path = str(path.relative_to(root)).replace("\\", "/")
    approved_count = 0
    current_by_id = {program["program_id"]: program for program in programs} if carry else by_id
    if carry and len(current_by_id) != len(programs):
        raise AIReviewAuditError(f"{path}: duplicate current program ID")
    if carry and any(p.get("review_status") == "ai_approved" for p in programs):
        raise AIReviewAuditError(f"{path}: input already contains stale AI approval")
    for program_id in candidate_ids:
        program = current_by_id.get(program_id)
        if not program or program.get("review_status") != "needs_review":
            continue
        if carry and (
            simple_logic_disqualifiers(program)
            or not _same_review_evidence(by_id[program_id], program)
        ):
            if not program.get("review", {}).get("override_path"):
                program.setdefault("review", {})["carry_forward_status"] = "evidence_changed"
            continue
        program["review_status"] = "ai_approved"
        program["review"] = {
            "method": "random_sampled_simple_logic",
            "policy_version": AI_REVIEW_POLICY_VERSION,
            "audit_path": audit_path,
            "candidate_count": len(candidate_ids),
            "sample_size": len(sample),
        }
        program["rules"] = {
            "kind": "manual_review",
            "reason": (
                "Legacy course-code evaluator is unavailable; AI-Approved status "
                "applies to structured_requirements"
            ),
        }
        approved_count += 1
    return approved_count
