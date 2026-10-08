"""
Tests for connectors/jira/scripts/poll_sla.py - SLA polling and self-healing logic.

Covers:
- fetch_sla_and_status: API response parsing for SLA + status fields
- update_issue_sla: self-healing, skip logic, and missing JSON handling
"""

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# Ensure project root is importable
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent.parent))

from connectors.jira.scripts.poll_sla import (
    STATUS_FIELDS,
    configured_field_ids,
    fetch_sla_and_status,
    update_issue_sla,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _configure_refresh_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests exercise refreshing two fields; configure them via env."""
    monkeypatch.setenv("JIRA_REFRESH_FIELDS", "customfield_10328,customfield_10161")


@pytest.fixture()
def fake_issue_json_in_progress(tmp_path: Path) -> Path:
    """
    Create a temporary issues directory with a single issue JSON file
    whose status is "In Progress" (statusCategory "In Progress").
    Returns the raw_dir (parent of issues/).
    """
    issues_dir = tmp_path / "issues"
    issues_dir.mkdir()

    issue_data = {
        "key": "TEST-1",
        "fields": {
            "summary": "Test issue for SLA poll",
            "status": {
                "name": "In Progress",
                "statusCategory": {
                    "name": "In Progress",
                },
            },
            "resolution": None,
            "resolutiondate": None,
            "updated": "2026-01-15T10:00:00.000+0000",
            "customfield_10328": None,
            "customfield_10161": None,
        },
    }

    json_path = issues_dir / "TEST-1.json"
    json_path.write_text(json.dumps(issue_data, indent=2))
    return tmp_path


# ---------------------------------------------------------------------------
# Test 1: fetch_sla_and_status returns all 6 field types
# ---------------------------------------------------------------------------


class TestFetchSlaAndStatus:
    """Tests for the fetch_sla_and_status function."""

    @patch("connectors.jira.scripts.poll_sla.httpx.Client")
    def test_returns_all_sla_and_status_fields(self, mock_client_cls: MagicMock) -> None:
        """
        When the Jira API returns 200 with all requested fields,
        fetch_sla_and_status should return a dict containing every
        SLA_FIELD and STATUS_FIELD.
        """
        api_fields = {
            # SLA fields
            "customfield_10328": {
                "name": "Time to first response",
                "ongoingCycle": {
                    "elapsedTime": {"millis": 120000},
                    "remainingTime": {"millis": 600000},
                    "breached": False,
                },
            },
            "customfield_10161": {
                "name": "Time to resolution",
                "completedCycles": [],
                "ongoingCycle": {
                    "elapsedTime": {"millis": 360000},
                    "remainingTime": {"millis": 1440000},
                    "breached": False,
                },
            },
            # Status fields
            "status": {
                "name": "In Progress",
                "statusCategory": {"name": "In Progress"},
            },
            "resolution": None,
            "resolutiondate": None,
            "updated": "2026-02-18T14:30:00.000+0000",
        }

        # Build mock response
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"fields": api_fields}

        mock_client_instance = MagicMock()
        mock_client_instance.get.return_value = mock_response
        mock_client_instance.__enter__ = MagicMock(return_value=mock_client_instance)
        mock_client_instance.__exit__ = MagicMock(return_value=False)
        mock_client_cls.return_value = mock_client_instance

        result = fetch_sla_and_status(
            base_url="https://api.atlassian.com/ex/jira/fake-cloud-id/rest/api/3",
            auth=("user@example.com", "fake-token"),
            issue_key="TEST-1",
        )

        assert result is not None

        # All configured fields must be present
        for field in configured_field_ids():
            assert field in result, f"field {field} missing from result"

        # All STATUS fields must be present
        for field in STATUS_FIELDS:
            assert field in result, f"Status field {field} missing from result"

        # Verify specific values
        assert result["customfield_10328"]["name"] == "Time to first response"
        assert result["status"]["name"] == "In Progress"
        assert result["resolution"] is None
        assert result["updated"] == "2026-02-18T14:30:00.000+0000"


# ---------------------------------------------------------------------------
# Test 2: update_issue_sla self-healing
# ---------------------------------------------------------------------------


class TestUpdateIssueSlaHealing:
    """Tests for self-healing when API reports an issue as resolved."""

    @patch("connectors.jira.scripts.poll_sla.fetch_sla_and_status")
    def test_self_healing_returns_healed_and_updates_json(
        self,
        mock_fetch: MagicMock,
        fake_issue_json_in_progress: Path,
    ) -> None:
        """
        Given a local JSON with status "In Progress",
        when the API says the issue is "Done" with resolution "Fixed",
        update_issue_sla should return "healed" and the JSON file
        should be updated with the new status fields.
        """
        raw_dir = fake_issue_json_in_progress

        # API returns resolved status
        mock_fetch.return_value = {
            "customfield_10328": {
                "name": "Time to first response",
                "completedCycles": [{"elapsedTime": {"millis": 60000}, "breached": False}],
            },
            "customfield_10161": {
                "name": "Time to resolution",
                "completedCycles": [{"elapsedTime": {"millis": 300000}, "breached": False}],
            },
            "status": {
                "name": "Done",
                "statusCategory": {"name": "Done"},
            },
            "resolution": {"name": "Fixed"},
            "resolutiondate": "2026-02-19T16:00:00.000+0000",
            "updated": "2026-02-19T16:00:01.000+0000",
        }

        result = update_issue_sla(
            issue_key="TEST-1",
            raw_dir=raw_dir,
            base_url="https://api.atlassian.com/ex/jira/fake-cloud-id/rest/api/3",
            auth=("user@example.com", "fake-token"),
        )

        assert result == "healed"

        # Verify JSON was updated on disk
        updated_json_path = raw_dir / "issues" / "TEST-1.json"
        with open(updated_json_path) as f:
            updated_data = json.load(f)

        fields = updated_data["fields"]

        # Status should now reflect "Done"
        assert fields["status"]["statusCategory"]["name"] == "Done"
        assert fields["status"]["name"] == "Done"

        # Resolution should be set
        assert fields["resolution"]["name"] == "Fixed"
        assert fields["resolutiondate"] == "2026-02-19T16:00:00.000+0000"

        # SLA fields should be updated
        assert fields["customfield_10328"]["name"] == "Time to first response"
        assert fields["customfield_10161"]["name"] == "Time to resolution"

        # `update_issue_sla` no longer transforms: `run()` batches the parquet
        # write by month (`transform_issues`). The anchoring this used to assert —
        # that the transform reads the directory the JSON was written to — now
        # lives with that batch, which takes `raw_dir` explicitly.


# ---------------------------------------------------------------------------
# Test 3: update_issue_sla skips when no useful data
# ---------------------------------------------------------------------------


class TestUpdateIssueSlaSkip:
    """Tests for the skip logic when SLA data is empty and status is not Done."""

    @patch("connectors.jira.scripts.poll_sla.fetch_sla_and_status")
    def test_skips_when_no_sla_data_and_not_resolved(
        self,
        mock_fetch: MagicMock,
        fake_issue_json_in_progress: Path,
    ) -> None:
        """
        When fetch_sla_and_status returns fields where SLA data is absent
        (null) and status is still not "Done", update_issue_sla should
        return "skipped" and NOT modify the JSON or call transform.
        """
        raw_dir = fake_issue_json_in_progress

        # API returns empty/null SLA data, status still In Progress
        mock_fetch.return_value = {
            "customfield_10328": None,
            "customfield_10161": None,
            "status": {
                "name": "In Progress",
                "statusCategory": {"name": "In Progress"},
            },
            "resolution": None,
            "resolutiondate": None,
            "updated": "2026-02-18T10:00:00.000+0000",
        }

        result = update_issue_sla(
            issue_key="TEST-1",
            raw_dir=raw_dir,
            base_url="https://api.atlassian.com/ex/jira/fake-cloud-id/rest/api/3",
            auth=("user@example.com", "fake-token"),
        )

        assert result == "skipped"

        # Nothing to transform, and nothing transforms here any more either.


# ---------------------------------------------------------------------------
# Test 4: update_issue_sla returns "skipped" when JSON is missing
# ---------------------------------------------------------------------------


class TestUpdateIssueSlaJsonMissing:
    """Tests for missing JSON file handling."""

    @patch("connectors.jira.scripts.poll_sla.fetch_sla_and_status")
    def test_returns_skipped_when_json_file_missing(
        self,
        mock_fetch: MagicMock,
        tmp_path: Path,
    ) -> None:
        """
        When the raw JSON file for the issue does not exist,
        update_issue_sla should return "skipped" immediately
        without calling the API or transform.
        """
        # Create the issues directory but no JSON file inside
        issues_dir = tmp_path / "issues"
        issues_dir.mkdir()

        result = update_issue_sla(
            issue_key="NONEXISTENT-999",
            raw_dir=tmp_path,
            base_url="https://api.atlassian.com/ex/jira/fake-cloud-id/rest/api/3",
            auth=("user@example.com", "fake-token"),
        )

        assert result == "skipped"

        # Should not have attempted to fetch or transform
        mock_fetch.assert_not_called()
        # Nothing is transformed here any more: `run()` batches the parquet write.


def test_run_writes_back_into_the_tree_it_scanned(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from connectors.jira.scripts import poll_sla

    scanned = tmp_path / "extracts" / "jira" / "data"
    monkeypatch.setenv("JIRA_PARQUET_DIR", str(scanned))
    monkeypatch.setattr(
        poll_sla,
        "load_config",
        lambda: {"data_dir": tmp_path / "raw", "base_url": "https://x", "email": "e", "api_token": "t"},
    )
    monkeypatch.setattr(poll_sla, "configured_field_ids", lambda: ["customfield_1"])
    seen: dict = {}

    def _find(parquet_dir):
        seen["scanned"] = parquet_dir
        return {"SUP-1"}, 0

    def _transform(keys, raw_dir=None, output_dir=None):
        seen["written"] = output_dir
        return list(keys)

    monkeypatch.setattr(poll_sla, "find_open_issues", _find)
    monkeypatch.setattr(poll_sla, "update_issue_sla", lambda *a: "updated")
    monkeypatch.setattr(poll_sla, "transform_issues", _transform)
    monkeypatch.setattr(poll_sla.time, "sleep", lambda s: None)

    poll_sla.run()

    assert seen["scanned"] == scanned
    assert seen["written"] == scanned


_ONGOING = json.dumps({"name": "Time to resolution", "completedCycles": [], "ongoingCycle": {"paused": True}})
_COMPLETED = json.dumps({"name": "Time to resolution", "completedCycles": [{"breached": False}]})


def _write_issues(path: Path, rows: list[dict]) -> None:
    import pandas as pd

    path.parent.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(rows)
    if "updated_at" in df.columns:
        df["updated_at"] = pd.to_datetime(df["updated_at"], utc=True)
    df.to_parquet(path)


def test_find_open_issues_adds_recent_done_tickets_with_an_ongoing_cycle(tmp_path: Path) -> None:
    import pandas as pd

    from connectors.jira.scripts.poll_sla import UNSETTLED_SLA_LOOKBACK_DAYS, find_open_issues

    now = pd.Timestamp.now(tz="UTC")
    old = now - pd.Timedelta(days=UNSETTLED_SLA_LOOKBACK_DAYS + 1)
    _write_issues(
        tmp_path / "issues" / "month=2026-09" / "data.parquet",
        [
            {"issue_key": "SUP-1", "status_category": "In Progress", "updated_at": now, "customfield_10161": None},
            {"issue_key": "SUP-2", "status_category": "Done", "updated_at": now, "customfield_10161": _ONGOING},
            {"issue_key": "SUP-3", "status_category": "Done", "updated_at": now, "customfield_10161": _COMPLETED},
            {"issue_key": "SUP-4", "status_category": "Done", "updated_at": old, "customfield_10161": _ONGOING},
            {"issue_key": "SUP-5", "status_category": "Done", "updated_at": now, "customfield_10161": None},
        ],
    )
    _write_issues(
        tmp_path / "issues" / "month=2024-01" / "data.parquet",
        [
            {"issue_key": "SUP-6", "status_category": "To Do", "updated_at": now},
            {"issue_key": "SUP-7", "status_category": "Done", "updated_at": now},
        ],
    )

    keys, unreadable = find_open_issues(tmp_path)

    assert unreadable == 0
    assert sorted(keys) == ["SUP-1", "SUP-2", "SUP-6"]


def test_has_ongoing_cycle_ignores_values_that_are_not_an_sla_object() -> None:
    from connectors.jira.scripts.poll_sla import _has_ongoing_cycle

    assert _has_ongoing_cycle(_ONGOING)
    assert not _has_ongoing_cycle(_COMPLETED)
    assert not _has_ongoing_cycle(None)
    assert not _has_ongoing_cycle(float("nan"))
    assert not _has_ongoing_cycle('"ongoingCycle"')
    assert not _has_ongoing_cycle("ongoingCycle {not json")
    assert not _has_ongoing_cycle(json.dumps({"ongoingCycle": None}))


@patch("connectors.jira.scripts.poll_sla.fetch_sla_and_status")
def test_done_ticket_gets_its_completed_cycle_and_is_not_reported_healed(mock_fetch: MagicMock, tmp_path: Path) -> None:
    issues_dir = tmp_path / "issues"
    issues_dir.mkdir()
    closed = {"name": "Closed", "statusCategory": {"name": "Done"}}
    (issues_dir / "SUP-2.json").write_text(
        json.dumps({"key": "SUP-2", "fields": {"status": closed, "customfield_10161": json.loads(_ONGOING)}})
    )
    mock_fetch.return_value = {
        "customfield_10161": json.loads(_COMPLETED),
        "status": closed,
        "resolution": {"name": "Done"},
        "resolutiondate": "2026-08-17T07:05:26.000+0000",
        "updated": "2026-08-25T07:01:49.000+0000",
    }

    result = update_issue_sla("SUP-2", tmp_path, "https://x", ("e", "t"))

    assert result == "updated"
    stored = json.loads((issues_dir / "SUP-2.json").read_text())
    assert stored["fields"]["customfield_10161"] == json.loads(_COMPLETED)


def test_find_open_issues_reads_an_sla_whose_alias_collides_with_a_builtin_column(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import pandas as pd

    from connectors.jira.scripts.poll_sla import find_open_issues

    monkeypatch.setenv("JIRA_REFRESH_FIELDS", "customfield_99001:resolution")
    now = pd.Timestamp.now(tz="UTC")
    _write_issues(
        tmp_path / "issues" / "month=2026-09" / "data.parquet",
        [
            {
                "issue_key": "SUP-1",
                "status_category": "Done",
                "updated_at": now,
                "resolution": "Fixed",
                "cf_resolution": _ONGOING,
            },
        ],
    )

    keys, unreadable = find_open_issues(tmp_path)

    assert (keys, unreadable) == (["SUP-1"], 0)


def test_find_open_issues_counts_a_partition_without_status_category_as_unreadable(tmp_path: Path) -> None:
    import pandas as pd

    from connectors.jira.scripts.poll_sla import find_open_issues

    now = pd.Timestamp.now(tz="UTC")
    _write_issues(tmp_path / "issues" / "month=2024-01" / "data.parquet", [{"issue_key": "SUP-9", "updated_at": now}])
    _write_issues(
        tmp_path / "issues" / "month=2026-09" / "data.parquet",
        [{"issue_key": "SUP-1", "status_category": "To Do", "updated_at": now, "customfield_10161": None}],
    )

    keys, unreadable = find_open_issues(tmp_path)

    assert (keys, unreadable) == (["SUP-1"], 1)
