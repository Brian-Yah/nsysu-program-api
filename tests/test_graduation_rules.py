from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from nsysu_program_api.graduation_rule_fetch import (
    graduation_rule_coverage,
    graduation_rule_regression_errors,
    parse_official_department_rule,
)
from nsysu_program_api.graduation_rules import (
    build_graduation_rules_api,
    validate_common_references,
    validate_department_references,
)

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_113_DEPARTMENT_CODES = {
    "B1010",
    "B1020",
    "B1030",
    "B1060",
    "B2010",
    "B2020",
    "B2030",
    "B2040",
    "B3010",
    "B3020",
    "B3040",
    "B3090",
    "B3100",
    "B3240",
    "B4010",
    "B4020",
    "B4030",
    "B4610",
    "B5020",
    "B5040",
    "B5090",
    "B6060",
    "B6090",
    "B7610",
    "B8010",
    "B8060",
}


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def schema_errors(schema_name: str, instance: dict) -> list[str]:
    schema = load(ROOT / "schemas" / schema_name)
    return [
        error.message
        for error in Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(
            instance
        )
    ]


def test_common_113_plus_fixture() -> None:
    common = load(ROOT / "data/graduation-rules/common/113-plus.json")
    assert schema_errors("graduation-common-rule.schema.json", common) == []
    assert validate_common_references(common) == []

    requirements = common["requirements"]
    assert requirements["language_literacy"]["chinese"]["credits"] == 3
    assert requirements["language_literacy"]["english"]["credits"] == 3
    assert requirements["language_literacy"]["eap_esp"]["minimum_courses"] == 1
    assert requirements["language_literacy"]["eap_esp"]["minimum_credits"] == 3
    assert requirements["cross_college"]["minimum_credits"] == 8
    assert requirements["cross_college"]["outside_home_college_required"] is True
    assert (
        requirements["cross_college"]["local_language_certification_maximum_exemption_credits"] == 2
    )
    assert requirements["liberal_arts"]["minimum_credits"] == 13
    assert requirements["liberal_arts"]["minimum_dimensions"] == 4
    assert requirements["liberal_arts"]["maximum_credits_counted_toward_minimum_graduation"] == 19
    assert requirements["experiential_courses"]["service_learning"]["required_credits"] == 1
    assert requirements["experiential_courses"]["university_way"]["required_events"] == 6
    assert requirements["sport_and_health"]["required_credits"] == 4
    assert sum(item["credits"] for item in requirements["sport_and_health"]["composition"]) == 4
    assert (
        requirements["sport_and_health"]["special_admission_compositions"][0]["required_credits"]
        == 8
    )
    assert requirements["english_proficiency_certification"]["required"] is True
    assert requirements["international_or_interdisciplinary_learning"]["required"] is True
    assert {item["category"] for item in requirements["credit_exclusions"]} == {
        "education_program",
        "sport",
        "military",
    }


def test_common_112_fixture_is_versioned_independently() -> None:
    common = load(ROOT / "data/graduation-rules/common/112.json")
    assert schema_errors("graduation-common-rule.schema.json", common) == []
    assert validate_common_references(common) == []
    assert common["effective_entry_year"] == {"minimum": "112", "maximum": "112"}

    requirements = common["requirements"]
    assert requirements["language_literacy"]["chinese"]["credits"] == 3
    assert requirements["language_literacy"]["english"]["credits"] == 3
    assert requirements["language_literacy"]["eap_esp"]["minimum_courses"] == 1
    assert requirements["cross_college"]["minimum_credits"] == 8
    assert requirements["liberal_arts"]["minimum_credits"] == 13
    assert requirements["liberal_arts"]["minimum_dimensions"] == 4
    science_colleges = requirements["liberal_arts"]["college_specific_rules"][0]
    assert science_colleges["college_groups"] == ["理學院", "工學院", "海洋科學學院"]
    assert "醫學院" not in science_colleges["college_groups"]
    assert requirements["experiential_courses"]["university_way"]["required_events"] == 6
    assert requirements["sport_and_health"]["required_credits"] == 4
    assert requirements["english_proficiency_certification"]["required"] is True


