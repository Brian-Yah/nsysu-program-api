"""Semester snapshots and stable program indexes for the static API."""

from __future__ import annotations

import re
from pathlib import Path

from .core import load_json, write_json
from .requirements import academic_version_key


def check_identity(catalog: dict, version: str) -> None:
    if catalog.get("academic_version") != version or not catalog.get("programs"):
        raise ValueError(f"missing or mismatched semester data for {version}")
    revision = catalog.get("data_revision")
    if type(revision) is not int or revision < 1:
        raise ValueError("data_revision must be a positive integer")
    ids = set()
    for item in catalog["programs"]:
        pid = item.get("program_id")
        if not re.fullmatch(r"prog_[a-f0-9]{16}", pid or "") or pid in ids:
            raise ValueError(f"invalid or duplicate program_id: {pid}")
        if item.get("academic_version") != version:
            raise ValueError(f"{pid} does not belong to {version}")
        ids.add(pid)


def _archive_previous(semester: Path, envelope: dict) -> None:
    path = semester / "programs.json"
    if not path.exists():
        return
    prior = load_json(path, None)
    if prior == envelope:
        return
    check_identity(prior, envelope["academic_version"])
    revision = prior["data_revision"]
    if envelope["data_revision"] <= revision:
        raise ValueError(f"changed semester requires data_revision greater than {revision}")
    previous_ids = {p["program_id"] for p in prior["programs"]}
    if previous_ids.difference(p["program_id"] for p in envelope["programs"]):
        raise ValueError("cannot remove programs within a semester; mark them discontinued")
    archive = semester / "revisions" / str(revision) / "programs.json"
    if archive.exists():
        if load_json(archive, None) != prior:
            raise ValueError(f"immutable revision collision: {archive}")
    else:
        write_json(archive, prior)


def _current_semester(api: Path, manifest: dict) -> str | None:
    """Never make an older term current because a checkout is incomplete."""
    latest = manifest.get("latest_academic_version")
    terms = [
        path.parent.name
        for path in (api / "semesters").glob("*/programs.json")
        if academic_version_key(path.parent.name)
    ]
    pointer = api / "latest" / "programs.json"
    if not terms and not pointer.exists() and not latest:
        return None
    if not terms or latest != max(terms, key=academic_version_key):
        raise ValueError("manifest does not identify the most recent published semester")
    current = load_json(pointer, None)
    if (
        not current
        or current.get("academic_version") != latest
        or current.get("data_revision") != manifest.get("data_revision")
        or current != load_json(api / "semesters" / latest / "programs.json", None)
    ):
        raise ValueError("inconsistent latest catalog, semester snapshot or manifest revision")
    return latest


def publish_semester(api: Path, envelope: dict, manifest: dict) -> bool:
    """Store a validated semester; return whether it may update global pointers."""
    version = envelope["academic_version"]
    semester = api / "semesters" / version
    latest = _current_semester(api, manifest)
    promote = not latest or academic_version_key(version) >= academic_version_key(latest)
    _archive_previous(semester, envelope)
    write_json(semester / "programs.json", envelope)
    fields = ("program_id", "name_zh", "type", "status", "review_status")
    index = [{key: p[key] for key in fields} for p in envelope["programs"]]
    write_json(semester / "program-index.json", index)

    # A historical rebuild can add a version to a program without moving the
    # program back in time. IDs absent from a subsequent semester stay accessible.
    for program in envelope["programs"]:
        base = api / "programs" / program["program_id"]
        versions = base / "versions"
        write_json(versions / f"{version}.json", program)
        available = sorted(
            (p.stem for p in versions.glob("*.json") if academic_version_key(p.stem)),
            key=academic_version_key,
        )
        newest = available[-1]
        current = program if version == newest else load_json(versions / f"{newest}.json", None)
        write_json(
            base / "index.json",
            {
                "program_id": program["program_id"],
                "latest_academic_version": newest,
                "versions": available,
                "program": current,
            },
        )
    return promote
