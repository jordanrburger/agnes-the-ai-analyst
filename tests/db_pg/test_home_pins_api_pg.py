from __future__ import annotations

import pytest

from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def fake_store(monkeypatch) -> FakeObjectStore:
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    return store


@pytest.fixture(autouse=True)
def _env(monkeypatch, fake_store):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def home_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "home_dashboard" or real(name))


def _skip_unless_pg(state_backend) -> None:
    if state_backend != "pg":
        pytest.skip("home_pins is Postgres-only (A3 ratchet)")


def _other_user(uid: str = "other1", email: str = "other@test.com") -> dict:
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id=uid, email=email, name=uid)
    return _auth(create_access_token(uid, email))


def _artifact(c, tok, *names: str, mode: str | None = "viewer", title: str = "Dash") -> str:
    queries = [{"name": n, "sql": "SELECT 1 AS n", "description": f"about {n}"} for n in names]
    body = {"markdown": f"# {title}", "title": title}
    if queries:
        body["queries"] = queries
    r = c.post("/api/artifacts", json=body, headers=tok)
    assert r.status_code in (200, 201), r.text
    aid = r.json()["id"]
    if mode:
        s = c.put(f"/api/artifacts/{aid}/data-settings", json={"data_mode": mode}, headers=tok)
        assert s.status_code == 200, s.text
    return aid


def _share(c, tok, aid: str, email: str = "other@test.com") -> None:
    r = c.put(f"/api/sharing/artifact/{aid}", json={"users": [{"email": email, "level": "read"}]}, headers=tok)
    assert r.status_code == 200, r.text


@pytest.fixture
def ctx(state_backend, seeded_app_both, home_on, monkeypatch):
    _skip_unless_pg(state_backend)
    monkeypatch.setattr("app.api.home_pins._held", lambda pub: False)
    return seeded_app_both["client"], _auth(seeded_app_both["admin_token"])


