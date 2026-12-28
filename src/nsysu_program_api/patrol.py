"""Stage weekly program checks without touching a published snapshot on failure."""

from __future__ import annotations

import shutil
from collections import Counter
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from .core import (
    CATALOG_URL,
    PARSER_VERSION,
    ProgramSourceFetcher,
    load_json,
    sha256,
    validate_program_url,
    write_json,
)
from .history import check_identity
from .pipeline import build_api, fetch_catalog, process_pdfs, semantic_diff
from .requirements import academic_version_key, select_applicable_rule_version


def semester(now: datetime | None = None) -> str:
    """Taipei academic calendar: August–January, February–July. Summer is explicit."""
    local = (now or datetime.now(UTC)).astimezone(UTC).replace(tzinfo=None) + timedelta(hours=8)
    year = local.year - 1911 - int(local.month < 8)
    term = 1 if local.month == 1 or local.month >= 8 else 2
    return f"{year}-{term}"


def _scheduled_closure(before: dict, row: dict) -> bool:
    cutoff = before.get("applications_close_on")
    if not cutoff or before["status"] != "active" or row["status"] != "suspended":
        return False
    observed = datetime.fromisoformat(row["source"]["retrieved_at"]).astimezone(UTC)
    return (
        row.get("applications_close_on") == cutoff
        and row.get("application_notice") == before.get("application_notice")
        and (observed + timedelta(hours=8)).date() >= date.fromisoformat(cutoff)
    )


def _scheduled_minimum(before: dict, row: dict) -> bool:
    """Only the exact, pre-checked total can expire without new review."""
    schedule = before.get("approval_credit_schedule")
    if not schedule or schedule != row.get("approval_credit_schedule"):
        return False
    baseline, future = schedule
    if not before["academic_version"] < future["from_approval_semester"] <= row["academic_version"]:
        return False
    expected = deepcopy(before["structured_requirements"])
    if expected["minimum_total_credits"] != baseline["minimum_total_credits"]:
        return False
    expected["minimum_total_credits"] = future["minimum_total_credits"]
    expected["completion_summary"]["minimum_total_credits"] = future["minimum_total_credits"]

    def separate_total(rules):
        rules = deepcopy(rules)
        items = rules["credit_constraints"]
        totals = [
            c for c in items if c["kind"] == "minimum_credits" and c["scope"]["kind"] == "program"
        ]
        rules["credit_constraints"] = [c for c in items if c not in totals]
        return rules, totals

    rest, old_totals = separate_total(expected)
    new_rest, new_totals = separate_total(row["structured_requirements"])
    return (
        rest == new_rest
        and len(old_totals) == len(new_totals) == 1
        and all(new_totals[0][k] == future[k] for k in ("source_page", "source_text"))
        and new_totals[0]["scope"] == old_totals[0]["scope"]
        and new_totals[0]["requirement_context"] == old_totals[0]["requirement_context"]
        and new_totals[0]["minimum_credits"] == future["minimum_total_credits"]
    )


