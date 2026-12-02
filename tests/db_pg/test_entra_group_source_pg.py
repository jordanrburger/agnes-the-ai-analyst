from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from tests._fake_graph import CLIENT_ID, TENANT_ID, FakeGraph

SOURCE = "microsoft_sync"


@pytest.fixture
def pg_instance(pg_engine_with_schema, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", pg_engine_with_schema.url.render_as_string(hide_password=False))
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.delenv("GOOGLE_ADMIN_SDK_SUBJECT", raising=False)
    monkeypatch.delenv("GOOGLE_ADMIN_SDK_MOCK_GROUPS", raising=False)

    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()

    from app.auth import group_resync
    from app.auth.group_sources import entra

    group_resync._reset_for_tests()
    yield pg_engine_with_schema
    entra.set_client_factory(None)
    group_resync._reset_for_tests()
    db_pg.dispose()


@pytest.fixture
def settings(monkeypatch):
    values = {"enabled": True, "tenant_id": TENANT_ID, "client_id": CLIENT_ID, "group_prefix": ""}
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: (
            values.get(keys[-1], default) if keys[:2] == ("group_sources", "entra") else default
        ),
    )
    return values


@pytest.fixture
def tenant(pg_instance, settings):
    from app.auth.group_sources import entra, entra_config
    from app.auth.group_sources.entra_client import GraphClient
    from src.repositories import system_secrets_repo

    fake = FakeGraph()
    system_secrets_repo().upsert(entra_config.VAULT_KEY, fake.client_secret)
    entra.set_client_factory(
        lambda tenant_id, client_id, secret: GraphClient(tenant_id, client_id, secret, http=fake.client())
    )
    fake.add_user("oid-alice", "alice@example.com")
    fake.set_groups("oid-alice", [("g-finance", "finance@example.com", "Finance")])
    return fake


@pytest.fixture
def alice(pg_instance):
    from src.repositories import google_group_sync_state_repo, users_repo

    users_repo().create(id="u-alice", email="alice@example.com", name="Alice")
    google_group_sync_state_repo().mark_google_sign_in("u-alice")
    return {"id": "u-alice", "email": "alice@example.com", "kind": "human"}


def _refresh(user) -> str:
    from app.auth import group_resync

    return group_resync.resync_user(user["id"], user["email"], min_age_seconds=0, trigger="freshness", source=SOURCE)


def _groups(user_id: str) -> dict[str, str]:
    from src.repositories import user_group_members_repo

    return {
        r["name"]: r["description"]
        for r in user_group_members_repo().list_groups_with_meta_for_user(user_id)
        if r["source"] == SOURCE
    }


def _state(user_id: str) -> dict:
    from src.repositories import group_sync_state_repo

    return group_sync_state_repo().get(user_id, SOURCE) or {}


def test_first_refresh_binds_by_address_and_mirrors_groups(tenant, alice):
    assert _refresh(alice) == "applied"
    assert _groups(alice["id"]) == {
        "entra:g-finance": "Mirrored from Microsoft Entra group finance@example.com (g-finance)"
    }
    state = _state(alice["id"])
    assert (state["external_id"], state["external_tenant"]) == ("oid-alice", TENANT_ID)
    tenant.calls.clear()
    tenant.set_groups("oid-alice", [("g-sales", "", "Sales")])
    assert _refresh(alice) == "applied"
    assert set(_groups(alice["id"])) == {"entra:g-sales"}
    assert "GET graph.microsoft.com/v1.0/users" not in tenant.calls


def test_synced_entra_group_is_shown_by_its_directory_name(tenant, alice, settings):
    from app.api.access import _display_name
    from src.repositories import user_group_members_repo

    settings["group_prefix"] = "agnes-"
    tenant.set_groups("oid-alice", [("g-fin", "agnes-finance@example.com", "Finance"), ("g-ops", "", "Agnes-Ops team")])
    _refresh(alice)
    rows = [r for r in user_group_members_repo().list_groups_with_meta_for_user(alice["id"]) if r["source"] == SOURCE]
    assert sorted(_display_name(r) for r in rows) == ["Finance", "Ops team"]


