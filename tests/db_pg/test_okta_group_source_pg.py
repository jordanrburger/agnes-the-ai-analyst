from __future__ import annotations

from datetime import UTC

import pytest
from cryptography.fernet import Fernet

from tests._fake_okta import FakeOkta

SOURCE = "okta_sync"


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
    from app.auth.group_sources import okta

    group_resync._reset_for_tests()
    yield pg_engine_with_schema
    okta.set_client_factory(None)
    group_resync._reset_for_tests()
    db_pg.dispose()


@pytest.fixture
def settings(monkeypatch):
    values = {"enabled": True, "domain": "acme.okta.com", "client_id": "0oaCLIENT", "group_prefix": ""}
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: values.get(keys[-1], default) if keys[:2] == ("group_sources", "okta") else default,
    )
    return values


@pytest.fixture
def okta_org(pg_instance, settings):
    from app.auth.group_sources import okta, okta_config, okta_keys
    from app.auth.group_sources.okta_client import OktaClient
    from src.repositories import system_secrets_repo

    pem = okta_keys.generate_signing_key()
    system_secrets_repo().upsert(okta_config.VAULT_KEY, pem)
    fake = FakeOkta(public_jwk=okta_keys.public_jwk(pem))
    okta.set_client_factory(lambda domain, client_id, key: OktaClient(domain, client_id, key, http=fake.client()))
    fake.add_user("00u1", "alice@example.com")
    fake.set_groups("00u1", [("00g1", "agnes-finance", "OKTA_GROUP")])
    fake.add_user("00uA", "okta-admin@example.com")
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


def test_first_refresh_binds_by_login_and_writes_groups(okta_org, alice):
    assert _refresh(alice) == "applied"
    assert _groups(alice["id"]) == {"okta:00g1": "agnes-finance"}
    state = _state(alice["id"])
    assert (state["external_id"], state["external_tenant"], state["login_at_link"]) == (
        "00u1",
        "acme.okta.com",
        "alice@example.com",
    )


def test_later_refreshes_go_by_stored_id_not_by_login(okta_org, alice):
    _refresh(alice)
    okta_org.users["00u1"]["profile"]["login"] = "alice.renamed@example.com"
    okta_org.calls.clear()
    okta_org.set_groups("00u1", [("00g2", "agnes-sales", "OKTA_GROUP")])
    assert _refresh(alice) == "applied"
    assert _groups(alice["id"]) == {"okta:00g2": "agnes-sales"}
    assert "GET /api/v1/users" not in okta_org.calls


def test_login_match_ignores_case(okta_org, alice):
    okta_org.users["00u1"]["profile"]["login"] = "Alice@Example.COM"
    assert _refresh(alice) == "applied"
    assert _state(alice["id"])["external_id"] == "00u1"


def test_no_okta_user_means_no_groups(okta_org, alice):
    del okta_org.users["00u1"]
    assert _refresh(alice) == "user_gone"
    assert _groups(alice["id"]) == {}
    assert _state(alice["id"]).get("external_id") is None


def test_two_okta_users_with_the_login_bind_nothing(okta_org, alice):
    okta_org.add_user("00u9", "ALICE@example.com")
    assert _refresh(alice) == "unavailable"
    assert _state(alice["id"])["last_outcome"] == "unavailable:ambiguous_login"
    assert _state(alice["id"]).get("external_id") is None


def test_empty_group_list_clears_memberships(okta_org, alice):
    _refresh(alice)
    okta_org.set_groups("00u1", [])
    assert _refresh(alice) == "applied"
    assert _groups(alice["id"]) == {}


def test_unavailable_keeps_memberships(okta_org, alice):
    _refresh(alice)
    okta_org.rate_limited = True
    assert _refresh(alice) == "unavailable"
    assert _groups(alice["id"]) == {"okta:00g1": "agnes-finance"}
    assert _state(alice["id"])["last_outcome"] == "unavailable:rate_limited"


@pytest.fixture
def group_org(okta_org, settings):
    settings["membership_mode"] = "group"
    settings["group_prefix"] = "grp_sales_"
    okta_org.group_names = {"00gA": "grp_sales_viewer", "00gB": "grp_sales_editor", "00gZ": "other_team"}
    okta_org.group_members = {"00gA": ["00u1"], "00gB": ["00u1"], "00gZ": ["00u1"]}
    return okta_org