def test_applied_math_113_fixture() -> None:
    rule = load(ROOT / "data/graduation-rules/113/bachelor/B2040.json")
    assert schema_errors("graduation-department-rule.schema.json", rule) == []
    assert validate_department_references(rule) == []
    assert rule["credit_requirements"]["minimum_graduation_credits"] == 128
    assert rule["credit_requirements"]["minimum_department_elective_credits"] is None
    choice = next(
        group for group in rule["course_groups"] if group["rule_kind"] == "choose_n_from_m"
    )
    assert choice["minimum_courses"] == 2
    assert len(choice["course_ids"]) == 3
    assert choice["maximum_courses"] is None
    assert rule["additional_credit_rules"][0]["additional_credits"] == 12
    unverified = [course for course in rule["courses"] if course["credits"] is None]
    assert unverified
    assert all(course["manual_review_required"] for course in unverified)


def test_ibba_113_fixture() -> None:
    rule = load(ROOT / "data/graduation-rules/113/bachelor/B4610.json")
    assert schema_errors("graduation-department-rule.schema.json", rule) == []
    assert validate_department_references(rule) == []
    assert rule["credit_requirements"] == {
        "minimum_graduation_credits": 128,
        "minimum_required_credits": 66,
        "minimum_elective_credits": 62,
        "minimum_department_elective_credits": None,
        "minimum_department_professional_credits": 38,
    }
    assert all(course["canonical_name_en"] for course in rule["courses"])
    choice = rule["course_groups"][0]
    assert (choice["minimum_courses"], len(choice["course_ids"])) == (3, 5)
    assert choice["minimum_credits"] == 9
    assert (
        next(
            group
            for group in rule["course_groups"]
            if group["group_id"] == "ibba_emi_liberal_arts_minimum"
        )["minimum_credits"]
        == 6
    )
    assert (
        next(
            group
            for group in rule["course_groups"]
            if group["group_id"] == "ibba_chinese_taught_elective_cap"
        )["maximum_counted_credits"]
        == 30
    )
    assert any("交換" in item["description"] for item in rule["manual_review_rules"])


def test_department_schema_supports_requested_relationships() -> None:
    rule = load(ROOT / "data/graduation-rules/113/bachelor/B4610.json")
    rule["courses"][0]["known_aliases"] = [{"name": "Calculus I", "language": "en"}]
    rule["courses"][0]["alternatives"] = [
        {
            "canonical_name_zh": "微積分甲",
            "canonical_name_en": "Calculus A",
            "known_aliases": [],
            "credits": 3,
            "source_document": "ibba-113",
            "approval_required": True,
            "notes": ["Schema capability fixture only."],
        }
    ]
    rule["course_groups"].append(
        {
            "group_id": "cross_category_fixture",
            "name_zh": "跨類別範例",
            "name_en": "Cross-category fixture",
            "rule_kind": "cross_category",
            "course_ids": ["ibba_calculus", "ibba_economics_1"],
            "minimum_courses": 2,
            "maximum_courses": None,
            "minimum_credits": 6,
            "category_requirements": [
                {"category": "quantitative", "minimum_courses": 1, "minimum_credits": 3},
                {"category": "economics", "minimum_courses": 1, "minimum_credits": 3},
            ],
            "counts_toward": "required",
            "source_document": "ibba-113",
            "manual_review_required": True,
            "notes": ["Schema capability fixture only."],
        }
    )
    rule["prerequisites"] = [
        {
            "course_id": "ibba_economics_2",
            "prerequisite_course_ids": ["ibba_economics_1"],
            "requirement": "required",
            "source_document": "ibba-113",
            "notes": [],
        }
    ]
    rule["non_duplicated_counting_groups"] = [
        {
            "group_id": "calculus_no_double_count",
            "course_ids": ["ibba_calculus", "ibba_economics_1"],
            "maximum_counted_courses": 1,
            "source_document": "ibba-113",
            "notes": ["Schema capability fixture only."],
        }
    ]
    assert schema_errors("graduation-department-rule.schema.json", rule) == []
    assert validate_department_references(rule) == []


