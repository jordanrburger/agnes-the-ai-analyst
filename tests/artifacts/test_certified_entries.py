# ruff: noqa: F811
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.artifacts.errors import ArtifactError
from src.semantic import certified_query as binder
from tests.artifacts.test_live_data import _artifact
from tests.metric_governance_helpers import enable_metric_governance
from tests.artifacts.test_verified_numbers import (  # noqa: F401
    Emails,
    FakeAccess,
    FakeAudience,
    FakeCache,
    FakeResult,
    FakeRunner,
    FakeUsers,
    access,
    audience,
    cache,
    catalog,
    limits,
    live,
    repos,
    runner,
    store,
    svc,
    sync_states,
)

SLUG = "big_values"
SQL = "SELECT SUM(amount) AS total FROM subs WHERE amount > $n"
PARAMETERS = [{"name": "n", "type": "int", "min": 0}]
ENTRY = {"name": "big", "certified_query": SLUG, "params": {"n": 3}}


@pytest.fixture
def certified(pg_engine, repos, catalog, sync_states, monkeypatch):
    enable_metric_governance(monkeypatch)
    from src.repositories.certified_queries_pg import CertifiedQueriesPgRepository

    repo = CertifiedQueriesPgRepository(pg_engine)
    monkeypatch.setattr("src.repositories.certified_queries_repo", lambda: repo, raising=False)
    monkeypatch.setattr("src.repositories.users_repo", lambda: Emails(), raising=False)
    specs = binder.normalize_parameters(PARAMETERS)
    parsed = binder.parse_template(SQL)
    snapshot = binder.definition_snapshot(parsed.canonical_sql(), specs, None)
    query = repo.create(
        slug=SLUG,
        title="Big values",
        question="What is the total above a threshold?",
        sql=SQL,
        parameters=PARAMETERS,
        inputs=[],
        metric_id=None,
        definition=snapshot,
        definition_hash=binder.hash_snapshot(snapshot),
        canon_version=binder.CANON_VERSION,
        created_by="u1",
    )

    def certify(owner: str = "svc") -> dict:
        repo.set_owner(query["id"], owner)
        return repo.certify(
            query_id=query["id"],
            expected_definition_hash=query["definition_hash"],
            owner_user_id=owner,
            reference_params={"n": 1},
            expected_result={"columns": ["total"], "rows": [[1]]},
            tolerance={},
            certified_by="u1",
            admin_override=False,
        )

    def check(certification: dict, status: str = "ok", age: timedelta = timedelta()) -> None:
        with pg_engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO certified_query_checks (certification_id, last_check_at, status) "
                    "VALUES (:id, :at, :status) ON CONFLICT (certification_id) "
                    "DO UPDATE SET last_check_at = :at, status = :status"
                ),
                {"id": certification["id"], "at": datetime.now(UTC) - age, "status": status},
            )

    return {"repo": repo, "query": query, "certify": certify, "check": check}


def _verification(svc, repos, live):
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    live.refresh_shared(pub, actor_user_id="u1")
    return live.snapshot(pub, "big")


def test_publish_refuses_a_query_with_no_current_certification(svc, repos, certified):
    with pytest.raises(ArtifactError) as raised:
        _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    assert raised.value.code == "certified_query_not_certified"
    assert raised.value.status == 422


def test_publish_pins_the_certification_and_usage_follows_the_head(svc, repos, certified, store, pg_engine):
    certification = certified["certify"]()
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    version = repos["pub"].get_version(pub["id"], 1)
    stored = json.loads(store.objects[version["queries_key"]])["queries"][0]
    assert stored["certified_query"] == SLUG
    assert stored["params"] == {"n": 3}
    assert stored["pin"]["certification_id"] == certification["id"]
    assert stored["pin"]["definition_hash"] == certification["definition_hash"]
    with pg_engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT query_name, certified_query_id, certification_id FROM artifact_certified_query_usage")
        ).all()
    assert rows == [("big", certified["query"]["id"], certification["id"])]
    repos["pub"].update_settings(pub["id"], status="trashed")
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM artifact_certified_query_usage")).scalar() == 0


def test_a_healthy_check_under_the_reference_identity_verifies(svc, repos, certified, live):
    certified["check"](certified["certify"]())
    snapshot = _verification(svc, repos, live)
    verification = snapshot["verification"]
    assert (verification["status"], verification["reason"]) == ("verified", None)
    assert verification["kind"] == "certified_query"
    assert verification["certified_query_slug"] == SLUG
    assert verification["certified_query_title"] == "Big values"
    assert verification["check_health"] == "healthy"
    assert verification["last_check_at"]


def test_a_different_data_identity_no_longer_fails_verification(svc, repos, certified, live):
    certified["check"](certified["certify"](owner="u2"))
    verification = _verification(svc, repos, live)["verification"]
    assert (verification["status"], verification["reason"]) == ("verified", None)


def test_a_missing_check_is_unverified_and_a_failing_or_overdue_one_lapses(svc, repos, certified, live):
    certification = certified["certify"]()
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    live.refresh_shared(pub, actor_user_id="u1")

    def verdict():
        verification = live.snapshot(pub, "big")["verification"]
        return verification["status"], verification["reason"]

    assert verdict() == ("unverified", "check_missing")
    certified["check"](certification, status="mismatch")
    assert verdict() == ("lapsed", "check_mismatch")
    certified["check"](certification, status="ok", age=timedelta(hours=30))
    assert verdict() == ("lapsed", "check_overdue")


