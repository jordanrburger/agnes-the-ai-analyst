from __future__ import annotations

import re
from html import unescape

import pytest

from tests.artifacts import reader_fixtures as _fx

artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state
reader_client = _fx.reader_client

SHARE = "sharE1"
_TAG = re.compile(rb'<script src="/_static/version-watch\.js"[^>]*>')


def _tag(client, query: str = "") -> bytes:
    found = _TAG.search(client.get(f"/p/{SHARE}{query}").content)
    assert found is not None
    return found.group(0)


def _token(client) -> str:
    found = re.search(rb' data-token="([^"]*)"', _tag(client))
    assert found is not None
    return unescape(found.group(1).decode())


def _head(client, token: str | None):
    headers = {"origin": "null"}
    if token is not None:
        headers["authorization"] = f"Bearer {token}"
    return client.get(f"/p/{SHARE}/head", headers=headers)


def test_an_anonymous_reader_of_a_public_link_sees_the_head_move(reader_client, reader_state):
    token = _token(reader_client)

    first = _head(reader_client, token)
    reader_state["artifact"]["head_version"] = 2
    second = _head(reader_client, token)

    assert (first.status_code, first.json()) == (200, {"head_version": 1})
    assert (second.status_code, second.json()) == (200, {"head_version": 2})
    assert second.headers["access-control-allow-origin"] == "null"
    assert reader_client.get("/_static/version-watch.js").status_code == 200


def test_screen_mode_is_marked_on_the_tag_only_when_asked(reader_client):
    assert b'data-screen="1"' in _tag(reader_client, "?refresh=auto")
    assert b"data-screen" not in _tag(reader_client)


@pytest.mark.parametrize(
    "change",
    [
        {"visibility": "instance"},
        {"share_generation": 1},
        {"password_hash": "set", "password_epoch": 1},
        {"status": "trashed"},
    ],
    ids=["link_closed", "link_rotated", "password_added", "trashed"],
)
def test_a_change_after_the_page_loaded_stops_the_answer(reader_client, reader_state, change):
    token = _token(reader_client)
    reader_state["artifact"].update(change)

    response = _head(reader_client, token)

    assert response.status_code in (403, 404)
    assert "head_version" not in response.text


@pytest.mark.parametrize("space_reader", [True, False])
def test_unlocking_a_screen_link_keeps_screen_mode(monkeypatch, space_reader):
    from app.api.artifacts_reader import _unlock_return_path

    monkeypatch.setattr("app.api.artifacts_reader.space_reader_enabled", lambda: space_reader)

    assert _unlock_return_path(f"/p/{SHARE}?refresh=auto", SHARE) == f"/p/{SHARE}?refresh=auto"
    assert _unlock_return_path(f"/p/{SHARE}?utm_source=tv&refresh=auto", SHARE) == (
        f"/p/{SHARE}?utm_source=tv&refresh=auto"
    )


def test_no_token_or_another_artifacts_token_gets_nothing(reader_client):
    from src.artifacts.secrets import mint_watch_token

    other = mint_watch_token({"id": "pub_other", "share_id": "shareB"}, user_id=None, binding=None)

    assert _head(reader_client, None).status_code == 403
    assert _head(reader_client, other).status_code == 403
