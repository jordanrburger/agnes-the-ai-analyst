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


def test_probe_discovers_by_prefix_and_pages_the_listing(org):
    from app.auth.group_sources import okta

    org.page_size = 1
    result = okta.probe("alice@example.com")
    assert [r.id for r in result.group_reports] == ["00gA", "00gB"]
    assert result.discovery_path == "discovery"


def test_refused_listing_falls_back_to_the_configured_ids(org, settings):
    from app.auth.group_sources import okta

    org.forbid_listing = True
    settings["groups"] = ["00gA"]
    result = okta.probe("alice@example.com")
    assert (result.ok, result.discovery_path, result.listing_error) == (True, "fallback", "group_listing_forbidden")
    assert [r.id for r in result.group_reports] == ["00gA"]


def test_an_empty_prefix_never_lists_groups(org, settings):
    from app.auth.group_sources import okta

    settings["group_prefix"] = ""
    settings["groups"] = ["00gA"]
    result = okta.probe("alice@example.com")
    assert [r.id for r in result.group_reports] == ["00gA"]
    assert not [c for c in org.calls if c == "GET /api/v1/groups"]


def test_an_empty_prefix_without_ids_is_not_a_listing_of_everything(org, settings):
    from app.auth.group_sources import okta

    settings["group_prefix"] = ""
    assert okta.probe("alice@example.com").error_code == "no_groups_found"
    assert not [c for c in org.calls if c == "GET /api/v1/groups"]


@pytest.mark.parametrize("prefix", ['grp"', "grp\\", "gr\np"])
def test_an_unusable_prefix_is_unavailable_and_calls_nothing(org, settings, prefix):
    from app.auth.group_sources import okta, okta_config

    settings["group_prefix"] = prefix
    assert okta_config.prefix_error(prefix)
    assert okta.probe("alice@example.com").error_code == "bad_prefix"
    assert not [c for c in org.calls if c == "GET /api/v1/groups"]


def test_a_failed_listing_is_not_retried_inside_the_window(org):
    from app.auth.group_sources import okta

    org.forbid_listing = True
    cfg = okta.okta_config.load()
    client = okta._client(cfg, okta.okta_config.signing_key_pem())
    for _ in range(3):
        with pytest.raises(okta.OktaUnavailable):
            okta._group_data(cfg, client)
    assert org.calls.count("GET /api/v1/groups") == 1