@pytest.fixture
def fast_refresh(monkeypatch):
    from app.auth.group_sources import okta

    monkeypatch.setattr("app.auth.group_resync.RESYNC_INTERVAL_SECONDS", 0)
    monkeypatch.setattr(okta, "_RETRY_SECONDS", 0)


def test_group_mode_mirrors_discovered_groups_by_prefix(group_org, alice):
    assert _refresh(alice) == "applied"
    assert _groups(alice["id"]) == {"okta:00gA": "grp_sales_viewer", "okta:00gB": "grp_sales_editor"}
    assert set().union(*group_org.token_scopes.values()) == {"okta.groups.read"}
    assert not [c for c in group_org.calls if c.startswith("GET /api/v1/users")]


def test_synced_okta_group_is_shown_by_its_okta_name(group_org, alice):
    from app.api.access import _display_name
    from app.services.library_sharing import share_targets
    from src.repositories import user_group_members_repo

    _refresh(alice)
    rows = [r for r in user_group_members_repo().list_groups_with_meta_for_user(alice["id"]) if r["source"] == SOURCE]
    assert sorted(_display_name(r) for r in rows) == ["Editor", "Viewer"]
    assert {t.name for t in share_targets(alice["id"]) if not t.is_everyone} == {"Editor", "Viewer"}


def test_group_mode_picks_up_new_groups(group_org, alice, fast_refresh):
    _refresh(alice)
    group_org.group_names["00gC"] = "grp_sales_admin"
    group_org.group_members["00gC"] = ["00u1"]
    _refresh(alice)
    assert "okta:00gC" in _groups(alice["id"])


def test_group_mode_failed_refresh_keeps_memberships(group_org, alice, fast_refresh):
    _refresh(alice)
    group_org.fail_with = 503
    assert _refresh(alice) == "applied"
    assert _groups(alice["id"]) == {"okta:00gA": "grp_sales_viewer", "okta:00gB": "grp_sales_editor"}


def test_group_mode_one_refused_group_does_not_block_the_others(group_org, alice, fast_refresh):
    group_org.forbidden_groups = {"00gB"}
    assert _refresh(alice) == "applied"
    assert _groups(alice["id"]) == {"okta:00gA": "grp_sales_viewer"}


def test_group_mode_keeps_memberships_of_a_group_that_becomes_unreadable(group_org, alice, fast_refresh):
    _refresh(alice)
    group_org.forbidden_groups = {"00gB"}
    group_org.group_members["00gA"] = []
    assert _refresh(alice) == "applied"
    assert _groups(alice["id"]) == {"okta:00gB": "grp_sales_editor"}


def test_group_mode_creates_listed_groups_without_members_only_when_switched_on(group_org, alice, monkeypatch):
    from app import switches
    from src.repositories import user_group_members_repo, user_groups_repo

    group_org.group_names["00gC"] = "grp_sales_ops"
    group_org.group_members["00gC"] = []
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: False if name == "okta_groups_upfront" else real(name))
    _refresh(alice)
    assert user_groups_repo().get_by_name("okta:00gC") is None

    monkeypatch.setattr(switches, "switch_value", real)
    _refresh(alice)
    ops = user_groups_repo().get_by_name("okta:00gC")
    assert (ops["description"], ops["created_by"]) == ("grp_sales_ops", "system:okta-sync")
    assert user_group_members_repo().list_members_for_group(ops["id"]) == []
    assert user_groups_repo().get_by_name("okta:00gZ") is None
    assert _groups(alice["id"]) == {"okta:00gA": "grp_sales_viewer", "okta:00gB": "grp_sales_editor"}


def test_group_mode_refused_listing_without_ids_changes_nothing(group_org, alice, fast_refresh):
    _refresh(alice)
    group_org.forbid_listing = True
    from app.auth.group_sources import okta

    okta.reset_clients()
    assert _refresh(alice) == "unavailable"
    assert _state(alice["id"])["last_outcome"] == "unavailable:group_listing_forbidden"
    assert len(_groups(alice["id"])) == 2