def test_official_table_parser_builds_courses_groups_and_manual_rules() -> None:
    def row(values: list[str]) -> str:
        return "<tr>" + "".join(f"<td>{value}</td>" for value in values) + "</tr>"

    empty_semesters = [""] * 12
    html = "<table>" + "".join(
        [
            row(["國立中山大學必修科目表（113學年度入學新生適用）"]),
            row(["系所別：測試學系"]),
            row(
                ["專<br>業<br>必<br>修", "一般必修", "程式設計", "3", *([""] * 11), "", "", ""]
            ),
            row(["資料結構", "", "", "", "3", *([""] * 8), "", "", ""]),
            row(["分組必修", "【A】：計 2 科任選 1 科"]),
            row(["人工智慧", *empty_semesters[:6], "3", *empty_semesters[7:], "A", "2", "1"]),
            row(["資料探勘", *empty_semesters[:7], "3", *empty_semesters[8:], "A", "2", "1"]),
            row(["最低畢<br>業學分數", "128", "必修比重", "50%"]),
            row(
                [
                    "修課<br>規定",
                    "1.通識教育課程必修28學分。2.專業必修科目計30學分。"
                    "3.本系選修課程至少修習24學分。4.國外同級學校畢業年級相當"
                    "國內高中二年級者應增加12學分。5.本系選修課程至少修習24學分。",
                ]
            ),
            row(["備註", "特殊資格須由系所人工審核。"]),
        ]
    ) + "</table>"

    rule = parse_official_department_rule(
        html,
        entry_year="113",
        department_code="B9990",
        department_name="測試學系",
        source_url="https://example.test/B9990",
        source_hash="a" * 64,
        reviewed_at="2026-08-21",
    )

    assert rule["credit_requirements"]["minimum_graduation_credits"] == 128
    assert rule["credit_requirements"]["minimum_department_professional_credits"] == 30
    assert rule["credit_requirements"]["minimum_department_elective_credits"] == 24
    assert len(rule["courses"]) == 4
    assert rule["courses"][0]["recommendedYear"] == 1
    assert rule["courses"][0]["recommendedSemester"] == "fall"
    assert rule["courses"][1]["recommendedYear"] == 2
    assert rule["course_groups"][0]["minimum_courses"] == 1
    assert len(rule["course_groups"][0]["course_ids"]) == 2
    assert rule["additional_credit_rules"][0]["additional_credits"] == 12
    assert any("特殊資格" in item["description"] for item in rule["manual_review_rules"])
    descriptions = [item["description"] for item in rule["manual_review_rules"]]
    assert not any("通識教育課程必修28學分" in value for value in descriptions)
    assert not any("應增加12學分" in value for value in descriptions)
    assert sum("本系選修課程至少修習24學分" in value for value in descriptions) == 1
    assert schema_errors("graduation-department-rule.schema.json", rule) == []
    assert validate_department_references(rule) == []


def test_postbac_medicine_elective_total_includes_department_subset() -> None:
    fixture = load(ROOT / "data/graduation-rules/115/bachelor/B8010.json")
    rules_text = next(
        rule["description"]
        for rule in fixture["manual_review_rules"]
        if "另須修滿選修" in rule["description"]
    )
    html = (
        "<table>"
        "<tr><td>最低畢業學分數</td><td>175</td></tr>"
        f"<tr><td>修課規定</td><td>{rules_text}</td></tr>"
        "</table>"
    )
    parsed = parse_official_department_rule(
        html,
        entry_year="115",
        department_code="B8010",
        department_name=fixture["department_name_zh"],
        source_url="https://example.test/B8010",
        source_hash="a" * 64,
        reviewed_at="2026-12-07",
    )
    published = load(ROOT / "api/v1/graduation-rules/115/bachelor/B8010.json")
    for rule in (fixture, parsed, published):
        credits = rule["credit_requirements"]
        assert credits["minimum_elective_credits"] == 4
        assert credits["minimum_department_elective_credits"] == 2


def test_zero_credit_graduation_condition_is_not_published_as_course_credit() -> None:
    def row(values: list[str]) -> str:
        return "<tr>" + "".join(f"<td>{value}</td>" for value in values) + "</tr>"

    html = "<table>" + "".join(
        [
            row(["專<br>業<br>必<br>修", "", "畢業條件", "0", *([""] * 11), "", "", ""]),
            row(["最低畢業學分數", "128"]),
        ]
    ) + "</table>"
    rule = parse_official_department_rule(
        html,
        entry_year="113",
        department_code="B9999",
        department_name="測試學系",
        source_url="https://example.test/B9999",
        source_hash="a" * 64,
        reviewed_at="2026-08-21",
    )

    course = rule["courses"][0]
    assert course["credits"] is None
    assert course["manual_review_required"] is True
    assert any("表列為0學分" in note for note in course["notes"])


