from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from src.workflows import service

VISIBLE_FROM = 1000
TOTAL = 3000


def _rows():
    base = datetime(2026, 1, 1, tzinfo=UTC)
    return [
        {
            "artifact_id": f"wf-{n:05d}",
            "owner_user_id": "o",
            "latest_version": 1,
            "active_version": None,
            "paused_reason": None,
            "updated_at": base - timedelta(seconds=n),
        }
        for n in range(TOTAL)
    ]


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
        "app.artifacts.access.effective_level", lambda user, artifact: "read" if artifact["n"] >= VISIBLE_FROM else None
    )
    return batches


def test_a_small_limit_stops_scanning_as_soon_as_it_knows_the_answer(monkeypatch):
    batches = _install(monkeypatch)
    rows, truncated = service.list_visible_workflows({"id": "u"}, 1)
    assert [r["artifact_id"] for r in rows] == [f"wf-{VISIBLE_FROM:05d}"] and truncated is True
    assert len(batches) == VISIBLE_FROM // 500 + 1


def test_everything_visible_is_returned_in_order_without_truncation(monkeypatch):
    batches = _install(monkeypatch)
    rows, truncated = service.list_visible_workflows({"id": "u"}, 5000)
    assert len(rows) == TOTAL - VISIBLE_FROM and truncated is False
    assert [r["artifact_id"] for r in rows] == sorted(r["artifact_id"] for r in rows)
    assert len(batches) == TOTAL // 500 + 1