def _scan(stage: Path, root: Path, prior: dict, version: str, agent: str) -> dict:
    """Verify every PDF even when its URL has not changed. Only reparse changed content."""
    old = {p["program_id"]: p for p in prior["programs"]}
    catalog = fetch_catalog(stage, version, agent)
    check_identity(catalog, version)
    ids = {p["program_id"] for p in catalog["programs"]}
    if missing := old.keys() - ids:
        raise ValueError(f"catalog lost programs; check removal or rename: {sorted(missing)}")
    fetcher = ProgramSourceFetcher(agent)
    changed = []
    for row in catalog["programs"]:
        pid = row["program_id"]
        before = old.get(pid)
        url = row["source_pdf"]
        validate_program_url(url)
        if url == CATALOG_URL:
            raise ValueError(f"{pid}: missing PDF")
        pdf = fetcher.get(url)
        digest = sha256(pdf.body)
        if before and before["source"]["pdf_binary_sha256"] == digest:
            old_file = root / "data/extracted" / prior["academic_version"] / f"{pid}.json"
            extraction = load_json(old_file, {})
            if extraction.get("academic_version") != prior["academic_version"] or any(
                extraction.get(key) != before.get(source_key)
                for key, source_key in (
                    ("selected_pdf_academic_version", "selected_pdf_academic_version"),
                    ("structured_courses", "course_catalog"),
                    ("structured_requirements", "structured_requirements"),
                )
            ):
                raise ValueError(f"{pid}: extraction and source disagree")
            selected, warnings = select_applicable_rule_version(
                extraction.get("rule_versions", []), version
            )
            if (
                extraction.get("program_id") == pid
                # Retain intact evidence and pinned reviews for the previous extractor.
                and before["source"]["parser_version"] in {"0.4.0", PARSER_VERSION}
                and before["selected_pdf_academic_version"] == selected["pdf_academic_version"]
                and (
                    not before.get("approval_credit_schedule")
                    or (
                        selected.get("approval_credit_schedule")
                        == before["approval_credit_schedule"]
                        and (
                            selected["requirements"] == before["structured_requirements"]
                            or _scheduled_minimum(
                                before,
                                {
                                    **row,
                                    "approval_credit_schedule": selected[
                                        "approval_credit_schedule"
                                    ],
                                    "structured_requirements": selected["requirements"],
                                },
                            )
                        )
                    )
                )
                and not set(warnings).difference(before["warnings"])
            ):
                for key in (
                    "course_catalog",
                    "structured_requirements",
                    "review_status",
                    "warnings",
                    "rules",
                    "selected_pdf_academic_version",
                ):
                    row[key] = before[key]
                if "approval_credit_schedule" in before:
                    row["approval_credit_schedule"] = before["approval_credit_schedule"]
                    row["structured_requirements"] = selected["requirements"]
                    extraction["structured_requirements"] = selected["requirements"]
                row["source"] = {
                    **before["source"],
                    **{
                        key: row["source"][key]
                        for key in ("retrieved_at", "pdf_url", "catalog_url")
                    },
                }
                extraction["academic_version"] = version
                write_json(stage / "data/extracted" / version / f"{pid}.json", extraction)
                continue
        cache = stage / "cache/pdf"
        cache.mkdir(parents=True, exist_ok=True)
        (cache / f"{digest}.pdf").write_bytes(pdf.body)
        row["source"].update(pdf_binary_sha256=digest, http=pdf.headers)
        changed.append(row)
    if changed:
        stats = process_pdfs(stage, {**catalog, "programs": changed}, agent, reuse_cache=True)
        if stats.get("failed") or stats.get("extracted") != len(changed):
            raise ValueError(f"incomplete PDF extraction: {stats['failures']}")
    return catalog


def _course_counts(program: dict) -> Counter:
    fields = (
        "course_code",
        "course_name_snapshot",
        "credits_snapshot",
        "opening_unit_snapshot",
        "requirement_group",
        "requirement_section",
        "requirement_label",
        "notes",
    )
    return Counter(tuple(course.get(k) for k in fields) for course in program["course_catalog"])