def test_refresh_replaces_rows_a_microsoft_sign_in_wrote(tenant, alice):
    from app.auth.microsoft_group_sync import MICROSOFT_SYNC_SENTINEL
    from src.repositories import user_group_members_repo, user_groups_repo

    stale = user_groups_repo().ensure("entra:g-old", description="old", created_by=MICROSOFT_SYNC_SENTINEL)
    user_group_members_repo().replace_microsoft_sync_groups(
        alice["id"], [stale["id"]], added_by=MICROSOFT_SYNC_SENTINEL
    )
    assert set(_groups(alice["id"])) == {"entra:g-old"}
    assert _refresh(alice) == "applied"
    assert set(_groups(alice["id"])) == {"entra:g-finance"}


def test_disabled_or_deleted_account_loses_its_entra_rows(tenant, alice):
    _refresh(alice)
    tenant.users["oid-alice"]["accountEnabled"] = False
    assert _refresh(alice) == "user_gone"
    assert _groups(alice["id"]) == {}
    tenant.users["oid-alice"]["accountEnabled"] = True
    assert _refresh(alice) == "applied"
    del tenant.users["oid-alice"]
    assert _refresh(alice) == "user_gone"
    assert _groups(alice["id"]) == {}


def test_graph_failure_leaves_rows_untouched(tenant, alice):
    _refresh(alice)
    tenant.fail_with = 503
    assert _refresh(alice) == "unavailable"
    assert set(_groups(alice["id"])) == {"entra:g-finance"}
    assert _state(alice["id"])["last_outcome"] == "unavailable:server_error"
    tenant.fail_with = None
    tenant.permissions_granted = False
    assert _refresh(alice) == "unavailable"
    assert set(_groups(alice["id"])) == {"entra:g-finance"}
    assert _state(alice["id"])["last_outcome"] == "unavailable:permission_missing"
    tenant.permissions_granted = True
    tenant.malformed_groups = True
    assert _refresh(alice) == "unavailable"
    assert set(_groups(alice["id"])) == {"entra:g-finance"}
    assert _state(alice["id"])["last_outcome"] == "unavailable:bad_response"


def test_sso_identity_binds_without_an_address_lookup(tenant, pg_instance):
    from src.repositories import user_external_identities_repo, users_repo

    users_repo().create(id="u-bob", email="bob@example.com", name="Bob")
    user_external_identities_repo().link(
        user_id="u-bob",
        provider_type="entra_oidc",
        tenant_id=TENANT_ID,
        subject="oid-bob",
        email_at_link="bob@example.com",
    )
    tenant.add_user("oid-bob", "bob.upn@example.com", mail="")
    tenant.set_groups("oid-bob", [("g-ops", "", "Ops")])
    assert _refresh({"id": "u-bob", "email": "bob@example.com"}) == "applied"
    assert set(_groups("u-bob")) == {"entra:g-ops"}
    assert _state("u-bob")["external_id"] == "oid-bob"
    assert "GET graph.microsoft.com/v1.0/users" not in tenant.calls


def test_password_account_gets_nothing(tenant, pg_instance):
    from src.repositories import users_repo

    users_repo().create(id="u-carol", email="carol@example.com", name="Carol")
    tenant.add_user("oid-carol", "carol@example.com")
    tenant.set_groups("oid-carol", [("g-finance", "finance@example.com", "Finance")])
    assert _refresh({"id": "u-carol", "email": "carol@example.com"}) == "not_eligible"
    assert _groups("u-carol") == {}


def test_prefix_and_paging_shape_what_is_mirrored(tenant, alice, settings):
    settings["group_prefix"] = "agnes-"
    tenant.page_size = 2
    tenant.set_groups(
        "oid-alice",
        [(f"g{i}", f"agnes-{i}@example.com", "") for i in range(5)]
        + [("g-s", "", "Agnes-Sales"), ("g-x", "", "Other")],
    )
    assert _refresh(alice) == "applied"
    assert set(_groups(alice["id"])) == {f"entra:g{i}" for i in range(5)} | {"entra:g-s"}


