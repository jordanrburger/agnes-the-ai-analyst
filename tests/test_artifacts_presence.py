"""Live cursors on the reader host, end to end on the in-memory reader fixtures.

Basic coverage of a new feature (issue #7230) plus its security properties:
who gets a presence token, what a token and a ticket can open, and when an
open socket is closed. The browser half is ``tests/test_artifacts_presence_js.py``.
"""

from __future__ import annotations

import json
import re
import time
from html import unescape

import anyio.from_thread
import pytest
from starlette.websockets import WebSocketDisconnect

from app.artifacts import presence, presence_hub
from app.artifacts.reader_auth import ReaderContext
from app.coordination.factory import coordination
from src.artifacts.secrets import mint_presence_token
from tests.artifacts import reader_fixtures as _fx

artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state
reader_client = _fx.reader_client

SHARE = "sharE1"
WS_URL = f"wss://{_fx.HOST}/p/{SHARE}/presence/ws"
BINDING = {"sb": "cookie", "sms": 1, "sadm": "", "sexp": 4102444800, "rsid": "sess-1"}
_TAG = re.compile(r'<script src="/_static/presence\.js"[^>]*>')

USERS = {
    "u1": {"id": "u1", "name": "Jana Nováková", "email": "jana@example.com", "active": True},
    "u2": {"id": "u2", "name": "Petr Svoboda", "email": "petr@example.com", "active": True},
    "u3": {"id": "u3", "name": "", "email": "eva@example.com", "active": True},
}


class _Users:
    def get_by_id(self, user_id: str) -> dict | None:
        return USERS.get(user_id)


class _Preferences:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get_artifact_live_cursors(self, user_id: str) -> str:
        return self.values.get(user_id, "unset")

    def get_artifact_live_cursors_many(self, user_ids: list[str]) -> dict[str, str]:
        return {user_id: self.values.get(user_id, "unset") for user_id in user_ids}

    def set_artifact_live_cursors(self, user_id: str, value: str) -> str:
        self.values[user_id] = value
        return value


@pytest.fixture
def live(reader_state, artifacts_on, monkeypatch):
    from app import switches

    state = {"on": True, "level": "read", "prefs": _Preferences()}
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: state["on"] if name == presence.SWITCH else real(name))
    monkeypatch.setattr("src.repositories.users_repo", lambda: _Users())
    monkeypatch.setattr("src.repositories.user_preferences_repo", lambda: state["prefs"])
    monkeypatch.setattr("app.artifacts.reader_auth.binding_holds", lambda binding, subject: True)
    monkeypatch.setattr("app.artifacts.reader_auth.reader_level", lambda user, art: state["level"])
    monkeypatch.setattr("src.artifacts.audience.audience_covers", lambda art, *a, **k: True)
    monkeypatch.setattr("app.api.artifacts_reader._under_limit", lambda *args: True)
    reader_state["artifact"].update(visibility="instance")
    return state


@pytest.fixture
def one_loop(reader_client):
    with anyio.from_thread.start_blocking_portal() as portal:
        reader_client.portal = portal
        try:
            yield reader_client
        finally:
            reader_client.portal = None


def _tail(reader_state, user_id: str = "u1", **over) -> str:
    from app.api.artifacts_reader import _presence_tail

    ctx = ReaderContext(
        artifact=reader_state["artifact"],
        actor={"id": user_id, "level": "read"},
        level="read",
        binding=dict(BINDING),
        **over,
    )
    return _presence_tail(ctx, 1).decode("utf-8")


def _token(reader_state, user_id: str = "u1") -> str:
    tag = _TAG.search(_tail(reader_state, user_id))
    assert tag is not None
    found = re.search(r' data-token="([^"]*)"', tag.group(0))
    assert found is not None
    return unescape(found.group(1))


def _ticket(client, token: str):
    return client.post(f"/p/{SHARE}/presence/ticket", headers={"authorization": f"Bearer {token}", "origin": "null"})


def _connect(client, reader_state, user_id: str):
    response = _ticket(client, _token(reader_state, user_id))
    assert response.status_code == 200, response.text
    ws = client.websocket_connect(WS_URL)
    ws.__enter__()
    ws.send_text(json.dumps({"t": "auth", "ticket": response.json()["ticket"]}))
    return ws, ws.receive_json()


def _until(ws, predicate, limit: int = 60) -> dict:
    for _ in range(limit):
        frame = ws.receive_json()
        if predicate(frame):
            return frame
    raise AssertionError("expected frame never came")


