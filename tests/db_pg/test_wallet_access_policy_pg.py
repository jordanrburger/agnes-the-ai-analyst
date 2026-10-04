from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    from cryptography.fernet import Fernet

    from tests.db_pg._parity_sweep_util import build_seeded_client

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import agents_repo, user_group_members_repo, user_groups_repo, users_repo

    for uid in ("ua", "ub", "uc", "ud", "uadmin"):
        users_repo().create(id=uid, email=f"{uid}@test.com", name=uid)
    g1 = user_groups_repo().create(name="g1")["id"]
    g2 = user_groups_repo().create(name="g2")["id"]
    for uid in ("ua", "ub"):
        user_group_members_repo().add_member(uid, g1, source="admin")
    user_group_members_repo().add_member("ud", g2, source="admin")
    admin = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)["id"]
    user_group_members_repo().add_member("uadmin", admin, source="admin")
    agents_repo().create(id="ag_x", owner_user_id="uc", name="X", slug="x")
    agents_repo().create(id="ag_y", owner_user_id="ub", name="Y", slug="y")
    return {"g1": g1, "g2": g2}


def _access(agent="ag_x", funder="ua", *, everyone=False, groups=(), expires_in=timedelta(days=10)):
    from src.repositories import wallet_access_repo

    repo = wallet_access_repo()
    cred, _ = repo.open_operation(
        adapter="apify",
        buying_agent_id=agent,
        funding_user_id=funder,
        idempotency_key=uuid.uuid4().hex,
        fingerprint="f",
        amount_atomic=1_000_000,
        share_everyone=everyone,
        group_ids=list(groups),
        renew_access_id=None,
        lease_s=120,
        lifetime=timedelta(days=14),
    )
    assert repo.store_credential(cred["id"], cred["operation_token"], "tok")
    assert repo.activate_credential(cred["id"], cred["operation_token"], datetime.now(UTC) + expires_in, None)
    return repo.get_access(cred["access_id"])


def _reload(access):
    from src.repositories import wallet_access_repo

    return wallet_access_repo().get_access(access["id"])


def _caller(user_id, agent_id=None, *, funding=None, human=False, admin=False):
    from app.api.mcp_policy import CallerAuthority
    from app.api.wallet_caller import WalletCaller

    if agent_id:
        from src.repositories import agents_repo

        owner = agents_repo().get_by_id(agent_id)["owner_user_id"]
        authority = CallerAuthority(user_id=owner, agent_id=agent_id, restricted=True)
        kind = "agent_session"
    else:
        authority = CallerAuthority(user_id=user_id, is_admin=admin)
        kind = "person_session"
    return WalletCaller(
        user_id=user_id,
        agent_id=agent_id,
        funding_user_id=funding if funding is not None else user_id,
        human=human,
        session_id=None,
        turn_id=None,
        credential_kind=kind,
        authority=authority,
    )


def _denied(access, caller):
    from src.wallet.access_policy import AccessDenied, authorize_call

    with pytest.raises(AccessDenied) as exc:
        authorize_call(access, caller, datetime.now(UTC))
    return exc.value.code


def _basis(access, caller):
    from src.wallet.access_policy import authorize_call

    return authorize_call(access, caller, datetime.now(UTC))


def _select(agent_id, *sources):
    from src.repositories import agents_repo

    agents_repo().update(agent_id, connections_mode="selected")
    agents_repo().set_scope(agent_id, [("connection", s) for s in sources])


def _refusal(fn, *args):
    from src.wallet.refusals import WalletRefused

    with pytest.raises(WalletRefused) as exc:
        fn(*args)
    return exc.value.code.value


def test_shared_agent_for_other_user_is_not_owner_pair(env):
    from src.wallet.access_policy import is_manager, usable_accesses

    access = _access()
    for_a = _caller("ua", "ag_x")
    for_b = _caller("ub", "ag_x")
    assert is_manager(access, for_a) and not is_manager(access, for_b)
    assert _basis(access, for_a).kind == "owner"
    assert _denied(access, for_b) == "access_not_shared_with_you"
    assert [a["id"] for a in usable_accesses(for_a)] == [access["id"]]
    assert usable_accesses(for_b) == []
    _select("ag_x")
    assert _basis(access, for_a).kind == "owner"
    assert _denied(access, for_b) == "access_not_shared_with_you"


def test_manager_is_exactly_agent_for_funding_user(env):
    from src.wallet.access_policy import is_manager

    access = _access()
    assert is_manager(access, _caller("ua", "ag_x"))
    assert is_manager(access, _caller("ua", human=True))
    assert not is_manager(access, _caller("ua"))
    assert not is_manager(access, _caller("ub", "ag_x"))
    assert not is_manager(access, _caller("uc", human=True))
    assert not is_manager(access, _caller("ua", "ag_y"))