def test_every_route_is_404_while_the_switch_is_off(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    assert c.get("/api/me/home/pins", headers=tok).status_code == 404
    assert c.post("/api/me/home/pins", json={"artifact_id": "a", "query_name": "q"}, headers=tok).status_code == 404
    assert c.put("/api/me/home/pins/order", json={"ids": []}, headers=tok).status_code == 404
    assert c.delete("/api/me/home/pins/x", headers=tok).status_code == 404
    assert c.get("/api/me/home/tile-candidates", headers=tok).status_code == 404
    assert c.post("/api/me/home/pins/from-query", json={"sql": "SELECT 42 AS n"}, headers=tok).status_code == 404
    assert c.get("/api/me/home/layout", headers=tok).status_code == 404


@pytest.mark.parametrize(
    "method,target,status,remaining",
    [
        pytest.param("DELETE", "/indicators/{indicator_id}?revision={revision}", 204, 1, id="individual"),
        pytest.param("DELETE", "/sets/{set_id}", 204, 0, id="automatic-set"),
        pytest.param("PUT", "/selection", 200, 0, id="unfollow"),
    ],
)
def test_monitoring_removal_releases_chat_artifact_quota(ctx, seeded_app_both, method, target, status, remaining):
    from app.instance_config import reset_cache
    from src.monitoring.home_pins import home_pin_set_id
    from src.repositories import artifacts_repo, home_pins_repo, monitoring_repo

    c, tok = ctx
    overlay = seeded_app_both["data_dir"] / "state" / "instance.yaml"
    overlay.write_text("features:\n  monitored_indicators: true\n")
    reset_cache()
    try:
        created = c.post("/api/me/home/pins/from-query", json={"sql": "SELECT 42 AS answer"}, headers=tok)
        assert created.status_code == 201, created.text
        chat_pin = created.json()
        ordinary = _artifact(c, tok, "ordinary")
        ordinary_pin = c.post(
            "/api/me/home/pins", json={"artifact_id": ordinary, "query_name": "ordinary"}, headers=tok
        )
        assert ordinary_pin.status_code == 201, ordinary_pin.text
        assert artifacts_repo().count_chat_pins("admin1") == 1
        repo = monitoring_repo()
        parent = repo.get_set(home_pin_set_id("admin1"))
        indicator = next(
            row for row in repo.list_indicators(parent["id"]) if row["source"]["_home_pin_id"] == chat_pin["id"]
        )
        response = c.request(
            method,
            "/api/v1/monitoring"
            + target.format(set_id=parent["id"], indicator_id=indicator["id"], revision=parent["config_revision"]),
            headers=tok,
            json={"set_id": parent["id"], "selected": False},
        )
        assert response.status_code == status, response.text
        assert artifacts_repo().get(chat_pin["artifact_id"])["status"] == "trashed"
        assert artifacts_repo().count_chat_pins("admin1") == 0
        assert artifacts_repo().get(ordinary)["status"] != "trashed"
        assert len(home_pins_repo().list_for_user("admin1")) == remaining
        replacement = c.post("/api/me/home/pins/from-query", json={"sql": "SELECT 43 AS answer"}, headers=tok)
        assert replacement.status_code == 201, replacement.text
        assert artifacts_repo().count_chat_pins("admin1") == 1
    finally:
        reset_cache()


def test_pin_roundtrip_and_idempotency(ctx):
    c, tok = ctx
    aid = _artifact(c, tok, "revenue", "costs")
    r = c.post("/api/me/home/pins", json={"artifact_id": aid, "query_name": "revenue"}, headers=tok)
    assert r.status_code == 201, r.text
    pin = r.json()
    assert pin["available"] is True and pin["unavailable_reason"] is None
    assert pin["artifact_title"] == "Dash" and pin["query_description"] == "about revenue"
    again = c.post("/api/me/home/pins", json={"artifact_id": aid, "query_name": "revenue"}, headers=tok)
    assert again.status_code == 200 and again.json()["id"] == pin["id"]
    second = c.post("/api/me/home/pins", json={"artifact_id": aid, "query_name": "costs"}, headers=tok).json()
    assert second["position"] > pin["position"]
    listed = c.get("/api/me/home/pins", headers=tok).json()
    assert listed["limit"] == 8
    assert [p["query_name"] for p in listed["pins"]] == ["revenue", "costs"]


def test_create_validation(ctx):
    c, tok = ctx
    plain = _artifact(c, tok, "q", mode=None)
    r = c.post("/api/me/home/pins", json={"artifact_id": plain, "query_name": "q"}, headers=tok)
    assert r.status_code == 400 and r.json()["detail"]["error"] == "no_live_data"
    live = _artifact(c, tok, "q")
    r = c.post("/api/me/home/pins", json={"artifact_id": live, "query_name": "nope"}, headers=tok)
    assert r.status_code == 400 and r.json()["detail"]["error"] == "unknown_query"
    r = c.post("/api/me/home/pins", json={"artifact_id": "missing", "query_name": "q"}, headers=tok)
    assert r.status_code == 404


def test_pin_limit(ctx):
    c, tok = ctx
    names = [f"q{i}" for i in range(9)]
    aid = _artifact(c, tok, *names)
    for name in names[:8]:
        assert (
            c.post("/api/me/home/pins", json={"artifact_id": aid, "query_name": name}, headers=tok).status_code == 201
        )
    r = c.post("/api/me/home/pins", json={"artifact_id": aid, "query_name": names[8]}, headers=tok)
    assert r.status_code == 409 and r.json()["detail"]["error"] == "pin_limit"
    again = c.post("/api/me/home/pins", json={"artifact_id": aid, "query_name": names[0]}, headers=tok)
    assert again.status_code == 200


def test_delete_and_other_users_pin(ctx):
    c, tok = ctx
    aid = _artifact(c, tok, "q")
    pin = c.post("/api/me/home/pins", json={"artifact_id": aid, "query_name": "q"}, headers=tok).json()
    other = _other_user()
    assert c.delete(f"/api/me/home/pins/{pin['id']}", headers=other).status_code == 404
    assert c.get("/api/me/home/pins", headers=other).json()["pins"] == []
    assert c.delete(f"/api/me/home/pins/{pin['id']}", headers=tok).status_code == 204
    assert c.delete(f"/api/me/home/pins/{pin['id']}", headers=tok).status_code == 404
    assert c.get("/api/me/home/pins", headers=tok).json()["pins"] == []


def test_reorder(ctx):
    c, tok = ctx
    aid = _artifact(c, tok, "a", "b", "c")
    ids = [
        c.post("/api/me/home/pins", json={"artifact_id": aid, "query_name": n}, headers=tok).json()["id"]
        for n in ("a", "b", "c")
    ]
    r = c.put("/api/me/home/pins/order", json={"ids": [ids[2], ids[0], ids[1]]}, headers=tok)
    assert r.status_code == 200, r.text
    assert [p["id"] for p in r.json()["pins"]] == [ids[2], ids[0], ids[1]]
    assert [p["id"] for p in c.get("/api/me/home/pins", headers=tok).json()["pins"]] == [ids[2], ids[0], ids[1]]
    for bad in ([ids[0]], [ids[0], ids[0], ids[1]], [*ids, "extra"], [ids[0], ids[1], "other"]):
        assert c.put("/api/me/home/pins/order", json={"ids": bad}, headers=tok).status_code == 400
    foreign = _other_user()
    assert c.put("/api/me/home/pins/order", json={"ids": ids}, headers=foreign).status_code == 400


def test_availability_reasons(ctx):
    c, tok = ctx
    other = _other_user()
    gone_query = _artifact(c, tok, "keep", "drop", title="Query gone")
    no_access = _artifact(c, tok, "q", title="Secret title")
    no_live = _artifact(c, tok, "q", title="No live")
    trashed = _artifact(c, tok, "q", title="Trashed one")
    for aid in (no_access, no_live, trashed):
        _share(c, tok, aid)
    ok = _artifact(c, tok, "q", title="Fine")
    _share(c, tok, ok)
    _share(c, tok, gone_query)
    for aid, name in ((gone_query, "drop"), (no_access, "q"), (no_live, "q"), (trashed, "q"), (ok, "q")):
        r = c.post("/api/me/home/pins", json={"artifact_id": aid, "query_name": name}, headers=other)
        assert r.status_code == 201, r.text

    v = c.post(
        f"/api/artifacts/{gone_query}/versions",
        json={"markdown": "# v2", "base_version": 1, "queries": [{"name": "keep", "sql": "SELECT 1 AS n"}]},
        headers=tok,
    )
    assert v.status_code in (200, 201), v.text
    c.put(f"/api/sharing/artifact/{no_access}", json={"users": []}, headers=tok)
    assert c.put(f"/api/artifacts/{no_live}/data-settings", json={"data_mode": "none"}, headers=tok).status_code == 200
    assert c.delete(f"/api/artifacts/{trashed}", headers=tok).status_code == 204

    pins = {p["artifact_id"]: p for p in c.get("/api/me/home/pins", headers=other).json()["pins"]}
    assert pins[gone_query]["unavailable_reason"] == "query_gone" and pins[gone_query]["available"] is False
    assert pins[no_access]["unavailable_reason"] == "no_access" and pins[no_access]["artifact_title"] is None
    assert pins[no_live]["unavailable_reason"] == "no_live_data"
    assert pins[trashed]["unavailable_reason"] == "removed" and pins[trashed]["artifact_title"] is None
    assert pins[ok]["available"] is True


def test_tile_candidates(ctx):
    import sqlalchemy as sa

    from src.db_pg import get_engine

    c, tok = ctx
    first = _artifact(c, tok, "a", "b", title="First")
    second = _artifact(c, tok, "c", title="Second")
    _artifact(c, tok, "z", mode=None, title="No live data")
    trashed = _artifact(c, tok, "t", title="Trashed")
    assert c.delete(f"/api/artifacts/{trashed}", headers=tok).status_code == 204
    hidden = _artifact(c, tok, "h", title="Hidden")
    other = _other_user()
    c.post("/api/me/home/pins", json={"artifact_id": first, "query_name": "b"}, headers=tok)

    catalog_reads = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if "from table_registry" in statement.lower():
            catalog_reads.append(statement)

    engine = get_engine()
    sa.event.listen(engine, "before_cursor_execute", capture)
    try:
        rows = c.get("/api/me/home/tile-candidates", headers=tok).json()["candidates"]
    finally:
        sa.event.remove(engine, "before_cursor_execute", capture)
    assert len(catalog_reads) == 1
    keys = [(r["artifact_id"], r["query_name"]) for r in rows]
    assert set(keys) == {(first, "a"), (first, "b"), (second, "c"), (hidden, "h")}
    assert keys.index((second, "c")) < keys.index((first, "a"))
    by_key = {(r["artifact_id"], r["query_name"]): r for r in rows}
    assert by_key[(first, "b")]["pinned"] is True and by_key[(first, "a")]["pinned"] is False
    assert by_key[(first, "a")]["description"] == "about a"
    assert by_key[(first, "a")]["data_mode"] == "viewer" and by_key[(first, "a")]["artifact_updated_at"]
    assert c.get("/api/me/home/tile-candidates", headers=other).json()["candidates"] == []
    _share(c, tok, hidden)
    seen = c.get("/api/me/home/tile-candidates", headers=other).json()["candidates"]
    assert [(r["artifact_id"], r["query_name"]) for r in seen] == [(hidden, "h")]


def test_pins_removed_with_the_user(ctx):
    c, tok = ctx
    aid = _artifact(c, tok, "q")
    other = _other_user()
    _share(c, tok, aid)
    c.post("/api/me/home/pins", json={"artifact_id": aid, "query_name": "q"}, headers=other)
    from src.repositories import home_pins_repo, users_repo

    users_repo().delete("other1")
    assert home_pins_repo().list_for_user("other1") == []


def _pins(c, tok, **params) -> dict:
    r = c.get("/api/me/home/pins", params=params, headers=tok)
    assert r.status_code == 200, r.text
    return {p["artifact_id"]: p for p in r.json()["pins"]}


def _no_hold(monkeypatch) -> None:
    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *a, **k: None)


