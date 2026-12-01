from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet

from app.secrets_vault import _reset_ephemeral_key_for_tests
from src.product_events import client_names, sink

pytestmark = pytest.mark.pg_only

BASE = "/api/admin/product-events"
NOW = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _stable_vault_key(monkeypatch):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    yield
    _reset_ephemeral_key_for_tests()


class _Receiver:
    def __init__(self) -> None:
        self.answer: tuple[int, bytes] = (200, b"")
        self.calls: list[tuple[str, dict, list]] = []

    def __call__(self, url, headers, payload):
        self.calls.append((url, dict(headers), payload))
        return self.answer


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    settings = {
        "enabled": True,
        "endpoint": "https://receiver.example.com/ingest",
        "instance_slug": "test-instance",
        "crm_account_id": "",
        "domain_accounts": {},
        "include_person": True,
        "batch_size": 200,
        "flush_interval_s": 300,
        "retention_days": 90,
    }
    receiver = _Receiver()
    monkeypatch.setattr("src.product_events.emit.enabled", lambda: True)
    monkeypatch.setattr("src.product_events.sink.settings", lambda: dict(settings))
    monkeypatch.setattr("src.product_events.sink.post_json", receiver)
    return SimpleNamespace(
        c=seeded_app_both["client"],
        admin=_auth(seeded_app_both["admin_token"]),
        analyst=_auth(seeded_app_both["analyst_token"]),
        analyst_token=seeded_app_both["analyst_token"],
        settings=settings,
        receiver=receiver,
    )


def _event_row(event_id: str) -> dict:
    return {
        "event_id": event_id,
        "occurred_at": datetime.now(UTC) - timedelta(hours=1),
        "instance": "test-instance",
        "person_id": "9a1f0c2b7d3e4f50",
        "email_domain": "example.com",
        "actor_kind": "person",
        "section": "chat",
        "event": "chat.answer_ended",
        "client_kind": "web",
        "duration_ms": 100,
        "ok": True,
        "attrs": {"outcome": "completed"},
        "schema_version": 1,
    }


class _Seeder:
    def __init__(self) -> None:
        self.count = 0

    def add_one(self) -> None:
        from src.repositories import product_events_repo

        repo = product_events_repo()
        self.count += 1
        event_id = f"seed{self.count:028d}"
        repo.append(_event_row(event_id))
        with repo.engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE product_events SET recorded_at = :t WHERE event_id = :id"),
                {"t": datetime.now(UTC) - timedelta(minutes=10), "id": event_id},
            )


@pytest.fixture
def seeded_rows(env) -> _Seeder:
    seeder = _Seeder()
    seeder.add_one()
    return seeder


def test_status_shape_and_vault_presence(env):
    r = env.c.get(f"{BASE}/status", headers=env.admin)
    assert r.status_code == 200, r.text
    assert set(r.json()) >= {
        "enabled",
        "endpoint_host",
        "auth_header_set",
        "endpoint_secret_set",
        "queued",
        "delivery",
        "counts_24h",
    }
    assert env.c.get(f"{BASE}/status", headers=env.analyst).status_code == 403
    assert env.c.get(f"{BASE}/auth-header", headers=env.admin).json() == {"has_value": False}
    assert env.c.put(f"{BASE}/auth-header", json={"value": ""}, headers=env.admin).status_code == 400
    assert env.c.put(f"{BASE}/auth-header", json={"value": "X-Token: abc"}, headers=env.admin).status_code == 204
    assert env.c.put(f"{BASE}/auth-header", json={"value": "no colon"}, headers=env.admin).status_code == 422
    assert env.c.get(f"{BASE}/auth-header", headers=env.admin).json() == {"has_value": True}
    assert env.c.delete(f"{BASE}/auth-header", headers=env.admin).status_code == 204
    assert env.c.get(f"{BASE}/auth-header", headers=env.admin).json() == {"has_value": False}
    rejected = env.c.put(f"{BASE}/endpoint-secret", json={"value": "a/b"}, headers=env.admin)
    assert rejected.status_code == 422
    assert rejected.json()["detail"] == {"error": "invalid_path_segment"}


def test_send_test_against_fake_receiver(env):
    env.receiver.answer = (200, b"")
    r = env.c.post(f"{BASE}/send-test", headers=env.admin)
    body = r.json()
    assert r.status_code == 200 and body["ok"] is True and body["status_code"] == 200
    _, headers, payload = env.receiver.calls[-1]
    assert headers["X-Agnes-Schema-Version"] == "1"
    assert payload[0]["event"] == "product.test" and payload[0]["actor_kind"] == "system"
    env.receiver.answer = (500, b"")
    assert env.c.post(f"{BASE}/send-test", headers=env.admin).json()["ok"] is False
    assert env.c.get(f"{BASE}/status", headers=env.admin).json()["last_error"]


