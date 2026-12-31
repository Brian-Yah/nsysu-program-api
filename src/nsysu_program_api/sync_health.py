"""Check the deployed API and sync workflows. By default, print a read-only report."""

import argparse
import json
import os
import subprocess
import time
from datetime import UTC, datetime, timedelta
from http.client import HTTPException
from pathlib import Path
from urllib.request import urlopen

REPORT = Path("maintenance/sync-health.json")
TITLE = "[ClearGrad] API 同步異常"
REPO = os.environ.get("GITHUB_REPOSITORY", "Brian-Yah/nsysu-program-api")
OWNER, NAME = REPO.split("/")
BASE = f"https://{OWNER.lower()}.github.io/{NAME}"


def github(path, *args):
    result = subprocess.run(
        ["gh", "api", f"repos/{REPO}/{path}", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=45,
    )
    return json.loads(result.stdout)


def published(path):
    for attempt in range(3):
        try:
            with urlopen(f"{BASE}/{path}", timeout=15) as response:
                return json.load(response)
        except (OSError, HTTPException, json.JSONDecodeError):
            if attempt == 2:
                raise
            time.sleep(3)


def timestamp(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("Missing time zone")
    return parsed.astimezone(UTC)


def inspect_sync(now, report):
    # The manifest can legitimately stay unchanged after a successful weekly check.
    for filename, label in (
        ("source-check.yml", "學程來源檢查"),
        ("graduation-rules-sync.yml", "畢業規則同步"),
    ):
        path = f"actions/workflows/{filename}"
        state = github(path)["state"]
        runs = github(f"{path}/runs?branch=main&status=success&per_page=1")["workflow_runs"]
        last = timestamp(runs[0]["updated_at"]) if runs else None
        report[filename] = {"state": state, "last_success": last.isoformat() if last else None}
        if state != "active":
            report["problems"].append(f"{label}已停用，請檢查 {filename}。")
        if not last or last > now + timedelta(minutes=5) or now - last > timedelta(days=9):
            report["problems"].append(f"{label}在最近 9 天內沒有有效的成功紀錄。")

    manifest = published("api/v1/manifest.json")
    rules = published("api/v1/graduation-rules/index.json")
    report.update(
        source=f"{BASE}/api/v1/manifest.json",
        semester=manifest["latest_academic_version"],
        program_count=manifest["program_count"],
        graduation_rule_count=rules["department_count"],
        data_revision=manifest["data_revision"],
    )
    valid = (
        manifest["program_count"] > 0
        and rules["department_count"] > 0
        and rules["department_count"] == manifest["graduation_rule_department_count"]
    )
    report["validation"] = "passed" if valid else "failed"
    if not valid:
        report["problems"].append("已發布的學程數或畢業規則索引數量異常。")


def check(now):
    report = {"checked_at": now.isoformat(timespec="seconds"), "problems": []}
    try:
        inspect_sync(now, report)
    except (
        OSError,
        HTTPException,
        ValueError,
        TypeError,
        KeyError,
        subprocess.SubprocessError,
    ) as exc:
        report["problems"].append(f"無法讀取或驗證同步資料 ({type(exc).__name__})")
    report["status"] = "alert" if report["problems"] else "ok"
    return report


def report_due(now, path):
    if not path.exists():
        return True
    previous = timestamp(json.loads(path.read_text(encoding="utf-8"))["checked_at"])
    return previous > now or now - previous >= timedelta(days=30)


def notify(report):
    # Only manage the bot's own alert. A maintainer's similarly named issue is independent.
    issues = github(
        "issues?state=open&creator=github-actions%5Bbot%5D&per_page=100",
        "--paginate",
        "--slurp",
    )
    alert = next(
        (
            item
            for page in issues
            for item in page
            if item["title"] == TITLE
            and item["user"]["login"] == "github-actions[bot]"
            and "pull_request" not in item
        ),
        None,
    )
    if report["problems"] and not alert:
        body = "\n".join(f"- {problem}" for problem in report["problems"])
        body += f"\n\n[查看最近的健康檢查](https://github.com/{REPO}/actions/workflows/health.yml)"
        github("issues", "-f", f"title={TITLE}", "-f", f"body={body}", "-f", f"assignees[]={OWNER}")
    elif alert and not report["problems"]:
        github(f"issues/{alert['number']}", "--method", "PATCH", "-f", "state=closed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publish", action="store_true", help="Manage alerts and write report")
    args = parser.parse_args()
    now = datetime.now(UTC)
    report = check(now)
    payload = json.dumps(report, indent=2, ensure_ascii=False)
    print(payload)
    if args.publish:
        if report_due(now, REPORT):
            REPORT.parent.mkdir(exist_ok=True)
            REPORT.write_text(payload + "\n", encoding="utf-8")
        notify(report)


if __name__ == "__main__":
    main()
