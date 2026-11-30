from __future__ import annotations

import asyncio
import csv
import io
from dataclasses import replace
from datetime import timedelta

import httpx2
import pytest

from tests.db_pg.test_wallet_access_api import (
    _access,
    _agent_pat,
    _audit,
    _buy_body,
    _person,
    _rows,
    _standing,
    env,
)
from tests.db_pg.test_wallet_access_purchase_pg import TOKEN
from tests.db_pg.test_wallet_access_renewal_pg import ScriptedApify

__all__ = ["env"]

_FIN = "/api/v1/wallet/finance/access"


def _apify(monkeypatch, fake) -> None:
    monkeypatch.setattr("src.wallet.access_network._default_inner", lambda: httpx2.ASGITransport(app=fake))


def _call(env, headers, access_id=None, keywords="maps"):
    body = {"arguments": {"keywords": keywords}}
    if access_id:
        body["access_id"] = access_id
    return env["client"].post("/api/v1/wallet/access/tools/apify_search_actors/call", headers=headers, json=body)


def _entry(listing, access_id):
    return next(a for a in listing.json()["accesses"] if a["access_id"] == access_id)


def _grant_wallet(user_id: str, item: str = "default") -> None:
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name=f"finance-{item}-{user_id}")["id"]
    user_group_members_repo().add_member(user_id, group, source="admin")
    resource_grants_repo().create(group, "wallet", item, assigned_by="test")


def test_finance_list_shows_usage_and_balance_status(env):
    shared = _access(groups=[env["g1"]])
    other = _access(agent="ag_b", funder="ud")
    assert _call(env, _person("ub")).status_code == 200
    listing = env["client"].get(_FIN, headers=env["admin"])
    assert listing.status_code == 200, listing.text
    assert {a["access_id"] for a in listing.json()["accesses"]} == {shared["id"], other["id"]}
    entry = _entry(listing, shared["id"])
    assert entry["usage"]["total"] == 1 and entry["usage"]["ok"] == 1
    assert entry["balance_status"] == "unknown" and entry["balance_usd"] is None
    assert entry["status"] == "active" and entry["reprovisionable"] is False
    assert [(g["generation"], g["status"], g["outcome"]) for g in entry["generations"]] == [(1, "active", "active")]
    assert entry["sharing"] == {"everyone": False, "group_ids": [env["g1"]], "locked": False}
    assert _entry(listing, other["id"])["usage"]["total"] == 0
    filtered = env["client"].get(_FIN, headers=env["admin"], params={"funding_user_id": "ud"})
    assert [a["access_id"] for a in filtered.json()["accesses"]] == [other["id"]]
    assert env["client"].get(_FIN, headers=env["admin"], params={"status": "revoked"}).json()["accesses"] == []
    bad = env["client"].get(_FIN, headers=env["admin"], params={"adapter": "nope"})
    assert bad.status_code == 422 and bad.json()["error"] == "access_adapter_unknown"
    assert TOKEN not in listing.text
    assert _audit(env, "wallet.access.finance.read")


def test_finance_list_is_paginated(env):
    ids = [_access()["id"] for _ in range(3)]
    first = env["client"].get(_FIN, headers=env["admin"], params={"limit": 2}).json()
    assert len(first["accesses"]) == 2 and first["next_offset"] == 2
    rest = env["client"].get(_FIN, headers=env["admin"], params={"limit": 2, "offset": 2}).json()
    assert rest["next_offset"] is None
    seen = [a["access_id"] for a in first["accesses"] + rest["accesses"]]
    assert sorted(seen) == sorted(ids) and seen[0] == ids[-1]