def test_group_mode_binds_the_okta_user_on_first_match(group_org, alice):
    _refresh(alice)
    assert _state(alice["id"])["external_id"] == "00u1"


def test_group_mode_reassigned_email_does_not_inherit_groups(group_org, alice, fast_refresh):
    _refresh(alice)
    group_org.users.pop("00u1")
    group_org.add_user("00u9", "alice@example.com")
    group_org.group_members = {"00gA": ["00u9"], "00gB": [], "00gZ": []}
    assert _refresh(alice) == "conflict"
    assert _groups(alice["id"]) == {}
    assert _state(alice["id"])["external_id"] == "00u1"


def test_group_mode_follows_the_bound_user_through_an_email_change(group_org, alice, fast_refresh):
    _refresh(alice)
    group_org.users["00u1"]["profile"]["login"] = "alice.new@example.com"
    group_org.users["00u1"]["profile"]["email"] = "alice.new@example.com"
    assert _refresh(alice) == "applied"
    assert len(_groups(alice["id"])) == 2


@pytest.mark.parametrize("status", ["DEPROVISIONED", "SUSPENDED"])
def test_group_mode_deactivated_member_loses_every_group(group_org, alice, pg_instance, fast_refresh, status):
    from app.auth.group_sources import okta
    from src.repositories import google_group_sync_state_repo, users_repo

    _refresh(alice)
    group_org.users["00u1"]["status"] = status
    group_org.forbidden_groups = {"00gB"}
    assert _refresh(alice) == "user_gone"
    assert _groups(alice["id"]) == {}

    users_repo().create(id="u-bob", email="bob@example.com", name="Bob")
    google_group_sync_state_repo().mark_google_sign_in("u-bob")
    group_org.add_user("00u2", "bob@example.com", status=status)
    group_org.group_members["00gA"].append("00u2")
    bob = {"id": "u-bob", "email": "bob@example.com", "kind": "human"}
    assert _refresh(bob) == "applied"
    assert _groups("u-bob") == {}
    assert _state("u-bob").get("external_id") is None
    report = okta.probe("bob@example.com")
    assert [(r.id, r.member_count) for r in report.group_reports if r.id == "00gA"] == [("00gA", 0)]
    assert report.groups == ()


def test_group_mode_status_follows_the_latest_successful_group_read(group_org, alice, fast_refresh):
    _refresh(alice)
    group_org.users["00u1"]["status"] = "SUSPENDED"
    group_org.failing_groups = {"00gB"}
    assert _refresh(alice) == "user_gone"
    group_org.failing_groups = {"00gA", "00gB"}
    assert _refresh(alice) == "user_gone"
    assert _groups(alice["id"]) == {}
    group_org.users["00u1"]["status"] = "ACTIVE"
    group_org.failing_groups = {"00gA"}
    assert _refresh(alice) == "applied"
    assert _groups(alice["id"]) == {"okta:00gB": "grp_sales_editor"}


def test_group_mode_unbound_account_cannot_take_an_already_bound_okta_user(group_org, alice, pg_instance, fast_refresh):
    from src.repositories import google_group_sync_state_repo, users_repo

    _refresh(alice)
    users_repo().create(id="u-eve", email="eve@example.com", name="Eve")
    google_group_sync_state_repo().mark_google_sign_in("u-eve")
    group_org.users["00u1"]["profile"]["email"] = "eve@example.com"
    group_org.users["00u1"]["profile"]["login"] = "eve@example.com"
    eve = {"id": "u-eve", "email": "eve@example.com", "kind": "human"}
    assert _refresh(eve) == "unavailable"
    assert _groups("u-eve") == {}


def test_bound_user_keeps_memberships_when_the_app_loses_its_role(okta_org, alice):
    _refresh(alice)
    okta_org.sees_users = False
    assert _refresh(alice) == "unavailable"
    assert _state(alice["id"])["last_outcome"] == "unavailable:role_missing"
    assert _groups(alice["id"]) == {"okta:00g1": "agnes-finance"}
    assert _state(alice["id"])["external_id"] == "00u1"