def test_status_hides_endpoint_secret_and_shows_host(env):
    env.c.put(f"{BASE}/endpoint-secret", json={"value": "s3cr3t-value-01"}, headers=env.admin)
    s = env.c.get(f"{BASE}/status", headers=env.admin).json()
    assert s["endpoint_host"] == "receiver.example.com" and s["endpoint_secret_set"] is True
    assert "s3cr3t-value-01" not in json.dumps(s)
    env.c.post(f"{BASE}/send-test", headers=env.admin)
    assert env.receiver.calls[-1][0].endswith("/s3cr3t-value-01")


def test_export_applies_include_person(env, seeded_rows):
    env.settings["include_person"] = True
    rows = [json.loads(line) for line in env.c.get(f"{BASE}/export?format=ndjson", headers=env.admin).text.splitlines()]
    assert rows and rows[0]["person_id"]
    env.settings["include_person"] = False
    rows = [json.loads(line) for line in env.c.get(f"{BASE}/export?format=ndjson", headers=env.admin).text.splitlines()]
    assert rows and all(r["person_id"] is None and r["email_domain"] is None for r in rows)
    csv_lines = env.c.get(f"{BASE}/export?format=csv", headers=env.admin).text.splitlines()
    assert csv_lines[0] == ",".join(sink.WIRE_COLUMNS) and len(csv_lines) == 2


def test_backfill_accepts_then_conflicts(env):
    from src.repositories import product_events_repo

    first = env.c.post(f"{BASE}/backfill?since=2026-01-01T00:00:00Z", headers=env.admin)
    assert first.status_code == 422 and first.json()["detail"] == {"error": "not_live_yet"}
    product_events_repo().set_state(live_since=datetime(2026, 6, 1, tzinfo=UTC))
    accepted = env.c.post(f"{BASE}/backfill?since=2026-01-01T00:00:00Z", headers=env.admin)
    assert accepted.status_code == 202 and accepted.json()["job_id"]
    conflict = env.c.post(f"{BASE}/backfill?since=2026-01-01T00:00:00Z", headers=env.admin)
    assert conflict.status_code == 409 and conflict.json()["detail"] == {"error": "backfill_running"}
    late = env.c.post(f"{BASE}/backfill?since=2026-01-01T00:00:00Z&until=2026-07-01T00:00:00Z", headers=env.admin)
    assert late.status_code == 422 and late.json()["detail"]["error"] == "until_after_live_since"


def test_status_reports_stalled_without_worker(env, seeded_rows):
    env.settings["flush_interval_s"] = 60
    s = env.c.get(f"{BASE}/status", headers=env.admin).json()
    assert (s["delivery"], s["reason"]) == ("stalled", "no_worker")


def test_flush_drops_on_4xx_and_defers_on_5xx(env, seeded_rows):
    from src.repositories import product_events_repo

    env.receiver.answer = (400, b"")
    out = sink.flush(now=NOW)
    assert out["dropped"] >= 1 and product_events_repo().backlog()["count"] == 0
    seeded_rows.add_one()
    env.receiver.answer = (503, b"")
    out = sink.flush(now=NOW, rand=lambda: 0.0)
    assert out["deferred"] == 1 and out["status"] == "failed"
    for i in range(4):
        sink.flush(now=NOW + timedelta(hours=3 * (i + 1)), rand=lambda: 0.0)
    assert product_events_repo().state()["paused"] is True