def test_a_microsoft_sign_in_binds_the_token_identity_and_another_tenant_is_left_alone(tenant, alice):
    from app.auth.group_sources import entra

    entra.note_sign_in(alice["id"], {"oid": "OID-ALICE", "tid": TENANT_ID.upper()}, alice["email"])
    assert (_state(alice["id"])["external_id"], _state(alice["id"])["external_tenant"]) == ("oid-alice", TENANT_ID)
    assert _refresh(alice) == "applied"
    assert "GET graph.microsoft.com/v1.0/users" not in tenant.calls
    entra.note_sign_in(
        alice["id"], {"oid": "oid-alice-b", "tid": "99999999-8888-7777-6666-555555555555"}, alice["email"]
    )
    tenant.set_groups("oid-alice", [])
    assert _refresh(alice) == "other_tenant"
    assert set(_groups(alice["id"])) == {"entra:g-finance"}
    assert _state(alice["id"])["last_outcome"] == "other_tenant"


def test_group_rows_from_the_acl_mirror_are_adopted_and_others_skipped(tenant, alice):
    from src.repositories import user_groups_repo

    user_groups_repo().ensure("entra:g-acl", description="acl", created_by="system:sharepoint-acl-sync")
    user_groups_repo().ensure("entra:g-admin", description="hand made", created_by="admin")
    tenant.set_groups("oid-alice", [("g-acl", "", "Acl"), ("g-admin", "", "Hand"), ("g-new", "", "New")])
    assert _refresh(alice) == "applied"
    assert set(_groups(alice["id"])) == {"entra:g-acl", "entra:g-new"}


def test_member_of_the_mapped_entra_group_gets_admin_and_an_unset_mapping_maps_nothing(
    tenant, alice, settings, monkeypatch
):
    from app.auth import microsoft_group_sync
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import user_groups_repo

    user_groups_repo().ensure_system(SYSTEM_ADMIN_GROUP, "System: full access to all data and admin actions")
    tenant.set_groups("oid-alice", [("g-finance", "finance@example.com", "Finance"), ("g-admins", "", "Agnes admins")])
    assert _refresh(alice) == "applied"
    assert set(_groups(alice["id"])) == {"entra:g-finance", "entra:g-admins"}

    settings["admin_group"] = "g-admins"
    assert _refresh(alice) == "applied"
    assert set(_groups(alice["id"])) == {"entra:g-finance", "entra:g-admins", "Admin"}

    signed_in_groups = [
        {"id": "g-finance", "mail": "finance@example.com", "displayName": "Finance"},
        {"id": "g-admins", "mail": "", "displayName": "Agnes admins"},
    ]
    monkeypatch.setattr(microsoft_group_sync, "fetch_user_groups", lambda token: signed_in_groups)
    assert microsoft_group_sync.mirror_user_groups(alice["id"], alice["email"], "token", "", adopt_legacy=False).applied
    assert set(_groups(alice["id"])) == {"entra:g-finance", "entra:g-admins", "Admin"}

    tenant.set_groups("oid-alice", [("g-finance", "finance@example.com", "Finance")])
    assert _refresh(alice) == "applied"
    assert set(_groups(alice["id"])) == {"entra:g-finance"}

    from app.auth.group_sources import entra

    entra.note_sign_in(alice["id"], {"oid": "oid-alice-elsewhere", "tid": "other-tenant"}, alice["email"])
    assert microsoft_group_sync.mirror_user_groups(alice["id"], alice["email"], "token", "", adopt_legacy=False).applied
    assert "Admin" not in _groups(alice["id"])


def test_a_first_microsoft_sign_in_gets_the_mapped_admin_before_any_refresh(alice, settings, monkeypatch):
    from app.auth import microsoft_group_sync
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import user_groups_repo

    user_groups_repo().ensure_system(SYSTEM_ADMIN_GROUP, "System: full access to all data and admin actions")
    settings["admin_group"] = "g-admins"
    signed_in_groups = [
        {"id": "g-admins", "mail": "", "displayName": "Agnes admins"},
        {"id": "g-team", "mail": "team-x@example.com", "displayName": "Team X"},
    ]
    monkeypatch.setattr(microsoft_group_sync, "fetch_user_groups", lambda token: signed_in_groups)
    result = microsoft_group_sync.mirror_user_groups(alice["id"], alice["email"], "token", "team-", adopt_legacy=False)
    assert result.applied
    assert set(_groups(alice["id"])) == {"entra:g-team", "Admin"}
