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


def _enable_in_overlay(**values):
    from app.api.admin_group_sources import _write

    _write({"domain": "acme.okta.com", "client_id": "0oa1", "enabled": True, **values})


def test_new_domain_through_the_generic_editor_turns_the_source_off(seeded_app):
    from app.auth.group_sources import okta_config

    _enable_in_overlay()
    assert okta_config.load().enabled is True
    assert _post(seeded_app, {"domain": "other.okta.com"}).status_code == 200
    assert okta_config.load().enabled is False


def test_new_client_id_through_the_generic_editor_turns_the_source_off(seeded_app):
    from app.auth.group_sources import okta_config

    _enable_in_overlay()
    assert _post(seeded_app, {"client_id": "0oa2", "enabled": True}).status_code == 200
    assert okta_config.load().enabled is False


def test_unchanged_target_keeps_the_source_enabled(seeded_app):
    from app.auth.group_sources import okta_config

    _enable_in_overlay()
    resp = _post(seeded_app, {"domain": "acme.okta.com", "client_id": "0oa1", "group_prefix": "x-", "enabled": True})
    assert resp.status_code == 200, resp.text
    assert okta_config.load().enabled is True
