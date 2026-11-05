from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from src.workflows import service

INVISIBLE_NEWEST = 1000
TOTAL = 3000


def _rows():
    base = datetime(2026, 1, 1, tzinfo=UTC)
    rows = [
        {
            "artifact_id": f"wf-{n:05d}",
            "owner_user_id": "o",
            "latest_version": 1,
            "active_version": None,
            "paused_reason": None,
            "updated_at": base + timedelta(seconds=n),
        }
        for n in range(TOTAL)
    ]
    return sorted(rows, key=lambda r: (r["updated_at"], r["artifact_id"]), reverse=True)


def _install(monkeypatch):
    rows = _rows()
    batches: list[int] = []

    def after(limit, cursor=None):
        batches.append(limit)
        start = 0
        if cursor is not None:
            start = next(i for i, r in enumerate(rows) if (r["updated_at"], r["artifact_id"]) == cursor) + 1
        return rows[start : start + limit]

    fake = SimpleNamespace(
        workflows=SimpleNamespace(list_workflows_after=after),
        artifacts=SimpleNamespace(
            get_many=lambda ids: {i: {"id": i, "title": i, "status": "live", "n": int(i[3:])} for i in ids}
        ),
        authority=SimpleNamespace(deputy_artifact_ids=lambda *a: set()),
    )
    monkeypatch.setattr("src.repositories.workflows_repo", lambda: fake.workflows)
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: fake.artifacts)
    monkeypatch.setattr("src.repositories.workflow_authority_repo", lambda: fake.authority)
    monkeypatch.setattr(
        "app.artifacts.access.effective_level",
        lambda user, artifact: "read" if artifact["n"] < TOTAL - INVISIBLE_NEWEST else None,
    )
    return batches


def test_a_small_limit_returns_the_newest_visible_and_stops_scanning(monkeypatch):
    batches = _install(monkeypatch)
    rows, truncated = service.list_visible_workflows({"id": "u"}, 2)
    newest_visible = TOTAL - INVISIBLE_NEWEST - 1
    assert [r["artifact_id"] for r in rows] == [f"wf-{newest_visible:05d}", f"wf-{newest_visible - 1:05d}"]
    assert truncated is True
    assert len(batches) == INVISIBLE_NEWEST // 500 + 1


def test_everything_visible_is_returned_newest_first_without_truncation(monkeypatch):
    batches = _install(monkeypatch)
    rows, truncated = service.list_visible_workflows({"id": "u"}, 5000)
    assert len(rows) == TOTAL - INVISIBLE_NEWEST and truncated is False
    stamps = [r["updated_at"] for r in rows]
    assert stamps == sorted(stamps, reverse=True)
    assert len(batches) == TOTAL // 500 + 1


def test_running_out_of_scan_budget_before_the_limit_is_filled_says_truncated(monkeypatch):
    _install(monkeypatch)
    monkeypatch.setattr(service, "_SCAN_CAP", INVISIBLE_NEWEST)
    rows, truncated = service.list_visible_workflows({"id": "u"}, 1)
    assert rows == [] and truncated is True


def test_a_trashed_workflow_is_not_listed(monkeypatch):
    _install(monkeypatch)
    monkeypatch.setattr(
        "src.repositories.artifacts_repo",
        lambda: SimpleNamespace(
            get_many=lambda ids: {
                i: {"id": i, "title": i, "status": "trashed" if i == "wf-00001" else "live", "n": int(i[3:])}
                for i in ids
            }
        ),
    )
    rows, _ = service.list_visible_workflows({"id": "u"}, 5000)
    assert "wf-00001" not in {r["artifact_id"] for r in rows} and len(rows) == TOTAL - INVISIBLE_NEWEST - 1
