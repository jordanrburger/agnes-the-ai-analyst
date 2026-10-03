from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _post(seeded_app, okta: dict):
    return seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"group_sources": {"okta": okta}}},
        headers=_auth(seeded_app["admin_token"]),
    )


def test_section_is_declared():
    from app.api import admin

    assert "group_sources" in admin._STATIC_EDITABLE_SECTIONS
    assert admin._SECTION_BASELINE_EFFECT["group_sources"] == "live"
    fields = admin._KNOWN_FIELDS["group_sources"]["okta"]["fields"]
    assert set(fields) == {"enabled", "domain", "client_id", "group_prefix"}


def test_enabling_through_the_generic_editor_is_refused(seeded_app):
    resp = _post(seeded_app, {"enabled": True})
    assert resp.status_code == 422, resp.text
    assert "group-source okta enable" in str(resp.json()["detail"])


def test_bad_domain_is_refused(seeded_app):
    resp = _post(seeded_app, {"domain": "https://acme.okta.com"})
    assert resp.status_code == 422, resp.text


def test_unknown_key_is_refused(seeded_app):
    resp = _post(seeded_app, {"signing_key": "x"})
    assert resp.status_code == 422, resp.text


def test_valid_settings_are_saved_and_read_back(seeded_app):
    from app.auth.group_sources import okta_config

    resp = _post(seeded_app, {"domain": "acme.okta.com", "client_id": "0oa1", "group_prefix": "agnes-"})
    assert resp.status_code == 200, resp.text
    cfg = okta_config.load()
    assert (cfg.domain, cfg.client_id, cfg.group_prefix, cfg.enabled) == ("acme.okta.com", "0oa1", "agnes-", False)
