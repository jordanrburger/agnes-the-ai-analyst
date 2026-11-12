from __future__ import annotations

import pytest

from tests.db_pg.test_access_policy_revisions_api_pg import _pg_client, _put, _register, _revisions

TENANT = "11111111-2222-3333-4444-555555555555"
OTHER_TENANT = "99999999-2222-3333-4444-555555555555"


def _user(user_id: str, tenant: str | None = None) -> dict:
    from src.repositories import user_external_identities_repo, users_repo

    users_repo().create(id=user_id, email=f"{user_id}@test.com", name=user_id)
    if tenant:
        user_external_identities_repo().link(
            user_id=user_id,
            provider_type="entra_oidc",
            tenant_id=tenant,
            subject=f"oid-{user_id}",
            email_at_link=f"{user_id}@test.com",
        )
    return {"id": user_id, "email": f"{user_id}@test.com"}


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    from app import switches

    client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
    table_id = _register(client, token, name="rid_tbl", server_only=True)
    real = switches.switch_value
    state = {"on": True}
    monkeypatch.setattr(
        switches, "switch_value", lambda name: state["on"] if name == "synced_row_rules" else real(name)
    )
    return client, token, table_id, state


def _attach(client, token, table_id, **extra):
    body = {"access_policy_sql": f"SELECT * FROM {table_id}", "access_policy_note": "why", **extra}
    return _put(client, token, table_id, body)


def test_required_identity_refuses_unlinked_and_other_tenant_readers(env):
    from src.access_policy import PolicyLinkedIdentityRequired, policied_relation, policy_cache_identity

    client, token, table_id, _ = env
    assert (
        _attach(client, token, table_id, access_policy_required_identity=f"entra_oidc:{TENANT.upper()}").status_code
        == 200
    )

    linked = _user("linked", TENANT)
    assert policied_relation(table_id, linked).policied
    policy_cache_identity(linked, table_id=table_id)

    for reader in (_user("password_only"), _user("old_tenant", OTHER_TENANT)):
        with pytest.raises(PolicyLinkedIdentityRequired) as refused:
            policied_relation(table_id, reader)
        assert refused.value.detail()["reason"] == "policy_requires_linked_identity"
        assert refused.value.detail()["required_identity"] == f"entra_oidc:{TENANT}"
        with pytest.raises(PolicyLinkedIdentityRequired):
            policy_cache_identity(reader, table_id=table_id)


def test_switch_gates_only_setting_and_clearing_the_rule_clears_it(env):
    from src.access_policy import PolicyLinkedIdentityRequired, policied_relation
    from src.repositories import table_registry_repo

    client, token, table_id, state = env
    required = f"entra_oidc:{TENANT}"

    assert _put(client, token, table_id, {"access_policy_required_identity": required}).status_code == 422
    assert _attach(client, token, table_id, access_policy_required_identity="entra_oidc:not-a-guid").status_code == 422

    state["on"] = False
    refused = _attach(client, token, table_id, access_policy_required_identity=required)
    assert refused.status_code == 422 and "synced_row_rules_disabled" in refused.text
    state["on"] = True
    assert _attach(client, token, table_id).status_code == 200
    assert _attach(client, token, table_id, access_policy_required_identity=required).status_code == 200
    assert _revisions(client, token, table_id)["count"] == 1

    state["on"] = False
    assert _attach(client, token, table_id, access_policy_note="edited").status_code == 200
    assert table_registry_repo().get(table_id)["access_policy_required_identity"] == required
    with pytest.raises(PolicyLinkedIdentityRequired):
        policied_relation(table_id, _user("unlinked"))

    assert _put(client, token, table_id, {"access_policy_sql": None}).status_code == 200
    assert table_registry_repo().get(table_id)["access_policy_required_identity"] is None