def test_112_department_rule_uses_112_common_rules() -> None:
    html = """
    <table>
      <tr><td>專<br>業<br>必<br>修</td><td></td><td>程式設計</td><td>3</td>
      <td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td>
      <td></td><td></td><td></td><td></td><td></td><td></td></tr>
      <tr><td>最低畢業學分數</td><td>128</td></tr>
    </table>
    """
    rule = parse_official_department_rule(
        html,
        entry_year="112",
        department_code="B9998",
        department_name="測試學系",
        source_url="https://example.test/B9998",
        source_hash="a" * 64,
        reviewed_at="2026-08-22",
    )

    assert rule["common_rule_ref"] == "../../common/112.json"
    assert rule["credit_requirements"]["minimum_graduation_credits"] == 128
    assert schema_errors("graduation-department-rule.schema.json", rule) == []


def test_graduation_sync_rejects_suspicious_data_loss() -> None:
    previous = {
        "courses": [{"course_id": str(index)} for index in range(20)],
        "credit_requirements": {"minimum_graduation_credits": 128},
    }
    candidate = {
        "courses": [{"course_id": str(index)} for index in range(5)],
        "credit_requirements": {"minimum_graduation_credits": None},
    }
    assert graduation_rule_regression_errors(previous, candidate) == [
        "course row count dropped from 20 to 5",
        "minimum graduation credits disappeared",
    ]

    ordinary_official_change = {
        "courses": [{"course_id": str(index)} for index in range(18)],
        "credit_requirements": {"minimum_graduation_credits": 130},
    }
    assert graduation_rule_regression_errors(previous, ordinary_official_change) == []


def test_graduation_coverage_reports_course_and_minimum_availability() -> None:
    coverage = graduation_rule_coverage(
        [
            {
                "courses": [{"course_id": "one"}],
                "credit_requirements": {"minimum_graduation_credits": 128},
            },
            {"courses": [], "credit_requirements": {"minimum_graduation_credits": None}},
        ]
    )
    assert coverage["department_count"] == 2
    assert coverage["with_course_table_count"] == 1
    assert coverage["with_minimum_graduation_credits_count"] == 1
    assert coverage["course_table_coverage_ratio"] == 0.5


def test_unknown_minimum_is_allowed_only_for_partial_manual_rule() -> None:
    rule = load(ROOT / "data/graduation-rules/113/bachelor/B2040.json")
    rule["credit_requirements"]["minimum_graduation_credits"] = None
    rule["courses"] = []
    rule["course_groups"] = []
    assert schema_errors("graduation-department-rule.schema.json", rule) == []
    assert validate_department_references(rule) == []

    rule["manual_review_rules"] = []
    errors = validate_department_references(rule)
    assert "unknown minimum_graduation_credits requires partial manual review rules" in errors
    assert "empty course rules require partial manual review rules" in errors


def test_113_department_fixtures_cover_all_active_bachelor_codes() -> None:
    paths = sorted((ROOT / "data/graduation-rules/113/bachelor").glob("*.json"))
    rules = [load(path) for path in paths]

    assert len(rules) == 26
    assert {rule["department_code"] for rule in rules} == EXPECTED_113_DEPARTMENT_CODES
    for rule in rules:
        assert schema_errors("graduation-department-rule.schema.json", rule) == []
        assert validate_department_references(rule) == []


def test_department_fixture_counts_follow_verified_lifecycles() -> None:
    expected_counts = {"112": 25, "113": 26, "114": 28, "115": 28}
    excluded = {
        "112": {"B3080", "B5610", "B7020", "B7620", "B8060", "B8070"},
        "113": {"B3080", "B5610", "B7020", "B7620", "B8070"},
        "114": {"B3080", "B5610", "B7020"},
        "115": {"B3080", "B5610", "B7610"},
    }
    for year, expected_count in expected_counts.items():
        codes = {
            path.stem
            for path in (ROOT / "data/graduation-rules" / year / "bachelor").glob(
                "*.json"
            )
        }
        assert len(codes) == expected_count
        assert codes.isdisjoint(excluded[year])


