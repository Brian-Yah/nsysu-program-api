"""Exercise the full catalog offline. No official PDF or live HTTP needed."""

import shutil
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from nsysu_program_api import patrol as sync
from nsysu_program_api.core import application_notice, load_json, stable_id

ROOT = Path(__file__).resolve().parents[1]


def test_dated_notice_preserves_existing_id_but_not_unrelated_name_variants():
    registry = {}
    kind = "integrated_program"
    old = stable_id("音樂劇學程", kind, registry)
    notice = "音樂劇學程 （★自116年2月1日起停止受理申請修讀學程）"
    assert stable_id(notice, kind, registry) == old
    assert stable_id("音樂劇學程（全英）", kind, registry) != old
    assert stable_id(notice, "micro_program", registry) != old


@pytest.mark.parametrize(
    ("utc", "expected"),
    [
        ((2027, 1, 31, 15, 59), "115-1"),
        ((2027, 1, 31, 16, 0), "115-2"),
        ((2027, 7, 31, 15, 59), "115-2"),
        ((2027, 7, 31, 16, 0), "116-1"),
    ],
)
def test_taipei_calendar(utc, expected):
    assert sync.semester(datetime(*utc, tzinfo=UTC)) == expected


@pytest.fixture()
def snapshot(monkeypatch):
    current = load_json(ROOT / "api/v1/latest/programs.json", None)
    term = current["academic_version"]
    new = load_json(ROOT / "data/source" / term / "catalog.json", None)
    digests = {p["source_pdf"]: p["source"]["pdf_binary_sha256"] for p in new["programs"]}
    calls = []

    def fake_fetch(stage, version, agent):
        result = deepcopy(new)
        result.update(academic_version=version, retrieved_at="2027-01-02T10:01:01Z")
        for row in result["programs"]:
            row["academic_version"] = version
            row["source"]["retrieved_at"] = result["retrieved_at"]
            for key in (
                "course_catalog",
                "structured_requirements",
                "selected_pdf_academic_version",
            ):
                row.pop(key)
            row["source"].update(pdf_binary_sha256=None, normalized_text_sha256=None)
        return result

    def fake_pdf(self, url):
        calls.append(url)
        return SimpleNamespace(body=url.encode(), headers={})

    monkeypatch.setattr(sync, "fetch_catalog", fake_fetch)
    monkeypatch.setattr(sync.ProgramSourceFetcher, "get", fake_pdf)
    monkeypatch.setattr(sync, "sha256", lambda body: digests[body.decode()])
    year, half = term.split("-")
    following = f"{year}-2" if half == "1" else f"{int(year) + 1}-1"
    return SimpleNamespace(
        new=new, current=current, term=term, following=following, digests=digests, calls=calls
    )


def test_prechecked_closure_uses_taipei_midnight():
    notice = "音樂劇學程 （★自116年2月1日起停止受理申請修讀學程）"
    before = {"name_zh": notice}
    after = {"name_zh": notice, "source": {"retrieved_at": "2027-01-31T16:00:00Z"}}
    application_notice(before, "2027-01-31T15:59:59Z")
    application_notice(after, after["source"]["retrieved_at"])
    assert before["status"] == "active"
    assert after["status"] == "suspended"
    assert sync._scheduled_closure(before, after)
    after["applications_close_on"] = "2027-01-31"
    assert not sync._scheduled_closure(before, after)


def test_prechecked_dates_advance_with_unchanged_pdfs(snapshot, monkeypatch):
    fetch = sync.fetch_catalog

    def on_august_first(stage, version, agent):
        result = fetch(stage, version, agent)
        result["retrieved_at"] = "2027-08-01T00:00:00Z"
        for row in result["programs"]:
            row["source"]["retrieved_at"] = result["retrieved_at"]
            if row.get("applications_close_on"):
                row["status"] = "suspended"
        return result

    monkeypatch.setattr(sync, "fetch_catalog", on_august_first)
    report = sync.patrol(ROOT, "test", target="116-1")
    assert report["status"] == "candidate", report.get("reasons")
    assert not report.get("held")
    assert report["updates"]["changed"] == 3


def test_no_release_for_timestamp_or_calendar_alone(snapshot):
    report = sync.patrol(ROOT, "test", target=snapshot.following)
    assert report["status"] == "unchanged"
    assert len(snapshot.calls) == len(snapshot.current["programs"])
    assert not any(report["diff"]["summary"].values())


@pytest.mark.parametrize("advance", [False, True])
def test_verified_metadata_change_is_publishable(snapshot, advance):
    before = (ROOT / "api/v1/manifest.json").read_bytes()
    row = snapshot.new["programs"][0]
    row["description"] = (row["description"] or "") + " 最新說明"
    term = snapshot.following if advance else snapshot.term
    report = sync.patrol(ROOT, "test", target=term)
    assert report["status"] == "candidate", report.get("reasons", [])[:3]
    assert report["next_revision"] == (1 if advance else snapshot.current["data_revision"] + 1)
    assert report["diff"]["summary"]["changed"] == 1
    assert (ROOT / "api/v1/manifest.json").read_bytes() == before


