import pytest

from nsysu_program_api.requirements import extract_completion_requirements


def row(number, name, unit, credits=3, *, notes="", section="elective", table="1:0"):
    return {
        "notes": notes,
        "source_page": 1,
        "table_id": table,
        "courses": [
            {
                "catalog_entry_id": f"entry_{number:016x}",
                "course_name_snapshot": name,
                "opening_unit_snapshot": unit,
                "credits_snapshot": credits,
                "requirement_section": section,
                "requirement_group": section,
            }
        ],
    }


def caps(rows):
    return extract_completion_requirements(rows, []).get("credit_constraints", [])


def test_merged_note_limits_each_numbered_title_independently():
    rows = [
        row(i * 2 + j, f"生物化學（{part}）", unit)
        for i, unit in enumerate(("化學系", "生科系", "海資系"))
        for j, part in enumerate(("一", "二"))
    ]
    rows[0]["notes"] = "1. 相同課名之學分僅認列一次2. 海資系開設之生物化學為英語授課"
    rows.extend([row(6, "另一科", "文學院"), row(7, "另一科", "理學院")])
    limits = caps(rows)
    assert len(limits) == 2
    assert all(x["maximum_counted_credits"] == 3 for x in limits)
    assert all(x["source_text"] == "相同課名之學分僅認列一次" for x in limits)
    assert {tuple(x["scope"]["catalog_entry_ids"]) for x in limits} == {
        tuple(r["courses"][0]["catalog_entry_id"] for r in rows[j:6:2]) for j in (0, 1)
    }


def test_repeated_single_title_note_is_not_a_global_limit():
    note = "同名課程只採計一次"
    rows = [
        row(1, "甲", "A", 2, notes=note),
        row(2, "甲", "B", 2, notes=note),
        row(3, "甲", "C", 2, section="core"),
        row(4, "甲", "D", 2, section="core"),
    ]
    limits = caps(rows)
    assert len(limits) == 1
    assert limits[0]["maximum_counted_credits"] == 2
    assert limits[0]["scope"]["catalog_entry_ids"] == [
        r["courses"][0]["catalog_entry_id"] for r in rows[:2]
    ]


@pytest.mark.parametrize(
    "other",
    [
        row(2, "甲", "B", 2),
        row(2, "甲", "A"),
        row(2, "甲", ""),
        row(2, "甲", "B", section="core"),
        row(2, "甲", "B", table="1:1"),
        row(2, "甲", "B", notes="新條件"),
        row(2, "甲（進階）", "B"),
    ],
)
def test_no_cap_for_different_credits_ambiguous_units_or_unrelated_groups(other):
    assert caps([row(1, "甲", "A", notes="相同課名之學分僅認列一次"), other]) == []


def test_requires_explicit_row_note_not_generic_page_text():
    rows = [row(1, "甲", "A"), row(2, "甲", "B")]
    result = extract_completion_requirements(rows, [(1, "相同課名之學分僅認列一次")])
    assert result.get("credit_constraints", []) == []