def _close_code(ws) -> int:
    with pytest.raises(WebSocketDisconnect) as closed:
        for _ in range(200):
            ws.receive_text()
    return closed.value.code


def _cur(ws, anchor: str = "#intro", x: float = 0.25, y: float = 0.5, **extra) -> None:
    ws.send_text(json.dumps({"t": "cur", "a": anchor, "x": x, "y": y, **extra}))


def test_only_a_signed_in_reader_gets_the_tag_and_a_ticket(reader_client, reader_state, live):
    reader_state["artifact"].update(visibility="public")
    page = reader_client.get(f"/p/{SHARE}").text
    assert not _TAG.search(page)
    assert reader_client.post(f"/p/{SHARE}/presence/ticket", headers={"origin": "null"}).status_code == 403

    assert _TAG.search(_tail(reader_state))
    assert _tail(reader_state, read_only=True) == ""
    response = _ticket(reader_client, _token(reader_state))
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "null"
    assert "access-control-allow-credentials" not in response.headers
    assert response.json()["visibility"] == "unset"


def test_a_token_for_another_artifact_is_refused(reader_client, reader_state, live):
    other = {**reader_state["artifact"], "id": "pub_2", "share_id": "other1"}
    token = mint_presence_token(other, user_id="u1", version_number=1, page_id=None, binding=BINDING)

    response = _ticket(reader_client, token)

    assert (response.status_code, response.json()["error"]) == (403, "invalid_presence_token")


def test_the_reader_menu_and_the_setting_both_gate_presence(reader_client, reader_state, live):
    token = _token(reader_state)
    reader_state["artifact"]["reader_menu"] = False
    assert _tail(reader_state) == ""
    assert _ticket(reader_client, token).json()["error"] == "live_cursors_off"

    reader_state["artifact"].update(reader_menu=True, live_cursors=False)
    assert _tail(reader_state) == ""
    assert _ticket(reader_client, token).status_code == 403


def test_a_ticket_opens_one_socket_only(one_loop, reader_state, live):
    response = _ticket(one_loop, _token(reader_state))
    ticket = response.json()["ticket"]
    with one_loop.websocket_connect(WS_URL) as first:
        first.send_text(json.dumps({"t": "auth", "ticket": ticket}))
        assert first.receive_json()["t"] == "hello"
        with one_loop.websocket_connect(WS_URL) as second:
            second.send_text(json.dumps({"t": "auth", "ticket": ticket}))
            assert _close_code(second) == presence_hub.CLOSE_AUTH


def test_a_socket_without_an_auth_frame_is_closed(one_loop, reader_state, live, monkeypatch):
    monkeypatch.setattr(presence_hub, "AUTH_DEADLINE_SECONDS", 0.2)
    with one_loop.websocket_connect(WS_URL) as ws:
        assert _close_code(ws) == presence_hub.CLOSE_AUTH


def test_names_and_colours_come_from_the_server(one_loop, reader_state, live):
    live["prefs"].values.update(u1="visible", u2="visible")
    watcher, hello = _connect(one_loop, reader_state, "u1")
    mover, _ = _connect(one_loop, reader_state, "u2")
    try:
        assert hello["visibility"] == "visible" and hello["peers"] == []
        _cur(mover, n="Mallory", c="#000000", p="forged", u="forged")
        frame = _until(watcher, lambda f: f["t"] == "delta" and any(p["a"] == "#intro" for p in f["up"]))
        peer = next(p for p in frame["up"] if p["a"] == "#intro")
        assert peer["n"] == "Petr Svoboda" and peer["c"] == presence.colour("u2")
        assert peer["p"] != "forged" and peer["u"] != "forged"
        assert (peer["x"], peer["y"]) == (0.25, 0.5)
        assert frame["count"] == 2
    finally:
        mover.__exit__(None, None, None)
        watcher.__exit__(None, None, None)


@pytest.mark.parametrize("choice", ["hidden", "unset"])
def test_a_reader_who_is_not_shown_stays_out_of_the_roster(one_loop, reader_state, live, choice):
    live["prefs"].values.update(u1="visible", u3="visible")
    if choice == "hidden":
        live["prefs"].values["u2"] = "hidden"
    shown, _ = _connect(one_loop, reader_state, "u1")
    quiet, hello = _connect(one_loop, reader_state, "u2")
    try:
        assert hello["visibility"] == choice
        assert [p["n"] for p in hello["peers"]] == ["Jana Nováková"]
        _cur(quiet, anchor="#secret")
        _cur(shown)
        _until(quiet, lambda f: f["t"] == "delta" and any(p["a"] == "#intro" for p in f["up"]))
        late, late_hello = _connect(one_loop, reader_state, "u3")
        late.__exit__(None, None, None)
        assert [p["n"] for p in late_hello["peers"]] == ["Jana Nováková"]
        assert late_hello["count"] == 2
    finally:
        quiet.__exit__(None, None, None)
        shown.__exit__(None, None, None)


