"""Follow-ups on the memory item PATCH and list reads (spec 2026-09-16 §2.2)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _created(c: TestClient, token: str) -> dict:
    """``{"id", "status"}`` of a fresh item — the status is whatever the
    instance's approval mode assigns, so a list read filters on that."""
    r = c.post("/api/memory", json={"title": "T", "content": "C", "category": "workflow"}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _create_item(c: TestClient, token: str) -> str:
    return _created(c, token)["id"]


def test_patch_with_follow_ups_is_a_typed_501_on_duckdb_before_any_write(seeded_app):
    c: TestClient = seeded_app["client"]
    created = _created(c, seeded_app["admin_token"])
    item_id = created["id"]
    r = c.patch(
        f"/api/memory/admin/{item_id}",
        json={"title": "Changed", "follow_ups": [{"text": "Trend", "applies_to": ["metric:revenue/mrr"]}]},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert r.status_code == 501, r.text
    assert r.json()["error"] == "requires_postgres_backend"
    items = c.get(
        "/api/memory", params={"status_filter": created["status"]}, headers=_auth(seeded_app["admin_token"])
    ).json()["items"]
    assert next(i for i in items if i["id"] == item_id)["title"] == "T", "nothing was written before the gate"


def test_patch_without_follow_ups_still_works_on_duckdb(seeded_app):
    c: TestClient = seeded_app["client"]
    item_id = _create_item(c, seeded_app["admin_token"])
    r = c.patch(f"/api/memory/admin/{item_id}", json={"title": "Changed"}, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text


def test_list_rows_carry_an_empty_follow_ups_list_on_duckdb(seeded_app):
    c: TestClient = seeded_app["client"]
    _create_item(c, seeded_app["admin_token"])
    items = c.get("/api/memory", headers=_auth(seeded_app["admin_token"])).json()["items"]
    assert items and all(i["follow_ups"] == [] for i in items)
    pending = c.get("/api/memory/admin/pending", headers=_auth(seeded_app["admin_token"])).json()["items"]
    assert all(i["follow_ups"] == [] for i in pending)


@pytest.mark.parametrize(
    "bad",
    [
        [{"text": "", "applies_to": []}],
        [{"text": "x" * 201, "applies_to": []}],
        [{"text": "ok", "applies_to": ["nonsense"]}],
        [{"text": f"q{i}", "applies_to": []} for i in range(13)],
    ],
)
def test_malformed_follow_ups_are_a_422(seeded_app, bad):
    c: TestClient = seeded_app["client"]
    item_id = _create_item(c, seeded_app["admin_token"])
    r = c.patch(f"/api/memory/admin/{item_id}", json={"follow_ups": bad}, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 422, r.text


def test_evidence_counts_ride_only_for_privileged_viewers(monkeypatch):
    from app.api import memory as mod

    class _Repo:
        def list_for_items(self, ids):
            return {
                "km_1": [
                    {"text": "T", "applies_to": ["table:x"], "source": "mined", "evidence": {"users": 3, "count": 9}}
                ]
            }

    monkeypatch.setattr(mod, "knowledge_follow_ups_repo", lambda: _Repo())
    public = mod._attach_follow_ups([{"id": "km_1"}])
    assert public[0]["follow_ups"][0]["evidence"] is None
    assert public[0]["follow_ups"][0]["text"] == "T"
    admin = mod._attach_follow_ups([{"id": "km_1"}], include_evidence=True)
    assert admin[0]["follow_ups"][0]["evidence"] == {"users": 3, "count": 9}


def test_the_deep_link_row_carries_follow_ups(seeded_app):
    """The edit modal reads GET /api/memory/admin/{id}; a row without the key
    would show an empty field and a save would wipe the stored list."""
    c: TestClient = seeded_app["client"]
    item_id = _create_item(c, seeded_app["admin_token"])
    r = c.get(f"/api/memory/admin/{item_id}", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    assert r.json()["follow_ups"] == []
