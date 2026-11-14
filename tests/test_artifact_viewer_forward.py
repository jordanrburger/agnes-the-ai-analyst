from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.artifacts import reader_fixtures as _fx
from tests.test_artifact_access_request_redirects import _reader_session
from tests.test_artifacts_handoff import (
    MAIN_URL,
    SHARE,
    _revoke,
    artifact,
    artifacts_on,
    coordination_reset,
    hosts,
    instance_artifact,
    reader_state,
)

__all__ = [
    "artifact",
    "artifacts_on",
    "coordination_reset",
    "hosts",
    "instance_artifact",
    "reader_state",
]

ID = "pub_1"
TAB = {"Accept": "text/html,application/xhtml+xml", "Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate"}


@pytest.fixture(autouse=True)
def viewer_switch(monkeypatch):
    import app.switches

    state = {"on": True}
    real = app.switches.switch_value
    monkeypatch.setattr(
        "app.switches.switch_value", lambda name: state["on"] if name == "artifact_viewer" else real(name)
    )
    return state


def _signed_in_reader(hosts, viewer_switch) -> TestClient:
    viewer_switch["on"] = False
    reader = _reader_session(hosts)
    viewer_switch["on"] = True
    return reader


@pytest.mark.parametrize(
    ("suffix", "target"),
    [
        ("", f"/artifacts/{ID}"),
        ("/v/1", f"/artifacts/{ID}?version=1"),
        ("/review", f"/artifacts/{ID}?comments=1"),
        ("/review?v=1", f"/artifacts/{ID}?version=1&comments=1"),
        ("/pages/research", f"/artifacts/{ID}?page=research"),
        ("/pages/research/v/2", f"/artifacts/{ID}?page=research&page_version=2"),
    ],
)
def test_member_opening_a_link_lands_in_the_viewer(hosts, viewer_switch, suffix, target):
    reader = _signed_in_reader(hosts, viewer_switch)
    response = reader.get(f"/p/{SHARE}{suffix}", headers=TAB, follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == f"{MAIN_URL}{target}"


@pytest.mark.parametrize(
    "headers",
    [
        {**TAB, "Sec-Fetch-Dest": "iframe"},
        {"Accept": "application/json"},
        {"Accept": "text/markdown"},
        {"Accept": "*/*"},
    ],
)
def test_frames_agents_and_scripts_keep_the_content(hosts, viewer_switch, headers):
    reader = _signed_in_reader(hosts, viewer_switch)
    response = reader.get(f"/p/{SHARE}", headers=headers, follow_redirects=False)
    assert response.status_code == 200


def test_stay_flag_keeps_the_reader_and_leaves_the_address_clean(hosts, viewer_switch):
    reader = _signed_in_reader(hosts, viewer_switch)
    response = reader.get(f"/p/{SHARE}?reader=1&utm_source=news", headers=TAB, follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == f"/p/{SHARE}?utm_source=news"
    assert reader.get(f"/p/{SHARE}?utm_source=news", headers=TAB, follow_redirects=False).status_code == 200


def test_moving_between_reader_pages_stays_on_the_reader(hosts, viewer_switch):
    reader = _signed_in_reader(hosts, viewer_switch)
    response = reader.get(
        f"/p/{SHARE}/review", headers={**TAB, "Sec-Fetch-Site": "same-origin"}, follow_redirects=False
    )
    assert response.status_code == 200


def test_version_history_and_pages_list_open_the_viewer(hosts, viewer_switch):
    reader = _signed_in_reader(hosts, viewer_switch)
    history = reader.get(f"/p/{SHARE}/versions?format=html", headers=TAB, follow_redirects=False)
    assert history.headers["location"] == f"{MAIN_URL}/artifacts/{ID}#pd-versions"
    listing = reader.get(f"/p/{SHARE}/pages", headers=TAB, follow_redirects=False)
    assert listing.headers["location"] == f"{MAIN_URL}/artifacts/{ID}"
    assert reader.get(f"/p/{SHARE}/versions", headers={"Accept": "application/json"}).status_code == 200


def test_raw_versions_keep_the_reader(hosts, viewer_switch):
    reader = _signed_in_reader(hosts, viewer_switch)
    assert reader.get(f"/p/{SHARE}/v/1?raw=1", headers=TAB, follow_redirects=False).status_code == 200


def test_switch_off_keeps_the_reader(hosts, viewer_switch):
    reader = _signed_in_reader(hosts, viewer_switch)
    viewer_switch["on"] = False
    assert reader.get(f"/p/{SHARE}", headers=TAB, follow_redirects=False).status_code == 200


def test_password_protected_keeps_the_reader(hosts, viewer_switch, reader_state):
    reader = _signed_in_reader(hosts, viewer_switch)
    reader_state["artifact"]["visibility"] = "public"
    reader_state["artifact"]["password_hash"] = "set"
    response = reader.get(f"/p/{SHARE}", headers=TAB, follow_redirects=False)
    assert response.headers.get("location", "").startswith(MAIN_URL) is False


def _public_reader(hosts, reader_state, member: bool) -> TestClient:
    reader_state["artifact"]["visibility"] = "public"
    reader = TestClient(hosts["reader"].app, base_url=_fx.BASE_URL)
    if member:
        reader.cookies.set("__Host-pub_member", "1")
    return reader


def test_anonymous_who_signed_in_before_is_checked_on_the_main_origin(hosts, reader_state):
    reader = _public_reader(hosts, reader_state, member=True)
    response = reader.get(f"/p/{SHARE}/v/1?utm_source=news", headers=TAB, follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == f"{MAIN_URL}/artifacts/open?share={SHARE}&version=1&utm_source=news"


def test_anonymous_stranger_on_a_public_link_never_touches_the_main_origin(hosts, reader_state):
    reader = _public_reader(hosts, reader_state, member=False)
    assert reader.get(f"/p/{SHARE}", headers=TAB, follow_redirects=False).status_code == 200


def test_anonymous_frame_without_fetch_metadata_is_not_probed(hosts, reader_state):
    reader = _public_reader(hosts, reader_state, member=True)
    response = reader.get(f"/p/{SHARE}", headers={"Accept": "text/html"}, follow_redirects=False)
    assert response.status_code == 200


def test_signed_in_reader_of_a_public_link_without_a_grant_stays_on_the_reader(hosts, viewer_switch, reader_state):
    reader = _signed_in_reader(hosts, viewer_switch)
    reader_state["artifact"]["visibility"] = "public"
    _revoke()
    assert reader.get(f"/p/{SHARE}", headers=TAB, follow_redirects=False).status_code == 200


def test_hidden_version_on_review_is_not_forwarded(hosts, viewer_switch):
    reader = _signed_in_reader(hosts, viewer_switch)
    response = reader.get(f"/p/{SHARE}/review?v=99", headers=TAB, follow_redirects=False)
    assert response.headers.get("location") == f"/p/{SHARE}/review"


def test_open_sends_a_signed_in_member_to_the_viewer(hosts, reader_state):
    reader_state["artifact"]["visibility"] = "public"
    response = hosts["signed_in"].get(f"/artifacts/open?share={SHARE}&page=research", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == f"/artifacts/{ID}?page=research"


def test_open_sends_anyone_else_back_to_the_reader(hosts, reader_state):
    reader_state["artifact"]["visibility"] = "public"
    response = hosts["main"].get(f"/artifacts/open?share={SHARE}&version=1&utm_source=news", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == f"{_fx.BASE_URL}/p/{SHARE}/v/1?reader=1&utm_source=news"
    back = hosts["reader"].get(f"/p/{SHARE}/v/1?reader=1", headers=TAB, follow_redirects=True)
    assert back.status_code == 200
    assert "reader=1" not in str(back.url)


def test_open_sends_a_versioned_review_back_to_the_review_page(hosts, reader_state):
    reader_state["artifact"]["visibility"] = "public"
    response = hosts["main"].get(f"/artifacts/open?share={SHARE}&version=1&comments=1", follow_redirects=False)
    assert response.headers["location"] == f"{_fx.BASE_URL}/p/{SHARE}/review?reader=1&v=1"


def test_open_without_a_grant_on_a_public_link_goes_back_to_the_reader(hosts, reader_state):
    reader_state["artifact"]["visibility"] = "public"
    _revoke()
    response = hosts["signed_in"].get(f"/artifacts/open?share={SHARE}", follow_redirects=False)
    assert response.headers["location"] == f"{_fx.BASE_URL}/p/{SHARE}?reader=1"


def test_open_without_access_goes_back_to_the_reader(hosts):
    _revoke()
    response = hosts["signed_in"].get(f"/artifacts/open?share={SHARE}", follow_redirects=False)
    assert response.headers["location"] == f"{_fx.BASE_URL}/p/{SHARE}?reader=1"


def test_open_with_switch_off_goes_back_to_the_reader(hosts, viewer_switch):
    viewer_switch["on"] = False
    response = hosts["signed_in"].get(f"/artifacts/open?share={SHARE}", follow_redirects=False)
    assert response.headers["location"] == f"{_fx.BASE_URL}/p/{SHARE}?reader=1"


@pytest.mark.parametrize("share", ["", "../evil", "a b", "x" * 200])
def test_open_rejects_malformed_shares(hosts, share):
    response = hosts["signed_in"].get("/artifacts/open", params={"share": share}, follow_redirects=False)
    assert response.status_code == 404


def test_open_drops_malformed_place_values(hosts):
    response = hosts["signed_in"].get(
        "/artifacts/open",
        params={"share": SHARE, "page": "../x", "version": "-1", "comments": "yes"},
        follow_redirects=False,
    )
    assert response.headers["location"] == f"/artifacts/{ID}"


def _handoff_back(hosts, anchor: str):
    from app.artifacts.reader_auth import HANDOFF_NONCE_COOKIE
    from src.artifacts.secrets import nonce_hash
    from tests.test_artifacts_handoff import _path_of

    reader, signed_in = hosts["reader"], hosts["signed_in"]
    reader.get(f"/p/{SHARE}", headers={"Accept": "text/html"}, follow_redirects=False)
    nonce = reader.cookies[f"__Host-{HANDOFF_NONCE_COOKIE.removeprefix('__Host-')}"]
    minted = signed_in.get(f"/artifacts/handoff?share={SHARE}&n={nonce_hash(nonce)}", follow_redirects=False)
    reader.cookies.set("__Host-pub_anchor", anchor)
    return reader.get(_path_of(minted.headers["location"]), follow_redirects=False)


def test_sign_in_hop_keeps_a_comment_anchor(hosts, viewer_switch):
    viewer_switch["on"] = False
    back = _handoff_back(hosts, f"{SHARE}:rv-thread-pct_1")
    assert back.status_code == 302
    assert back.headers["location"] == f"/p/{SHARE}#rv-thread-pct_1"
    assert "__Host-pub_member=1" in back.headers.get("set-cookie", "")


def test_sign_in_hop_ignores_another_links_anchor(hosts, viewer_switch):
    viewer_switch["on"] = False
    back = _handoff_back(hosts, "otherShare:present")
    assert back.headers["location"] == f"/p/{SHARE}"


def test_sign_in_hop_drops_anything_else(hosts, viewer_switch):
    viewer_switch["on"] = False
    back = _handoff_back(hosts, f"{SHARE}:javascript:alert(1)")
    assert back.headers["location"] == f"/p/{SHARE}"


STAY_COOKIE = f"__Host-pub_stay_{SHARE}"
CROSS_SITE = {**TAB, "Sec-Fetch-Site": "cross-site"}


def _sets_stay(response) -> bool:
    return any(cookie.startswith(f"{STAY_COOKIE}=1;") for cookie in response.headers.get_list("set-cookie"))


def test_staying_on_the_reader_lasts_the_browser_session(hosts, viewer_switch):
    reader = _signed_in_reader(hosts, viewer_switch)
    hop = reader.get(f"/p/{SHARE}?reader=1", headers=TAB, follow_redirects=False)
    [cookie] = hop.headers.get_list("set-cookie")
    assert cookie.startswith(f"{STAY_COOKIE}=1;")
    assert "max-age" not in cookie.lower() and "expires" not in cookie.lower()


@pytest.mark.parametrize("suffix", ["", "/v/1", "/review", "/versions?format=html"])
def test_staying_keeps_every_reader_page_and_renews_the_choice(hosts, viewer_switch, suffix):
    reader = _signed_in_reader(hosts, viewer_switch)
    reader.get(f"/p/{SHARE}?reader=1", headers=TAB, follow_redirects=False)
    response = reader.get(f"/p/{SHARE}{suffix}", headers=CROSS_SITE, follow_redirects=False)
    assert response.status_code == 200
    assert _sets_stay(response)


def test_staying_on_one_artifact_does_not_keep_another(hosts, viewer_switch):
    reader = _signed_in_reader(hosts, viewer_switch)
    reader.cookies.set("__Host-pub_stay_otherShare", "1")
    reader.cookies.set("__Host-pub_stay", "1")
    response = reader.get(f"/p/{SHARE}", headers=CROSS_SITE, follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == f"{MAIN_URL}/artifacts/{ID}"
    assert not any("pub_stay" in cookie for cookie in response.headers.get_list("set-cookie"))


def test_staying_never_opens_an_artifact_the_reader_lost(hosts, viewer_switch):
    reader = _signed_in_reader(hosts, viewer_switch)
    reader.get(f"/p/{SHARE}?reader=1", headers=TAB, follow_redirects=False)
    _revoke()
    assert reader.get(f"/p/{SHARE}", headers=CROSS_SITE, follow_redirects=False).status_code != 200