def test_switch_off_refuses_publishing_and_serves_existing_entries_unverified(svc, repos, certified, live, monkeypatch):
    certified["check"](certified["certify"]())
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    live.refresh_shared(pub, actor_user_id="u1")
    monkeypatch.setattr("app.instance_config.get_metric_governance_enabled", lambda: False)
    verification = live.snapshot(pub, "big")["verification"]
    assert (verification["status"], verification["reason"]) == ("unverified", "feature_disabled")
    with pytest.raises(ArtifactError) as raised:
        _artifact(svc, repos, mode="shared", queries=[dict(ENTRY, name="other")])
    assert raised.value.code == "feature_disabled"


def test_a_moved_check_time_shows_the_catch_up_sweep_as_due_now(svc, repos, certified, tmp_path, monkeypatch):
    import yaml

    from app.instance_config import reset_cache
    from src.semantic.certified_query_checks import next_scheduled_sweep

    certified["certify"]()
    _artifact(svc, repos, mode="shared", queries=[dict(ENTRY)])
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "instance.yaml").write_text(yaml.safe_dump({"certified_queries": {"check_time": "04:15"}}))
    (state / "scheduler_last_run.json").write_text(
        json.dumps({"certified-queries-check": "2026-10-12T02:30:00+00:00"})
    )
    reset_cache()

    now = datetime(2026, 10, 12, 10, 0, tzinfo=UTC)
    assert next_scheduled_sweep(certified["query"]["id"], now) == now


def test_auto_refresh_covers_a_certified_entry_only_with_the_switch_on_and_a_healthy_certification(
    svc, repos, certified, live, sync_states, monkeypatch
):
    certification = certified["certify"]()
    certified["check"](certification)
    sql_entry = {"name": "raw_orders", "sql": "SELECT 1 AS n FROM orders", "description": None}
    pub = _artifact(svc, repos, mode="shared", queries=[dict(ENTRY), sql_entry])

    assert live.auto_refresh_candidates(pub) == []

    certified["repo"].set_refresh_on_open(certified["query"]["id"], True)
    assert live.auto_refresh_candidates(pub) == ["big"]
    due = {q["name"]: q["auto_refresh_due"] for q in live.manifest_for(pub, viewer={"id": "u1"})["queries"]}
    assert due == {"big": True, "raw_orders": False}

    out = live.refresh_shared(pub, actor_user_id="u1", only=["big", "raw_orders"], auto=True)
    assert out["refreshed"] is True
    assert repos["data"].get(pub["id"], "big")["refreshed_at"] is not None
    assert repos["data"].get(pub["id"], "raw_orders") is None
    assert live.auto_refresh_candidates(pub) == []

    monkeypatch.setattr(live, "_interval", lambda artifact: 0)
    assert live.auto_refresh_candidates(pub) == []
    sync_states.states["subs_tbl"]["last_sync"] = datetime.now(UTC)
    assert live.auto_refresh_candidates(pub) == ["big"]

    certified["check"](certification, age=timedelta(hours=30))
    assert live.auto_refresh_candidates(pub) == []

    certified["check"](certification)
    assert live.auto_refresh_candidates(pub) == ["big"]
    certified["repo"].revoke_active(certified["query"]["id"], "u1", "wrong")
    assert live.auto_refresh_candidates(pub) == []


def test_a_certified_entry_over_two_tables_is_due_when_only_the_second_resyncs(catalog, sync_states, tmp_path):
    import os
    import time

    from src.artifacts import certified_entries
    from src.artifacts.queries import Query

    parquet = tmp_path / "extracts" / "local" / "data" / "orders.parquet"
    parquet.write_bytes(b"PAR1")
    os.utime(parquet, (time.time() - 3600, time.time() - 3600))
    catalog.rows.append({"id": "orders_tbl", "name": "orders", "query_mode": "local"})
    first = datetime.now(UTC) - timedelta(minutes=5)
    sync_states.states["subs_tbl"]["last_sync"] = first
    sync_states.states["orders_tbl"] = {"hash": "h2", "last_sync": first, "key_kind": "id"}
    query = Query(
        name="big",
        sql="",
        description=None,
        max_rows=None,
        certified={"slug": SLUG, "params": {}},
        pin={"tables": ["subs_tbl", "orders_tbl"]},
    )
    stored = {
        "evidence": {
            "kind": "certified_query",
            "dependencies": [
                {"table_id": "subs_tbl", "as_of": first.isoformat()},
                {"table_id": "orders_tbl", "as_of": first.isoformat()},
            ],
        }
    }
    now = datetime.now(UTC)

    assert certified_entries._source_is_newer_than_result(query, now, stored, catalog.rows) is False
    sync_states.states["orders_tbl"]["last_sync"] = first + timedelta(minutes=2)
    assert certified_entries._source_is_newer_than_result(query, now, stored, catalog.rows) is True
    catalog.rows[1]["query_mode"] = "remote"
    assert certified_entries._source_is_newer_than_result(query, now, stored, catalog.rows) is False
