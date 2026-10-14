from __future__ import annotations

import pytest

from app.auth import sso_presets
from app.auth.providers.sso import evaluate_claims

TENANT_GUID = "11111111-2222-3333-4444-555555555555"
ISSUER = "https://example.okta.com"


def _entra_cfg(**overrides):
    cfg = {
        "provider_type": "entra_oidc",
        "preset": "entra",
        "tenant_id": TENANT_GUID,
        "issuer": None,
        "client_id": "app-client-id",
        "allowed_email_domains": ["example.com"],
    }
    cfg.update(overrides)
    return cfg


def _okta_cfg(**overrides):
    cfg = {
        "provider_type": "okta_oidc",
        "preset": "okta",
        "tenant_id": None,
        "issuer": ISSUER,
        "client_id": "app-client-id",
        "allowed_email_domains": ["example.com"],
    }
    cfg.update(overrides)
    return cfg


def _okta_claims(**overrides):
    claims = {
        "iss": ISSUER,
        "aud": "app-client-id",
        "sub": "00u1abcDEF",
        "email": "User@Example.com",
        "email_verified": True,
        "name": "Example User",
    }
    claims.update(overrides)
    return claims


@pytest.mark.parametrize(
    "issuer",
    [
        "https://example.okta.com",
        "https://example.okta.com/",
        "https://example.okta.com/oauth2/default",
        "https://login.example.com",
        "https://idp.example.com:8443/realms/agnes",
    ],
)
def test_issuer_accepts_absolute_https_urls(issuer):
    assert sso_presets.issuer_error(issuer) is None


@pytest.mark.parametrize(
    "issuer",
    [
        "",
        "   ",
        "example.okta.com",
        "http://example.okta.com",
        "https://example.okta.com?x=1",
        "https://example.okta.com#frag",
        "https://example.okta.com?",
        "https://user:pw@example.okta.com",
        "https://10.0.0.5",
        "https://[::1]",
        "https://example.okta.com/.well-known/openid-configuration",
        "https://exam ple.okta.com",
        "https://",
    ],
)
def test_issuer_refuses_everything_that_is_not_a_bare_https_issuer(issuer):
    assert sso_presets.issuer_error(issuer) is not None


def test_preset_error_names_the_allowed_values():
    assert sso_presets.preset_error("okta") is None
    assert sso_presets.preset_error("entra") is None
    assert sso_presets.preset_error("generic") is None
    assert "entra, okta, generic" in (sso_presets.preset_error("saml") or "")


def test_preset_and_provider_type_map_one_to_one():
    for preset in sso_presets.PRESETS:
        assert sso_presets.PRESET_BY_PROVIDER_TYPE[sso_presets.provider_type_of(preset)] == preset
    assert sso_presets.preset_of({"provider_type": "okta_oidc"}) == "okta"
    assert sso_presets.preset_of({"provider_type": "entra_oidc"}) == "entra"
    assert sso_presets.preset_of({}) == "entra"


def test_normalize_issuer_strips_whitespace_and_trailing_slash():
    assert sso_presets.normalize_issuer("  https://example.okta.com/  ") == "https://example.okta.com"
    assert sso_presets.normalize_issuer(None) == ""


def test_discovery_url_per_preset():
    assert sso_presets.discovery_url(_entra_cfg()) == (
        f"https://login.microsoftonline.com/{TENANT_GUID}/v2.0/.well-known/openid-configuration"
    )
    assert sso_presets.discovery_url(_okta_cfg()) == "https://example.okta.com/.well-known/openid-configuration"
    assert sso_presets.discovery_url(_okta_cfg(issuer="https://example.okta.com/oauth2/default/")) == (
        "https://example.okta.com/oauth2/default/.well-known/openid-configuration"
    )
    assert sso_presets.discovery_url(_okta_cfg(provider_type="generic_oidc", issuer="https://idp.example.com")) == (
        "https://idp.example.com/.well-known/openid-configuration"
    )