def test_usage_csv_group_overlap_note(env):
    from src.repositories import user_group_members_repo, user_groups_repo

    g3 = user_groups_repo().create(name="g3")["id"]
    for uid in ("ua", "ub"):
        user_group_members_repo().add_member(uid, g3, source="admin")
    shared = _access(groups=[env["g1"], g3])
    assert _call(env, _person("ub")).status_code == 200
    by_group = env["client"].get(f"{_FIN}/usage", headers=env["admin"], params={"group_by": "group"})
    assert by_group.status_code == 200, by_group.text
    body = by_group.json()
    assert body["access_id"] is None and body["group_by"] == "group"
    assert sorted((row["key"], row["total"]) for row in body["rows"]) == sorted([(env["g1"], 1), (g3, 1)])
    assert "overlap" in body["note"]
    by_access = env["client"].get(f"{_FIN}/usage", headers=env["admin"], params={"group_by": "access"}).json()
    assert [(row["key"], row["ok"]) for row in by_access["rows"]] == [(shared["id"], 1)]
    assert by_access["note"] is None
    exported = env["client"].get(f"{_FIN}/usage", headers=env["admin"], params={"group_by": "group", "format": "csv"})
    assert exported.status_code == 200 and exported.headers["content-type"].startswith("text/csv")
    lines = list(csv.reader(io.StringIO(exported.text)))
    assert lines[0][0] == "note" and "overlap" in lines[0][1]
    assert lines[1][:3] == ["key", "total", "started"]
    assert sorted(line[0] for line in lines[2:]) == sorted([env["g1"], g3])
    plain = env["client"].get(f"{_FIN}/usage", headers=env["admin"], params={"group_by": "tool", "format": "csv"})
    assert next(csv.reader(io.StringIO(plain.text)))[0] == "key"
    later = env["client"].get(f"{_FIN}/usage", headers=env["admin"], params={"until": "2000-01-01T00:00:00Z"})
    assert later.json()["rows"] == []


