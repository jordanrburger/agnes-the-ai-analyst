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
    assert f'src="/p/{SHARE}/guest/frame?utm_source=news"' in body
    assert "Sign in" in body
    assert "reader-menu.js" not in body
    assert response.headers["x-frame-options"] == "DENY"


def test_an_older_version_frames_that_version(guest):
    body = guest.get(f"/p/{SHARE}/v/1", headers=TAB).text
    assert f'src="/p/{SHARE}/guest/frame?v=1"' in body
    assert "Version 1" in body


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
