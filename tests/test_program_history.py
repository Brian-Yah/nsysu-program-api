from pathlib import Path

import pytest

from nsysu_program_api.core import load_json, write_json
from nsysu_program_api.institutional import POLICY_ID
from nsysu_program_api.pipeline import build_api

FIRST = "prog_0123456789abcdef"
SECOND = "prog_123456789abcdef0"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    write_json(tmp_path / "data/policies/program-requirements.json", {"policy_id": POLICY_ID})
    for name in ("program", "institutional-policy"):
        write_json(tmp_path / "schemas" / f"{name}.schema.json", {})
    return tmp_path


def build(root, term="115-1", revision=1, ids=(FIRST,), name="學程"):
    programs = [
        {
            "program_id": pid,
            "academic_version": term,
            "name_zh": name,
            "type": "micro_program",
            "status": "active",
            "source": {},
            "review_status": "source_only",
        }
        for pid in ids
    ]
    write_json(
        root / "data/source" / term / "catalog.json",
        {
            "academic_version": term,
            "data_revision": revision,
            "retrieved_at": "2026-08-01T00:00:00Z",
            "programs": programs,
        },
    )
    return build_api(root, term, programs_only=True)


def test_old_build_and_summer_preserve_latest_and_per_program_history(root):
    api = root / "api/v1"
    build(root, ids=(FIRST, SECOND))
    initial = (api / "semesters/115-1/programs.json").read_bytes()
    build(root, "115-S")
    latest = build(root, "116-1", name="新名稱")
    assert build(root, "115-2") == latest
    assert build(root, ids=(FIRST, SECOND)) == latest
    assert load_json(api / "manifest.json", None)["latest_academic_version"] == "116-1"
    assert load_json(api / "latest/programs.json", None)["academic_version"] == "116-1"
    assert (api / "semesters/115-1/programs.json").read_bytes() == initial
    index = load_json(api / "programs" / FIRST / "index.json", None)
    assert index["versions"] == ["115-1", "115-2", "115-S", "116-1"]
    assert index["latest_academic_version"] == "116-1"
    assert index["program"]["name_zh"] == "新名稱"
    old = load_json(api / "programs" / SECOND / "index.json", None)
    assert old["versions"] == ["115-1"]
    assert old["program"]["name_zh"] == "學程"


def test_revision_archive_is_immutable_and_rejects_silent_replacement(root):
    semester = root / "api/v1/semesters/115-1"
    build(root, revision=7)
    old = (semester / "programs.json").read_bytes()
    build(root, revision=7)
    assert not (semester / "revisions").exists()
    build(root, revision=8, name="修訂")
    assert (semester / "revisions/7/programs.json").read_bytes() == old
    current = (semester / "programs.json").read_bytes()
    for rev in [7, 8]:
        with pytest.raises(ValueError, match="data_revision"):
            build(root, revision=rev, name="錯誤")
    write_json(semester / "revisions/8/programs.json", {"inconsistent": True})
    with pytest.raises(ValueError, match="revision collision"):
        build(root, revision=9)
    assert (semester / "programs.json").read_bytes() == current
    published = load_json(root / "data/published/115-1" / f"{FIRST}.json", None)
    assert published["name_zh"] == "修訂"


def test_same_term_deletion_and_duplicate_ids_do_not_overwrite_latest(root):
    build(root, ids=(FIRST, SECOND))
    with pytest.raises(ValueError, match="cannot remove"):
        build(root, revision=2, ids=(FIRST,))
    with pytest.raises(ValueError, match="duplicate"):
        build(root, revision=2, ids=(FIRST, FIRST))
    with pytest.raises(ValueError, match="missing or mismatched"):
        build(root, revision=2, ids=())
    assert len(load_json(root / "api/v1/latest/programs.json", None)["programs"]) == 2


def test_program_only_build_preserves_graduation_metadata_and_does_not_rebuild_it(root):
    api = root / "api/v1"
    paths = {
        "graduation_requirements": "graduation-requirements/index.json",
        "graduation_rules": "graduation-rules/index.json",
    }
    write_json(api / "manifest.json", {"graduation_rule_department_count": 124, "paths": paths})
    for path in paths.values():
        write_json(api / path, {"existing": True})
    # Malformed sources would trigger failures if graduation builders ran here.
    write_json(root / "data/graduation-requirements/115/bachelor.json", {"invalid": True})
    write_json(root / "data/graduation-rules/common/115.json", {"invalid": True})
    manifest = build(root)
    for key, path in paths.items():
        assert manifest["paths"][key] == path
        assert load_json(api / path, None) == {"existing": True}
    assert manifest["graduation_rule_department_count"] == 124
    write_json(api / paths["graduation_rules"], {
        "department_count": 107,
        "ai_approved_department_count": 20,
        "manual_review_required_department_count": 86,
    })
    updated = build(root)
    assert updated["graduation_rule_department_count"] == 107
    assert updated["graduation_rule_manual_review_required_department_count"] == 86


@pytest.mark.parametrize("fault", ["no_version", "old_term", "bad_revision", "bad_pointer"])
def test_inconsistent_latest_blocks_publication(root, fault):
    api = root / "api/v1"
    build(root)
    manifest = build(root, "115-2")
    if fault == "no_version":
        write_json(api / "manifest.json", {})
    elif fault == "old_term":
        write_json(api / "manifest.json", {**manifest, "latest_academic_version": "115-1"})
    elif fault == "bad_revision":
        write_json(api / "manifest.json", {**manifest, "data_revision": 5})
    else:
        old = load_json(api / "semesters/115-1/programs.json", {})
        write_json(api / "latest/programs.json", old)
    with pytest.raises(ValueError, match="manifest"):
        build(root, "116-1")
    assert not (api / "semesters/116-1/programs.json").exists()
