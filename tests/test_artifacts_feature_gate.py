from __future__ import annotations

import pytest

_OFF_GET_ROUTES = (
    "/api/artifacts",
    "/api/artifacts/tags",
    "/api/artifacts/facets",
    "/api/artifacts/people?q=ab",
    "/api/artifacts/by-share/some-share",
    "/api/artifacts/by-code/acorn-acorn-acorn-acorn",
    "/api/artifacts/art_1",
    "/api/artifacts/art_1/comments",
    "/api/artifacts/art_1/decisions",
    "/api/artifacts/art_1/watches",
    "/api/me/artifact-watches",
    "/api/me/artifact-watch-channels",
    "/api/me/artifact-follows",
    "/api/me/artifact-events",
    "/api/me/artifact-updates/settings",
    "/api/me/artifact-updates",
    "/api/me/artifact-updates/rules",
    "/api/me/artifact-updates/digests",
    "/api/design-systems",
    "/api/design-systems/some-ref",
)


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _error_code(response) -> str | None:
    detail = response.json().get("detail")
    return detail.get("error") if isinstance(detail, dict) else None


@pytest.fixture
def artifacts_off(monkeypatch):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "0")


@pytest.mark.parametrize("path", _OFF_GET_ROUTES)
def test_artifact_read_routes_answer_artifacts_disabled_while_the_switch_is_off(seeded_app, artifacts_off, path):
    r = seeded_app["client"].get(path, headers=_bearer(seeded_app["analyst_token"]))
    assert r.status_code == 404, r.text
    assert _error_code(r) == "artifacts_disabled"


def test_artifact_create_answers_artifacts_disabled_while_the_switch_is_off(seeded_app, artifacts_off):
    r = seeded_app["client"].post(
        "/api/artifacts", headers=_bearer(seeded_app["analyst_token"]), json={"title": "t", "html": "<p>x</p>"}
    )
    assert r.status_code == 404, r.text
    assert _error_code(r) == "artifacts_disabled"


def test_artifact_watch_channel_create_answers_artifacts_disabled_while_the_switch_is_off(seeded_app, artifacts_off):
    r = seeded_app["client"].post(
        "/api/me/artifact-watch-channels",
        headers=_bearer(seeded_app["analyst_token"]),
        json={"name": "n", "kind": "url", "url": "https://example.com/hook"},
    )
    assert r.status_code == 404, r.text
    assert _error_code(r) == "artifacts_disabled"


def test_admin_design_system_examples_answer_artifacts_disabled_while_the_switch_is_off(seeded_app, artifacts_off):
    r = seeded_app["client"].get("/api/admin/design-systems/examples", headers=_bearer(seeded_app["admin_token"]))
    assert r.status_code == 404, r.text
    assert _error_code(r) == "artifacts_disabled"


def test_an_unauthenticated_caller_is_still_refused_before_the_gate(seeded_app, artifacts_off):
    assert seeded_app["client"].get("/api/artifacts").status_code == 401


@pytest.mark.parametrize(
    "path",
    ("/api/artifacts", "/api/artifacts/tags", "/api/me/artifact-watches", "/api/design-systems"),
)
def test_artifact_read_routes_are_not_disabled_once_the_switch_is_on(seeded_app, monkeypatch, path):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    r = seeded_app["client"].get(path, headers=_bearer(seeded_app["analyst_token"]))
    assert _error_code(r) != "artifacts_disabled", r.text


def test_the_gate_reads_the_switch_on_every_request(seeded_app, monkeypatch):
    client = seeded_app["client"]
    headers = _bearer(seeded_app["analyst_token"])

    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    assert _error_code(client.get("/api/design-systems", headers=headers)) != "artifacts_disabled"
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "0")
    assert _error_code(client.get("/api/design-systems", headers=headers)) == "artifacts_disabled"


def test_the_design_system_resolve_route_follows_the_web_editor_switch(seeded_app, monkeypatch):
    from app import switches

    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    headers = _bearer(seeded_app["analyst_token"])
    path = "/api/design-systems/resolve?ref=ds_missing@1"
    real = switches.switch_value

    monkeypatch.setattr(switches, "switch_value", lambda name: False if name == "artifact_web_editor" else real(name))
    off = seeded_app["client"].get(path, headers=headers)
    assert off.status_code == 404 and _error_code(off) == "not_found"

    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "artifact_web_editor" else real(name))
    on = seeded_app["client"].get(path, headers=headers)
    assert _error_code(on) != "not_found"