def _review_gates(previous: dict, catalog: dict, published: dict) -> list[str]:
    reasons = []
    prior = {p["program_id"]: p for p in previous["programs"]}
    approved = {
        p["program_id"]
        for p in published["programs"]
        if p["review_status"] in {"approved", "ai_approved"}
    }
    for row in catalog["programs"]:
        pid = row["program_id"]
        before = prior.get(pid)
        if (
            not before
            or (before.get("status") != row.get("status") and not _scheduled_closure(before, row))
            or any(
                before.get(k) != row.get(k)
                for k in (
                    "type",
                    "name_zh",
                    "application_notice",
                    "applications_close_on",
                    "approval_credit_schedule",
                )
            )
        ):
            reasons.append(f"{pid}: new program or changed identity/status")
            continue
        if row.get("program_website") and row["program_website"] != before.get("program_website"):
            url = urlsplit(row["program_website"])
            if (
                url.scheme != "https"
                or not (url.hostname or "").endswith(".nsysu.edu.tw")
                or url.username
                or url.password
            ):
                reasons.append(f"{pid}: verify new external link")
        if not row.get("course_catalog") or not row.get("structured_requirements"):
            reasons.append(f"{pid}: incomplete extraction")
        if set(row["warnings"]) - set(before["warnings"]):
            reasons.append(f"{pid}: new parser warnings")
        if (
            all(
                before["source"].get(key) == row["source"].get(key)
                for key in ("parser_version", "pdf_binary_sha256", "normalized_text_sha256")
            )
            and all(
                before.get(key) == row.get(key)
                for key in (
                    "selected_pdf_academic_version",
                    "course_catalog",
                    "rules",
                )
            )
            and (
                before["structured_requirements"] == row["structured_requirements"]
                or _scheduled_minimum(before, row)
            )
        ):
            continue
        if pid in approved:
            reasons.append(f"{pid}: previously approved evidence changed")
        if lost := _course_counts(before) - _course_counts(row):
            reasons.append(f"{pid}: {lost.total()} existing courses missing or changed")
        rules = row["structured_requirements"]
        if (
            not row["selected_pdf_academic_version"]
            or any(
                c.get("resolution_status") == "unresolved"
                for c in rules.get("source_conflicts", [])
            )
            or not all(c.get("evidence_match") for c in row["course_catalog"])
            or rules != before["structured_requirements"]
        ):
            reasons.append(f"{pid}: verify changed requirements or evidence")
    return reasons


def _hold_for_review(root: Path, stage: Path, prior: dict, catalog: dict, held: set[str]) -> None:
    """Keep each held program and its evidence together; never mix two PDFs."""
    old = prior["academic_version"]
    version = catalog["academic_version"]
    accepted = {p["program_id"]: p for p in catalog["programs"] if p["program_id"] not in held}
    for original in prior["programs"]:
        pid = original["program_id"]
        if pid not in held:
            continue
        row = deepcopy(original)
        row["academic_version"] = version
        accepted[pid] = row
        file = f"{pid}.json"
        extraction = load_json(root / "data/extracted" / old / file, None)
        if (
            not extraction
            or extraction.get("program_id") != pid
            or extraction.get("academic_version") != old
        ):
            raise ValueError(f"{pid}: cannot retain missing evidence")
        extraction["academic_version"] = version
        write_json(stage / "data/extracted" / version / file, extraction)
    catalog["programs"] = [accepted[p["program_id"]] for p in prior["programs"]]


def _stage_release(root: Path, stage: Path, prior: dict, catalog: dict) -> None:
    old = prior["academic_version"]
    version = catalog["academic_version"]
    if old != version and (
        any(
            (root / "data" / name / version).exists()
            for name in ("reviewed", "extracted", "published", "source")
        )
        or (root / "data/ai-review" / f"{version}.json").exists()
    ):
        raise ValueError(f"{version}: unpublished semester already exists; review it first")
    for folder in ("schemas", "api/v1", "data/policies"):
        shutil.copytree(root / folder, stage / folder)
    # Re-use only matching evidence; build_api rechecks every review pin, the complete
    # candidate set and sampled hashes. Never infer a new approval from a changed file.
    for path in (root / "data/reviewed" / old).glob("prog_*.json"):
        review = load_json(path, None)
        if review["academic_version"] != old:
            raise ValueError("inconsistent prior review")
        review["academic_version"] = version
        write_json(stage / "data/reviewed" / version / path.name, review)
    audit = load_json(root / "data/ai-review" / f"{old}.json", None)
    if audit:
        if audit["academic_version"] != old:
            raise ValueError("inconsistent prior audit")
        audit["academic_version"] = version
        write_json(stage / "data/ai-review" / f"{version}.json", audit)
    write_json(stage / "data/source" / version / "catalog.json", catalog)
    result = build_api(stage, version, programs_only=True)
    if result["latest_academic_version"] != version:
        raise ValueError("failed to advance program release")
    old_rows = load_json(root / "api/v1/latest/programs.json", None)["programs"]
    new_rows = load_json(stage / "api/v1/latest/programs.json", None)["programs"]
    by_id = {row["program_id"]: row for row in new_rows}
    for row in old_rows:
        new = by_id[row["program_id"]]
        if new["review_status"] != row["review_status"] and not (
            _scheduled_closure(row, new)
            and row["review_status"] == "ai_approved"
            and new["review_status"] == "needs_review"
        ):
            raise ValueError(f"{row['program_id']}: review status changed")
        if row["review_status"] in {"approved", "ai_approved"} and (
            new["course_catalog"] != row["course_catalog"]
            or new["selected_pdf_academic_version"] != row["selected_pdf_academic_version"]
            or new["rules"] != row["rules"]
            and not _scheduled_closure(row, new)
        ):
            raise ValueError(f"{row['program_id']}: approved rules or courses changed")
        previous_rules = deepcopy(row["structured_requirements"])
        if _scheduled_closure(row, new) and new["review_status"] == "needs_review":
            previous_rules["completion_summary"]["model_status"] = "partial"
        if new["structured_requirements"] != previous_rules and not _scheduled_minimum(row, new):
            raise ValueError(f"{row['program_id']}: published requirements changed")