def test_empty_sharing_is_owner_pair_only(env):
    access = _access()
    assert _basis(access, _caller("ua", human=True)).kind == "owner"
    assert _denied(access, _caller("ub", human=True)) == "access_not_shared_with_you"
    assert _denied(access, _caller("uc", human=True)) == "access_not_shared_with_you"
    assert _denied(access, _caller("ua", "ag_y")) == "access_not_shared_with_you"


def test_sharing_beyond_reach_refused(env):
    from src.repositories import users_repo
    from src.wallet.access_policy import parse_sharing, set_sharing

    access = _access()
    manager = _caller("ua", "ag_x")
    assert _refusal(set_sharing, access["id"], parse_sharing([f"group:{env['g2']}"]), manager) == "sharing_beyond_reach"
    result = set_sharing(access["id"], parse_sharing(["self", f"group:{env['g1']}"]), manager)
    assert result.ok and result.group_ids == frozenset({env["g1"]})
    users_repo().update("ua", active=False)
    assert _refusal(set_sharing, access["id"], parse_sharing(["everyone"]), manager) == "sharing_beyond_reach"


def test_everyone_always_within_reach(env):
    from src.wallet.access_policy import parse_sharing, set_sharing

    access = _access()
    assert set_sharing(access["id"], parse_sharing(["everyone"]), _caller("ua", "ag_x")).ok
    basis = _basis(_reload(access), _caller("ud", human=True))
    assert basis.kind == "everyone" and basis.group_ids == frozenset()


def test_group_share_ends_when_funding_user_leaves_group(env):
    from src.repositories import user_group_members_repo

    access = _access(groups=[env["g1"]])
    basis = _basis(access, _caller("ub", human=True))
    assert basis.kind == "group" and basis.group_ids == frozenset({env["g1"]})
    user_group_members_repo().remove_member("ua", env["g1"])
    assert _denied(access, _caller("ub", human=True)) == "access_not_shared_with_you"
    assert _basis(access, _caller("ua", "ag_x")).kind == "owner"


def test_group_share_uses_callers_funding_user_groups(env):
    access = _access(groups=[env["g1"]])
    assert _basis(access, _caller("ub", "ag_x")).kind == "group"
    assert _denied(access, _caller("uc", "ag_x")) == "access_not_shared_with_you"
    assert _denied(access, _caller("ud", "ag_y")) == "access_not_shared_with_you"


def test_inactive_funding_user_disables_access(env):
    from src.repositories import users_repo
    from src.wallet.access_policy import usable_accesses

    access = _access(everyone=True)
    users_repo().update("ua", active=False)
    assert _denied(access, _caller("ua", "ag_x")) == "access_not_active"
    assert _denied(access, _caller("ub", human=True)) == "access_not_active"
    assert usable_accesses(_caller("ub", human=True)) == []


def test_recipient_cannot_manage(env):
    from src.wallet.access_policy import parse_sharing, set_sharing

    access = _access(everyone=True)
    for caller in (_caller("ub", human=True), _caller("ub", "ag_x"), _caller("ua", "ag_y"), _caller("ua")):
        assert _refusal(set_sharing, access["id"], parse_sharing([]), caller) == "not_access_manager"
    assert _refusal(set_sharing, "missing", parse_sharing([]), _caller("ua", human=True)) == "access_not_found"


def test_admin_without_share_is_denied(env):
    access = _access()
    assert _denied(access, _caller("uadmin", human=True, admin=True)) == "access_not_shared_with_you"


def test_selected_agent_needs_source_in_scope_except_owner_pair_agent(env):
    access = _access(everyone=True)
    _select("ag_x")
    _select("ag_y")
    assert _basis(access, _caller("ua", "ag_x")).kind == "owner"
    assert _denied(access, _caller("ua", "ag_y")) == "connection_not_in_scope"
    _select("ag_y", access["mcp_source_id"])
    assert _basis(access, _caller("ua", "ag_y")).kind == "everyone"


def test_shared_but_out_of_scope_agent_refused(env):
    from src.wallet.access_policy import usable_accesses

    access = _access(everyone=True)
    _select("ag_x")
    assert _denied(access, _caller("ub", "ag_x")) == "connection_not_in_scope"
    assert usable_accesses(_caller("ub", "ag_x")) == []
    assert _basis(access, _caller("ub", human=True)).kind == "everyone"


def test_unresolved_caller_refused_before_everyone(env):
    access = _access(everyone=True)
    assert _denied(access, _caller("ub", funding="")) == "caller_unresolved"