def test_revoke_stops_next_call_and_is_sticky(env):
    from src.repositories import mcp_sources_repo

    shared = _access(groups=[env["g1"]])
    url = f"{_FIN}/{shared['id']}/revocation"
    missing = env["client"].put(url, headers=env["admin"], json={"reason": ""})
    assert missing.status_code == 422
    r = env["client"].put(url, headers=env["admin"], json={"reason": "left the company"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "revoked"
    assert mcp_sources_repo().get(shared["mcp_source_id"])["enabled"] is False
    denied = _call(env, _person("ub"))
    assert denied.status_code in (403, 404)
    owner = _call(env, _person("ua"), access_id=shared["id"])
    assert owner.status_code == 403 and owner.json()["error"] == "access_revoked"
    again = env["client"].put(url, headers=env["admin"], json={"reason": "again"})
    assert again.status_code == 200 and again.json()["status"] == "revoked"
    share = env["client"].put(
        f"/api/v1/wallet/access/{shared['id']}/sharing", headers=_agent_pat(), json={"sharing": ["everyone"]}
    )
    assert share.status_code == 403 and share.json()["error"] == "access_revoked"
    audit = _audit(env, "wallet.access.revoke")
    controls = [row for row in audit if "before" in row["params"]]
    assert len(controls) == 2 and all(row["user_id"] for row in controls)
    first, second = sorted((row["params"] for row in controls), key=lambda p: p["reason"] != "left the company")
    assert first["before"]["status"] != "revoked" and first["after"]["status"] == "revoked"
    assert first["after"]["revoked_reason"] == "left the company" and first["reason"] == "left the company"
    assert second["before"] == second["after"] and second["reason"] == "again"
    assert all(row["resource"] == f"purchased_access:{shared['id']}" for row in controls)
    assert env["client"].put(f"{_FIN}/nope/revocation", headers=env["admin"], json={"reason": "x"}).status_code == 404


def test_narrow_is_atomic_with_lock(env):
    access = _access(everyone=True, groups=[env["g1"]])
    url = f"{_FIN}/{access['id']}/sharing"
    r = env["client"].put(url, headers=env["admin"], json={"sharing": [f"group:{env['g1']}"], "reason": "too wide"})
    assert r.status_code == 200, r.text
    assert r.json()["sharing"] == {"everyone": False, "group_ids": [env["g1"]], "locked": True}
    widen = env["client"].put(
        f"/api/v1/wallet/access/{access['id']}/sharing", headers=_agent_pat(), json={"sharing": ["everyone"]}
    )
    assert widen.status_code == 403 and widen.json()["error"] == "sharing_locked"
    unlock = env["client"].delete(
        f"{_FIN}/{access['id']}/sharing-lock", headers=env["admin"], params={"reason": "reviewed"}
    )
    assert unlock.status_code == 204, unlock.text
    widened = env["client"].put(
        f"/api/v1/wallet/access/{access['id']}/sharing", headers=_agent_pat(), json={"sharing": ["everyone"]}
    )
    assert widened.status_code == 200, widened.text
    narrowed = _audit(env, "wallet.access.narrow")
    assert [row["resource"] for row in narrowed] == [f"purchased_access:{access['id']}"]
    params = narrowed[0]["params"]
    assert params["reason"] == "too wide"
    assert params["before"]["share_everyone"] is True and params["before"]["sharing_locked_by"] is None
    assert params["after"]["share_everyone"] is False and params["after"]["group_ids"] == [env["g1"]]
    assert params["after"]["sharing_locked_by"]
    unlocked = _audit(env, "wallet.access.unlock")
    assert [row["params"]["reason"] for row in unlocked] == ["reviewed"]
    assert (
        unlocked[0]["params"]["before"]["sharing_locked_by"]
        and unlocked[0]["params"]["after"]["sharing_locked_by"] is None
    )
    bad = env["client"].put(url, headers=env["admin"], json={"sharing": ["nobody"], "reason": "x"})
    assert bad.status_code == 422 and bad.json()["error"] == "invalid_sharing"
    gone = env["client"].delete(f"{_FIN}/nope/sharing-lock", headers=env["admin"], params={"reason": "x"})
    assert gone.status_code == 404


def test_finance_cannot_widen(env):
    access = _access()
    r = env["client"].put(
        f"{_FIN}/{access['id']}/sharing", headers=env["admin"], json={"sharing": ["everyone"], "reason": "x"}
    )
    assert r.status_code == 403 and r.json()["error"] == "finance_can_only_narrow"
    listing = env["client"].get(_FIN, headers=env["admin"])
    assert _entry(listing, access["id"])["sharing"] == {"everyone": False, "group_ids": [], "locked": False}


def test_provisioning_route_reprovisions(env, monkeypatch):
    _standing()
    _apify(monkeypatch, ScriptedApify(token=TOKEN, missing_tool=True))
    bought = env["client"].post("/api/v1/wallet/access", headers=_agent_pat(), json=_buy_body())
    assert bought.status_code == 201, bought.text
    access_id = bought.json()["access_id"]
    assert bought.json()["status"] == "provisioning_failed"
    entry = _entry(env["client"].get(_FIN, headers=env["admin"]), access_id)
    assert entry["reprovisionable"] is True
    assert entry["generations"][0]["outcome"] == "failed_paid"
    assert entry["generations"][0]["failure_reason"] == "validation_failed"
    _apify(monkeypatch, ScriptedApify(token=TOKEN))
    fixed = env["client"].post(
        f"{_FIN}/{access_id}/provisioning", headers=env["admin"], json={"reason": "merchant fixed"}
    )
    assert fixed.status_code == 200, fixed.text
    assert fixed.json()["status"] == "active"
    again = env["client"].post(
        f"{_FIN}/{access_id}/provisioning", headers=env["admin"], json={"reason": "merchant fixed"}
    )
    assert again.status_code == 409 and again.json()["error"] == "nothing_to_reprovision"
    assert env["signer"].calls == 1
    reprovisions = _audit(env, "wallet.access.reprovision")
    claimed = [row["params"] for row in reprovisions if "before" in row["params"]]
    assert claimed[0]["reason"] == "merchant fixed"
    assert claimed[0]["before"]["credential_status"] == "failed"
    assert claimed[0]["after"]["credential_status"] == "pending"
    assert [row["params"].get("refusal") for row in reprovisions if "before" not in row["params"]] == [
        None,
        "nothing_to_reprovision",
    ]
    assert (
        env["client"].post(f"{_FIN}/nope/provisioning", headers=env["admin"], json={"reason": "x"}).status_code == 404
    )


def test_provisioning_route_reports_a_failed_retry(env, monkeypatch):
    _standing()
    _apify(monkeypatch, ScriptedApify(token=TOKEN, missing_tool=True))
    bought = env["client"].post("/api/v1/wallet/access", headers=_agent_pat(), json=_buy_body())
    access_id = bought.json()["access_id"]
    retried = env["client"].post(
        f"{_FIN}/{access_id}/provisioning", headers=env["admin"], json={"reason": "merchant fixed"}
    )
    assert retried.status_code == 503, retried.text
    assert retried.json()["error"] == "reprovision_failed"
    assert "validation_failed" in retried.json()["detail"]
    audits = [row for row in _audit(env, "wallet.access.reprovision") if "before" not in row["params"]]
    assert [(row["params"].get("refusal"), row["params"].get("reason")) for row in audits] == [
        ("reprovision_failed", "validation_failed")
    ]
    entry = _entry(env["client"].get(_FIN, headers=env["admin"]), access_id)
    assert entry["status"] == "provisioning_failed" and entry["reprovisionable"] is True
    assert env["signer"].calls == 1


def test_failed_renewal_on_active_access_is_reprovisionable(env, monkeypatch):
    _standing()
    first = env["client"].post("/api/v1/wallet/access", headers=_agent_pat(), json=_buy_body())
    access_id = first.json()["access_id"]
    _apify(monkeypatch, ScriptedApify(token=TOKEN, missing_tool=True))
    renewal = env["client"].post(
        "/api/v1/wallet/access", headers=_agent_pat(), json=_buy_body(amount_usd="2", renew_access_id=access_id)
    )
    assert renewal.status_code == 201, renewal.text
    entry = _entry(env["client"].get(_FIN, headers=env["admin"]), access_id)
    assert entry["status"] == "active" and entry["reprovisionable"] is True
    assert [(g["generation"], g["outcome"]) for g in entry["generations"]] == [(1, "active"), (2, "failed_paid")]


def test_paid_generation_that_lost_activation_is_labelled(env, monkeypatch):
    from src.repositories import wallet_access_repo
    from src.wallet.access_provision import provision

    _standing()
    _apify(monkeypatch, ScriptedApify(token=TOKEN, missing_tool=True))
    access_id = env["client"].post("/api/v1/wallet/access", headers=_agent_pat(), json=_buy_body()).json()["access_id"]
    _apify(monkeypatch, ScriptedApify(token=TOKEN))
    renewal = env["client"].post(
        "/api/v1/wallet/access", headers=_agent_pat(), json=_buy_body(amount_usd="2", renew_access_id=access_id)
    )
    assert renewal.status_code == 201, renewal.text
    repo = wallet_access_repo()
    gen1 = repo.credentials(access_id)[0]
    token = repo.claim_operation(gen1["id"], from_statuses={"failed"})
    inner = httpx2.ASGITransport(app=ScriptedApify(token=TOKEN))
    asyncio.run(provision(gen1["id"], token, inner=inner))
    entry = _entry(env["client"].get(_FIN, headers=env["admin"]), access_id)
    gens = {g["generation"]: g for g in entry["generations"]}
    assert gens[1]["outcome"] == "paid_lost_activation" and gens[1]["paid"] is True
    assert gens[1]["failure_reason"] == "operation_lost"
    assert gens[2]["outcome"] == "active"
    assert entry["reprovisionable"] is False


def test_failed_unpaid_access_shows_failed_status(env):
    from src.repositories import wallet_access_repo

    repo = wallet_access_repo()
    cred, _ = repo.open_operation(
        adapter="apify",
        buying_agent_id="ag_x",
        manager_user_id="ua",
        idempotency_key="k-unpaid",
        fingerprint="f",
        amount_atomic=1_000_000,
        share_everyone=False,
        group_ids=[],
        renew_access_id=None,
        lease_s=120,
        lifetime=timedelta(days=14),
    )
    assert repo.fail_credential(cred["id"], cred["operation_token"], "purchase_refused")
    entry = _entry(env["client"].get(_FIN, headers=env["admin"]), cred["access_id"])
    assert entry["status"] == "failed" and entry["reprovisionable"] is False
    assert entry["generations"][0]["outcome"] == "failed_unpaid" and entry["generations"][0]["paid"] is False
    r = env["client"].post(f"{_FIN}/{cred['access_id']}/provisioning", headers=env["admin"], json={"reason": "x"})
    assert r.status_code == 409 and r.json()["error"] == "nothing_to_reprovision"


def test_test_calls_go_through_executor(env):
    other = _access(agent="ag_b", funder="ud")
    url = f"{_FIN}/{other['id']}/test-calls"
    r = env["client"].post(
        url, headers=env["admin"], json={"tool": "apify_search_actors", "arguments": {"keywords": "x"}}
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["ok"] is True and out["access_id"] == other["id"] and TOKEN not in r.text
    row = _rows(
        env,
        "SELECT credential_kind, caller_user_id, agent_id, authorization_basis, outcome FROM access_usage WHERE id = :i",
        i=out["usage_id"],
    )[0]
    assert row["credential_kind"] == "admin_test" and row["caller_user_id"] == "admin1"
    assert row["agent_id"] is None and row["outcome"] == "ok"
    assert row["authorization_basis"]["kind"] == "finance"
    unknown = env["client"].post(url, headers=env["admin"], json={"tool": "nope", "arguments": {}})
    assert unknown.status_code == 404 and unknown.json()["error"] == "access_tool_unknown"
    invalid = env["client"].post(url, headers=env["admin"], json={"tool": "apify_search_actors", "arguments": {"x": 1}})
    assert invalid.status_code == 422
    env["client"].put(f"{_FIN}/{other['id']}/revocation", headers=env["admin"], json={"reason": "r"})
    revoked = env["client"].post(
        url, headers=env["admin"], json={"tool": "apify_search_actors", "arguments": {"keywords": "x"}}
    )
    assert revoked.status_code == 403 and revoked.json()["error"] == "access_revoked"
    assert [row["params"]["ok"] for row in _audit(env, "wallet.access.test")] == [True, False, False, False]
    assert all("arguments" not in row["params"] for row in _audit(env, "wallet.access.test"))
    missing = env["client"].post(
        f"{_FIN}/nope/test-calls", headers=env["admin"], json={"tool": "apify_search_actors", "arguments": {}}
    )
    assert missing.status_code == 404


def test_test_call_identity_never_reaches_ordinary_callers(env):
    other = _access(agent="ag_b", funder="ud")
    assert _call(env, env["admin"], access_id=other["id"]).status_code == 404


def _all_routes(access_id: str):
    return (
        ("GET", _FIN, {}),
        ("GET", f"{_FIN}/usage", {}),
        ("PUT", f"{_FIN}/{access_id}/revocation", {"json": {"reason": "r"}}),
        ("PUT", f"{_FIN}/{access_id}/sharing", {"json": {"sharing": ["self"], "reason": "r"}}),
        ("DELETE", f"{_FIN}/{access_id}/sharing-lock", {"params": {"reason": "r"}}),
        ("POST", f"{_FIN}/{access_id}/provisioning", {"json": {"reason": "r"}}),
        ("POST", f"{_FIN}/{access_id}/test-calls", {"json": {"tool": "apify_search_actors", "arguments": {}}}),
    )


def test_non_finance_forbidden(env):
    access = _access()
    for method, path, kw in _all_routes(access["id"]):
        r = env["client"].request(method, path, headers=_person("ua"), **kw)
        assert r.status_code == 403, (method, path, r.text)
    assert _rows(env, "SELECT status FROM purchased_access WHERE id = :i", i=access["id"]) == [{"status": "active"}]


def test_wallet_grant_holder_is_finance(env):
    _grant_wallet("ud")
    access = _access()
    assert env["client"].get(_FIN, headers=_person("ud")).status_code == 200
    r = env["client"].put(f"{_FIN}/{access['id']}/revocation", headers=_person("ud"), json={"reason": "r"})
    assert r.status_code == 200 and r.json()["status"] == "revoked"


def test_finance_reader_reads_access_but_cannot_control_it(env):
    _grant_wallet("ud", "finance-read")
    access = _access()
    listing = env["client"].get(_FIN, headers=_person("ud"))
    assert listing.status_code == 200, listing.text
    assert [a["access_id"] for a in listing.json()["accesses"]] == [access["id"]]
    assert env["client"].get(f"{_FIN}/usage", headers=_person("ud")).status_code == 200
    csv_export = env["client"].get(f"{_FIN}/usage", headers=_person("ud"), params={"format": "csv"})
    assert csv_export.status_code == 200 and csv_export.headers["content-type"].startswith("text/csv")
    for method, path, kw in _all_routes(access["id"])[2:]:
        r = env["client"].request(method, path, headers=_person("ud"), **kw)
        assert r.status_code == 403, (method, path, r.text)
    assert _rows(env, "SELECT status FROM purchased_access WHERE id = :i", i=access["id"]) == [{"status": "active"}]


def test_agent_credentials_cannot_use_finance_routes(env):
    _grant_wallet("ua")
    access = _access()
    for method, path, kw in _all_routes(access["id"]):
        r = env["client"].request(method, path, headers=_agent_pat(), **kw)
        assert r.status_code in (401, 403), (method, path, r.text)
    assert _rows(env, "SELECT status FROM purchased_access WHERE id = :i", i=access["id"]) == [{"status": "active"}]


def test_finance_sees_access_notices(env):
    from src.repositories import wallet_repo

    access = _access()
    wallet_repo().enqueue_notice(
        f"low:{access['id']}",
        "access.low_balance",
        ["ua"],
        {"access_id": access["id"], "adapter": "apify", "balance_atomic": 100_000, "threshold_atomic": 500_000},
    )
    r = env["client"].get("/api/v1/wallet/notices", headers=env["admin"], params={"kind": "access.low_balance"})
    assert r.status_code == 200, r.text
    assert [n["kind"] for n in r.json()["notices"]] == ["access.low_balance"]
    assert access["id"] in r.json()["notices"][0]["message"]


def test_duckdb_backend_501(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_token = build_seeded_client("duckdb", tmp_path, monkeypatch, pg_engine)
    headers = {"Authorization": f"Bearer {admin_token}"}
    for method, path, kw in _all_routes("x"):
        r = client.request(method, path, headers=headers, **kw)
        assert r.status_code == 501, (method, path, r.text)
        assert r.json()["error"] == "requires_postgres_backend"


@pytest.mark.parametrize("group_by", ["user", "agent", "group", "access", "tool"])
def test_usage_group_by_values(env, group_by):
    _access()
    r = env["client"].get(f"{_FIN}/usage", headers=env["admin"], params={"group_by": group_by})
    assert r.status_code == 200, r.text
    assert r.json()["group_by"] == group_by


def _finance_caller(user_id: str = "admin1", kind: str = "admin_test"):
    from app.api.mcp_policy import CallerAuthority
    from app.api.wallet_caller import WalletCaller

    return WalletCaller(
        user_id=user_id,
        agent_id=None,
        spender_user_id=user_id,
        human=True,
        session_id=None,
        turn_id=None,
        credential_kind=kind,
        authority=CallerAuthority(user_id=user_id, agent_id=None, restricted=False),
    )


def test_admin_test_label_grants_no_reach(env):
    from datetime import UTC, datetime

    from src.wallet.access_policy import AccessDenied, authorize_call, reachable_accesses, usable_accesses, within_reach

    other = _access(agent="ag_b", funder="ud")
    caller = _finance_caller()
    assert usable_accesses(caller) == []
    assert reachable_accesses([other], caller) == []
    assert within_reach(other, caller) is False
    with pytest.raises(AccessDenied):
        authorize_call(other, caller, datetime.now(UTC))
    basis = authorize_call(other, caller, datetime.now(UTC), finance_test=True)
    assert basis.kind == "finance"
    agent = replace(caller, agent_id="ag_x")
    with pytest.raises(AccessDenied):
        authorize_call(other, agent, datetime.now(UTC), finance_test=True)


def test_test_calls_refuse_spending_tools(env):
    other = _access(agent="ag_b", funder="ud")
    r = env["client"].post(
        f"{_FIN}/{other['id']}/test-calls",
        headers=env["admin"],
        json={"tool": "apify_call_actor", "arguments": {"actor": "apify/hello-world"}},
    )
    assert r.status_code == 403, r.text
    assert r.json()["error"] == "access_tool_not_testable"
    assert _rows(env, "SELECT id FROM access_usage") == []
    assert env["apify"].rpc_methods().count("tools/call") == 0
    for tool in ("apify_fetch_actor_details", "apify_get_dataset_items", "apify_get_actor_run"):
        listed = env["client"].post(f"{_FIN}/{other['id']}/test-calls", headers=env["admin"], json={"tool": tool})
        assert listed.status_code != 403 or listed.json()["error"] != "access_tool_not_testable", tool
    refusals = [row["params"].get("refusal") for row in _audit(env, "wallet.access.test")]
    assert [r for r in refusals if r] == ["access_tool_not_testable"]


def test_finance_list_pages_in_sql(env, monkeypatch):
    from src.repositories.wallet_access_pg import WalletAccessPgRepository

    ids = [_access(groups=[env["g1"]])["id"] for _ in range(3)]
    assert _call(env, _person("ub"), access_id=ids[0]).status_code == 200
    seen: dict = {}
    real_list = WalletAccessPgRepository.list_accesses
    real_usage = WalletAccessPgRepository.usage_summary

    def spy_list(self, **kw):
        seen.setdefault("list", []).append(kw)
        return real_list(self, **kw)

    def spy_usage(self, **kw):
        seen.setdefault("usage", []).append(kw)
        return real_usage(self, **kw)

    monkeypatch.setattr(WalletAccessPgRepository, "list_accesses", spy_list)
    monkeypatch.setattr(WalletAccessPgRepository, "usage_summary", spy_usage)
    first = env["client"].get(_FIN, headers=env["admin"], params={"limit": 2}).json()
    assert [a["access_id"] for a in first["accesses"]] == [ids[2], ids[1]] and first["next_offset"] == 2
    assert all(a["usage"]["total"] == 0 for a in first["accesses"])
    assert seen["list"][0]["limit"] == 3 and seen["list"][0]["offset"] == 0 and seen["list"][0]["newest_first"] is True
    assert sorted(seen["usage"][0]["access_ids"]) == sorted([ids[2], ids[1]])
    last = env["client"].get(_FIN, headers=env["admin"], params={"limit": 2, "offset": 2}).json()
    assert [(a["access_id"], a["usage"]["ok"]) for a in last["accesses"]] == [(ids[0], 1)]
    assert last["next_offset"] is None


def test_repo_list_accesses_limit_and_usage_ids(env):
    from src.repositories import wallet_access_repo

    ids = [_access(groups=[env["g1"]])["id"] for _ in range(3)]
    assert _call(env, _person("ub"), access_id=ids[0]).status_code == 200
    repo = wallet_access_repo()
    assert [a["id"] for a in repo.list_accesses(newest_first=True, limit=2, offset=1)] == [ids[1], ids[0]]
    assert [a["id"] for a in repo.list_accesses()] == ids
    assert repo.usage_summary(group_by="access", access_ids=[ids[1]]) == []
    assert [row["key"] for row in repo.usage_summary(group_by="access", access_ids=ids)] == [ids[0]]


def test_finance_refusals_are_audited(env):
    access = _access()
    env["client"].put(f"{_FIN}/{access['id']}/revocation", headers=env["admin"], json={"reason": "   "})
    env["client"].put(f"{_FIN}/nope/revocation", headers=env["admin"], json={"reason": "r"})
    env["client"].delete(f"{_FIN}/nope/sharing-lock", headers=env["admin"], params={"reason": "r"})
    env["client"].put(f"{_FIN}/{access['id']}/revocation", headers=env["admin"], json={"reason": "r"})
    env["client"].delete(f"{_FIN}/{access['id']}/sharing-lock", headers=env["admin"], params={"reason": "r"})
    revoke = [row["params"].get("refusal") for row in _audit(env, "wallet.access.revoke")]
    assert "reason_required" in revoke and "access_not_found" in revoke
    unlock = [row["params"].get("refusal") for row in _audit(env, "wallet.access.unlock")]
    assert unlock == ["access_not_found", "access_revoked"]


def test_re_revoke_retries_projection_sync(env, monkeypatch):
    access = _access()
    calls: list = []
    monkeypatch.setattr("src.wallet.access_provision.sync_projection", lambda access_id: calls.append(access_id))
    for _ in range(2):
        r = env["client"].put(f"{_FIN}/{access['id']}/revocation", headers=env["admin"], json={"reason": "r"})
        assert r.status_code == 200
    assert calls == [access["id"], access["id"]]


def test_finance_list_names_people_agents_groups_and_merchant(env):
    shared = _access(groups=[env["g1"]])
    entry = _entry(env["client"].get(_FIN, headers=env["admin"]), shared["id"])
    assert entry["buying_agent_name"] == "X"
    assert entry["funding_user_email"] == "ua@test.com"
    assert entry["funding_user_name"] == "ua"
    assert entry["group_names"] == {env["g1"]: "g1"}
    assert entry["merchant_name"] == "Apify"


def test_revoke_is_rolled_back_when_its_audit_record_fails(env, monkeypatch):
    from src.repositories import wallet_access_repo
    from src.wallet import control_audit

    access = _access()

    def broken(*_a, **_k):
        raise RuntimeError("audit store down")

    monkeypatch.setattr(control_audit, "insert_audit_row", broken)
    r = env["client"].put(f"{_FIN}/{access['id']}/revocation", headers=env["admin"], json={"reason": "r"})
    assert r.status_code == 503 and r.json()["error"] == "control_audit_failed"
    assert wallet_access_repo().get_access(access["id"])["status"] == access["status"]


def test_narrow_unlock_and_reprovision_need_a_reason(env):
    access = _access(everyone=True, groups=[env["g1"]])
    base = f"{_FIN}/{access['id']}"
    for reason in (None, "   "):
        body = {"sharing": [f"group:{env['g1']}"]} if reason is None else {"sharing": ["self"], "reason": reason}
        r = env["client"].put(f"{base}/sharing", headers=env["admin"], json=body)
        assert r.status_code == 422 and r.json()["error"] == "reason_required"
        params = {} if reason is None else {"reason": reason}
        r = env["client"].delete(f"{base}/sharing-lock", headers=env["admin"], params=params)
        assert r.status_code == 422 and r.json()["error"] == "reason_required"
        r = env["client"].post(f"{base}/provisioning", headers=env["admin"], json=params)
        assert r.status_code == 422 and r.json()["error"] == "reason_required"
    listing = env["client"].get(_FIN, headers=env["admin"])
    assert _entry(listing, access["id"])["sharing"] == {"everyone": True, "group_ids": [env["g1"]], "locked": False}


def test_narrow_and_unlock_are_rolled_back_when_their_audit_record_fails(env, monkeypatch):
    from src.wallet import control_audit

    access = _access(everyone=True, groups=[env["g1"]])
    base = f"{_FIN}/{access['id']}"
    assert (
        env["client"]
        .put(f"{base}/sharing", headers=env["admin"], json={"sharing": ["self"], "reason": "r"})
        .status_code
        == 200
    )

    def broken(*_a, **_k):
        raise RuntimeError("audit store down")

    monkeypatch.setattr(control_audit, "insert_audit_row", broken)
    r = env["client"].delete(f"{base}/sharing-lock", headers=env["admin"], params={"reason": "r"})
    assert r.status_code == 503 and r.json()["error"] == "control_audit_failed"
    r = env["client"].put(f"{base}/sharing", headers=env["admin"], json={"sharing": ["self"], "reason": "r"})
    assert r.status_code == 503 and r.json()["error"] == "control_audit_failed"
    listing = env["client"].get(_FIN, headers=env["admin"])
    assert _entry(listing, access["id"])["sharing"] == {"everyone": False, "group_ids": [], "locked": True}


def test_search_narrows_only_what_the_caller_can_see(env):
    mine = _access(funder="ua")
    theirs = _access(agent="ag_b", funder="ud")
    c = env["client"]
    by_payer = c.get(_FIN, headers=env["admin"], params={"q": "UD@test"}).json()["accesses"]
    assert [a["access_id"] for a in by_payer] == [theirs["id"]]
    by_service = c.get(_FIN, headers=env["admin"], params={"q": "ápify"}).json()["accesses"]
    assert {a["access_id"] for a in by_service} == {mine["id"], theirs["id"]}
    own = c.get("/api/v1/wallet/access", headers=_person("ua"), params={"q": "apify"}).json()["accesses"]
    assert [a["access_id"] for a in own] == [mine["id"]]
    assert c.get("/api/v1/wallet/access", headers=_person("ua"), params={"q": "ud"}).json()["accesses"] == []
    assert c.get(_FIN, headers=_person("ua"), params={"q": "apify"}).status_code == 403