def test_the_token_can_hide_a_reader_but_never_show_one(one_loop, reader_state, live):
    token = _token(reader_state)
    headers = {"authorization": f"Bearer {token}", "origin": "null", "content-type": "application/json"}

    def _set(value: str):
        return one_loop.post(
            f"/p/{SHARE}/presence/visibility", headers=headers, content=json.dumps({"visibility": value})
        )

    refused = _set("visible")
    assert (refused.status_code, refused.json()["error"]) == (403, "consent_required")
    assert "u1" not in live["prefs"].values
    live["prefs"].values["u1"] = "visible"
    ws, hello = _connect(one_loop, reader_state, "u1")
    try:
        assert hello["visibility"] == "visible"
        assert _set("hidden").json() == {"visibility": "hidden"}
        assert live["prefs"].values["u1"] == "hidden"
        assert _until(ws, lambda f: f["t"] == "vis") == {"t": "vis", "visibility": "hidden"}
    finally:
        ws.__exit__(None, None, None)


def _choice_form(client, *, origin: str | None = _fx.BASE_URL, **fields):
    headers = {"origin": origin} if origin else {}
    return client.post(f"/p/{SHARE}/presence/choice", data=fields, headers=headers)


def test_only_the_trusted_choice_page_shows_a_reader(one_loop, reader_state, live, monkeypatch):
    from app.artifacts.reader_auth import VIEWER_COOKIE
    from src.artifacts.secrets import mint_viewer_cookie

    monkeypatch.setattr(
        "app.artifacts.reader_auth.live_session_user", lambda user_id, *a, **k: USERS.get(user_id)
    )
    anonymous = _choice_form(one_loop, visibility="visible", csrf_token="x")
    assert anonymous.status_code != 200 and "u1" not in live["prefs"].values

    one_loop.cookies.set("__Host-" + VIEWER_COOKIE, mint_viewer_cookie("u1", _fx.HOST), domain=_fx.HOST)
    page = one_loop.get(f"/p/{SHARE}/presence/choice")
    assert page.status_code == 200
    assert presence.CHOICE_QUESTION in unescape(page.text)
    assert page.headers["cross-origin-opener-policy"] == "same-origin"
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert "u1" not in live["prefs"].values
    found = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
    assert found is not None
    csrf = unescape(found.group(1))

    assert _choice_form(one_loop, visibility="visible").status_code == 403
    assert _choice_form(one_loop, visibility="visible", csrf_token="forged").status_code == 403
    assert "u1" not in live["prefs"].values

    ws, hello = _connect(one_loop, reader_state, "u1")
    try:
        assert hello["visibility"] == "unset"
        done = _choice_form(one_loop, visibility="visible", csrf_token=csrf)
        assert done.status_code == 200 and "You can close this tab." in done.text
        assert live["prefs"].values["u1"] == "visible"
        assert _until(ws, lambda f: f["t"] == "vis") == {"t": "vis", "visibility": "visible"}
    finally:
        ws.__exit__(None, None, None)

    reader_state["artifact"]["reader_menu"] = False
    assert one_loop.get(f"/p/{SHARE}/presence/choice").status_code == 404


def test_lost_access_closes_the_socket_on_the_next_recheck(one_loop, reader_state, live, monkeypatch):
    monkeypatch.setattr(presence_hub, "RECHECK_SECONDS", 0.1)
    ws, _ = _connect(one_loop, reader_state, "u1")
    live["level"] = None
    assert _close_code(ws) == presence_hub.CLOSE_GONE
    assert _ticket(one_loop, _token_without_check(reader_state)).status_code == 403


def _token_without_check(reader_state) -> str:
    return mint_presence_token(reader_state["artifact"], user_id="u1", version_number=1, page_id=None, binding=BINDING)