def test_with_values_returns_the_stored_result_without_running_the_query(ctx, monkeypatch):
    c, tok = ctx
    _no_hold(monkeypatch)
    aid = _artifact(c, tok, "q", title="Values")
    assert c.post("/api/me/home/pins", json={"artifact_id": aid, "query_name": "q"}, headers=tok).status_code == 201

    assert _pins(c, tok)[aid]["last_value"] is None
    assert _pins(c, tok, with_values="true")[aid]["last_value"] is None

    live = c.get(f"/api/artifacts/{aid}/data/q", headers=tok)
    assert live.status_code == 200, live.text
    value = _pins(c, tok, with_values="true")[aid]["last_value"]
    assert value["rows"] == live.json()["rows"]
    assert value["refreshed_at"] == live.json()["refreshed_at"]

    from src.artifacts.errors import ArtifactError

    monkeypatch.setattr(
        "src.artifacts.code_review.hold_error", lambda hold: ArtifactError("code_review_pending", 409, "held")
    )
    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *a, **k: {"state": "pending"})
    assert _pins(c, tok, with_values="true")[aid]["last_value"] is None


def test_with_values_never_serves_a_value_after_access_ends(ctx, monkeypatch):
    c, tok = ctx
    _no_hold(monkeypatch)
    other = _other_user()
    aid = _artifact(c, tok, "q", title="Shared values")
    _share(c, tok, aid)
    assert c.post("/api/me/home/pins", json={"artifact_id": aid, "query_name": "q"}, headers=other).status_code == 201
    assert c.get(f"/api/artifacts/{aid}/data/q", headers=other).status_code == 200
    assert _pins(c, other, with_values="true")[aid]["last_value"] is not None

    c.put(f"/api/sharing/artifact/{aid}", json={"users": []}, headers=tok)

    pin = _pins(c, other, with_values="true")[aid]
    assert pin["available"] is False
    assert pin["last_value"] is None


