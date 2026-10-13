from __future__ import annotations

import time

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg_only


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def held_lease(seeded_app_both, state_backend, monkeypatch):
    if state_backend != "pg":
        pytest.skip("the BigQuery enforcement lease is a Postgres advisory lock")
    import src.db_pg as db_pg

    monkeypatch.setattr(db_pg, "_BIGQUERY_ENFORCEMENT_LEASE_WAIT_SECONDS", 0.3)
    key = db_pg._BIGQUERY_ENFORCEMENT_LEASE_ID
    with db_pg.get_engine().connect() as holder:
        holder.execute(sa.text("SELECT pg_advisory_lock(:key)"), {"key": key})
        holder.commit()
        try:
            yield seeded_app_both
        finally:
            holder.execute(sa.text("SELECT pg_advisory_unlock(:key)"), {"key": key})
            holder.commit()


def test_the_lease_gives_up_after_its_deadline(held_lease):
    import src.db_pg as db_pg

    started = time.monotonic()
    with pytest.raises(db_pg.BigQueryEnforcementLeaseBusy), db_pg.bigquery_enforcement_lease():
        pass
    assert time.monotonic() - started < 5


def test_a_connection_write_during_another_change_is_a_retryable_conflict(held_lease):
    from src.repositories import source_connections_repo

    source_connections_repo().create(
        id="bq-default",
        name="bq-default",
        source_type="bigquery",
        config={"project": "my-test-project", "enforcement_mode": "service"},
        token_env=None,
        is_default=True,
        created_by="admin1",
    )
    started = time.monotonic()

    r = held_lease["client"].put(
        "/api/admin/source-connections/bq-default",
        json={"config": {"project": "other-project", "enforcement_mode": "service"}, "confirm_connection_change": True},
        headers=_auth(held_lease["admin_token"]),
    )

    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "enforcement_change_in_progress"
    assert time.monotonic() - started < 10
    assert source_connections_repo().get("bq-default")["config"]["project"] == "my-test-project"
