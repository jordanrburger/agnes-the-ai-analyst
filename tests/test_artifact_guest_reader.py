from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.artifacts import reader_fixtures as _fx
from tests.test_artifacts_handoff import (
    SHARE,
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


@pytest.fixture
def guest(hosts, reader_state) -> TestClient:
    reader_state["artifact"]["visibility"] = "public"
    return TestClient(hosts["reader"].app, base_url=_fx.BASE_URL)


def test_stranger_gets_the_agnes_bar_above_the_document(guest):
    response = guest.get(f"/p/{SHARE}?utm_source=news", headers=TAB)
    assert response.status_code == 200
    body = response.text
    assert 'class="gr-bar"' in body
    assert f'src="/p/{SHARE}/guest/frame?v=1&amp;latest=1&amp;utm_source=news"' in body
    assert "Sign in" in body
    assert "reader-menu.js" not in body
    assert response.headers["x-frame-options"] == "DENY"


def test_an_older_version_frames_that_version(guest):
    body = guest.get(f"/p/{SHARE}/v/1", headers=TAB).text
    assert f'src="/p/{SHARE}/guest/frame?v=1"' in body
    assert "Version 1" in body


def test_a_copied_passage_link_names_the_version_the_frame_shows(guest, reader_state):
    import re
    from urllib.parse import parse_qs, urlsplit

    from tests._passage_js import guest_copies, run_passage

    built = run_passage("P.withPassage(hash, spec)", hash="", spec={"exact": "Hello", "prefix": "", "suffix": ""})
    body = guest.get(f"/p/{SHARE}", headers=TAB).text
    frame_src = re.search(r'id="gr-frame"[^>]*src="([^"]+)"', body).group(1).replace("&amp;", "&")
    passage_url = re.search(r'data-passage-url="([^"]+)"', body).group(1)
    frame_version = parse_qs(urlsplit(frame_src).query)["v"]
    copied = guest_copies(passage_url, built)["written"]
    assert frame_version == ["1"] and copied == [passage_url + built]
    assert urlsplit(copied[0]).path == f"/p/{SHARE}/v/1"


def test_author_hidden_items_stay_hidden(guest, reader_state):
    reader_state["artifact"]["reader_menu"] = True
    reader_state["artifact"]["reader_menu_hidden"] = ["markdown", "present"]
    body = guest.get(f"/p/{SHARE}", headers=TAB).text
    assert "Download as Markdown" not in body
    assert 'data-gr="present"' not in body
    assert "Copy link" in body


def test_a_sheet_offers_its_workbook_of_the_shown_version(guest, reader_state, monkeypatch):
    import app.api.artifacts_reader as reader

    reader_state["artifact"]["reader_menu"] = True
    reader_state["artifact"]["content_kind"] = "sheet"
    monkeypatch.setattr(reader, "_version_source", lambda ctx, number: "sheet")
    body = guest.get(f"/p/{SHARE}/v/1", headers=TAB).text
    assert f'href="/p/{SHARE}/sheet.xlsx?v=1" download>Download xlsx' in body

    reader_state["artifact"]["reader_menu_hidden"] = ["xlsx"]
    assert "Download xlsx" not in guest.get(f"/p/{SHARE}", headers=TAB).text

    reader_state["artifact"]["reader_menu_hidden"] = []
    reader_state["artifact"]["reader_menu"] = False
    assert "Download xlsx" not in guest.get(f"/p/{SHARE}", headers=TAB).text


def test_a_document_offers_no_workbook(guest, reader_state):
    reader_state["artifact"]["reader_menu"] = True
    assert "Download xlsx" not in guest.get(f"/p/{SHARE}", headers=TAB).text


@pytest.mark.parametrize(
    "headers",
    [
        {**TAB, "Sec-Fetch-Dest": "iframe"},
        {"Accept": "text/markdown"},
        {"Accept": "*/*"},
    ],
)
def test_frames_and_agents_keep_the_plain_document(guest, headers):
    body = guest.get(f"/p/{SHARE}", headers=headers).text
    assert 'class="gr-bar"' not in body


def test_switch_off_keeps_todays_reader(guest, viewer_switch):
    viewer_switch["on"] = False
    assert 'class="gr-bar"' not in guest.get(f"/p/{SHARE}", headers=TAB).text


@pytest.mark.parametrize("path", ["guest/frame", "signin"])
def test_switch_off_hides_the_guest_routes(guest, viewer_switch, path):
    viewer_switch["on"] = False
    assert guest.get(f"/p/{SHARE}/{path}", headers=TAB, follow_redirects=False).status_code == 404


def test_guest_frame_is_the_document_framed_by_the_reader_host_only(guest):
    response = guest.get(f"/p/{SHARE}/guest/frame", headers={**TAB, "Sec-Fetch-Dest": "iframe"})
    assert response.status_code == 200
    assert "frame-ancestors 'self'" in response.headers["content-security-policy"]
    assert "guest-frame.js" in response.text
    assert "present.js" in response.text
    assert "reader-menu.js" not in response.text


@pytest.mark.parametrize(
    "name",
    [
        "guest-reader.js",
        "guest-reader.css",
        "guest-frame.js",
        "guest-drafts.js",
        "guest-theme.js",
        "style-custom.css",
        "design-tokens.css",
        "color-scales.css",
        "look-next.css",
        "color-roles.css",
    ],
)
def test_guest_assets_are_served(guest, name):
    assert guest.get(f"/_static/{name}").status_code == 200


def test_guest_page_reads_the_app_colour_roles(guest, monkeypatch):
    monkeypatch.setattr("app.instance_config.get_instance_theme", lambda: "blue")
    monkeypatch.setattr("app.web.look.look_mode", lambda: "on")
    monkeypatch.setattr("app.instance_config.get_theme_css_overrides", lambda: {"--ds-primary": "#123456"})
    monkeypatch.setattr(
        "app.instance_config.get_look_next_accent", lambda: {"primary": "#654321", "secondary": "#abcdef"}
    )
    body = guest.get(f"/p/{SHARE}", headers=TAB).text
    assert '<html lang="en" data-theme="blue" data-look="next" data-palette="next">' in body
    sheets = [line for line in body.splitlines() if 'rel="stylesheet"' in line]
    assert [s.split('href="')[1].split('"')[0] for s in sheets] == [
        "/_static/style-custom.css",
        "/_static/design-tokens.css",
        "/_static/look-next.css",
        "/_static/color-scales.css",
        "/_static/color-roles.css",
        "/_static/guest-reader.css",
    ]
    assert "--ds-primary: #123456;" in body
    assert "--ln-blue: #654321;" in body
    assert body.index("--ln-blue: #654321;") < body.index('href="/_static/guest-reader.css"')


def test_a_script_sending_html_accept_without_fetch_metadata_gets_the_document(guest):
    assert 'class="gr-bar"' not in guest.get(f"/p/{SHARE}", headers={"Accept": "text/html"}).text


def test_guest_frame_keeps_the_reads_are_recorded_notice(guest, reader_state):
    reader_state["artifact"]["readership_enabled"] = True
    body = guest.get(f"/p/{SHARE}/guest/frame", headers={**TAB, "Sec-Fetch-Dest": "iframe"}).text
    assert "read-notice.js" in body


def test_guest_frame_allows_downloads_but_never_same_origin(guest):
    body = guest.get(f"/p/{SHARE}", headers=TAB).text
    assert 'sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox allow-downloads"' in body
    assert "allow-same-origin" not in body


def test_sign_in_starts_the_handoff_for_a_stranger(guest):
    response = guest.get(f"/p/{SHARE}/signin", headers=TAB, follow_redirects=False)
    assert response.status_code == 401
    assert "/artifacts/handoff?share=" in response.text


def test_link_end_date_is_the_notice(guest, reader_state):
    reader_state["artifact"]["public_link_ends_at"] = "2099-03-04T10:00:00+00:00"
    reader_state["artifact"]["expires_at"] = "2099-01-01T00:00:00+00:00"
    body = guest.get(f"/p/{SHARE}", headers=TAB).text
    assert "This link stops working on Mar 4, 2099." in body
    assert "Available until" not in body
    assert "Valid until" not in body


def test_no_link_end_means_no_link_notice(guest, reader_state):
    reader_state["artifact"]["expires_at"] = "2020-01-01T00:00:00+00:00"
    body = guest.get(f"/p/{SHARE}", headers=TAB).text
    assert "stops working" not in body
    assert "Available until" not in body


def test_validity_uses_the_viewer_wording_when_the_viewer_shows_it(guest, reader_state, monkeypatch):
    import app.switches

    real = app.switches.switch_value
    monkeypatch.setattr(
        "app.switches.switch_value",
        lambda name: True if name in ("artifact_viewer", "artifact_settings_redesign") else real(name),
    )
    monkeypatch.setattr(_fx.FakeService, "effective_reminder_days", lambda self, pub: 14, raising=False)
    reader_state["artifact"]["expires_at"] = "2020-01-02T00:00:00+00:00"
    body = guest.get(f"/p/{SHARE}", headers=TAB).text
    assert "This may be out of date." in body
    assert "Valid until Jan 2, 2020. Check with its owner before relying on it." in body
    assert "stops working" not in body


@pytest.fixture
def embeds(monkeypatch):
    import app.switches

    state = {"on": False}
    real = app.switches.switch_value
    monkeypatch.setattr(
        "app.switches.switch_value", lambda name: state["on"] if name == "artifact_embeds" else real(name)
    )
    return state


@pytest.mark.parametrize("on", [False, True])
def test_guest_page_takes_media_play_from_its_frame_only_with_embeds_on(guest, embeds, on):
    embeds["on"] = on
    body = guest.get(f"/p/{SHARE}", headers=TAB).text
    assert ('<script src="/_static/review-embed.js" data-frame="gr-frame"></script>' in body) is on


NAMELESS = "nameless-author"
NAMELESS_EMAIL = "nameless@example.com"


@pytest.fixture
def nameless_author(reader_state, monkeypatch):
    from src.repositories import users_repo

    real = users_repo()

    class _Users:
        def __getattr__(self, name):
            return getattr(real, name)

        def get_by_id(self, user_id):
            if user_id == NAMELESS:
                return {"id": NAMELESS, "email": NAMELESS_EMAIL, "name": None, "active": True}
            return real.get_by_id(user_id)

    monkeypatch.setattr("src.repositories.users_repo", lambda: _Users())
    reader_state["repo"].versions[0]["author_user_id"] = NAMELESS
    reader_state["service"].threads = [
        {
            "id": "pct_1",
            "version_number": 1,
            "author_user_id": NAMELESS,
            "body": "Looks good",
            "mentions": [{"user_id": NAMELESS, "name": NAMELESS_EMAIL}],
            "replies": [{"id": "pcr_1", "author_user_id": NAMELESS, "body": "Thanks"}],
        }
    ]


def test_an_anonymous_reader_never_sees_an_email(guest, nameless_author, reader_state):
    reader_state["artifact"]["owner_user_id"] = NAMELESS
    responses = [
        guest.get(f"/p/{SHARE}/versions"),
        guest.get(f"/p/{SHARE}/comments"),
        guest.get(f"/p/{SHARE}", headers=TAB),
        guest.get(f"/p/{SHARE}", headers={"Accept": "text/html"}),
    ]
    for response in responses:
        assert response.status_code == 200, response.text
        assert NAMELESS_EMAIL not in response.text
    assert guest.get(f"/p/{SHARE}/versions").json()["versions"][0]["author"]


def test_a_signed_in_reader_still_sees_an_authors_email(hosts, viewer_switch, nameless_author):
    from tests.test_artifact_access_request_redirects import _reader_session

    viewer_switch["on"] = False
    reader = _reader_session(hosts)
    viewer_switch["on"] = True
    versions = reader.get(f"/p/{SHARE}/versions", headers={"Accept": "application/json"}).json()
    assert versions["versions"][0]["author"] == NAMELESS_EMAIL
    thread = reader.get(f"/p/{SHARE}/comments").json()["threads"][0]
    assert thread["author_name"] == NAMELESS_EMAIL
    assert thread["mentions"] == [{"name": NAMELESS_EMAIL}]


def test_an_anonymous_reader_gets_no_drafts_even_with_form_responses_on(guest, reader_state):
    reader_state["artifact"]["form_responses"] = True
    body = guest.get(f"/p/{SHARE}", headers=TAB).text
    assert 'class="gr-bar"' in body
    assert "data-draft-reader" not in body
    assert 'id="gr-draft"' not in body
    assert "guest-drafts.js" not in body


def _attribute_query(body: str, pattern: str) -> tuple[str, list[tuple[str, str]]]:
    import html
    import re
    from urllib.parse import parse_qsl, urlsplit

    match = re.search(pattern, body)
    assert match is not None
    parts = urlsplit(html.unescape(match.group(1)))
    return parts.path, parse_qsl(parts.query)


def test_the_link_language_reaches_the_guest_frame_and_the_sign_in(guest):
    body = guest.get(f"/p/{SHARE}?utm_source=news&lang=pt-BR", headers=TAB).text
    frame_path, frame_query = _attribute_query(body, r'<iframe[^>]* src="([^"]+)"')
    assert frame_path == f"/p/{SHARE}/guest/frame"
    assert frame_query == [("v", "1"), ("latest", "1"), ("utm_source", "news"), ("lang", "pt-BR")]
    assert _attribute_query(body, r'href="([^"]+)">Sign in</a>') == (f"/p/{SHARE}/signin", [("lang", "pt-BR")])


@pytest.mark.parametrize("query", ["lang=en&lang=cs", "lang=en%22%3E%3Cx", "lang=e", "lang="])
def test_a_repeated_or_malformed_language_stays_off_the_guest_frame(guest, query):
    body = guest.get(f"/p/{SHARE}?{query}", headers=TAB).text
    _path, frame_query = _attribute_query(body, r'<iframe[^>]* src="([^"]+)"')
    assert "lang" not in dict(frame_query)
    assert _attribute_query(body, r'href="([^"]+)">Sign in</a>') == (f"/p/{SHARE}/signin", [])


def test_copy_link_on_an_older_version_names_the_latest(guest):
    import re

    body = guest.get(f"/p/{SHARE}/v/1", headers=TAB).text
    copy_url = re.search(r'data-copy-url="([^"]+)"', body).group(1)
    assert copy_url.endswith(f"/p/{SHARE}?latest=1")
