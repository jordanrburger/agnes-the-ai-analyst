from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa

from tests.db_pg.test_wallet_access_api import _access, _person, _rows, env

__all__ = ["env"]

_FIN = "/api/v1/wallet/finance/access"


def _sql(env, statement, **params):
    with env["engine"].begin() as conn:
        conn.execute(sa.text(statement), params)


def _add_generation(env, access_id, generation, payer, status):
    _sql(
        env,
        "INSERT INTO access_credentials (id, access_id, generation, payer_user_id, spent_by_user_id,"
        " idempotency_key, fingerprint, amount_atomic, status, operation_token, operation_expires_at,"
        " cleanup_after, failure_reason) VALUES (:id, :a, :g, :p, :p, :k, 'f', 1000000, :s, :t, :lease,"
        " :cleanup, :fr)",
        id=uuid.uuid4().hex,
        a=access_id,
        g=generation,
        p=payer,
        k=uuid.uuid4().hex,
        s=status,
        t=uuid.uuid4().hex,
        lease=datetime.now(UTC) + timedelta(minutes=5),
        cleanup=datetime.now(UTC) + timedelta(days=30),
        fr="purchase_refused" if status == "failed" else None,
    )


def _set_first_generation(env, access_id, payer, status="active"):
    _sql(
        env,
        "UPDATE access_credentials SET payer_user_id = :p, spent_by_user_id = :p, status = :s"
        " WHERE access_id = :a AND generation = 1",
        p=payer,
        s=status,
        a=access_id,
    )


def _entries(env, access_id, **params):
    listing = env["client"].get(_FIN, headers=env["admin"], params=params)
    assert listing.status_code == 200, listing.text
    return [a for a in listing.json()["accesses"] if a["access_id"] == access_id]


def _caller(user_id, *, agent_id=None):
    from app.api.mcp_policy import CallerAuthority
    from app.api.wallet_caller import WalletCaller

    return WalletCaller(
        user_id=user_id,
        agent_id=agent_id,
        spender_user_id=user_id,
        human=agent_id is None,
        session_id=None,
        turn_id=None,
        credential_kind="agent_session" if agent_id else "person_session",
        authority=CallerAuthority(user_id=user_id, agent_id=agent_id),
    )


def test_active_generation_payer_wins_over_a_newer_failed_generation(env):
    access = _access(funder="ua")
    _set_first_generation(env, access["id"], "ub")
    _add_generation(env, access["id"], 2, "ud", "failed")
    [entry] = _entries(env, access["id"])
    assert entry["funding_user_id"] == "ub"
    assert entry["funding_user_email"] == "ub@test.com"
    assert entry["manager_user_id"] == "ua"
    assert entry["manager_user_email"] == "ua@test.com"
    assert [(g["generation"], g["payer_user_id"], g["spent_by_user_id"]) for g in entry["generations"]] == [
        (1, "ub", "ub"),
        (2, "ud", "ud"),
    ]


def test_a_renewal_paid_by_someone_else_changes_the_current_payer_only(env):
    access = _access(funder="ua")
    _set_first_generation(env, access["id"], "ub", "superseded")
    _add_generation(env, access["id"], 2, "ud", "active")
    [entry] = _entries(env, access["id"])
    assert entry["funding_user_id"] == "ud"
    assert entry["funding_user_email"] == "ud@test.com"
    assert entry["manager_user_id"] == "ua"
    assert [g["payer_user_id"] for g in entry["generations"]] == ["ub", "ud"]


def test_latest_generation_payer_is_shown_when_nothing_is_active(env):
    access = _access(funder="ua")
    _set_first_generation(env, access["id"], "ub", "superseded")
    _add_generation(env, access["id"], 2, "ud", "failed")
    [entry] = _entries(env, access["id"])
    assert entry["funding_user_id"] == "ud"
    assert entry["manager_user_id"] == "ua"


def test_finance_filter_means_paid_for_any_generation(env):
    access = _access(funder="ua")
    _set_first_generation(env, access["id"], "ub", "superseded")
    _add_generation(env, access["id"], 2, "ud", "active")
    assert len(_entries(env, access["id"], funding_user_id="ub")) == 1
    assert len(_entries(env, access["id"], funding_user_id="ud")) == 1
    assert _entries(env, access["id"], funding_user_id="ua") == []


def test_access_view_separates_the_payer_from_the_manager(env):
    from src.wallet.access import access_view

    access = _access(funder="ua")
    _set_first_generation(env, access["id"], "ub")
    manager_view = access_view(access["id"], _caller("ua"))
    assert (manager_view.funding_user_id, manager_view.manager_user_id, manager_view.is_manager) == (
        "ub",
        "ua",
        True,
    )
    payer_view = access_view(access["id"], _caller("ub"))
    assert (payer_view.funding_user_id, payer_view.manager_user_id, payer_view.is_manager) == ("ub", "ua", False)


def test_every_access_has_a_generation_so_the_payer_is_never_null(env):
    access = _access(funder="ua")
    rows = _rows(
        env, "SELECT payer_user_id, spent_by_user_id FROM access_credentials WHERE access_id = :a", a=access["id"]
    )
    assert rows == [{"payer_user_id": "ua", "spent_by_user_id": "ua"}]


def test_is_manager_reads_the_manager_not_the_payer():
    from src.wallet.access_policy import is_manager

    access = {"buying_agent_id": "ag_x", "manager_user_id": "ua", "funding_user_id": "ub"}
    assert is_manager(access, _caller("ua", agent_id="ag_x")) is True
    assert is_manager(access, _caller("ub", agent_id="ag_x")) is False
    assert is_manager(access, _caller("ua", agent_id="ag_other")) is False
    assert is_manager(access, _caller("ua")) is True
    assert is_manager(access, _caller("ub")) is False


def test_a_shared_call_records_the_caller_never_the_payer(env):
    access = _access(funder="ua", groups=[env["g1"]])
    _set_first_generation(env, access["id"], "ud")
    response = env["client"].post(
        "/api/v1/wallet/access/tools/apify_search_actors/call",
        headers=_person("ub"),
        json={"arguments": {"keywords": "maps"}, "access_id": access["id"]},
    )
    assert response.status_code == 200, response.text
    rows = _rows(env, "SELECT caller_user_id, funding_user_id FROM access_usage WHERE access_id = :a", a=access["id"])
    assert rows == [{"caller_user_id": "ub", "funding_user_id": "ub"}]
    assert "ud" not in {value for row in rows for value in row.values()}
