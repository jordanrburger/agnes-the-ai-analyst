from __future__ import annotations

import pytest

from tests._fake_okta import FakeOkta


@pytest.fixture
def settings(monkeypatch):
    values = {
        "enabled": True,
        "domain": "acme.okta.com",
        "client_id": "0oaCLIENT",
        "group_prefix": "grp_sales_",
        "membership_mode": "group",
        "groups": [],
    }
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: values.get(keys[-1], default) if keys[:2] == ("group_sources", "okta") else default,
    )
    return values


@pytest.fixture
def org(settings, monkeypatch):
    from app.auth.group_sources import okta, okta_config, okta_keys
    from app.auth.group_sources.okta_client import OktaClient

    pem = okta_keys.generate_signing_key()
    fake = FakeOkta(public_jwk=okta_keys.public_jwk(pem))
    monkeypatch.setattr(okta_config, "signing_key_pem", lambda: pem)
    okta.set_client_factory(lambda domain, client_id, key: OktaClient(domain, client_id, key, http=fake.client()))
    fake.add_user("00u1", "Alice@Example.com")
    fake.add_user("00u2", "bob@example.com")
    fake.group_names = {"00gA": "grp_sales_viewer", "00gB": "grp_sales_editor", "00gZ": "other_team"}
    fake.group_members = {"00gA": ["00u1", "00u2"], "00gB": ["00u1"]}
    yield fake
    okta.set_client_factory(None)


def _keys(result) -> dict[str, str]:
    return {g.key: g.label for g in result.groups}


def test_groups_setting_parses_lists_and_comma_text():
    from app.auth.group_sources import okta_config

    assert okta_config.parse_groups("00gA, 00gB 00gA") == ("00gA", "00gB")
    assert okta_config.parse_groups([" 00gA ", "", "00gB"]) == ("00gA", "00gB")
    assert okta_config.parse_groups(None) == ()
    assert okta_config.groups_error(("00gA",)) is None
    assert okta_config.groups_error(("grp sales",)) is not None


def test_mode_follows_membership_mode(settings):
    from app.auth.group_sources import okta_config

    assert okta_config.load().group_centric is True
    settings["membership_mode"] = ""
    assert okta_config.load().group_centric is False


def test_client_pages_members_through_the_link_header(org):
    from app.auth.group_sources import okta_keys
    from app.auth.group_sources.okta_client import GROUPS_SCOPE, OktaClient

    for i in range(5):
        org.add_user(f"00x{i}", f"user{i}@example.com")
    org.group_members["00gA"] = [f"00x{i}" for i in range(5)]
    org.page_size = 2
    pem = okta_keys.generate_signing_key()
    org.public_jwk = okta_keys.public_jwk(pem)
    client = OktaClient(org.domain, org.client_id, pem, http=org.client())
    client.set_scope(GROUPS_SCOPE)
    members = client.list_group_members("00gA")
    assert [m.login for m in members] == [f"user{i}@example.com" for i in range(5)]
    assert org.calls.count("GET /api/v1/groups/00gA/users") == 3


def test_fetch_maps_a_login_to_group_names_case_insensitively(org):
    from app.auth.group_sources import okta

    result = okta.fetch("u1", "ALICE@example.com")
    assert _keys(result) == {"okta:00gA": "grp_sales_viewer", "okta:00gB": "grp_sales_editor"}
    assert _keys(okta.fetch("u2", "bob@example.com")) == {"okta:00gA": "grp_sales_viewer"}
    assert _keys(okta.fetch("u3", "nobody@example.com")) == {}


def test_fetch_requests_the_groups_scope_and_makes_no_per_user_calls(org):
    from app.auth.group_sources import okta

    okta.fetch("u1", "alice@example.com")
    assert set().union(*org.token_scopes.values()) == {"okta.groups.read"}
    assert not [c for c in org.calls if c.startswith("GET /api/v1/users")]


def test_membership_is_cached_between_sign_ins(org):
    from app.auth.group_sources import okta

    okta.fetch("u1", "alice@example.com")
    before = len(org.calls)
    okta.fetch("u2", "bob@example.com")
    assert len(org.calls) == before


def test_fallback_group_name_falls_back_to_the_id(org, settings):
    from app.auth.group_sources import okta

    org.forbid_listing = True
    org.hide_group_names = True
    settings["groups"] = ["00gA"]
    assert _keys(okta.fetch("u1", "alice@example.com")) == {"okta:00gA": "00gA"}


