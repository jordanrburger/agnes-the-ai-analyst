from __future__ import annotations

import pytest

from tests._fake_okta import FakeOkta


@pytest.fixture
def signing_key():
    from app.auth.group_sources import okta_keys

    return okta_keys.generate_signing_key()


@pytest.fixture
def okta(signing_key):
    from app.auth.group_sources import okta_keys

    fake = FakeOkta(public_jwk=okta_keys.public_jwk(signing_key))
    fake.add_user("00u1", "alice@example.com")
    fake.set_groups("00u1", [("00g1", "agnes-finance", "OKTA_GROUP"), ("00g2", "Everyone", "BUILT_IN")])
    return fake


def _client(okta, signing_key, **kwargs):
    from app.auth.group_sources.okta_client import OktaClient

    return OktaClient(
        kwargs.get("domain", okta.domain), kwargs.get("client_id", okta.client_id), signing_key, http=okta.client()
    )


def test_lists_a_users_groups_with_dpop(okta, signing_key):
    client = _client(okta, signing_key)
    groups = client.list_groups("00u1")
    assert [(g.id, g.name, g.type) for g in groups] == [
        ("00g1", "agnes-finance", "OKTA_GROUP"),
        ("00g2", "Everyone", "BUILT_IN"),
    ]
    assert okta.calls.count("POST /oauth2/v1/token") == 2


def test_token_is_reused_across_calls(okta, signing_key):
    client = _client(okta, signing_key)
    client.list_groups("00u1")
    client.get_user("00u1")
    assert okta.calls.count("POST /oauth2/v1/token") == 2


def test_works_when_dpop_is_not_required(okta, signing_key):
    okta.dpop_required = False
    client = _client(okta, signing_key)
    assert client.get_user("00u1").status == "ACTIVE"


def test_a_rotated_nonce_is_picked_up(okta, signing_key):
    client = _client(okta, signing_key)
    client.get_user("00u1")
    okta.nonce = "nonce-2"
    assert client.get_user("00u1").id == "00u1"


def test_find_by_login_ignores_case_and_returns_every_hit(okta, signing_key):
    okta.add_user("00u2", "Alice@Example.com")
    client = _client(okta, signing_key)
    assert sorted(u.id for u in client.find_by_login("ALICE@example.com")) == ["00u1", "00u2"]
    assert client.find_by_login("nobody@example.com") == []


def test_a_login_differing_only_in_case_is_found(okta, signing_key):
    client = _client(okta, signing_key)
    assert [u.id for u in client.find_by_login("ALICE@EXAMPLE.COM")] == ["00u1"]


def test_a_login_that_could_break_the_filter_is_never_sent(okta, signing_key):
    client = _client(okta, signing_key)
    assert client.find_by_login('a" or profile.login sw "') == []
    assert "GET /api/v1/users" not in okta.calls


def test_unknown_user_raises_not_found(okta, signing_key):
    from app.auth.group_sources.okta_client import OktaNotFound

    with pytest.raises(OktaNotFound):
        _client(okta, signing_key).get_user("00uMISSING")


def test_groups_are_read_across_pages(okta, signing_key):
    okta.page_size = 2
    okta.set_groups("00u1", [(f"00g{i}", f"agnes-{i}", "OKTA_GROUP") for i in range(5)])
    groups = _client(okta, signing_key).list_groups("00u1")
    assert [g.id for g in groups] == [f"00g{i}" for i in range(5)]


def test_next_link_to_another_host_is_refused(okta, signing_key, monkeypatch):
    from app.auth.group_sources.okta_client import OktaUnavailable

    okta.page_size = 1
    okta.set_groups("00u1", [("00g1", "a", "OKTA_GROUP"), ("00g2", "b", "OKTA_GROUP")])
    original = okta.handle

    def hostile(request):
        response = original(request)
        if "Link" in response.headers:
            response.headers["Link"] = '<https://evil.example.com/api/v1/users/00u1/groups?after=1>; rel="next"'
        return response

    monkeypatch.setattr(okta, "handle", hostile)
    with pytest.raises(OktaUnavailable) as raised:
        _client(okta, signing_key).list_groups("00u1")
    assert raised.value.code == "bad_response"
    assert all("evil" not in call for call in okta.calls)


@pytest.mark.parametrize(
    "mutate, code",
    [
        (lambda o: setattr(o, "rate_limited", True), "rate_limited"),
        (lambda o: setattr(o, "fail_with", 503), "server_error"),
        (lambda o: setattr(o, "granted_scopes", set()), "scope_not_granted"),
        (lambda o: setattr(o, "has_admin_role", False), "role_missing"),
        (lambda o: setattr(o, "client_id", "0oaOTHER"), "client_rejected"),
    ],
)
def test_failures_map_to_codes(okta, signing_key, mutate, code):
    from app.auth.group_sources.okta_client import OktaClient, OktaUnavailable

    client = OktaClient(okta.domain, "0oaCLIENT", signing_key, http=okta.client())
    mutate(okta)
    with pytest.raises(OktaUnavailable) as raised:
        client.list_groups("00u1")
    assert raised.value.code == code