def test_unbound_user_is_unavailable_when_the_app_sees_no_users(okta_org, alice):
    okta_org.sees_users = False
    assert _refresh(alice) == "unavailable"
    assert _state(alice["id"])["last_outcome"] == "unavailable:role_missing"
    assert _state(alice["id"]).get("external_id") is None
    assert _groups(alice["id"]) == {}


def test_suspended_user_loses_groups(okta_org, alice):
    _refresh(alice)
    okta_org.users["00u1"]["status"] = "SUSPENDED"
    assert _refresh(alice) == "user_gone"
    assert _groups(alice["id"]) == {}


def test_deleted_user_with_login_reused_is_a_conflict(okta_org, alice):
    _refresh(alice)
    del okta_org.users["00u1"]
    okta_org.add_user("00u2", "alice@example.com")
    okta_org.set_groups("00u2", [("00g7", "agnes-admins", "OKTA_GROUP")])
    assert _refresh(alice) == "conflict"
    assert _groups(alice["id"]) == {}
    assert _state(alice["id"])["external_id"] == "00u1"
    assert _refresh(alice) == "conflict"


def test_unlink_lets_the_account_rebind(okta_org, alice):
    from src.repositories import group_sync_state_repo

    _refresh(alice)
    del okta_org.users["00u1"]
    okta_org.add_user("00u2", "alice@example.com")
    okta_org.set_groups("00u2", [("00g7", "agnes-admins", "OKTA_GROUP")])
    _refresh(alice)
    group_sync_state_repo().unlink(alice["id"], SOURCE)
    assert _refresh(alice) == "applied"
    assert _state(alice["id"])["external_id"] == "00u2"
    assert _groups(alice["id"]) == {"okta:00g7": "agnes-admins"}


def test_binding_from_another_domain_is_ignored(okta_org, alice, settings):
    _refresh(alice)
    settings["domain"] = "other.okta.com"
    okta_org.domain = "other.okta.com"
    okta_org.users.clear()
    okta_org.add_user("00uX", "alice@example.com")
    okta_org.set_groups("00uX", [("00gX", "agnes-other", "OKTA_GROUP")])
    assert _refresh(alice) == "applied"
    state = _state(alice["id"])
    assert (state["external_id"], state["external_tenant"]) == ("00uX", "other.okta.com")
    assert _groups(alice["id"]) == {"okta:00gX": "agnes-other"}


def test_prefix_filters_groups_case_insensitively(okta_org, alice, settings):
    settings["group_prefix"] = "Agnes-"
    okta_org.set_groups(
        "00u1",
        [("00g1", "agnes-finance", "OKTA_GROUP"), ("00g2", "hr-all", "OKTA_GROUP"), ("00g3", "AGNES-ops", "APP_GROUP")],
    )
    _refresh(alice)
    assert _groups(alice["id"]) == {"okta:00g1": "agnes-finance", "okta:00g3": "AGNES-ops"}


def test_builtin_groups_are_skipped(okta_org, alice):
    okta_org.set_groups("00u1", [("00g0", "Everyone", "BUILT_IN"), ("00g1", "agnes-finance", "OKTA_GROUP")])
    _refresh(alice)
    assert _groups(alice["id"]) == {"okta:00g1": "agnes-finance"}


def test_okta_admin_group_grants_no_admin(okta_org, alice):
    from src.repositories import user_group_members_repo

    okta_org.set_groups("00u1", [("00gA", "Admin", "OKTA_GROUP")])
    _refresh(alice)
    names = {r["name"] for r in user_group_members_repo().list_groups_with_meta_for_user(alice["id"])}
    assert "okta:00gA" in names and "Admin" not in names


ADMIN_GROUP = "00gADM"


@pytest.fixture
def admin_org(okta_org, settings, pg_instance):
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import user_groups_repo

    user_groups_repo().ensure_system(SYSTEM_ADMIN_GROUP, "System: full access to all data and admin actions")
    settings["admin_group"] = ADMIN_GROUP
    okta_org.set_groups("00u1", [("00g1", "agnes-finance", "OKTA_GROUP"), (ADMIN_GROUP, "agnes-admins", "OKTA_GROUP")])
    return okta_org