def test_lost_program_does_not_start_pdf_processing(snapshot):
    snapshot.new["programs"].pop()
    with pytest.raises(ValueError, match="catalog lost"):
        sync.patrol(ROOT, "test", target=snapshot.term)
    assert snapshot.calls == []


def test_reject_old_term_before_network(snapshot):
    with pytest.raises(ValueError, match="roll back"):
        sync.patrol(ROOT, "test", target="110-2")
    assert snapshot.calls == []


def test_only_changed_pdf_is_reparsed_and_prior_approval_blocks_publication(snapshot, monkeypatch):
    pid = next(
        row["program_id"]
        for row in snapshot.current["programs"]
        if row["review_status"] in {"approved", "ai_approved"}
    )
    old_row = next(row for row in snapshot.new["programs"] if row["program_id"] == pid)
    snapshot.digests[old_row["source_pdf"]] = "a" * 64

    def reparse(stage, catalog, agent, reuse_cache):
        assert reuse_cache and len(catalog["programs"]) == 1
        row = catalog["programs"][0]
        assert row["program_id"] == pid
        assert (stage / "cache/pdf" / ("a" * 64 + ".pdf")).is_file()
        for k in ("course_catalog", "structured_requirements", "selected_pdf_academic_version"):
            row[k] = old_row[k]
        return {"extracted": 1}

    monkeypatch.setattr(sync, "process_pdfs", reparse)
    report = sync.patrol(ROOT, "test", target=snapshot.term)
    assert report["status"] == "review_required"
    assert any("previously approved" in reason for reason in report["reasons"])


@pytest.mark.parametrize("change", ["drop", "credits_snapshot", "requirement_group"])
def test_reject_partial_or_changed_pdf_courses(snapshot, change):
    before = next(p for p in snapshot.new["programs"] if len(p["course_catalog"]) > 1)
    after = deepcopy(before)
    if change == "drop":
        after["course_catalog"].pop()
    else:
        after["course_catalog"][0][change] = "changed"
    reasons = sync._review_gates({"programs": [before]}, {"programs": [after]}, {"programs": []})
    assert any("existing courses missing or changed" in reason for reason in reasons)


def test_broken_source_never_publishes(snapshot, monkeypatch):
    def unavailable(*args):
        raise TimeoutError("unavailable")

    monkeypatch.setattr(sync.ProgramSourceFetcher, "get", unavailable)
    with pytest.raises(TimeoutError):
        sync.patrol(ROOT, "test", target=snapshot.term)
    assert not snapshot.calls


def test_mixed_safe_and_held_records_use_separate_evidence(snapshot):
    first, second = snapshot.new["programs"][:2]
    first["status"] = "suspended"
    second["description"] = (second["description"] or "") + " 修訂"
    report = sync.patrol(ROOT, "test", target=snapshot.following)
    assert report["status"] == "candidate", report.get("reasons")
    assert report["held"] == [first["program_id"]]
    assert report["diff"]["summary"]["changed"] == 2
    assert report["updates"]["changed"] == 1


def test_apply_then_repeat_keeps_history_and_graduation_data(snapshot, tmp_path):
    for folder in ("api/v1", "schemas", "data/policies"):
        shutil.copytree(ROOT / folder, tmp_path / folder)
    for name in ("source", "reviewed", "extracted"):
        folder = Path("data") / name / snapshot.term
        if (ROOT / folder).exists():
            shutil.copytree(ROOT / folder, tmp_path / folder)
    for path in ("data/program-id-registry.json", f"data/ai-review/{snapshot.term}.json"):
        if (ROOT / path).exists():
            (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / path, tmp_path / path)
    api = tmp_path / "api/v1"
    manifest = load_json(api / "manifest.json", None)
    version = snapshot.term
    first = snapshot.new["programs"][0]
    first["description"] = (first["description"] or "") + " 修訂"
    result = sync.patrol(tmp_path, "test", target=version, apply=True)
    assert result["status"] == "updated", result.get("reasons", [])[:3]
    rev = snapshot.current["data_revision"]
    archive = api / "semesters" / version / "revisions" / str(rev) / "programs.json"
    assert load_json(archive, None) == snapshot.current
    revised = load_json(api / "latest/programs.json", None)
    assert revised["data_revision"] == rev + 1
    assert revised["programs"][0]["description"] == first["description"]
    snapshot.new["programs"][1]["program_website"] = "https://www.nsysu.edu.tw/program-info/"
    result = sync.patrol(tmp_path, "test", target=snapshot.following, apply=True)
    assert result["status"] == "updated", result.get("reasons", [])[:3]
    assert result["next_revision"] == 1
    assert load_json(api / "semesters" / version / "programs.json", None) == revised
    after = load_json(api / "manifest.json", None)
    for key in manifest:
        if key.startswith("graduation_"):
            assert manifest[key] == after[key]
    result = sync.patrol(tmp_path, "test", target=snapshot.following, apply=True)
    assert result["status"] == "unchanged"
    assert load_json(api / "manifest.json", None) == after
    assert load_json(archive, None) == snapshot.current