@pytest.fixture
def usage_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: name in ("home_dashboard", "home_usage_numbers") or real(name)
    )


def _finished_run(run_id: str, owner: str, finished_days_ago: int) -> None:
    import sqlalchemy as sa

    from src.repositories import agent_runs_repo

    repo = agent_runs_repo()
    repo.open_run(run_id, "agent-1", owner, "schedule", "go")
    repo.close_run(run_id, "succeeded")
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE agent_runs SET finished_at = NOW() - make_interval(days => :d) WHERE id = :id"),
            {"d": finished_days_ago, "id": run_id},
        )


def test_usage_numbers_are_offered_by_scope(state_backend, seeded_app_both, usage_on):
    _skip_unless_pg(state_backend)
    c = seeded_app_both["client"]
    admin, analyst = _auth(seeded_app_both["admin_token"]), _auth(seeded_app_both["analyst_token"])
    scopes = {u["key"]: u["scope"] for u in c.get("/api/me/home/tile-candidates", headers=admin).json()["usage"]}
    assert scopes["my_questions"] == "personal" and scopes["instance_active_people"] == "instance"
    offered = c.get("/api/me/home/tile-candidates", headers=analyst).json()["usage"]
    assert {u["scope"] for u in offered} == {"personal"}
    assert c.post("/api/me/home/pins/usage", json={"key": "instance_questions"}, headers=analyst).status_code == 404
    assert c.get("/api/me/home/usage/instance_questions", headers=analyst).status_code == 404
    assert c.get("/api/me/home/usage/instance_questions", headers=admin).status_code == 200