def patrol(root: Path, agent: str, *, target: str | None = None, apply: bool = False) -> dict:
    version = target or semester()
    published = load_json(root / "api/v1/latest/programs.json", None)
    old = published["academic_version"]
    if not academic_version_key(version) or not academic_version_key(old):
        raise ValueError("invalid program semester")
    if academic_version_key(version) < academic_version_key(old):
        raise ValueError("patrol cannot roll back a semester")
    check_identity(published, old)
    prior = load_json(root / "data/source" / old / "catalog.json", None)
    check_identity(prior, old)
    if prior["data_revision"] != published["data_revision"] or {
        r["program_id"] for r in prior["programs"]
    } != {r["program_id"] for r in published["programs"]}:
        raise ValueError("source and release disagree")
    with TemporaryDirectory(prefix="nsysu-patrol-") as folder:
        stage = Path(folder)
        (stage / "data").mkdir()
        shutil.copyfile(
            root / "data/program-id-registry.json", stage / "data/program-id-registry.json"
        )
        catalog = _scan(stage, root, prior, version, agent)
        diff = semantic_diff(prior, catalog)
        report = {
            "status": "unchanged",
            "checked_semester": version,
            "published_semester": old,
            "published_revision": published["data_revision"],
            "diff": diff,
        }
        if not any(diff["summary"].values()):
            return report
        catalog["data_revision"] = prior["data_revision"] + 1 if old == version else 1
        reasons = _review_gates(prior, catalog, published)
        if reasons:
            held = {reason.split(":", 1)[0] for reason in reasons}
            report.update(reasons=reasons, held=sorted(held))
            if (
                diff["added"]
                or diff["removed"]
                or not any(d["program_id"] not in held for d in diff["changed"])
            ):
                return {**report, "status": "review_required"}
            _hold_for_review(root, stage, prior, catalog, held)
        report["updates"] = semantic_diff(prior, catalog)["summary"]
        try:
            _stage_release(root, stage, prior, catalog)
        except (ValueError, RuntimeError) as exc:
            return {**report, "status": "review_required", "reasons": [*reasons, str(exc)]}
        if apply:
            # Applied only to the disposable Actions checkout. CI validates the staged
            # tree before a single non-forced commit and before deployment.
            for base, pattern in (
                ("api/v1", "*.json"),
                ("data", "*.json"),
                ("reports", f"manual-review-{version}.json"),
            ):
                for source in (stage / base).rglob(pattern):
                    path = root / source.relative_to(stage)
                    if path.exists() and path.read_bytes() == source.read_bytes():
                        continue
                    path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, path)
        return {
            **report,
            "status": "updated" if apply else "candidate",
            "next_revision": catalog["data_revision"],
        }
