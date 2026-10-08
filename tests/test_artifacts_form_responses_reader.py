from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.artifacts import pages
from app.artifacts.reader_auth import VIEWER_COOKIE
from src.artifacts.secrets import hash_secret, mint_viewer_cookie
from tests.artifacts import reader_fixtures as _fx

COOKIE = "__Host-" + VIEWER_COOKIE
HOST = _fx.HOST
BASE_URL = _fx.BASE_URL
artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state

SHARE = "sharE1"
ANALYST = "analyst1"
ORIGIN = {"Origin": BASE_URL, "Accept": "application/json"}


@pytest.fixture
def coordination_reset():
    from app.coordination.factory import reset_coordination_for_tests

    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


@pytest.fixture
def reader(shared_app, seeded_app, artifacts_on, reader_state, coordination_reset) -> TestClient:
    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST, form_responses=True)
    return TestClient(shared_app, base_url=BASE_URL)


def _signed_in(client: TestClient, *, view_as: bool = False) -> TestClient:
    client.cookies.set(COOKIE, mint_viewer_cookie(ANALYST, HOST, view_as=view_as), domain=HOST)
    return client


def _calls(reader_state) -> list:
    return reader_state["service"].comment_calls


def test_respond_page_signed_in_renders_with_chrome_headers(reader):
    response = _signed_in(reader).get(f"/p/{SHARE}/respond")
    assert response.status_code == 200
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["cross-origin-opener-policy"] == "same-origin"
    assert "Analyst" in response.text
    assert 'id="rs-send"' in response.text
    assert "/_static/markdown-safe.js" in response.text


def test_respond_page_switch_off_shows_disabled_state(reader, reader_state):
    reader_state["artifact"]["form_responses"] = False
    body = _signed_in(reader).get(f"/p/{SHARE}/respond").text
    assert "does not accept answers" in body
    assert 'id="rs-send"' not in body


def test_respond_page_view_as_offers_nothing_to_send(reader):
    body = _signed_in(reader, view_as=True).get(f"/p/{SHARE}/respond").text
    assert "read-only" in body
    assert 'id="rs-send"' not in body


def test_respond_page_for_anonymous_on_public_link_asks_to_sign_in(reader, reader_state):
    reader_state["artifact"]["visibility"] = "public"
    response = reader.get(f"/p/{SHARE}/respond")
    assert response.status_code == 200
    assert "Sign in" in response.text
    assert 'id="rs-send"' not in response.text


def test_respond_page_for_anonymous_on_instance_artifact_goes_through_sign_in(reader):
    response = reader.get(f"/p/{SHARE}/respond")
    assert response.status_code == 401
    assert 'id="rs-send"' not in response.text


def test_respond_page_on_final_artifact_still_offers_send(reader, reader_state):
    reader_state["artifact"]["status"] = "final"
    body = _signed_in(reader).get(f"/p/{SHARE}/respond").text
    assert 'id="rs-send"' in body


def test_respond_page_audience_follows_comment_visibility(reader, reader_state):
    reader_state["artifact"]["comments_visible"] = False
    assert "authors and editors" in _signed_in(reader).get(f"/p/{SHARE}/respond").text


def test_post_responses_creates_form_comment(reader, reader_state):
    response = _signed_in(reader).post(
        f"/p/{SHARE}/responses", json={"title": "Q1", "body": "Yes", "version": 1}, headers=ORIGIN
    )
    assert response.status_code == 201
    [(kind, kwargs)] = _calls(reader_state)
    assert kind == "create"
    assert kwargs["origin"] == "form"
    assert kwargs["body"] == "Yes"
    assert kwargs["title"] == "Q1"
    assert kwargs["version_number"] == 1
    assert kwargs["actor"]["id"] == ANALYST


@pytest.mark.parametrize("version", [99, "x", True, None])
def test_post_responses_unknown_version_falls_back_to_head(reader, reader_state, version):
    response = _signed_in(reader).post(
        f"/p/{SHARE}/responses", json={"body": "Yes", "version": version}, headers=ORIGIN
    )
    assert response.status_code == 201
    assert _calls(reader_state)[0][1]["version_number"] is None


def test_post_responses_anonymous_is_refused(reader, reader_state):
    reader_state["artifact"]["visibility"] = "public"
    response = reader.post(f"/p/{SHARE}/responses", json={"body": "Yes"}, headers=ORIGIN)
    assert response.status_code == 403
    assert response.json()["error"] == "sign_in_required"
    assert _calls(reader_state) == []


def test_post_responses_view_as_is_refused(reader, reader_state):
    response = _signed_in(reader, view_as=True).post(f"/p/{SHARE}/responses", json={"body": "Yes"}, headers=ORIGIN)
    assert response.status_code == 403
    assert response.json()["error"] == "view_as_read_only"
    assert _calls(reader_state) == []


def test_post_responses_switch_off_is_refused(reader, reader_state):
    reader_state["artifact"]["form_responses"] = False
    response = _signed_in(reader).post(f"/p/{SHARE}/responses", json={"body": "Yes"}, headers=ORIGIN)
    assert response.status_code == 409
    assert response.json()["error"] == "form_responses_disabled"
    assert _calls(reader_state) == []


