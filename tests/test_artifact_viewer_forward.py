from __future__ import annotations

from urllib.parse import parse_qsl, urlsplit, urlunsplit

import pytest
from fastapi.testclient import TestClient

from app.artifacts import viewer_links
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
    ("suffix", "target"),
    [
        ("", f"/artifacts/{ID}?standalone=1"),
        ("/v/1", f"/artifacts/{ID}?version=1&standalone=1"),
        ("/review", f"/artifacts/{ID}?comments=1&standalone=1"),
        ("/pages/research/v/2", f"/artifacts/{ID}?page=research&page_version=2&standalone=1"),
    ],
)
def test_full_page_artifact_opens_the_standalone_viewer(hosts, viewer_switch, reader_state, suffix, target):
    reader_state["artifact"]["open_as"] = "full_page"
    reader = _signed_in_reader(hosts, viewer_switch)
    response = reader.get(f"/p/{SHARE}{suffix}", headers=TAB, follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == f"{MAIN_URL}{target}"


def test_full_page_keeps_tags_next_to_standalone(hosts, viewer_switch, reader_state):
    reader_state["artifact"]["open_as"] = "full_page"
    reader = _signed_in_reader(hosts, viewer_switch)
    response = reader.get(f"/p/{SHARE}?utm_source=news", headers=TAB, follow_redirects=False)
    assert parse_qsl(urlsplit(response.headers["location"]).query) == [("utm_source", "news"), ("standalone", "1")]


def test_viewer_artifact_has_no_standalone_flag(hosts, viewer_switch, reader_state):
    reader_state["artifact"]["open_as"] = "viewer"
    reader = _signed_in_reader(hosts, viewer_switch)
    response = reader.get(f"/p/{SHARE}", headers=TAB, follow_redirects=False)
    assert response.headers["location"] == f"{MAIN_URL}/artifacts/{ID}"


def test_open_sends_a_member_to_the_standalone_viewer_for_a_full_page_artifact(hosts, reader_state):
    reader_state["artifact"]["visibility"] = "public"
    reader_state["artifact"]["open_as"] = "full_page"
    response = hosts["signed_in"].get(f"/artifacts/open?share={SHARE}&page=research", follow_redirects=False)
    assert response.headers["location"] == f"/artifacts/{ID}?page=research&standalone=1"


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


def test_password_protected_link_opens_the_viewer_for_its_owner(hosts, viewer_switch, reader_state):
    reader = _signed_in_reader(hosts, viewer_switch)
    reader_state["artifact"]["visibility"] = "public"
    reader_state["artifact"]["password_hash"] = "set"
    response = reader.get(f"/p/{SHARE}", headers=TAB, follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == f"{MAIN_URL}/artifacts/{ID}"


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


def test_signed_in_reader_of_a_public_link_without_a_grant_gets_the_guest_reader(hosts, viewer_switch, reader_state):
    reader = _signed_in_reader(hosts, viewer_switch)
    reader_state["artifact"]["visibility"] = "public"
    _revoke()
    response = reader.get(f"/p/{SHARE}", headers=TAB, follow_redirects=False)
    assert response.status_code == 200
    assert 'class="gr"' in response.text
    assert f'href="/p/{SHARE}/review">Open comments</a>' in response.text
    assert ">Sign in</a>" not in response.text
    assert "artifacts-access" not in response.text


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
    return any(cookie.startswith(f"{STAY_COOKIE}=") for cookie in response.headers.get_list("set-cookie"))


def test_staying_on_the_reader_lasts_half_an_hour(hosts, viewer_switch):
    reader = _signed_in_reader(hosts, viewer_switch)
    hop = reader.get(f"/p/{SHARE}?reader=1", headers=TAB, follow_redirects=False)
    [cookie] = hop.headers.get_list("set-cookie")
    assert cookie.startswith(f"{STAY_COOKIE}=")
    assert "max-age=1800" in cookie.lower()


@pytest.mark.parametrize("path", ["", "/v/1", "/review", "/versions?format=html"])
def test_staying_keeps_the_chosen_page_and_renews_the_choice(hosts, viewer_switch, path):
    reader = _signed_in_reader(hosts, viewer_switch)
    joiner = "&" if "?" in path else "?"
    reader.get(f"/p/{SHARE}{path}{joiner}reader=1", headers=TAB, follow_redirects=False)
    response = reader.get(f"/p/{SHARE}{path}", headers=CROSS_SITE, follow_redirects=False)
    assert response.status_code == 200
    [cookie] = [c for c in response.headers.get_list("set-cookie") if c.startswith(f"{STAY_COOKIE}=")]
    assert "max-age=1800" in cookie.lower()


def test_staying_on_the_artifact_link_does_not_keep_its_review(hosts, viewer_switch):
    reader = _signed_in_reader(hosts, viewer_switch)
    reader.get(f"/p/{SHARE}?reader=1", headers=TAB, follow_redirects=False)
    response = reader.get(f"/p/{SHARE}/review", headers=CROSS_SITE, follow_redirects=False)
    assert response.status_code == 302


@pytest.mark.parametrize("chosen", ["/review", "/v/1", "/pages/research"])
def test_staying_on_one_reader_page_still_opens_the_artifact_link_in_the_viewer(hosts, viewer_switch, chosen):
    reader = _signed_in_reader(hosts, viewer_switch)
    reader.get(f"/p/{SHARE}{chosen}?reader=1", headers=TAB, follow_redirects=False)
    response = reader.get(f"/p/{SHARE}", headers=CROSS_SITE, follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == f"{MAIN_URL}/artifacts/{ID}"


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


def _target(response) -> tuple[str, dict[str, str]]:
    parts = urlsplit(response.headers["location"])
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", "")), dict(parse_qsl(parts.query))


SPACE_QUERY = (
    "space=spaceA&space_path=root1,spaceA&space_position=120&space_offset=20&space_limit=10&space_q=q1"
    "&utm_source=news&utm_foo=x"
)
SPACE_KEPT = {
    "space": "spaceA",
    "space_path": "root1,spaceA",
    "space_position": "120",
    "space_offset": "20",
    "space_limit": "10",
    "space_q": "q1",
    "utm_source": "news",
}


def test_member_forward_keeps_the_space_trail_and_campaign_tags(hosts, viewer_switch):
    reader = _signed_in_reader(hosts, viewer_switch)
    response = reader.get(f"/p/{SHARE}/pages/research?{SPACE_QUERY}", headers=TAB, follow_redirects=False)
    assert response.status_code == 302
    assert _target(response) == (f"{MAIN_URL}/artifacts/{ID}", {"page": "research", **SPACE_KEPT})


@pytest.mark.parametrize(
    ("query", "kept"),
    [
        ("space=../evil&space_path=a,../evil", {}),
        ("space=https://evil.example&space_position=1", {}),
        ("space=spaceA&space=spaceB", {}),
        ("space_path=root1&space_position=4", {}),
        ("space=spaceA&space_path=root1,other", {"space": "spaceA"}),
        ("space=spaceA&space_path=a,b,c,d,e,f,g,h,spaceA", {"space": "spaceA"}),
        ("space=spaceA&space_path=x,x,spaceA", {"space": "spaceA"}),
        ("space=spaceA&space_position=-1&space_limit=0&space_offset=999999", {"space": "spaceA"}),
        ("space=spaceA&space_q=" + "q" * 201, {"space": "spaceA"}),
    ],
)
def test_member_forward_drops_malformed_space_context(hosts, viewer_switch, query, kept):
    reader = _signed_in_reader(hosts, viewer_switch)
    response = reader.get(f"/p/{SHARE}?{query}", headers=TAB, follow_redirects=False)
    assert _target(response) == (f"{MAIN_URL}/artifacts/{ID}", kept)


def test_anonymous_member_probe_carries_the_space_trail(hosts, reader_state):
    reader = _public_reader(hosts, reader_state, member=True)
    response = reader.get(f"/p/{SHARE}?{SPACE_QUERY}", headers=TAB, follow_redirects=False)
    assert _target(response) == (f"{MAIN_URL}/artifacts/open", {"share": SHARE, **SPACE_KEPT})


def test_open_carries_the_space_trail_to_the_viewer_and_back_to_the_reader(hosts, reader_state):
    reader_state["artifact"]["visibility"] = "public"
    url = f"/artifacts/open?share={SHARE}&{SPACE_QUERY}"
    member = hosts["signed_in"].get(url, follow_redirects=False)
    assert _target(member) == (f"/artifacts/{ID}", SPACE_KEPT)
    stranger = hosts["main"].get(url, follow_redirects=False)
    assert _target(stranger) == (f"{_fx.BASE_URL}/p/{SHARE}", {"reader": "1", **SPACE_KEPT})


@pytest.mark.parametrize("value", ["//evil.example", "https://evil.example/x", "/\\evil.example"])
def test_forward_and_open_never_leave_the_instance(hosts, viewer_switch, value):
    reader = _signed_in_reader(hosts, viewer_switch)
    params = {"space": value, "space_path": value, "utm_source": value}
    forward = reader.get(f"/p/{SHARE}", params=params, headers=TAB, follow_redirects=False)
    assert _target(forward)[0] == f"{MAIN_URL}/artifacts/{ID}"
    probe = hosts["signed_in"].get(
        "/artifacts/open", params={"share": SHARE, "page": value, **params}, follow_redirects=False
    )
    assert _target(probe)[0] == f"/artifacts/{ID}"
    assert "space" not in _target(probe)[1]


@pytest.mark.parametrize("anchor", ["methods", "present=3", "rv-thread-pct_1"])
def test_sign_in_hop_keeps_a_section_and_a_slide(hosts, viewer_switch, anchor):
    viewer_switch["on"] = False
    back = _handoff_back(hosts, f"{SHARE}:{anchor}")
    assert back.headers["location"] == f"/p/{SHARE}#{anchor}"


@pytest.mark.parametrize("suffix", ["", "/v/1"])
def test_print_once_serves_the_document_without_choosing_the_reader(hosts, viewer_switch, suffix):
    reader = _signed_in_reader(hosts, viewer_switch)
    printed = reader.get(f"/p/{SHARE}{suffix}?reader=once", headers=CROSS_SITE, follow_redirects=False)
    assert printed.status_code == 200
    assert printed.headers["content-type"].startswith("text/html")
    assert not any("pub_stay" in cookie for cookie in printed.headers.get_list("set-cookie"))
    assert reader.get(f"/p/{SHARE}", headers=CROSS_SITE, follow_redirects=False).status_code == 302


def test_print_once_does_not_renew_a_stay(hosts, viewer_switch):
    reader = _signed_in_reader(hosts, viewer_switch)
    reader.cookies.set(STAY_COOKIE, "1")
    printed = reader.get(f"/p/{SHARE}?reader=once", headers=CROSS_SITE, follow_redirects=False)
    assert printed.status_code == 200
    assert not _sets_stay(printed)


def test_print_once_on_a_public_link_skips_the_guest_reader(hosts, reader_state):
    reader = _public_reader(hosts, reader_state, member=False)
    guest = reader.get(f"/p/{SHARE}", headers=TAB, follow_redirects=False)
    printed = reader.get(f"/p/{SHARE}/v/1?reader=once", headers=TAB, follow_redirects=False)
    assert 'class="gr-bar"' in guest.text
    assert printed.status_code == 200
    assert 'class="gr-bar"' not in printed.text
    assert not any("pub_stay" in cookie for cookie in printed.headers.get_list("set-cookie"))


NAVIGATION = {**TAB, "Sec-Fetch-User": "?1"}


@pytest.fixture
def follows(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr("src.artifacts.follows.follow_on_open", lambda **kw: calls.append(kw))
    return calls


def test_opening_the_head_document_follows_on_its_forward(hosts, viewer_switch, follows):
    reader = _signed_in_reader(hosts, viewer_switch)
    follows.clear()
    response = reader.get(f"/p/{SHARE}", headers=NAVIGATION, follow_redirects=False)
    assert _target(response)[0] == f"{MAIN_URL}/artifacts/{ID}"
    [call] = follows
    assert call["headers"]["sec-fetch-user"] == "?1"
    assert call["read_only"] is False and str(call["artifact"]["id"]) == ID


@pytest.mark.parametrize("suffix", ["/v/1", "/pages/research", "/review", "?reader=1", "/versions?format=html"])
def test_other_forwards_do_not_follow(hosts, viewer_switch, follows, suffix):
    reader = _signed_in_reader(hosts, viewer_switch)
    follows.clear()
    response = reader.get(f"/p/{SHARE}{suffix}", headers=NAVIGATION, follow_redirects=False)
    assert response.status_code == 302
    assert follows == []


@pytest.mark.parametrize("home_mode", ["index", "authored"])
def test_a_space_head_follows_on_its_forward_whatever_its_home(hosts, viewer_switch, follows, monkeypatch, home_mode):
    class _Spaces:
        def get(self, artifact_id):
            return {"artifact_id": artifact_id, "home_mode": home_mode}

    reader = _signed_in_reader(hosts, viewer_switch)
    follows.clear()
    monkeypatch.setattr("app.api.artifacts_reader.space_reader_enabled", lambda: True)
    monkeypatch.setattr("src.repositories.artifact_spaces_repo", lambda: _Spaces())
    response = reader.get(f"/p/{SHARE}", headers=NAVIGATION, follow_redirects=False)
    assert _target(response)[0] == f"{MAIN_URL}/artifacts/{ID}"
    assert follows


SAME_ORIGIN = {**TAB, "Sec-Fetch-Site": "same-origin"}


def test_moving_inside_the_reader_right_after_unlocking_lands_in_the_viewer(hosts, viewer_switch):
    reader = _signed_in_reader(hosts, viewer_switch)
    reader.cookies.set("__Host-pub_unlocked", viewer_links.stay_mark(SHARE))
    response = reader.get(f"/p/{SHARE}", headers=SAME_ORIGIN, follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == f"{MAIN_URL}/artifacts/{ID}"
    assert any(c.startswith("__Host-pub_unlocked=") for c in response.headers.get_list("set-cookie"))


def test_unlocking_another_artifact_does_not_move_this_one_out_of_the_reader(hosts, viewer_switch):
    reader = _signed_in_reader(hosts, viewer_switch)
    reader.cookies.set("__Host-pub_unlocked", viewer_links.stay_mark("otherShare"))
    assert reader.get(f"/p/{SHARE}", headers=SAME_ORIGIN, follow_redirects=False).status_code == 200


@pytest.mark.parametrize(
    ("reader", "main", "same"),
    [
        ("hub.agnes.example.com", "agnes.example.com", True),
        ("artifacts.example.com", "app.example.com", True),
        ("agnes.example.com", "agnes.example.com", True),
        ("artifacts.localhost", "127.0.0.1", False),
        ("reader.example.net", "app.example.com", False),
        ("a.localhost", "b.localhost", False),
        ("hub.team.example.com", "app.example.com", True),
        ("app.example.com", "hub.team.example.com", True),
        ("example.com", "artifacts.example.com", True),
    ],
)
def test_same_site_matches_what_a_browser_sends_lax_cookies_to(reader, main, same):
    assert viewer_links.same_site(reader, main) is same


def _frame_unlocks(reader_host: str, level: str) -> bool:
    from types import SimpleNamespace

    from app.api.artifacts_reader import _viewer_frame_unlocks

    request = SimpleNamespace(url=SimpleNamespace(hostname=reader_host))
    ctx = SimpleNamespace(artifact={"visibility": "public", "password_hash": "set"}, level=level)
    return _viewer_frame_unlocks(request, ctx, "https://app.example.com")


def test_a_locked_link_stays_on_the_reader_when_the_viewer_frame_cannot_carry_the_unlock():
    assert _frame_unlocks("artifacts.example.com", "read") is True
    assert _frame_unlocks("reader.example.net", "read") is False
    assert _frame_unlocks("reader.example.net", "manage") is True


def test_an_anonymous_browser_right_after_unlocking_is_checked_on_the_main_origin(hosts, reader_state):
    reader = _public_reader(hosts, reader_state, member=False)
    reader.cookies.set("__Host-pub_unlocked", viewer_links.stay_mark(SHARE))
    response = reader.get(f"/p/{SHARE}", headers=SAME_ORIGIN, follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == f"{MAIN_URL}/artifacts/open?share={SHARE}"


@pytest.mark.parametrize(
    ("link", "target"),
    [
        ("?lang=en", ("", {"lang": "en"})),
        ("/v/1?lang=en", ("", {"version": "1", "lang": "en"})),
        ("/review?v=1&lang=en", ("", {"version": "1", "comments": "1", "lang": "en"})),
        ("/pages/research/v/2?lang=en", ("", {"page": "research", "page_version": "2", "lang": "en"})),
        (f"/pages/research?{SPACE_QUERY}&lang=zh-Hant", ("", {"page": "research", **SPACE_KEPT, "lang": "zh-Hant"})),
        ("?refresh=auto&lang=en", ("", {"refresh": "auto", "lang": "en"})),
    ],
)
def test_member_forward_keeps_the_link_language_next_to_the_rest(hosts, viewer_switch, link, target):
    reader = _signed_in_reader(hosts, viewer_switch)
    response = reader.get(f"/p/{SHARE}{link}", headers=TAB, follow_redirects=False)
    assert _target(response) == (f"{MAIN_URL}/artifacts/{ID}{target[0]}", target[1])


@pytest.mark.parametrize(
    "query", ["lang=en&lang=cs", "lang=en%22%3E%3Cscript%3E", "lang=e", "lang=en_US", "lang=" + "a" * 9, "lang="]
)
def test_member_forward_drops_a_repeated_or_malformed_language(hosts, viewer_switch, query):
    reader = _signed_in_reader(hosts, viewer_switch)
    response = reader.get(f"/p/{SHARE}?utm_source=news&{query}", headers=TAB, follow_redirects=False)
    assert _target(response) == (f"{MAIN_URL}/artifacts/{ID}", {"utm_source": "news"})


def test_anonymous_member_probe_carries_the_link_language(hosts, reader_state):
    reader = _public_reader(hosts, reader_state, member=True)
    response = reader.get(f"/p/{SHARE}/v/1?lang=en", headers=TAB, follow_redirects=False)
    assert _target(response) == (f"{MAIN_URL}/artifacts/open", {"share": SHARE, "version": "1", "lang": "en"})


def test_open_carries_the_link_language_to_the_viewer_and_back_to_the_reader(hosts, reader_state):
    reader_state["artifact"]["visibility"] = "public"
    url = f"/artifacts/open?share={SHARE}&version=1&comments=1&utm_source=news&lang=en"
    member = hosts["signed_in"].get(url, follow_redirects=False)
    assert _target(member) == (
        f"/artifacts/{ID}",
        {"version": "1", "comments": "1", "utm_source": "news", "lang": "en"},
    )
    stranger = hosts["main"].get(url, follow_redirects=False)
    assert _target(stranger) == (
        f"{_fx.BASE_URL}/p/{SHARE}/review",
        {"reader": "1", "v": "1", "lang": "en", "utm_source": "news"},
    )


@pytest.mark.parametrize("query", ["lang=en&lang=cs", "lang=en%0d%0aX:1", "lang=../x"])
def test_open_drops_a_repeated_or_malformed_language(hosts, query):
    response = hosts["signed_in"].get(f"/artifacts/open?share={SHARE}&{query}", follow_redirects=False)
    assert response.headers["location"] == f"/artifacts/{ID}"


def test_the_review_chrome_frames_the_document_in_the_link_language(hosts, viewer_switch):
    import html
    import re

    reader = _signed_in_reader(hosts, viewer_switch)
    response = reader.get(f"/p/{SHARE}/review?v=1&lang=en", headers=SAME_ORIGIN, follow_redirects=False)
    assert response.status_code == 200
    match = re.search(r'<iframe[^>]* src="([^"]+)"', response.text)
    assert match is not None
    frame = urlsplit(html.unescape(match.group(1)))
    assert (frame.path, parse_qsl(frame.query)) == (f"/p/{SHARE}/review/frame", [("v", "1"), ("lang", "en")])


def test_the_sign_in_round_trip_keeps_the_link_language(hosts, viewer_switch):
    from app.artifacts.reader_auth import HANDOFF_NONCE_COOKIE
    from src.artifacts.secrets import nonce_hash
    from tests.test_artifacts_handoff import _path_of

    reader, signed_in = hosts["reader"], hosts["signed_in"]
    reader.get(f"/p/{SHARE}/signin?lang=en", headers={"Accept": "text/html"}, follow_redirects=False)
    nonce = reader.cookies[f"__Host-{HANDOFF_NONCE_COOKIE.removeprefix('__Host-')}"]
    minted = signed_in.get(f"/artifacts/handoff?share={SHARE}&n={nonce_hash(nonce)}", follow_redirects=False)
    back = reader.get(_path_of(minted.headers["location"]), follow_redirects=False)
    assert back.headers["location"] == f"/p/{SHARE}/signin?lang=en"
    landed = reader.get(back.headers["location"], follow_redirects=False)
    assert landed.headers["location"] == f"{MAIN_URL}/artifacts/{ID}?lang=en"


def test_sign_in_without_the_viewer_returns_to_the_reader_in_the_link_language(hosts, viewer_switch, monkeypatch):
    reader = _signed_in_reader(hosts, viewer_switch)
    monkeypatch.setattr("app.api.artifacts_reader.main_origin", lambda: "")
    response = reader.get(f"/p/{SHARE}/signin?page=research&lang=en&lang=cs", follow_redirects=False)
    assert response.headers["location"] == f"/p/{SHARE}/pages/research"
    response = reader.get(f"/p/{SHARE}/signin?page=research&lang=en", follow_redirects=False)
    assert response.headers["location"] == f"/p/{SHARE}/pages/research?lang=en"
