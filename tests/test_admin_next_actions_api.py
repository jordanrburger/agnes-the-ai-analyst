"""``GET /api/admin/telemetry/next-actions`` — admin gate, typed 501 on DuckDB,
and the pure summariser behind the numbers (spec 2026-09-16 §1.4)."""

from __future__ import annotations

from fastapi.testclient import TestClient


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_non_admin_and_anonymous_are_refused(seeded_app):
    c: TestClient = seeded_app["client"]
    assert c.get("/api/admin/telemetry/next-actions", headers=_auth(seeded_app["analyst_token"])).status_code in (
        401,
        403,
    )
    assert c.get("/api/admin/telemetry/next-actions").status_code in (401, 403)


def test_typed_501_on_duckdb_even_with_a_bad_window(seeded_app):
    c: TestClient = seeded_app["client"]
    r = c.get(
        "/api/admin/telemetry/next-actions", params={"window": "nonsense"}, headers=_auth(seeded_app["admin_token"])
    )
    assert r.status_code == 501, r.text
    assert r.json()["error"] == "requires_postgres_backend"


def test_summarise_counts_offered_accepted_edited_and_rates():
    from app.api.admin_usage import summarise_next_actions

    contents = [
        "a\n\n```next_actions\n- Break it down by country\n- Chart it\n```\n",
        "b\n\n```next_actions\n- Compare to last year\n```\n",
        "no block",
    ]
    accepts = [
        {"user_id": "u1", "props": {"text": "Break it down by country", "source": "model", "edited": False}},
        {"user_id": "u2", "props": {"text": "break it down by country!", "source": "model", "edited": True}},
        {"user_id": "u1", "props": {"text": "Compare margin", "source": "memory", "edited": False, "item_id": "km_1"}},
    ]
    offers = [{"user_id": "u1", "props": {"text": "Compare margin", "source": "memory", "item_id": "km_1"}}]
    out = summarise_next_actions(accepts, offers, contents, window="7d", capped=False)
    assert out["offered"] == {"model": 3, "memory": 1}
    assert out["accepted"] == {"model": 2, "memory": 1}
    assert out["edited"] == {"model": 1, "memory": 0}
    assert out["acceptance_rate"] == {"model": round(2 / 3, 3), "memory": 1.0}
    assert out["top_accepted"][0] == {"text": "Break it down by country", "source": "model", "users": 2, "count": 2}
    assert out["window"] == "7d"


def test_summarise_never_divides_by_zero_and_says_when_capped():
    from app.api.admin_usage import summarise_next_actions

    out = summarise_next_actions([], [], [], window="all", capped=True)
    assert out["acceptance_rate"] == {"model": None, "memory": None}
    assert out["top_accepted"] == []
    assert any("capped" in n for n in out["notes"])


def test_summarise_says_when_the_event_walk_was_capped():
    from app.api.admin_usage import summarise_next_actions

    out = summarise_next_actions([], [], [], window="all", capped=False, events_capped=True)
    assert any("events were capped" in n for n in out["notes"])


def test_summarise_names_the_units_of_the_two_denominators():
    from app.api.admin_usage import summarise_next_actions

    out = summarise_next_actions([], [], [], window="7d", capped=False)
    assert any("offered.memory counts one offer per reader, turn and item" in n for n in out["notes"])