def test_me_product_events_records_tool_call(env):
    from src.repositories import product_events_repo

    body = {
        "event": "tool.called",
        "tool_name": "catalog",
        "ok": True,
        "client_name": "claude-code",
        "client_version": "2.1.0",
        "error_type": "weird text",
        "duration_ms": 10_000_000,
        "occurred_at": "2020-01-01T00:00:00Z",
    }
    assert env.c.post("/api/me/product-events", json=body, headers=env.analyst).status_code == 204
    window = {"since": datetime.now(UTC) - timedelta(days=1), "until": datetime.now(UTC) + timedelta(days=1)}
    (row,) = list(product_events_repo().export_rows(**window))
    assert row["event"] == "tool.called" and row["client_name"] == "claude_code" and row["client_kind"] == "mcp"
    assert row["attrs"]["reported_by"] == "client" and row["error_type"] == "other" and row["duration_ms"] == 3_600_000
    remembered = client_names.lookup(client_names.credential_key_for_token(env.analyst_token))
    assert remembered["client_name"] == "claude_code" and remembered["client_version"] == "2.1.0"
    local = env.c.post(
        "/api/me/product-events", json={"event": "tool.called", "tool_name": "query_local"}, headers=env.analyst
    )
    assert local.status_code == 204
    unknown = env.c.post(
        "/api/me/product-events", json={"event": "tool.called", "tool_name": "not_a_tool"}, headers=env.analyst
    )
    assert unknown.status_code == 422 and unknown.json()["detail"] == {"error": "unknown_tool"}
    other = env.c.post(
        "/api/me/product-events", json={"event": "chat.message_sent", "tool_name": "catalog"}, headers=env.analyst
    )
    assert other.status_code == 422
    recorded = len(list(product_events_repo().export_rows(**window)))
    capture = env.c.post(
        "/api/me/product-events",
        json={"event": "tool.called", "tool_name": "remember_standing_instruction"},
        headers=env.analyst,
    )
    assert capture.status_code == 204
    assert len(list(product_events_repo().export_rows(**window))) == recorded


def test_refused_table_records_why_and_never_what_was_typed(env):
    from src.repositories import product_events_repo

    registered = env.c.post(
        "/api/admin/register-table",
        json={"name": "locked_data", "source_type": "keboola", "query_mode": "local"},
        headers=env.admin,
    )
    assert registered.status_code in (200, 201, 409)
    window = {"since": datetime.now(UTC) - timedelta(days=1), "until": datetime.now(UTC) + timedelta(days=1)}

    def denials() -> list[dict]:
        return [r for r in product_events_repo().export_rows(**window) if r["event"] == "data.access_denied"]

    assert env.c.get("/api/data/locked_data/check-access", headers=env.analyst).status_code == 403
    assert env.c.get("/api/data/typed_by_a_person/check-access", headers=env.analyst).status_code == 403
    queried = env.c.post("/api/query", json={"sql": "SELECT * FROM locked_data"}, headers=env.analyst)
    assert queried.status_code == 403
    rows = denials()
    registered_rows = {r["tool_name"]: r for r in rows if r["object_id"] is not None}
    (typed_row,) = [r for r in rows if r["object_id"] is None]
    registered_row = registered_rows["data.access_check"]
    assert registered_rows["query"]["attrs"]["denial_reason"] == "in_no_package"
    assert registered_row["object_id"] == "locked_data" and registered_row["ok"] is False
    assert registered_row["attrs"]["next_step"] == "ask_admin"
    assert typed_row["object_id"] is None and typed_row["attrs"]["next_step"] == "check_name"
    assert "typed_by_a_person" not in json.dumps(typed_row, default=str)


def test_creating_an_agent_records_one_agent_created_event(env):
    from src.repositories import product_events_repo

    created = env.c.post("/api/v1/agents", json={"name": "Counted"}, headers=env.analyst)
    assert created.status_code == 201, created.text
    window = {"since": datetime.now(UTC) - timedelta(days=1), "until": datetime.now(UTC) + timedelta(days=1)}
    rows = [r for r in product_events_repo().export_rows(**window) if r["event"] == "agent.created"]
    assert [r["object_id"] for r in rows] == [created.json()["id"]]
    assert rows[0]["section"] == "agents"


def test_me_home_events_records_views_and_opens_without_content(env):
    from src.repositories import product_events_repo

    window = {"since": datetime.now(UTC) - timedelta(days=1), "until": datetime.now(UTC) + timedelta(days=1)}

    def home_rows() -> list[dict]:
        return [r for r in product_events_repo().export_rows(**window) if r["event"].startswith("home.")]

    viewed = {"event": "home.viewed", "layout": "focus"}
    assert env.c.post("/api/me/home-events", json=viewed, headers=env.analyst).status_code == 204
    assert env.c.post("/api/me/home-events", json=viewed, headers=env.analyst).status_code == 204
    opened = {"event": "home.item_opened", "item": "needs_you", "kind": "finding"}
    assert env.c.post("/api/me/home-events", json=opened, headers=env.analyst).status_code == 204
    number = {"event": "home.item_opened", "item": "number", "kind": "metric"}
    assert env.c.post("/api/me/home-events", json=number, headers=env.analyst).status_code == 204
    rows = sorted(home_rows(), key=lambda r: r["occurred_at"])
    assert [(r["event"], r["section"], r["client_kind"], r["actor_kind"]) for r in rows] == [
        ("home.viewed", "home", "web", "person"),
        ("home.item_opened", "home", "web", "person"),
        ("home.item_opened", "home", "web", "person"),
    ]
    assert rows[0]["attrs"] == {"layout": "focus"}
    assert rows[1]["attrs"] == {"item": "needs_you", "kind": "finding"}
    assert rows[2]["attrs"] == {"item": "number", "kind": "metric"}
    assert all(r["object_id"] is None for r in rows)

    for bad in (
        {"event": "home.item_opened"},
        {"event": "home.item_opened", "item": "agent"},
        {"event": "home.item_opened", "item": "number", "kind": "Revenue for ana@example.com"},
        {"event": "home.item_opened", "item": "number", "kind": "acme_q4_churn"},
        {"event": "home.viewed", "layout": "grid"},
        {"event": "chat.message_sent"},
    ):
        assert env.c.post("/api/me/home-events", json=bad, headers=env.analyst).status_code == 422, bad
    assert len(home_rows()) == 3