def test_status_and_expiry_refusals(env):
    from src.repositories import wallet_access_repo

    expired = _access(expires_in=timedelta(seconds=-1))
    assert _denied(expired, _caller("ua", "ag_x")) == "access_expired"
    revoked = _access()
    wallet_access_repo().revoke(revoked["id"], "fin", "test")
    assert _denied(_reload(revoked), _caller("ua", "ag_x")) == "access_revoked"
    pending, _ = wallet_access_repo().open_operation(
        adapter="apify",
        buying_agent_id="ag_x",
        funding_user_id="ua",
        idempotency_key="pending",
        fingerprint="f",
        amount_atomic=1_000_000,
        share_everyone=False,
        group_ids=[],
        renew_access_id=None,
        lease_s=120,
        lifetime=timedelta(days=14),
    )
    access = wallet_access_repo().get_access(pending["access_id"])
    assert _denied(access, _caller("ua", "ag_x")) == "access_not_active"


def test_usable_accesses_order_and_all_adapters(env):
    from src.repositories import wallet_access_repo
    from src.wallet.access_policy import usable_accesses

    own_short = _access(expires_in=timedelta(days=3))
    own_long = _access(expires_in=timedelta(days=5))
    other = _access("ag_y", "ub", everyone=True, expires_in=timedelta(days=9))
    gone = _access(everyone=True)
    wallet_access_repo().revoke(gone["id"], "fin", "test")
    caller = _caller("ua", "ag_x")
    expected = [own_long["id"], own_short["id"], other["id"]]
    assert [a["id"] for a in usable_accesses(caller)] == expected
    assert [a["id"] for a in usable_accesses(caller, "apify")] == expected
    assert usable_accesses(caller)[0]["authorization"] == {"kind": "owner", "group_ids": []}
    assert _refusal(usable_accesses, caller, "nope") == "access_adapter_unknown"


def test_parse_sharing(env):
    from src.wallet.access_policy import SharingSpec, parse_sharing

    assert parse_sharing([]) == SharingSpec(everyone=False, group_ids=frozenset())
    assert parse_sharing(["self", "everyone", "group:g9", "group:g9"]) == SharingSpec(True, frozenset({"g9"}))
    for bad in (["group:"], ["all"], ["group: "]):
        with pytest.raises(ValueError):
            parse_sharing(bad)


def test_finance_narrow_lock_unlock_and_revoke(env):
    from src.wallet.access_policy import (
        finance_narrow,
        finance_revoke,
        finance_unlock,
        parse_sharing,
        set_sharing,
    )

    access = _access(groups=[env["g1"]])
    assert _refusal(finance_narrow, access["id"], parse_sharing([f"group:{env['g2']}"]), "fin") == (
        "finance_can_only_narrow"
    )
    assert _refusal(finance_narrow, access["id"], parse_sharing(["everyone"]), "fin") == "finance_can_only_narrow"
    result = finance_narrow(access["id"], parse_sharing([]), "fin")
    assert result.ok and result.locked and result.group_ids == frozenset()
    manager = _caller("ua", "ag_x")
    assert _refusal(set_sharing, access["id"], parse_sharing(["everyone"]), manager) == "sharing_locked"
    assert finance_unlock(access["id"], "fin") is True
    assert set_sharing(access["id"], parse_sharing(["everyone"]), manager).ok
    assert finance_revoke(access["id"], "fin", "abuse") is True
    assert finance_revoke(access["id"], "fin", "abuse") is False
    assert _denied(_reload(access), manager) == "access_revoked"


def test_everyone_does_not_reach_non_persons(env):
    import sqlalchemy as sa

    from src.repositories import agents_repo, user_group_members_repo, users_repo
    from src.wallet.access_policy import usable_accesses

    users_repo().create_service_account("usvc", "usvc@test.com", "Svc")
    users_repo().create(id="usys", email="usys@test.com", name="Sys")
    with users_repo()._engine.begin() as conn:
        conn.execute(sa.text("UPDATE users SET kind = 'system' WHERE id = 'usys'"))
    agents_repo().create(id="ag_svc", owner_user_id="usvc", name="Svc agent", slug="svc-agent")
    access = _access(everyone=True)
    callers = (
        _caller("usvc", human=True),
        _caller("usvc"),
        _caller("usvc", "ag_svc"),
        _caller("usys", human=True),
        _caller("ub", "ag_x", funding="usvc"),
    )
    for caller in callers:
        assert _denied(access, caller) == "access_not_shared_with_you"
        assert usable_accesses(caller) == []
    assert _basis(access, _caller("ub", human=True)).kind == "everyone"
    grouped = _access(groups=[env["g1"]])
    user_group_members_repo().add_member("usvc", env["g1"], source="admin")
    assert _basis(grouped, _caller("usvc", "ag_svc")).kind == "group"