def test_builder_publishes_static_paths_and_removes_stale_file(tmp_path: Path) -> None:
    for name in (
        "graduation-common-rule.schema.json",
        "graduation-department-rule.schema.json",
    ):
        destination = tmp_path / "schemas" / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / "schemas" / name, destination)
    shutil.copytree(ROOT / "data/graduation-rules", tmp_path / "data/graduation-rules")
    stale = tmp_path / "api/v1/graduation-rules/113/bachelor/STALE.json"
    stale.parent.mkdir(parents=True, exist_ok=True)
    stale.write_text("{}", encoding="utf-8")
    manifest = tmp_path / "api/v1/manifest.json"
    manifest.write_text('{"data_revision": 8, "graduation_rule_department_count": 124}')

    index = build_graduation_rules_api(tmp_path)
    updated = load(manifest)
    assert updated["data_revision"] == 8
    assert updated["graduation_rule_department_count"] == index["department_count"]
    assert updated["graduation_rule_manual_review_required_department_count"] == (
        index["manual_review_required_department_count"]
    )

    expected_count = len(
        list((tmp_path / "data/graduation-rules").glob("[0-9][0-9][0-9]/bachelor/*.json"))
    )
    assert index["department_count"] == expected_count
    assert index["paths"]["common_by_entry_year"] == {
        "112": "common/112.json",
        "113_plus": "common/113-plus.json",
    }
    assert (tmp_path / "api/v1/graduation-rules/common/112.json").exists()
    assert (tmp_path / "api/v1/graduation-rules/common/113-plus.json").exists()
    assert (tmp_path / "api/v1/graduation-rules/113/bachelor/B2040.json").exists()
    assert (tmp_path / "api/v1/graduation-rules/113/bachelor/B4610.json").exists()
    assert (tmp_path / "api/v1/graduation-rules/index.json").exists()
    assert not stale.exists()
    department_path = tmp_path / "api/v1/graduation-rules/113/bachelor/B2040.json"
    department = load(department_path)
    assert (department_path.parent / department["common_rule_ref"]).resolve() == (
        tmp_path / "api/v1/graduation-rules/common/113-plus.json"
    ).resolve()
    department_112_path = tmp_path / "api/v1/graduation-rules/112/bachelor/B2040.json"
    department_112 = load(department_112_path)
    assert (
        department_112_path.parent / department_112["common_rule_ref"]
    ).resolve() == (tmp_path / "api/v1/graduation-rules/common/112.json").resolve()


def test_builder_applies_complete_pinned_graduation_ai_review(tmp_path: Path) -> None:
    for name in (
        "graduation-common-rule.schema.json",
        "graduation-department-rule.schema.json",
    ):
        destination = tmp_path / "schemas" / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / "schemas" / name, destination)
    shutil.copytree(ROOT / "data/graduation-rules", tmp_path / "data/graduation-rules")
    shutil.copytree(
        ROOT / "data/graduation-ai-review",
        tmp_path / "data/graduation-ai-review",
    )

    index = build_graduation_rules_api(tmp_path)

    expected_rules = list(
        (tmp_path / "data/graduation-rules").glob(
            "[0-9][0-9][0-9]/bachelor/*.json"
        )
    )
    expected_years = sorted({path.parents[1].name for path in expected_rules})
    assert index["department_count"] == len(expected_rules)
    assert set(index["entry_years"]) >= {"112", "113", "114", "115"}
    assert index["entry_years"] == expected_years
    assert index["latest_entry_year"] == expected_years[-1]
    assert index["ai_approved_department_count"] == 20
    # Human-approved source rules are neither AI approvals nor pending reviews.
    reviewed_sources = {
        path.relative_to(tmp_path / "data/graduation-rules"): load(path)
        for path in expected_rules
        if load(path)["review_status"] == "reviewed"
    }
    assert index["reviewed_department_count"] == len(reviewed_sources)
    assert index["manual_review_required_department_count"] == (
        len(expected_rules) - 20 - len(reviewed_sources)
    )
    for relative_path, source in reviewed_sources.items():
        assert load(tmp_path / "api/v1/graduation-rules" / relative_path) == source
    for path in (tmp_path / "api/v1/graduation-rules").glob(
        "[0-9][0-9][0-9]/bachelor/*.json"
    ):
        published = load(path)
        assert schema_errors("graduation-department-rule.schema.json", published) == []
        assert validate_department_references(published) == []
    approved = load(tmp_path / "api/v1/graduation-rules/113/bachelor/B1010.json")
    assert approved["review_status"] == "ai_approved"
    assert approved["coverage"] == "complete"
    assert approved["ai_review"]["decision"] == "ai_approved"
    assert not any(
        item["rule_id"].endswith("_official_table_review_pending")
        for item in approved["manual_review_rules"]
    )
    assert schema_errors("graduation-department-rule.schema.json", approved) == []
    assert validate_department_references(approved) == []

    blocked = load(tmp_path / "api/v1/graduation-rules/113/bachelor/B1030.json")
    assert blocked["review_status"] == "manual_review_required"
    assert blocked["coverage"] == "partial"
    assert blocked["ai_review"]["blocking_reason_details"]
    assert schema_errors("graduation-department-rule.schema.json", blocked) == []


