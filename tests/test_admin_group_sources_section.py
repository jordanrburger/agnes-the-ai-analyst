from __future__ import annotations

import pytest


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


def _enable_in_overlay(**values):
    from app.api.admin_group_sources import _write

    _write({"domain": "acme.okta.com", "client_id": "0oa1", "group_prefix": "agnes-", "enabled": True, **values})


def _stored():
    from app.auth.group_sources import okta_config

    return okta_config.load()


def test_resubmitting_the_stored_values_is_accepted(seeded_app):
    _enable_in_overlay()
    before = _stored()
    resp = _post(
        seeded_app, {"domain": " ACME.okta.com ", "client_id": "0oa1 ", "group_prefix": "agnes-", "enabled": True}
    )
    assert resp.status_code == 200, resp.text
    assert _stored() == before
    assert before.enabled is True


def test_resubmitting_the_unset_defaults_is_accepted(seeded_app):
    resp = _post(seeded_app, {"domain": "", "client_id": "", "group_prefix": "", "enabled": False})
    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize(
    "change",
    [
        {"domain": "other.okta.com"},
        {"client_id": "0oa2"},
        {"group_prefix": "team-"},
        {"enabled": False},
        {"client_id": "0oa2", "enabled": True},
    ],
)
def test_any_change_through_the_generic_editor_is_refused_and_changes_nothing(seeded_app, change):
    _enable_in_overlay()
    before = _stored()
    resp = _post(seeded_app, change)
    assert resp.status_code == 422, resp.text
    detail = str(resp.json()["detail"])
    assert "Group sources panel" in detail and "agnes admin group-source okta" in detail
    assert _stored() == before


def test_new_settings_on_an_unconfigured_source_are_refused(seeded_app):
    resp = _post(seeded_app, {"domain": "acme.okta.com", "client_id": "0oa1", "group_prefix": "agnes-"})
    assert resp.status_code == 422, resp.text
    assert _stored().domain == ""


@pytest.mark.parametrize("section", [[], 5, "okta"])
def test_a_section_that_is_not_a_mapping_is_refused(seeded_app, section):
    resp = seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"group_sources": section}},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 422, resp.text


@pytest.mark.parametrize("okta", [[], 5, "on"])
def test_an_okta_entry_that_is_not_a_mapping_is_refused(seeded_app, okta):
    resp = _post(seeded_app, okta)
    assert resp.status_code == 422, resp.text


def test_a_save_validated_before_a_turn_off_and_written_after_it_is_refused(seeded_app, monkeypatch):
    from app.api import admin

    _enable_in_overlay()
    validate = admin._validate_group_sources_section
    calls = []

    def turned_off_after_first_check(sections):
        validate(sections)
        calls.append(1)
        if len(calls) == 1:
            _enable_in_overlay(enabled=False)

    monkeypatch.setattr(admin, "_validate_group_sources_section", turned_off_after_first_check)
    resp = _post(
        seeded_app, {"domain": "acme.okta.com", "client_id": "0oa1", "group_prefix": "agnes-", "enabled": True}
    )
    assert resp.status_code == 422, resp.text
    assert "group-source okta enable" in str(resp.json()["detail"])
    assert _stored().enabled is False