def _held(user_id: str) -> set[tuple[str, str]]:
    from src.repositories import user_group_members_repo

    return {(r["name"], r["source"]) for r in user_group_members_repo().list_groups_with_meta_for_user(user_id)}


def test_member_of_the_admin_group_gets_admin_until_the_source_is_turned_off(admin_org, alice):
    from src.repositories import group_sync_state_repo

    assert _refresh(alice) == "applied"
    assert _held(alice["id"]) == {
        ("okta:00g1", SOURCE),
        (f"okta:{ADMIN_GROUP}", SOURCE),
        ("Admin", SOURCE),
    }
    assert group_sync_state_repo().purge_source(SOURCE) == 3
    assert _held(alice["id"]) == set()


def test_only_the_configured_group_id_maps_to_admin(admin_org, alice, settings):
    admin_org.set_groups("00u1", [("00g1", "agnes-finance", "OKTA_GROUP")])
    _refresh(alice)
    assert ("Admin", SOURCE) not in _held(alice["id"])

    admin_org.set_groups("00u1", [("00gX", "Admin", "OKTA_GROUP")])
    _refresh(alice)
    assert _held(alice["id"]) == {("okta:00gX", SOURCE)}

    admin_org.set_groups("00u1", [(ADMIN_GROUP, "agnes-admins", "OKTA_GROUP")])
    settings["admin_group"] = ""
    _refresh(alice)
    assert _held(alice["id"]) == {(f"okta:{ADMIN_GROUP}", SOURCE)}


def test_foreign_group_with_same_key_is_not_adopted(okta_org, alice):
    from src.repositories import user_groups_repo

    user_groups_repo().create("okta:00g1", description="made by hand", created_by="admin1")
    _refresh(alice)
    assert _groups(alice["id"]) == {}


def test_renamed_okta_group_keeps_its_key_and_updates_its_label(okta_org, alice):
    _refresh(alice)
    okta_org.set_groups("00u1", [("00g1", "agnes-finance-emea", "OKTA_GROUP")])
    _refresh(alice)
    assert _groups(alice["id"]) == {"okta:00g1": "agnes-finance-emea"}


def test_a_superseded_refresh_leaves_the_group_label_unchanged(okta_org, alice):
    from datetime import datetime

    from app.auth.group_sources import okta
    from app.auth.group_sources.apply import apply_fetch

    _refresh(alice)
    okta_org.set_groups("00u1", [("00g1", "agnes-finance-emea", "OKTA_GROUP")])
    stale = okta.fetch(alice["id"], alice["email"])
    outcome = apply_fetch(SOURCE, okta.ADDED_BY, alice["id"], stale, datetime(2000, 1, 1, tzinfo=UTC))
    assert outcome == "superseded"
    assert _groups(alice["id"]) == {"okta:00g1": "agnes-finance"}


def test_password_account_gets_nothing(okta_org, pg_instance):
    from src.repositories import users_repo

    users_repo().create(id="u-bob", email="bob@example.com", name="Bob")
    okta_org.add_user("00uB", "bob@example.com")
    okta_org.set_groups("00uB", [("00g1", "agnes-finance", "OKTA_GROUP")])
    okta_org.calls.clear()
    assert _refresh({"id": "u-bob", "email": "bob@example.com"}) == "not_eligible"
    assert okta_org.calls == []


def test_one_okta_user_never_binds_to_two_accounts(okta_org, alice, pg_instance):
    from src.repositories import google_group_sync_state_repo, users_repo

    _refresh(alice)
    users_repo().create(id="u-twin", email="ALICE@example.com", name="Twin")
    google_group_sync_state_repo().mark_google_sign_in("u-twin")
    assert _refresh({"id": "u-twin", "email": "ALICE@example.com"}) == "unavailable"
    assert _state("u-twin")["last_outcome"] == "unavailable:binding_conflict"


def test_disabled_or_incomplete_source_is_not_configured(okta_org, settings):
    from app.auth.group_sources import okta

    assert okta.configured() is True
    settings["enabled"] = False
    assert okta.configured() is False
    settings["enabled"] = True
    settings["client_id"] = ""
    assert okta.configured() is False


