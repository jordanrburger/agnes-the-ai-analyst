"""``POST /api/telemetry/web-journeys`` and ``GET /api/admin/telemetry/web-journeys``
end to end on Postgres (#2951 phase 1).

``web_journey_samples`` is Postgres-only under the A3 ratchet, so Postgres is
the only backend that can serve either route. The DuckDB side's contract —
the typed 501 before body validation, the admin gate — is pinned in
``tests/test_web_telemetry_api.py`` and ``tests/test_admin_llm_cost_api.py``;
the repository's aggregation in ``tests/db_pg/test_web_journeys_pg.py``.
"""

from __future__ import annotations

from ._parity_sweep_util import build_seeded_client


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _sample(journey: str, duration_ms: float) -> dict:
    return {
        "journey": journey,
        "duration_ms": duration_ms,
        "long_tasks": 1,
        "long_task_ms": 60.0,
        "layout_shift": 0.01,
    }


def _journeys(client, token) -> dict:
    r = client.get("/api/admin/telemetry/web-journeys", params={"window": "1d"}, headers=_auth(token))
    assert r.status_code == 200, r.text
    return {row["journey"]: row for row in r.json()["journeys"]}


class TestWebJourneysRoundTrip:
    def test_posted_samples_reach_the_admin_percentiles(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
        samples = [_sample("chat_load", float(ms)) for ms in (100, 200, 300, 400, 500)]
        samples.append(_sample("chat_open", 50.0))

        r = client.post("/api/telemetry/web-journeys", json={"samples": samples}, headers=_auth(admin_token))
        assert r.status_code == 204, r.text

        rows = _journeys(client, admin_token)
        assert rows["chat_load"]["n"] == 5
        assert rows["chat_load"]["p50_ms"] == 300
        # Below the five-sample floor: counted, but no percentile is claimed.
        assert rows["chat_open"]["n"] == 1
        assert rows["chat_open"]["p50_ms"] is None

    def test_a_smuggled_key_is_refused_and_nothing_is_stored(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
        bad = {**_sample("chat_load", 100.0), "message": "hello"}

        r = client.post("/api/telemetry/web-journeys", json={"samples": [bad]}, headers=_auth(admin_token))
        assert r.status_code == 422

        assert _journeys(client, admin_token).get("chat_load", {}).get("n", 0) == 0

    def test_posted_events_are_stored_per_user_and_an_admin_reads_them(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
        events = [
            {"kind": "pageview", "path": "/chat?q=secret", "visit": "visitabc12345678"},
            {"kind": "action", "path": "/chat", "visit": "visitabc12345678", "name": "click", "detail": "send"},
            {
                "kind": "error",
                "path": "/chat",
                "visit": "visitabc12345678",
                "name": "fetch",
                "detail": "GET /x",
                "status": 500,
            },
        ]
        r = client.post("/api/telemetry/web-events", json={"events": events}, headers=_auth(admin_token))
        assert r.status_code == 204, r.text
        assert "X-Agnes-Web-Events" not in r.headers

        r = client.get("/api/admin/telemetry/web-events", params={"window": "1d"}, headers=_auth(admin_token))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["pages"][0]["route"] == "/chat" and body["pages"][0]["views"] == 1
        assert body["errors"][0]["message"] == "GET /x"
        assert body["timeline"] == [] and body["user"] is None

        r = client.get(
            "/api/admin/telemetry/web-events",
            params={"window": "1d", "user": "ADMIN@test.com"},
            headers=_auth(admin_token),
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["user"]["id"] == "admin1"
        assert [e["kind"] for e in body["timeline"]] == ["error", "action", "pageview"]
        assert all("q=secret" not in e["path"] for e in body["timeline"])

        r = client.get(
            "/api/admin/telemetry/web-events",
            params={"user": "nobody@test.com"},
            headers=_auth(admin_token),
        )
        assert r.status_code == 404

    def test_the_admin_read_rejects_an_unknown_window(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
        r = client.get("/api/admin/telemetry/web-journeys", params={"window": "2w"}, headers=_auth(admin_token))
        assert r.status_code in (400, 422)