def test_a_group_never_read_makes_the_fetch_unavailable(org):
    from app.auth.group_sources import okta
    from app.auth.group_sources.types import Unavailable

    org.forbidden_groups = {"00gB"}
    assert okta.fetch("u1", "alice@example.com") == Unavailable("group_forbidden")


def test_new_groups_appear_on_the_next_refresh(org, monkeypatch):
    from app.auth.group_sources import okta

    assert set(_keys(okta.fetch("u1", "alice@example.com"))) == {"okta:00gA", "okta:00gB"}
    org.group_names["00gC"] = "grp_sales_admin"
    org.group_members["00gC"] = ["00u1"]
    monkeypatch.setattr("app.auth.group_resync.RESYNC_INTERVAL_SECONDS", 0)
    assert set(_keys(okta.fetch("u1", "alice@example.com"))) == {"okta:00gA", "okta:00gB", "okta:00gC"}


def test_discovery_pages_the_group_listing(org):
    from app.auth.group_sources import okta

    org.page_size = 1
    assert set(_keys(okta.fetch("u1", "alice@example.com"))) == {"okta:00gA", "okta:00gB"}
    assert "okta:00gZ" not in _keys(okta.fetch("u1", "alice@example.com"))


def test_refused_listing_falls_back_to_the_configured_ids(org, settings):
    from app.auth.group_sources import okta

    org.forbid_listing = True
    settings["groups"] = ["00gA"]
    assert _keys(okta.fetch("u1", "alice@example.com")) == {"okta:00gA": "grp_sales_viewer"}
    result = okta.probe("alice@example.com")
    assert (result.ok, result.discovery_path, result.listing_error) == (True, "fallback", "group_listing_forbidden")


def test_refused_listing_without_ids_is_unavailable(org):
    from app.auth.group_sources import okta
    from app.auth.group_sources.types import Unavailable

    org.forbid_listing = True
    assert okta.fetch("u1", "alice@example.com") == Unavailable("group_listing_forbidden")


def test_a_failed_refresh_keeps_the_last_known_members(org, monkeypatch):
    from app.auth.group_sources import okta

    assert len(okta.fetch("u1", "alice@example.com").groups) == 2
    org.forbidden_groups = {"00gB"}
    org.group_members["00gA"] = []
    monkeypatch.setattr("app.auth.group_resync.RESYNC_INTERVAL_SECONDS", 0)
    monkeypatch.setattr(okta, "_RETRY_SECONDS", 0)
    assert _keys(okta.fetch("u1", "alice@example.com")) == {"okta:00gB": "grp_sales_editor"}


def test_probe_reports_each_group_and_survives_a_403(org):
    from app.auth.group_sources import okta

    org.forbidden_groups = {"00gB"}
    result = okta.probe("alice@example.com")
    assert result.ok is True
    assert [(r.id, r.name, r.member_count, r.error_code) for r in result.group_reports] == [
        ("00gA", "grp_sales_viewer", 2, ""),
        ("00gB", "00gB", 0, "group_forbidden"),
    ]
    assert [g.name for g in result.groups] == ["grp_sales_viewer"]
    assert (result.discovery_path, result.listing_error) == ("discovery", "")


def test_probe_fails_when_no_group_is_readable(org):
    from app.auth.group_sources import okta

    org.forbidden_groups = {"00gA", "00gB"}
    result = okta.probe("alice@example.com")
    assert (result.ok, result.error_code) == (False, "group_forbidden")


def test_probe_with_no_matching_group_fails(org, settings):
    from app.auth.group_sources import okta

    settings["group_prefix"] = "nothing_"
    assert okta.probe("alice@example.com").error_code == "no_groups_found"


def test_without_a_group_list_the_per_user_mode_is_unchanged(org, settings):
    from app.auth.group_sources import okta

    settings["membership_mode"] = "user"
    org.set_groups("00u1", [("00g9", "agnes-finance", "OKTA_GROUP")])
    result = okta.probe("alice@example.com")
    assert (result.ok, result.okta_user_id, result.group_reports) == (True, "00u1", ())
    assert set().union(*org.token_scopes.values()) == {"okta.users.read"}