def test_post_responses_comments_limited_reader_is_refused(reader, reader_state):
    reader_state["artifact"].update(comments_open=False, visibility="public", owner_user_id="owner-1")
    response = _signed_in(reader).post(f"/p/{SHARE}/responses", json={"body": "Yes"}, headers=ORIGIN)
    assert response.status_code == 403
    assert _calls(reader_state) == []


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ("x" * 32769, "form_response_too_large"),
        ("é" * 16385, "form_response_too_large"),
        ("", "form_response_empty"),
        ("  \n", "form_response_empty"),
    ],
)
def test_post_responses_body_limits(reader, reader_state, body, code):
    response = _signed_in(reader).post(f"/p/{SHARE}/responses", json={"body": body}, headers=ORIGIN)
    assert response.status_code == 422
    assert response.json()["error"] == code
    assert _calls(reader_state) == []


def test_post_responses_body_at_the_limit_is_accepted(reader, reader_state):
    response = _signed_in(reader).post(f"/p/{SHARE}/responses", json={"body": "x" * 32768}, headers=ORIGIN)
    assert response.status_code == 201


def test_post_responses_missing_body_key_is_empty(reader):
    response = _signed_in(reader).post(f"/p/{SHARE}/responses", json={"title": "t"}, headers=ORIGIN)
    assert response.status_code == 422


@pytest.mark.parametrize("origin", ["null", "https://evil.example"])
def test_post_responses_refuses_null_and_foreign_origin(reader, reader_state, origin):
    response = _signed_in(reader).post(
        f"/p/{SHARE}/responses", json={"body": "Yes"}, headers={"Origin": origin, "Accept": "application/json"}
    )
    assert response.status_code in (400, 403)
    assert _calls(reader_state) == []


def test_post_responses_without_origin_is_refused(reader, reader_state):
    response = _signed_in(reader).post(
        f"/p/{SHARE}/responses", json={"body": "Yes"}, headers={"Accept": "application/json"}
    )
    assert response.status_code in (400, 403)
    assert _calls(reader_state) == []


def test_post_responses_calls_the_service_once_so_the_rate_limit_is_charged_once(reader, reader_state):
    _signed_in(reader).post(f"/p/{SHARE}/responses", json={"body": "Yes"}, headers=ORIGIN)
    assert len(_calls(reader_state)) == 1


def test_post_responses_on_final_artifact_answers_the_service_refusal(reader, reader_state, monkeypatch):
    from src.artifacts.errors import ArtifactError

    reader_state["artifact"]["status"] = "final"

    def refuse(**kwargs):
        raise ArtifactError("artifact_final", 409, "this artifact is final")

    monkeypatch.setattr(reader_state["service"], "create_comment", refuse)
    response = _signed_in(reader).post(f"/p/{SHARE}/responses", json={"body": "Yes"}, headers=ORIGIN)
    assert response.status_code in (403, 409)


def test_helper_tag_injected_for_data_mode_none_when_switch_on(reader):
    body = _signed_in(reader).get(f"/p/{SHARE}").text
    assert '/_static/agnes-artifact.js"' in body
    assert 'data-form-responses="1"' in body
    assert 'data-token=""' in body
    assert 'data-version="1"' in body


def test_helper_tag_absent_when_switch_off(reader, reader_state):
    reader_state["artifact"]["form_responses"] = False
    assert "agnes-artifact.js" not in _signed_in(reader).get(f"/p/{SHARE}").text


def test_helper_tag_injected_for_anonymous_reader_of_public_link(reader, reader_state):
    reader_state["artifact"]["visibility"] = "public"
    body = reader.get(f"/p/{SHARE}").text
    assert 'data-form-responses="1"' in body
    assert 'data-token=""' in body


def test_live_data_tag_keeps_its_shape_without_the_switch():
    tag = pages.live_data_script_tag("s1", "tok", ttl_s=900)
    assert "data-form-responses" not in tag
    assert "data-version" not in tag
    assert 'data-token="tok"' in tag


def test_respond_script_is_served_and_uses_only_the_shared_sanitizer():
    from pathlib import Path

    source = Path("app/web/static/artifacts/respond.js").read_text()
    assert "AgnesMarkdown.render" in source
    assert "marked.parse" not in source
    assert source.count("innerHTML") == 1
    assert "eval(" not in source and "document.write" not in source


def test_respond_page_on_password_protected_artifact_challenges_a_locked_reader(reader, reader_state):
    reader_state["artifact"].update(owner_user_id="owner-1", visibility="public", password_hash=hash_secret("partner-2027"), password_epoch=1)
    response = _signed_in(reader).get(f"/p/{SHARE}/respond", headers={"Accept": "text/html"})
    assert response.status_code == 401
    assert f'action="/p/{SHARE}/unlock"' in response.text
    assert 'id="rs-send"' not in response.text
    assert _calls(reader_state) == []


def test_post_responses_on_password_protected_artifact_challenges_a_locked_reader(reader, reader_state):
    reader_state["artifact"].update(owner_user_id="owner-1", visibility="public", password_hash=hash_secret("partner-2027"), password_epoch=1)
    response = _signed_in(reader).post(f"/p/{SHARE}/responses", json={"body": "Yes"}, headers=ORIGIN)
    assert response.status_code == 401
    assert _calls(reader_state) == []


def test_comments_listing_carries_origin_for_form_and_comment_threads(reader, reader_state):
    base = {"version_number": 1, "body": "x", "status": "open", "created_at": "2026-10-01"}
    reader_state["service"].threads = [
        {**base, "id": "t1", "kind": "document", "origin": "form"},
        {**base, "id": "t2", "kind": "document"},
    ]
    response = _signed_in(reader).get(f"/p/{SHARE}/comments", headers=ORIGIN)
    assert response.status_code == 200, response.text
    origins = {t["id"]: t["origin"] for t in response.json()["threads"]}
    assert origins == {"t1": "form", "t2": "comment"}
