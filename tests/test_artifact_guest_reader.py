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


def test_guest_frame_is_the_document_framed_by_the_reader_host_only(guest):
    response = guest.get(f"/p/{SHARE}/guest/frame", headers={**TAB, "Sec-Fetch-Dest": "iframe"})
    assert response.status_code == 200
    assert "frame-ancestors 'self'" in response.headers["content-security-policy"]
    assert "guest-frame.js" in response.text
    assert "present.js" in response.text
    assert "reader-menu.js" not in response.text


@pytest.mark.parametrize("name", ["guest-reader.js", "guest-reader.css", "guest-frame.js"])
def test_guest_assets_are_served(guest, name):
    assert guest.get(f"/_static/{name}").status_code == 200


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
