from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.semantic import certified_query_checks as checks
from tests.db_pg import test_certified_queries_api as api_tests
from tests.db_pg.test_certified_queries_api import _certify, _create, _h

cq_env = api_tests.cq_env

NOW = datetime(2026, 10, 10, 12, 0, tzinfo=UTC)
QUERY = {"definition_hash": "h1", "owner_user_id": "u1"}
CERT = {"id": "c1", "definition_hash": "h1", "reference_owner_user_id": "u1", "revoked_at": None}


def _check(status, age_hours=1):
    return {"status": status, "last_check_at": NOW - timedelta(hours=age_hours)}


@pytest.mark.parametrize(
    "query,cert,check,superseded,expected",
    [
        (QUERY, CERT, _check("ok"), False, ("healthy", None)),
        (QUERY, CERT, None, False, ("missing", None)),
        (QUERY, CERT, _check("ok", 27), False, ("lapsed", "overdue")),
        (QUERY, CERT, _check("ok", 25), False, ("healthy", None)),
        (QUERY, CERT, _check("mismatch", 1), False, ("lapsed", "mismatch")),
        (QUERY, CERT, _check("error", 1), False, ("lapsed", "error")),
        (QUERY, {**CERT, "revoked_at": NOW}, _check("ok"), False, ("lapsed", "revoked")),
        (None, CERT, _check("ok"), False, ("lapsed", "revoked")),
        ({**QUERY, "definition_hash": "h2"}, CERT, _check("ok"), False, ("lapsed", "stale")),
        ({**QUERY, "owner_user_id": "u2"}, CERT, _check("ok"), False, ("lapsed", "stale")),
        (QUERY, CERT, _check("ok"), True, ("lapsed", "stale")),
    ],
)
def test_health_states(query, cert, check, superseded, expected):
    health = checks.evaluate_health(query, cert, check, NOW, superseded=superseded)
    assert (health.state, health.reason) == expected


def _owned_certified(client, admin_token):
    query = _create(client, admin_token).json()
    client.put(
        f"/api/admin/certified-query-owners/{query['id']}", json={"owner": "admin@test.com"}, headers=_h(admin_token)
    )
    assert _certify(client, admin_token, query).status_code == 200
    from src.repositories import certified_queries_repo

    repo = certified_queries_repo()
    return query, repo, repo.newest_active_certifications([query["id"]])[query["id"]]["id"]


def test_older_job_cannot_overwrite_a_newer_outcome(cq_env):
    client, admin_token, _ = cq_env
    _, repo, cert_id = _owned_certified(client, admin_token)
    t1 = NOW
    t0 = NOW - timedelta(minutes=5)

    assert repo.record_check(cert_id, t1, "mismatch", {"kind": "cells"})["recorded"] is True
    late = repo.record_check(cert_id, t0, "ok", None)
    assert late == {"recorded": False, "reason": "superseded", "previous_status": "mismatch"}
    assert repo.get_check(cert_id)["status"] == "mismatch"


def test_a_check_for_a_replaced_certification_is_not_recorded(cq_env):
    client, admin_token, _ = cq_env
    query, repo, cert_id = _owned_certified(client, admin_token)
    assert _certify(client, admin_token, query).status_code == 200

    outcome = repo.record_check(cert_id, NOW, "ok", None)
    assert outcome["recorded"] is False and outcome["reason"] == "not_current"
    assert repo.get_check(cert_id) is None


def test_mismatch_lapses_the_health_and_notifies_once(cq_env, monkeypatch, pg_engine):
    client, admin_token, _ = cq_env
    query, repo, cert_id = _owned_certified(client, admin_token)
    sent = []
    monkeypatch.setattr(
        "app.notifications.publish_notification", lambda user, payload, **kw: sent.append((user, payload))
    )

    assert checks.run_check(cert_id, NOW)["status"] == "ok"
    assert checks.certification_health(cert_id, NOW).state == "healthy"
    assert sent == []

    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE certified_query_certifications SET expected_result = CAST(:r AS JSONB) WHERE id = :id"),
            {"r": '{"columns": ["x"], "rows": [[5], [8]]}', "id": cert_id},
        )
    assert checks.run_check(cert_id, NOW + timedelta(hours=24))["status"] == "mismatch"
    assert checks.run_check(cert_id, NOW + timedelta(hours=48))["status"] == "mismatch"

    health = checks.certification_health(cert_id, NOW + timedelta(hours=48))
    assert (health.state, health.reason) == ("lapsed", "mismatch")
    assert len(sent) == 1
    assert sent[0][0] == repo.get(query["id"])["owner_user_id"]
    assert "data" not in str(repo.get_check(cert_id)["detail"])