def test_usage_numbers_are_hidden_while_their_switch_is_off(state_backend, seeded_app_both, home_on, monkeypatch):
    from app import switches

    _skip_unless_pg(state_backend)
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name != "home_usage_numbers" and real(name))
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    assert c.get("/api/me/home/tile-candidates", headers=tok).json()["usage"] == []
    assert c.post("/api/me/home/pins/usage", json={"key": "my_questions"}, headers=tok).status_code == 404
    assert c.get("/api/me/home/usage/my_questions", headers=tok).status_code == 404


def test_usage_pin_roundtrip_counts_the_window_against_the_one_before(state_backend, seeded_app_both, usage_on):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    _finished_run("run-now", "analyst1", 1)
    _finished_run("run-before", "analyst1", 40)
    _finished_run("run-other", "admin1", 1)

    r = c.post("/api/me/home/pins/usage", json={"key": "my_agent_runs"}, headers=tok)
    assert r.status_code == 201, r.text
    pin = r.json()
    assert pin["kind"] == "usage" and pin["usage_scope"] == "personal" and pin["available"] is True
    assert c.post("/api/me/home/pins/usage", json={"key": "my_agent_runs"}, headers=tok).status_code == 200

    listed = c.get("/api/me/home/pins?with_values=true", headers=tok).json()["pins"]
    value = listed[0]["last_value"]
    row = dict(zip(value["columns"], value["rows"][0], strict=True))
    assert row["value"] == 1 and row["previous"] == 1 and row["note"] == "Last 30 days"
    candidates = c.get("/api/me/home/tile-candidates", headers=tok).json()["usage"]
    assert {u["key"]: u["pinned"] for u in candidates}["my_agent_runs"] is True

    from src.repositories import home_pins_repo

    home_pins_repo().add("analyst1", "", "retired_number", limit=8, kind="usage")
    gone = [p for p in c.get("/api/me/home/pins", headers=tok).json()["pins"] if p["query_name"] == "retired_number"]
    assert gone[0]["available"] is False and gone[0]["unavailable_reason"] == "removed"

    assert c.delete(f"/api/me/home/pins/{pin['id']}", headers=tok).status_code == 204
    assert all(
        p["kind"] != "usage" or p["query_name"] != "my_agent_runs"
        for p in c.get("/api/me/home/pins", headers=tok).json()["pins"]
    )


@pytest.fixture
def metrics_on(home_on, monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "home_semantic_metric_numbers" or real(name))


def _metric(metric_id: str, sql: str, **extra) -> None:
    from src.repositories import metric_repo

    metric_repo().create(
        id=metric_id, name=metric_id, display_name=metric_id.title(), category="revenue", sql=sql, **extra
    )


SERIES_SQL = (
    "SELECT DATE '2026-09-01' AS month, 8.125 AS mrr UNION ALL "
    "SELECT DATE '2026-10-01', 10.25 UNION ALL SELECT DATE '2026-08-01', 5.50"
)