def test_switching_off_closes_sockets_and_removes_the_tag(one_loop, reader_state, live, monkeypatch):
    from app.artifacts.headers import content_csp

    monkeypatch.setattr(presence_hub, "RECHECK_SECONDS", 0.1)
    assert f"wss://{_fx.HOST}" in content_csp(f"https://{_fx.HOST}")
    token = _token(reader_state)
    ws, _ = _connect(one_loop, reader_state, "u1")
    live["on"] = False
    assert _close_code(ws) == presence_hub.CLOSE_GONE
    assert _tail(reader_state) == ""
    assert _ticket(one_loop, token).status_code == 404
    assert "wss://" not in content_csp(f"https://{_fx.HOST}")


def test_a_remote_batch_is_merged_never_republished_and_expires(one_loop, reader_state, live, monkeypatch):
    monkeypatch.setattr(presence_hub, "LEASE_EXPIRY_SECONDS", 0.6)
    channel = presence_hub.CHANNEL_PREFIX + presence.room_key("pub_1", 1, "")
    seen: list[dict] = []
    stop = coordination().subscribe(channel, lambda raw: seen.append(json.loads(raw)))
    ws, _ = _connect(one_loop, reader_state, "u1")
    try:
        remote = {"p": "remote1", "u": "k1", "n": "Remote Reader", "c": "#336699", "a": "#intro", "x": 0.1, "y": 0.2}
        coordination().publish(channel, json.dumps({"origin": "elsewhere", "seq": 1, "up": [remote], "gone": []}))
        frame = _until(ws, lambda f: f["t"] == "delta" and f["up"])
        assert frame["up"][0]["n"] == "Remote Reader" and frame["count"] == 1
        gone = _until(ws, lambda f: f["t"] == "delta" and f["gone"])
        assert gone["gone"] == ["remote1"]
        own = [m for m in seen if m.get("origin") not in ("elsewhere", None)]
        assert all("remote1" not in json.dumps(m) for m in own)
    finally:
        stop()
        ws.__exit__(None, None, None)


def test_socket_limits_per_person_and_per_room(one_loop, reader_state, live, monkeypatch):
    monkeypatch.setattr(
        presence,
        "limits",
        lambda: {"max_sockets_per_user": 1, "max_sockets_per_room": 2, "max_sockets_total": 1000},
    )
    first, _ = _connect(one_loop, reader_state, "u1")
    try:
        response = _ticket(one_loop, _token(reader_state, "u1"))
        with one_loop.websocket_connect(WS_URL) as twin:
            twin.send_text(json.dumps({"t": "auth", "ticket": response.json()["ticket"]}))
            assert _close_code(twin) == presence_hub.CLOSE_LIMIT
        second, _ = _connect(one_loop, reader_state, "u2")
        try:
            response = _ticket(one_loop, _token(reader_state, "u3"))
            with one_loop.websocket_connect(WS_URL) as third:
                third.send_text(json.dumps({"t": "auth", "ticket": response.json()["ticket"]}))
                assert _close_code(third) == presence_hub.CLOSE_LIMIT
        finally:
            second.__exit__(None, None, None)
    finally:
        first.__exit__(None, None, None)


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    @staticmethod
    def time() -> float:
        return time.time()


def test_frames_past_the_rate_limit_are_dropped_unread(one_loop, reader_state, live, monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(presence_hub, "time", clock)
    live["prefs"].values.update(u1="visible", u2="visible")
    watcher, _ = _connect(one_loop, reader_state, "u1")
    sender, _ = _connect(one_loop, reader_state, "u2")
    try:
        for step in range(presence_hub.MAX_FRAMES_PER_SECOND):
            _cur(sender, x=step / 100)
        for _ in range(5):
            sender.send_text("not json")
        _until(watcher, lambda f: f["t"] == "delta" and any(p["x"] == 0.39 for p in f["up"]))
        clock.now += 2
        _cur(sender, anchor="#after")
        frame = _until(watcher, lambda f: f["t"] == "delta" and any(p["a"] == "#after" for p in f["up"]))
        assert frame["count"] == 2
    finally:
        sender.__exit__(None, None, None)
        watcher.__exit__(None, None, None)


def test_oversized_frames_close_the_socket(one_loop, reader_state, live):
    ws, _ = _connect(one_loop, reader_state, "u1")
    oversized = json.dumps({"t": "cur", "a": "#" + "a" * presence_hub.MAX_FRAME_BYTES, "x": 0.1, "y": 0.1})
    for _ in range(presence_hub.MAX_MALFORMED_IN_ROW):
        ws.send_text(oversized)
    assert _close_code(ws) == presence_hub.CLOSE_MALFORMED