def test_entra_tenant_is_quoted_into_one_path_segment():
    url = sso_presets.discovery_url(_entra_cfg(tenant_id="a/b?c"))
    assert "a%2Fb%3Fc" in url
    assert url.count("/.well-known/") == 1


def test_authorize_params_select_account_is_entra_only():
    assert sso_presets.authorize_params(_entra_cfg()) == {"prompt": "select_account"}
    assert sso_presets.authorize_params(_okta_cfg()) == {}
    assert sso_presets.authorize_params(_okta_cfg(provider_type="generic_oidc")) == {}


def test_idp_registration_carries_the_redirect_uri_and_claims():
    reg = sso_presets.idp_registration("okta", "https://agnes.example.com/auth/sso/callback")
    assert reg["redirect_uri"] == "https://agnes.example.com/auth/sso/callback"
    assert reg["scopes"] == "openid email profile"
    assert reg["subject_claim"] == "sub"
    assert reg["realm_claim"] == "iss"
    assert {"sub", "iss", "aud", "email"} <= set(reg["required_claims"])
    entra = sso_presets.idp_registration("entra", "https://agnes.example.com/auth/sso/callback")
    assert entra["subject_claim"] == "oid"
    assert entra["realm_claim"] == "tid"


def test_okta_claims_happy_path_maps_sub_and_issuer_and_lowercases_email():
    error, email, subject, realm = evaluate_claims(_okta_claims(), _okta_cfg())
    assert error is None
    assert email == "user@example.com"
    assert subject == "00u1abcDEF"
    assert realm == ISSUER


def test_okta_claims_accept_issuer_with_trailing_slash_on_either_side():
    assert evaluate_claims(_okta_claims(iss=ISSUER + "/"), _okta_cfg())[0] is None
    assert evaluate_claims(_okta_claims(), _okta_cfg(issuer=ISSUER + "/"))[0] is None


def test_okta_claims_accept_a_list_audience_naming_the_client():
    assert evaluate_claims(_okta_claims(aud=["other", "app-client-id"]), _okta_cfg())[0] is None


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"email": ""}, "sso_no_email"),
        ({"email": "not-an-address"}, "sso_no_email"),
        ({"email_verified": False}, "sso_email_unverified"),
        ({"sub": ""}, "sso_no_subject"),
        ({"iss": "https://other.okta.com"}, "sso_wrong_issuer"),
        ({"iss": ""}, "sso_wrong_issuer"),
        ({"iss": "https://example.okta.com/oauth2/default"}, "sso_wrong_issuer"),
        ({"aud": "someone-else"}, "sso_wrong_audience"),
        ({"aud": ["someone-else"]}, "sso_wrong_audience"),
        ({"aud": None}, "sso_wrong_audience"),
        ({"email": "user@evil.example"}, "domain_not_allowed"),
    ],
)
def test_okta_claims_refusals(overrides, expected):
    assert evaluate_claims(_okta_claims(**overrides), _okta_cfg())[0] == expected


def test_okta_claims_email_verified_absent_is_refused():
    claims = _okta_claims()
    del claims["email_verified"]
    assert evaluate_claims(claims, _okta_cfg())[0] == "sso_email_unverified"
    assert evaluate_claims(_okta_claims(email_verified="true"), _okta_cfg())[0] == "sso_email_unverified"


def _document(**overrides):
    doc = {
        "issuer": ISSUER,
        "authorization_endpoint": ISSUER + "/oauth2/v1/authorize",
        "token_endpoint": ISSUER + "/oauth2/v1/token",
        "jwks_uri": ISSUER + "/oauth2/v1/keys",
    }
    doc.update(overrides)
    return doc