def test_rate_limit_is_unavailable(okta, signing_key):
    from app.auth.group_sources.okta_client import OktaUnavailable

    client = _client(okta, signing_key)
    client.get_user("00u1")
    okta.rate_limited = True
    with pytest.raises(OktaUnavailable) as raised:
        client.list_groups("00u1")
    assert raised.value.code == "rate_limited"


def test_a_key_okta_does_not_know_is_rejected(okta):
    from app.auth.group_sources import okta_keys
    from app.auth.group_sources.okta_client import OktaClient, OktaUnavailable

    stranger = okta_keys.generate_signing_key()
    with pytest.raises(OktaUnavailable) as raised:
        OktaClient(okta.domain, okta.client_id, stranger, http=okta.client()).get_user("00u1")
    assert raised.value.code == "client_rejected"


def test_network_failure_is_unavailable(signing_key):
    import httpx

    from app.auth.group_sources.okta_client import OktaClient, OktaUnavailable

    def boom(request):
        raise httpx.ConnectError("down")

    http = httpx.Client(transport=httpx.MockTransport(boom))
    with pytest.raises(OktaUnavailable) as raised:
        OktaClient("acme.okta.com", "0oaCLIENT", signing_key, http=http).get_user("00u1")
    assert raised.value.code == "network"


def test_nothing_secret_reaches_the_logs_or_the_url(okta, signing_key, caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    client = _client(okta, signing_key)
    client.list_groups("00u1")
    text = caplog.text
    body_marker = signing_key.splitlines()[1]
    assert body_marker not in text
    assert all(token not in text for token in okta.tokens)
    assert all("client_assertion" not in call and "access_token" not in call for call in okta.calls)


def test_can_see_users_when_the_app_has_a_role(okta, signing_key):
    assert _client(okta, signing_key).can_see_users() is True


def test_cannot_see_users_when_okta_answers_an_empty_list(okta, signing_key):
    okta.sees_users = False
    assert _client(okta, signing_key).can_see_users() is False


class _Recorder:
    def __init__(self):
        self.closed = 0

    def close(self):
        self.closed += 1


def test_close_closes_only_a_client_it_built_itself(okta, signing_key, monkeypatch):
    from app.auth.group_sources.okta_client import OktaClient

    built = _Recorder()
    monkeypatch.setattr("src.net.ssrf_safe_client.build_client", lambda **kwargs: built)
    own = OktaClient(okta.domain, okta.client_id, signing_key)
    own._client()
    own.close()
    assert built.closed == 1

    injected = _Recorder()
    OktaClient(okta.domain, okta.client_id, signing_key, http=injected).close()
    assert injected.closed == 0


def test_evicted_client_stays_open_for_one_generation_then_closes(okta, signing_key, monkeypatch):
    from app.auth.group_sources import okta as source
    from app.auth.group_sources.okta_config import OktaConfig

    built: list[_Recorder] = []

    def build_client(**kwargs):
        built.append(_Recorder())
        return built[-1]

    monkeypatch.setattr("src.net.ssrf_safe_client.build_client", build_client)
    source.set_client_factory(None)
    try:
        first = source._client(OktaConfig(True, okta.domain, "0oaA", ""), signing_key)
        first._client()
        second = source._client(OktaConfig(True, okta.domain, "0oaB", ""), signing_key)
        second._client()
        assert [r.closed for r in built] == [0, 0]
        third = source._client(OktaConfig(True, okta.domain, "0oaC", ""), signing_key)
        third._client()
        assert [r.closed for r in built] == [1, 0, 0]
        source.reset_clients()
        assert [r.closed for r in built] == [1, 1, 0]
        source.reset_clients()
        assert [r.closed for r in built] == [1, 1, 1]
    finally:
        source.set_client_factory(None)


def test_set_client_factory_closes_current_and_retired_clients(okta, signing_key, monkeypatch):
    from app.auth.group_sources import okta as source
    from app.auth.group_sources.okta_config import OktaConfig

    built: list[_Recorder] = []

    def build_client(**kwargs):
        built.append(_Recorder())
        return built[-1]

    monkeypatch.setattr("src.net.ssrf_safe_client.build_client", build_client)
    source.set_client_factory(None)
    try:
        source._client(OktaConfig(True, okta.domain, "0oaA", ""), signing_key)._client()
        source._client(OktaConfig(True, okta.domain, "0oaB", ""), signing_key)._client()
        assert [r.closed for r in built] == [0, 0]
        source.set_client_factory(None)
        assert [r.closed for r in built] == [1, 1]
    finally:
        source.set_client_factory(None)


def test_injected_http_client_is_never_closed_by_the_cache(okta, signing_key):
    from app.auth.group_sources import okta as source
    from app.auth.group_sources.okta_client import OktaClient
    from app.auth.group_sources.okta_config import OktaConfig

    injected = _Recorder()
    source.set_client_factory(lambda domain, client_id, key: OktaClient(domain, client_id, key, http=injected))
    try:
        source._client(OktaConfig(True, okta.domain, "0oaC", ""), signing_key)
        source.reset_clients()
        source.reset_clients()
        assert injected.closed == 0
    finally:
        source.set_client_factory(None)
