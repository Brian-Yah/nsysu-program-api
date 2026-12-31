import json
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest

from nsysu_program_api import sync_health as health

NOW = datetime(2026, 12, 10, 8, tzinfo=UTC)


def test_report_interval(tmp_path):
    path = tmp_path / "report.json"
    assert health.report_due(NOW, path)
    path.write_text(json.dumps({"checked_at": NOW.isoformat()}), encoding="utf-8")
    assert not health.report_due(NOW + timedelta(days=30, seconds=-1), path)
    assert health.report_due(NOW + timedelta(days=30), path)


def test_only_manage_one_bot_alert(monkeypatch):
    gh = Mock(return_value=[[]])
    monkeypatch.setattr(health, "github", gh)
    alert = {"problems": ["stale"]}
    health.notify(alert)
    assert gh.call_args.args[0] == "issues"
    assert f"assignees[]={health.OWNER}" in gh.call_args.args
    gh.reset_mock()
    item = {"title": health.TITLE, "number": 7, "user": {"login": "github-actions[bot]"}}
    gh.return_value = [[dict(item, user={"login": "person"})], [item]]
    health.notify(alert)
    assert gh.call_count == 1
    health.notify({"problems": []})
    assert gh.call_args.args == ("issues/7", "--method", "PATCH", "-f", "state=closed")


def test_publish_writes_once_and_keeps_checking(monkeypatch, tmp_path):
    report = tmp_path / "maintenance" / "sync-health.json"
    notify = Mock()
    monkeypatch.setattr(health, "REPORT", report)
    monkeypatch.setattr(health, "notify", notify)
    monkeypatch.setattr(health, "inspect_sync", lambda now, data: data.update(program_count=25))
    monkeypatch.setattr("sys.argv", ["sync_health.py"])
    health.main()
    assert not report.exists()
    notify.assert_not_called()
    monkeypatch.setattr("sys.argv", ["sync_health.py", "--publish"])
    health.main()
    assert json.loads(report.read_text(encoding="utf-8"))["status"] == "ok"
    monkeypatch.setattr(health, "inspect_sync", Mock(side_effect=TimeoutError))
    health.main()
    assert json.loads(report.read_text(encoding="utf-8"))["status"] == "ok"
    assert notify.call_args.args[0]["status"] == "alert"


def test_unavailable_endpoint(monkeypatch):
    monkeypatch.setattr(health, "github", Mock(side_effect=TimeoutError))
    assert health.check(NOW)["status"] == "alert"


@pytest.mark.parametrize(
    ("source_days", "rules_days", "state", "status"),
    [
        (7, 7, "active", "ok"),
        (10, 7, "active", "alert"),
        (7, 10, "active", "alert"),
        (7, 7, "disabled_inactivity", "alert"),
    ],
)
def test_weekly_checks_independent_of_manifest_age(
    monkeypatch, source_days, rules_days, state, status
):
    def github(path):
        if "/runs?" not in path:
            return {"state": state}
        assert "status=success" in path
        age = source_days if "source-check" in path else rules_days
        return {"workflow_runs": [{"updated_at": (NOW - timedelta(days=age)).isoformat()}]}

    pages = {
        "api/v1/manifest.json": {
            "generated_at": "2025-01-01T00:00:00Z",
            "latest_academic_version": "115-1",
            "program_count": 142,
            "graduation_rule_department_count": 107,
            "data_revision": 8,
        },
        "api/v1/graduation-rules/index.json": {"department_count": 107},
    }
    monkeypatch.setattr(health, "github", github)
    monkeypatch.setattr(health, "published", pages.__getitem__)
    assert health.check(NOW)["status"] == status
    pages["api/v1/graduation-rules/index.json"]["department_count"] = 0
    assert health.check(NOW)["status"] == "alert"