def test_metadata_error_accepts_endpoints_on_the_issuer_host():
    assert sso_presets.metadata_error(_document(), _okta_cfg()) is None
    assert sso_presets.metadata_error(_document(token_endpoint="https://EXAMPLE.okta.com/t"), _okta_cfg()) is None
    custom = _okta_cfg(issuer="https://idp.example.com:8443/realms/agnes", provider_type="generic_oidc")
    doc = _document(
        issuer="https://idp.example.com:8443/realms/agnes",
        authorization_endpoint="https://idp.example.com:8443/realms/agnes/protocol/openid-connect/auth",
        token_endpoint="https://idp.example.com:8443/realms/agnes/protocol/openid-connect/token",
        jwks_uri="https://idp.example.com:8443/realms/agnes/protocol/openid-connect/certs",
    )
    assert sso_presets.metadata_error(doc, custom) is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"token_endpoint": "https://evil.example/token"},
        {"jwks_uri": "http://example.okta.com/oauth2/v1/keys"},
        {"authorization_endpoint": "https://example.okta.com:8443/authorize"},
        {"authorization_endpoint": ""},
        {"jwks_uri": None},
        {"token_endpoint": "https://user@example.okta.com/token"},
        {"issuer": "https://other.example"},
        {"issuer": "https://example.okta.com/oauth2/default"},
        {"issuer": ""},
        {"proxy": "http://attacker.example:3128"},
        {"verify": False},
        {"token_placement": "uri"},
    ],
)
def test_metadata_error_refuses_endpoints_off_the_issuer_host_or_not_https(overrides):
    assert sso_presets.metadata_error(_document(**overrides), _okta_cfg()) is not None


def test_metadata_error_leaves_entra_alone():
    assert sso_presets.metadata_error(_document(token_endpoint="https://evil.example/token"), _entra_cfg()) is None


def test_issuer_host_includes_the_port_and_lowercases():
    assert sso_presets.issuer_host("https://IdP.Example.com:8443/realms/x/") == "idp.example.com:8443"
    assert sso_presets.issuer_host("https://example.okta.com") == "example.okta.com"


def test_destination_error_refuses_private_and_loopback_hosts(monkeypatch):
    from tests.db_pg._sso_dns import install_fake_dns

    install_fake_dns(monkeypatch)
    assert sso_presets.destination_error(ISSUER) is None
    assert "private" in (sso_presets.destination_error("https://idp.internal") or "")
    assert "private" in (sso_presets.destination_error("https://localhost") or "")
    assert "private" in (sso_presets.destination_error("https://127.0.0.1") or "")
    assert "private" in (sso_presets.destination_error("https://169.254.169.254") or "")
    monkeypatch.setenv("AGNES_SSRF_ALLOWED_HOSTS", "idp.internal")
    assert sso_presets.destination_error("https://idp.internal") is None
    assert sso_presets.private_networks_mode("https://idp.internal") == "allow"
    assert sso_presets.private_networks_mode(ISSUER) == "refuse"


def test_generic_preset_evaluates_like_okta():
    cfg = _okta_cfg(provider_type="generic_oidc", preset="generic", issuer="https://idp.example.com")
    error, _email, subject, realm = evaluate_claims(_okta_claims(iss="https://idp.example.com"), cfg)
    assert error is None
    assert (subject, realm) == ("00u1abcDEF", "https://idp.example.com")


def test_entra_claims_still_use_oid_and_tid_never_sub():
    claims = {
        "email": "user@example.com",
        "oid": "AAAAAAAA-1111-2222-3333-BBBBBBBBBBBB",
        "tid": TENANT_GUID.upper(),
        "sub": "pairwise-sub-must-be-ignored",
        "iss": "https://login.microsoftonline.com/x/v2.0",
        "aud": "app-client-id",
    }
    error, _email, subject, realm = evaluate_claims(claims, _entra_cfg())
    assert error is None
    assert subject == "aaaaaaaa-1111-2222-3333-bbbbbbbbbbbb"
    assert realm == TENANT_GUID
    assert evaluate_claims({**claims, "tid": "00000000-0000-0000-0000-000000000001"}, _entra_cfg())[0] == (
        "sso_wrong_tenant"
    )
    assert evaluate_claims({**claims, "oid": ""}, _entra_cfg())[0] == "sso_no_subject"
