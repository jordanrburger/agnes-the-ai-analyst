from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from app.auth.access import (
    WALLET_READ_IDS,
    access_denied_detail,
    has_resource_access,
    require_any_resource_access,
    require_wallet_notice_manager,
    wallet_can_control,
    wallet_can_manage_notices,
    wallet_page_visible,
)
from app.auth.session_principal import AgentPrincipal
from app.resource_types import RESOURCE_TYPES, ResourceType

ADMIN = {"id": "admin1", "email": "admin@test.com"}
READER = {"id": "analyst1", "email": "analyst@test.com"}
MANAGER = {"id": "km_admin1", "email": "km@test.com"}
NOBODY = {"id": "viewer1", "email": "viewer@test.com"}


def _grant(user_id: str, resource_id: str) -> str:
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name=f"wallet-{resource_id}-{uuid.uuid4().hex[:8]}")
    user_group_members_repo().add_member(user_id, group["id"], source="admin")
    resource_grants_repo().create(group_id=group["id"], resource_type="wallet", resource_id=resource_id)
    return group["id"]


@pytest.fixture
def grants(seeded_app):
    _grant(READER["id"], "finance-read")
    _grant(MANAGER["id"], "default")
    return seeded_app


@pytest.fixture
def wallet_exists(monkeypatch):
    from src import repositories

    class _Repo:
        def any_wallet_exists(self) -> bool:
            return True

    monkeypatch.setattr(repositories, "wallet_repo", lambda: _Repo())


def _read(user):
    return require_any_resource_access(ResourceType.WALLET, WALLET_READ_IDS)(user=user)


def _agent(intersection: dict, owner: str = "admin1") -> AgentPrincipal:
    return AgentPrincipal(
        session_id="agent-sess-1",
        agent_id="agent-1",
        owner_user_id=owner,
        owner_email="admin@test.com",
        intersection=intersection,
        caller_user_id=owner,
        caller_email="admin@test.com",
    )


def test_read_ids():
    assert WALLET_READ_IDS == ("default", "finance-investigate", "finance-read")


def test_reader_sees_page(grants, wallet_exists):
    assert wallet_page_visible(READER) is True
    assert wallet_page_visible(MANAGER) is True
    assert _read(READER) is READER
    assert _read(MANAGER) is MANAGER


def test_reader_cannot_control(grants):
    assert wallet_can_control(READER) is False
    assert has_resource_access(READER, ResourceType.WALLET, "default") is False
    assert wallet_can_control(MANAGER) is True


def test_no_grant_no_page(grants, wallet_exists):
    assert wallet_page_visible(NOBODY) is False
    assert wallet_can_control(NOBODY) is False
    with pytest.raises(HTTPException) as exc:
        _read(NOBODY)
    assert exc.value.status_code == 403
    assert exc.value.detail == {"code": "wallet_grant_required"}


def test_admin_passes_both(grants, wallet_exists):
    assert _read(ADMIN) is ADMIN
    assert wallet_can_control(ADMIN) is True
    assert wallet_page_visible(ADMIN) is True


def test_restricted_agent_principal_bounded_by_scope(grants):
    reader_scoped = _agent({"wallet": frozenset({"finance-read"})})
    assert _read(reader_scoped) is reader_scoped
    assert wallet_can_control(reader_scoped) is False
    for denied in (_agent({}), _agent({"wallet": frozenset({"other"})}), _agent({"chat": frozenset({"chat"})})):
        with pytest.raises(HTTPException) as exc:
            _read(denied)
        assert exc.value.status_code == 403
        assert wallet_can_control(denied) is False
    manager_scoped = _agent({"wallet": frozenset({"default"})})
    assert _read(manager_scoped) is manager_scoped
    assert wallet_can_control(manager_scoped) is False


def test_other_resource_type_keeps_generic_detail(seeded_app):
    dep = require_any_resource_access(ResourceType.CHAT, ("chat",))
    with pytest.raises(HTTPException) as exc:
        dep(user=NOBODY)
    assert exc.value.status_code == 403
    assert isinstance(exc.value.detail, str)


def test_reader_grant_listed_in_access_blocks():
    spec = RESOURCE_TYPES[ResourceType.WALLET]
    items = [i for b in spec.list_blocks() for i in b["items"]]
    assert [i["resource_id"] for i in items] == ["default", "finance-read", "finance-investigate"]
    reader = items[1]
    assert reader["description"] == "Read and export Agent Wallet records; no controls"
    investigator = items[2]
    assert investigator["name"] == "Agent Wallet investigator"
    assert "acknowledge or resolve" in investigator["description"]
    assert "default" in spec.id_format
    assert "finance-read" in spec.id_format
    assert "finance-investigate" in spec.id_format


def test_reader_is_a_grant_notice_recipient(grants):
    from src.wallet.notices import _grant_holders

    holders = _grant_holders()
    assert MANAGER["id"] in holders
    assert ADMIN["id"] in holders
    assert READER["id"] in holders


def test_manager_routes_keep_friendly_denial():
    assert access_denied_detail(ResourceType.WALLET, "default") == (
        "Access denied to Agent Wallet — it is not enabled for your account."
    )
    assert access_denied_detail(ResourceType.WALLET, "finance-read") == (
        "Access denied to Agent Wallet — it is not enabled for your account."
    )
    assert access_denied_detail(ResourceType.WALLET, "other") == "Access denied to wallet 'other'"


def test_investigator_reads_and_manages_notices_but_cannot_control(grants, wallet_exists):
    investigator = {"id": "investigator1", "email": "inv@test.com"}
    _grant(investigator["id"], "finance-investigate")
    assert _read(investigator) is investigator
    assert wallet_page_visible(investigator) is True
    assert wallet_can_control(investigator) is False
    assert wallet_can_manage_notices(investigator) is True
    assert require_wallet_notice_manager(investigator) is investigator


def test_reader_and_strangers_cannot_manage_notices(grants):
    assert wallet_can_manage_notices(READER) is False
    assert wallet_can_manage_notices(NOBODY) is False
    assert wallet_can_manage_notices(MANAGER) is True
    assert wallet_can_manage_notices(ADMIN) is True
    with pytest.raises(HTTPException) as exc:
        require_wallet_notice_manager(READER)
    assert exc.value.status_code == 403
    assert exc.value.detail == {"code": "wallet_grant_required"}


def test_agent_principal_never_manages_notices(grants):
    assert wallet_can_manage_notices(_agent({"wallet": frozenset({"default", "finance-investigate"})})) is False


def test_agnes_own_system_accounts_get_no_wallet_notices(grants):
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo
    from src.wallet.notices import _grant_holders

    users_repo().create(id="scheduler-sys", email="scheduler@system.local", name="scheduler")
    admin_group = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    user_group_members_repo().add_member("scheduler-sys", admin_group["id"], source="admin")
    holders = _grant_holders()
    assert "scheduler-sys" not in holders
    assert ADMIN["id"] in holders