def test_metric_pin_shows_the_latest_periods_of_the_metric(state_backend, seeded_app_both, metrics_on):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    _metric("mrr", SERIES_SQL, unit="USD")

    offered = c.get("/api/me/home/tile-candidates", headers=tok).json()["metrics"]
    assert [(m["metric_id"], m["unit"], m["pinned"]) for m in offered] == [("mrr", "USD", False)]
    r = c.post("/api/me/home/pins/metric", json={"metric_id": "mrr"}, headers=tok)
    assert r.status_code == 201, r.text
    pin = r.json()
    assert pin["kind"] == "metric" and pin["available"] is True and pin["artifact_id"] == ""
    assert c.post("/api/me/home/pins/metric", json={"metric_id": "mrr"}, headers=tok).status_code == 200

    value = c.get("/api/me/home/metrics/mrr", headers=tok).json()
    assert value["error"] is None and value["columns"] == ["period", "value", "unit"]
    assert value["rows"] == [["2026-08-01", 5.5, "USD"], ["2026-09-01", 8.125, "USD"], ["2026-10-01", 10.25, "USD"]]

    from src.repositories import metric_repo

    metric_repo().delete("mrr")
    gone = c.get("/api/me/home/pins", headers=tok).json()["pins"]
    assert gone[0]["available"] is False and gone[0]["unavailable_reason"] == "metric_gone"


def test_metric_on_a_table_the_caller_cannot_read_is_not_offered(state_backend, seeded_app_both, metrics_on):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    _metric("secret_revenue", "SELECT SUM(amount) FROM unregistered_orders", table_name="unregistered_orders")

    assert c.get("/api/me/home/tile-candidates", headers=tok).json()["metrics"] == []
    assert c.post("/api/me/home/pins/metric", json={"metric_id": "secret_revenue"}, headers=tok).status_code == 404
    assert c.get("/api/me/home/metrics/secret_revenue", headers=tok).status_code == 404


def test_metric_that_is_not_one_number_comes_back_as_a_failing_number(state_backend, seeded_app_both, metrics_on):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    _metric("mrr_by_plan", "SELECT DATE '2026-10-01' AS month, 'pro' AS plan, 10 AS mrr")

    value = c.get("/api/me/home/metrics/mrr_by_plan", headers=tok).json()
    assert value["rows"] == [] and value["error"]
    refused = c.post("/api/me/home/pins/metric", json={"metric_id": "mrr_by_plan"}, headers=tok)
    assert refused.status_code == 422 and refused.json()["detail"]["error"] == "metric_not_a_number"


def test_pinning_and_unpinning_records_home_pin_changed(ctx, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from src.repositories import product_events_repo

    monkeypatch.setattr("src.product_events.emit.enabled", lambda: True)
    c, tok = ctx
    aid = _artifact(c, tok, "revenue")
    pin = c.post("/api/me/home/pins", json={"artifact_id": aid, "query_name": "revenue"}, headers=tok).json()
    assert (
        c.post("/api/me/home/pins", json={"artifact_id": aid, "query_name": "revenue"}, headers=tok).status_code == 200
    )
    assert c.delete(f"/api/me/home/pins/{pin['id']}", headers=tok).status_code == 204
    window = {"since": datetime.now(UTC) - timedelta(days=1), "until": datetime.now(UTC) + timedelta(days=1)}
    rows = [r for r in product_events_repo().export_rows(**window) if r["event"] == "home.pin_changed"]
    assert [(r["attrs"]["change"], r["attrs"]["kind"], r["object_id"], r["section"]) for r in rows] == [
        ("added", "artifact", aid, "home"),
        ("removed", "artifact", aid, "home"),
    ]


def test_a_pin_removed_by_monitoring_records_home_pin_changed(ctx, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from src.monitoring.home_pins import _cleanup_removed_pins
    from src.repositories import product_events_repo

    monkeypatch.setattr("src.product_events.emit.enabled", lambda: True)
    monkeypatch.setattr("app.api.home_pins.cleanup_removed_home_pins", lambda *a, **k: None)
    rows = [
        {"id": "pin-metric", "kind": "metric", "artifact_id": "", "query_name": "revenue/mrr"},
        {"id": "pin-usage", "kind": "usage", "artifact_id": "", "query_name": "chats"},
    ]
    _cleanup_removed_pins("admin1", rows, None)
    window = {"since": datetime.now(UTC) - timedelta(days=1), "until": datetime.now(UTC) + timedelta(days=1)}
    events = [r for r in product_events_repo().export_rows(**window) if r["event"] == "home.pin_changed"]
    assert sorted((r["attrs"]["kind"], r["attrs"]["change"], r["object_id"]) for r in events) == [
        ("metric", "removed", "revenue/mrr"),
        ("usage", "removed", "chats"),
    ]