def test_missing_key_is_unavailable_and_deletes_nothing(okta_org, alice):
    from app.auth.group_sources import okta_config
    from src.repositories import system_secrets_repo

    _refresh(alice)
    system_secrets_repo().delete(okta_config.VAULT_KEY)
    assert _refresh(alice) == "unavailable"
    assert _groups(alice["id"]) == {"okta:00g1": "agnes-finance"}


def test_google_memberships_are_untouched(okta_org, alice):
    from src.repositories import user_group_members_repo, user_groups_repo

    google = user_groups_repo().ensure("team@example.com", created_by="system:google-sync")["id"]
    user_group_members_repo().add_member(alice["id"], google, "google_sync", "system:google-sync")
    _refresh(alice)
    okta_org.set_groups("00u1", [])
    _refresh(alice)
    rows = user_group_members_repo().list_groups_with_meta_for_user(alice["id"])
    assert {(r["name"], r["source"]) for r in rows} == {("team@example.com", "google_sync")}


def test_request_path_schedules_okta_when_enabled(okta_org, alice, monkeypatch):
    from app.auth import group_resync

    submitted: list[tuple] = []

    class _Executor:
        def submit(self, fn, *args):
            submitted.append(args)

    monkeypatch.setattr(group_resync, "_get_executor", lambda *_: _Executor())
    assert group_resync.schedule_if_stale(alice) is True
    assert submitted == [("u-alice", "alice@example.com", SOURCE)]


def test_probe_reports_groups_without_writing(okta_org, alice, settings):
    from app.auth.group_sources import okta

    settings["group_prefix"] = "agnes-"
    okta_org.set_groups("00u1", [("00g1", "agnes-finance", "OKTA_GROUP"), ("00g2", "hr-all", "OKTA_GROUP")])
    result = okta.probe("alice@example.com")
    assert (result.ok, result.okta_user_id) == (True, "00u1")
    assert [(g.name, g.mirrored) for g in result.groups] == [("agnes-finance", True), ("hr-all", False)]
    assert _groups(alice["id"]) == {} and _state(alice["id"]) == {}


@pytest.mark.parametrize(
    "mutate, code",
    [
        (lambda o: setattr(o, "has_admin_role", False), "role_missing"),
        (lambda o: setattr(o, "granted_scopes", set()), "scope_not_granted"),
        (lambda o: o.users.pop("00u1"), "user_not_found"),
        (lambda o: setattr(o, "sees_users", False), "role_missing"),
    ],
)
def test_probe_says_what_to_fix(okta_org, mutate, code):
    from app.auth.group_sources import okta

    mutate(okta_org)
    result = okta.probe("alice@example.com")
    assert (result.ok, result.error_code) == (False, code)


def test_a_raising_source_does_not_stop_another_from_being_scheduled(okta_org, alice, monkeypatch):
    import dataclasses

    from app.auth import group_resync
    from app.auth.group_sources import okta

    def _unreadable() -> bool:
        raise RuntimeError("settings unreadable")

    broken = dataclasses.replace(okta.spec(), name="broken_source", configured=_unreadable)
    monkeypatch.setattr(group_resync, "_sources", lambda: {broken.name: broken, SOURCE: okta.spec()})
    submitted: list[tuple] = []

    class _Executor:
        def submit(self, fn, *args):
            submitted.append(args)

    monkeypatch.setattr(group_resync, "_get_executor", lambda *_: _Executor())
    assert group_resync.schedule_if_stale(alice) is True
    assert submitted == [("u-alice", "alice@example.com", SOURCE)]


def test_password_account_is_recorded_as_not_eligible_and_counted(okta_org, pg_instance):
    from src.repositories import group_sync_state_repo, users_repo

    users_repo().create(id="u-bob", email="bob@example.com", name="Bob")
    okta_org.add_user("00uB", "bob@example.com")
    assert _refresh({"id": "u-bob", "email": "bob@example.com"}) == "not_eligible"
    assert _state("u-bob")["last_outcome"] == "not_eligible"
    assert _groups("u-bob") == {}
    assert group_sync_state_repo().stats(SOURCE)["not_eligible_users"] == 1