@pytest.mark.parametrize("reviewed_count", [0, 1, 2])
def test_builder_counts_human_reviews_separately_from_ai_and_pending(
    tmp_path: Path, reviewed_count: int
) -> None:
    for name in (
        "graduation-common-rule.schema.json",
        "graduation-department-rule.schema.json",
    ):
        destination = tmp_path / "schemas" / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / "schemas" / name, destination)

    source_root = tmp_path / "data/graduation-rules"
    for directory in ("common", "113"):
        shutil.copytree(ROOT / "data/graduation-rules" / directory, source_root / directory)
    audit_path = tmp_path / "data/graduation-ai-review/113.json"
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "data/graduation-ai-review/113.json", audit_path)

    # Keep the pinned 113 AI audit intact; model later community approvals in
    # separate cohorts, independent of the live fixtures' current review status.
    expected_rules = {}
    for position, year in enumerate(("114", "115")):
        relative_path = Path(year) / "bachelor/B4010.json"
        rule = load(ROOT / "data/graduation-rules" / relative_path)
        rule.pop("ai_review", None)
        rule["manual_review_rules"] = [
            item for item in rule["manual_review_rules"]
            if not item["rule_id"].endswith("_official_table_review_pending")
        ]
        # Substantive manual evaluation rules must survive publication.
        assert rule["manual_review_rules"]
        if position < reviewed_count:
            rule["review_status"] = "reviewed"
            rule["coverage"] = "complete"
            rule["reviewed_at"] = "2026-08-31"
        else:
            rule["review_status"] = "manual_review_required"
            rule["coverage"] = "partial"
            rule["manual_review_rules"].append({
                "rule_id": "b4010_official_table_review_pending",
                "description": "Pending table review fixture.",
                "reason": "Awaiting review.",
                "source_document": rule["sources"][0]["source_id"],
                "resolution": "Review each official course row before approval.",
            })
        destination = source_root / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(rule, ensure_ascii=False), encoding="utf-8")
        expected_rules[relative_path] = rule

    total = len(list(source_root.glob("[0-9][0-9][0-9]/bachelor/*.json")))
    # Rebuilding must preserve approvals and produce identical counts.
    for _ in range(2):
        index = build_graduation_rules_api(tmp_path)
        assert index["department_count"] == total
        assert index["reviewed_department_count"] == reviewed_count
        assert index["ai_approved_department_count"] == 20
        assert index["manual_review_required_department_count"] == total - 20 - reviewed_count
        assert sum(
            index[f"{status}_department_count"]
            for status in ("reviewed", "ai_approved", "manual_review_required")
        ) == total
        assert load(tmp_path / "api/v1/graduation-rules/index.json") == index
        for relative_path, expected in expected_rules.items():
            published = load(tmp_path / "api/v1/graduation-rules" / relative_path)
            assert published == expected
            assert load(source_root / relative_path) == expected
            assert schema_errors("graduation-department-rule.schema.json", published) == []
            assert validate_department_references(published) == []
            entry = next(
                item for item in index["departments"]
                if item["entry_year"] == expected["entry_year"]
                and item["department_code"] == expected["department_code"]
            )
            assert entry["review_status"] == expected["review_status"]
            assert entry["coverage"] == expected["coverage"]
            summary = next(
                item for item in index["entry_year_summary"]
                if item["entry_year"] == expected["entry_year"]
            )
            assert summary["department_count"] == 1
            assert summary["ai_approved_department_count"] == 0
            assert summary["manual_review_required_department_count"] == int(
                expected["review_status"] == "manual_review_required"
            )