def test_me_home_events_is_quiet_while_reporting_is_off(env, monkeypatch):
    from src.repositories import product_events_repo

    monkeypatch.setattr("src.product_events.emit.enabled", lambda: False)
    body = {"event": "home.viewed", "layout": "classic"}
    assert env.c.post("/api/me/home-events", json=body, headers=env.analyst).status_code == 204
    window = {"since": datetime.now(UTC) - timedelta(days=1), "until": datetime.now(UTC) + timedelta(days=1)}
    assert list(product_events_repo().export_rows(**window)) == []


def test_adoption_home_counts_people_opens_and_pins(env, monkeypatch):
    from src.product_events import emit

    def home(headers: dict, body: dict) -> None:
        assert env.c.post("/api/me/home-events", json=body, headers=headers).status_code == 204

    home(env.analyst, {"event": "home.viewed", "layout": "focus"})
    home(env.analyst, {"event": "home.item_opened", "item": "needs_you", "kind": "review"})
    home(env.analyst, {"event": "home.item_opened", "item": "needs_you", "kind": "review"})
    home(env.analyst, {"event": "home.item_opened", "item": "number", "kind": "artifact"})
    home(env.admin, {"event": "home.viewed", "layout": "classic"})
    emit.record(
        "home.item_opened",
        actor="ben@example.com",
        attrs={"item": "needs_you", "kind": "review"},
        source_ref=("open-test", str(datetime.now(UTC).timestamp())),
    )
    for change in ("added", "added", "removed"):
        emit.record(
            "home.pin_changed",
            actor="ana@example.com",
            attrs={"kind": "metric", "change": change},
            source_ref=("pin-test", change + str(datetime.now(UTC).timestamp())),
        )

    assert env.c.get("/api/admin/adoption/home", headers=env.analyst).status_code == 403
    body = env.c.get("/api/admin/adoption/home?window=7d", headers=env.admin).json()
    assert body["recording"] is True and body["available"] is True
    assert (body["people"], body["visits"], body["acted_people"], body["opens"]) == (2, 2, 1, 4)
    assert (body["pins_added"], body["pins_removed"]) == (2, 1)
    assert body["kinds"] == [
        {"item": "needs_you", "kind": "review", "opens": 3, "people": 2},
        {"item": "number", "kind": "artifact", "opens": 1, "people": 1},
    ]
    persons = {p["email"]: p for p in body["persons"]}
    analyst = next(p for email, p in persons.items() if email and "admin" not in email)
    assert (analyst["days"], analyst["visits"], analyst["opens"]) == (1, 1, 3)
    assert analyst["user_id"] and analyst["last_seen"]
    assert len(body["persons"]) == 3 and body["persons_truncated"] is False
    found = env.c.get("/api/admin/adoption/home?window=7d&q=" + analyst["email"].upper(), headers=env.admin).json()
    assert [p["email"] for p in found["persons"]] == [analyst["email"]] and found["opens"] == 4
    monkeypatch.setattr("app.api.admin_adoption._HOME_PERSONS_CAP", 1)
    capped = env.c.get("/api/admin/adoption/home?window=7d", headers=env.admin).json()
    assert len(capped["persons"]) == 1 and capped["persons_truncated"] is True
    below = next(p for p in body["persons"][1:] if p["email"])
    beyond = env.c.get("/api/admin/adoption/home?window=7d&q=" + below["email"], headers=env.admin).json()
    assert [p["email"] for p in beyond["persons"]] == [below["email"]] and beyond["persons_truncated"] is False
    assert env.c.get("/api/admin/adoption/home?q=" + "x" * 500, headers=env.admin).status_code == 200

    monkeypatch.setattr("src.product_events.emit.enabled", lambda: False)
    off = env.c.get("/api/admin/adoption/home", headers=env.admin).json()
    assert off["recording"] is False and off["opens"] == 4
