"""Live cursors on the reader host, end to end on the in-memory reader fixtures.

Basic coverage of a new feature (issue #7230) plus its security properties:
who gets a presence token, what a token and a ticket can open, and when an
open socket is closed. The browser half is ``tests/test_artifacts_presence_js.py``.
"""

from __future__ import annotations

import json
import re
from html import unescape

import anyio.from_thread
import pytest
from starlette.websockets import WebSocketDisconnect

from app.artifacts import presence, presence_hub
from app.artifacts.reader_auth import ReaderContext
from app.artifacts import reader_auth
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
_REAL_READER_LEVEL = reader_auth.reader_level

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
    try:
        with pytest.raises(WebSocketDisconnect) as closed:
            for _ in range(200):
                ws.receive_text()
    finally:
        ws.__exit__(None, None, None)
    return closed.value.code


def _cur(ws, anchor: str = "#intro", x: float = 0.25, y: float = 0.5, **extra) -> None:
    ws.send_text(json.dumps({"t": "cur", "a": anchor, "x": x, "y": y, **extra}))


def _auth(client, ticket: str, url: str = WS_URL):
    ws = client.websocket_connect(url)
    ws.__enter__()
    ws.send_text(json.dumps({"t": "auth", "ticket": ticket}))
    return ws


def _in_loop(client, func):
    async def _call():
        return await func()

    return client.portal.call(_call)


def _peer(user_id: str):
    current = presence_hub._HUB
    assert current is not None
    return next(p for room in current.rooms.values() for p in room.local.values() if p.user_id == user_id)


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
    assert response.json()["choice"] == f"/p/{SHARE}/presence/choice"


def test_an_unused_ticket_leaves_nothing_in_the_coordination_store(reader_client, reader_state, live):
    assert _ticket(reader_client, _token(reader_state)).status_code == 200
    store = getattr(coordination(), "_kv", {})
    assert not [key for key in store if key.startswith(presence.TICKET_KEY_PREFIX)]


@pytest.mark.parametrize(
    "bound",
    [
        {"art": "pub_2", "shr": "other1"},
        {"ver": 2},
        {"pag": "ap_nope"},
    ],
)
def test_a_token_bound_elsewhere_is_refused(reader_client, reader_state, live, bound):
    target = {**reader_state["artifact"]}
    if "art" in bound:
        target.update(id=bound["art"], share_id=bound["shr"])
    token = mint_presence_token(
        target, user_id="u1", version_number=bound.get("ver", 1), page_id=bound.get("pag"), binding=BINDING
    )

    response = _ticket(reader_client, token)

    assert response.status_code == 403
    assert response.json()["error"] in ("invalid_presence_token", "version_gone")


def test_the_reader_menu_and_the_setting_both_gate_presence(reader_client, reader_state, live):
    token = _token(reader_state)
    reader_state["artifact"]["reader_menu"] = False
    assert _tail(reader_state) == ""
    assert _ticket(reader_client, token).json()["error"] == "live_cursors_off"

    reader_state["artifact"].update(reader_menu=True, live_cursors=False)
    assert _tail(reader_state) == ""
    assert _ticket(reader_client, token).status_code == 403


def test_a_ticket_opens_one_socket_on_its_own_share_only(one_loop, reader_state, live):
    ticket = _ticket(one_loop, _token(reader_state)).json()["ticket"]
    elsewhere = _auth(one_loop, ticket, f"wss://{_fx.HOST}/p/other1/presence/ws")
    assert _close_code(elsewhere) == presence_hub.CLOSE_AUTH
    ticket = _ticket(one_loop, _token(reader_state)).json()["ticket"]
    first = _auth(one_loop, ticket)
    try:
        assert first.receive_json()["t"] == "hello"
        second = _auth(one_loop, ticket)
        assert _close_code(second) == presence_hub.CLOSE_AUTH
    finally:
        first.__exit__(None, None, None)


def test_a_socket_without_an_auth_frame_is_closed(one_loop, reader_state, live, monkeypatch):
    monkeypatch.setattr(presence_hub, "AUTH_DEADLINE_SECONDS", 0.2)
    with one_loop.websocket_connect(WS_URL) as ws:
        assert _close_code(ws) == presence_hub.CLOSE_AUTH


def test_unauthenticated_sockets_past_the_cap_are_refused_before_accept(one_loop, reader_state, live, monkeypatch):
    monkeypatch.setattr(presence, "limits", lambda: {**presence.LIMIT_DEFAULTS, "max_unauthenticated_sockets": 1})
    monkeypatch.setattr(presence_hub, "AUTH_DEADLINE_SECONDS", 3.0)
    with one_loop.websocket_connect(WS_URL) as waiting:
        with pytest.raises(WebSocketDisconnect) as refused:
            with one_loop.websocket_connect(WS_URL):
                pass
        assert refused.value.code == presence_hub.CLOSE_BUSY
        waiting.send_text(json.dumps({"t": "auth", "ticket": "nope"}))
        assert _close_code(waiting) == presence_hub.CLOSE_AUTH


def test_a_ticket_reflects_access_and_choice_at_join_not_at_issue(one_loop, reader_state, live):
    live["prefs"].values["u1"] = "visible"
    ticket = _ticket(one_loop, _token(reader_state)).json()["ticket"]
    live["prefs"].values["u1"] = "hidden"
    ws = _auth(one_loop, ticket)
    try:
        assert ws.receive_json()["visibility"] == "hidden"
    finally:
        ws.__exit__(None, None, None)

    ticket = _ticket(one_loop, _token(reader_state)).json()["ticket"]
    live["level"] = None
    assert _close_code(_auth(one_loop, ticket)) == presence_hub.CLOSE_AUTH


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
    from src.artifacts.secrets import mint_viewer_cookie

    monkeypatch.setattr("app.artifacts.reader_auth.live_session_user", lambda user_id, *a, **k: USERS.get(user_id))
    anonymous = _choice_form(one_loop, visibility="visible", csrf_token="x")
    assert anonymous.status_code != 200 and "u1" not in live["prefs"].values

    one_loop.cookies.set("__Host-" + reader_auth.VIEWER_COOKIE, mint_viewer_cookie("u1", _fx.HOST), domain=_fx.HOST)
    page = one_loop.get(f"/p/{SHARE}/presence/choice")
    assert page.status_code == 200
    assert "Show your cursor to others?" in unescape(page.text)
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
        assert (
            done.status_code == 200 and "Your cursor is shown" in done.text and "You can close this tab." in done.text
        )
        assert live["prefs"].values["u1"] == "visible"
        assert _until(ws, lambda f: f["t"] == "vis") == {"t": "vis", "visibility": "visible"}
    finally:
        ws.__exit__(None, None, None)

    reader_state["artifact"]["reader_menu"] = False
    assert one_loop.get(f"/p/{SHARE}/presence/choice").status_code == 404


def test_the_recheck_never_raises_visibility(one_loop, reader_state, live):
    ws, _ = _connect(one_loop, reader_state, "u1")
    try:
        live["prefs"].values["u1"] = "visible"
        _in_loop(one_loop, lambda: presence_hub.hub().recheck())
        assert _peer("u1").visibility == "unset"
    finally:
        ws.__exit__(None, None, None)


def _schedule(client, start):
    async def _start():
        return [start()]

    return client.portal.call(_start)[0]


def _schedule_refresh(client, user_id: str):
    return _schedule(client, lambda: presence_hub.hub().refresh_visibility(user_id))


def _wait(client, task) -> None:
    async def _done(finished):
        await finished

    client.portal.call(_done, task)


def test_overlapping_refreshes_end_on_the_stored_choice(one_loop, reader_state, live, monkeypatch):
    import threading

    ws, _ = _connect(one_loop, reader_state, "u1")
    first_read, release = threading.Event(), threading.Event()
    calls: list[str] = []

    def _read(user_id: str) -> str:
        calls.append(user_id)
        if len(calls) == 1:
            first_read.set()
            release.wait(5)
            return "visible"
        return live["prefs"].values.get(user_id, "unset")

    monkeypatch.setattr(presence, "visibility_of", _read)
    try:
        older = _schedule_refresh(one_loop, "u1")
        assert first_read.wait(5)
        live["prefs"].values["u1"] = "hidden"
        newer = _schedule_refresh(one_loop, "u1")
        release.set()
        _wait(one_loop, older)
        _wait(one_loop, newer)
        assert _peer("u1").visibility == "hidden"
    finally:
        release.set()
        ws.__exit__(None, None, None)


@pytest.mark.parametrize(("before", "after"), [("visible", "hidden"), ("hidden", "visible")])
def test_a_choice_during_a_join_reaches_the_new_socket(one_loop, reader_state, live, monkeypatch, before, after):
    import threading

    live["prefs"].values["u1"] = before
    ticket = _ticket(one_loop, _token(reader_state)).json()["ticket"]
    join_read, release = threading.Event(), threading.Event()
    calls: list[str] = []

    def _read(user_id: str) -> str:
        calls.append(user_id)
        value = live["prefs"].values.get(user_id, "unset")
        if len(calls) == 1:
            join_read.set()
            release.wait(5)
        return value

    monkeypatch.setattr(presence, "visibility_of", _read)
    ws = _auth(one_loop, ticket)
    try:
        assert join_read.wait(5)
        live["prefs"].values["u1"] = after
        refresh = _schedule_refresh(one_loop, "u1")
        release.set()
        assert ws.receive_json()["t"] == "hello"
        _wait(one_loop, refresh)
        assert _peer("u1").visibility == after
    finally:
        release.set()
        ws.__exit__(None, None, None)


def test_a_recheck_leaves_a_newer_choice_alone(one_loop, reader_state, live, monkeypatch):
    import threading

    ws, _ = _connect(one_loop, reader_state, "u1")
    started, release = threading.Event(), threading.Event()
    real = presence.open_artifact

    def _slow(*args):
        started.set()
        release.wait(5)
        return real(*args)

    monkeypatch.setattr(presence, "open_artifact", _slow)
    try:
        recheck = _schedule(one_loop, lambda: presence_hub.hub().loop.create_task(presence_hub.hub().recheck()))
        assert started.wait(5)
        live["prefs"].values["u1"] = "visible"
        _wait(one_loop, _schedule_refresh(one_loop, "u1"))
        release.set()
        _wait(one_loop, recheck)
        assert _peer("u1").visibility == "visible"
    finally:
        release.set()
        ws.__exit__(None, None, None)


def test_a_failed_read_hides_the_reader(one_loop, reader_state, live, monkeypatch):
    live["prefs"].values["u1"] = "visible"
    ws, hello = _connect(one_loop, reader_state, "u1")

    def _broken(user_id: str) -> str:
        raise RuntimeError("database down")

    monkeypatch.setattr(presence, "visibility_of", _broken)
    try:
        assert hello["visibility"] == "visible"
        _wait(one_loop, _schedule_refresh(one_loop, "u1"))
        assert _peer("u1").visibility == "hidden"
    finally:
        ws.__exit__(None, None, None)


def test_a_failing_recheck_closes_sockets_once_validation_is_stale(one_loop, reader_state, live, monkeypatch):
    def _broken(rooms):
        raise RuntimeError("database down")

    monkeypatch.setattr(presence, "recheck", _broken)
    monkeypatch.setattr(presence_hub, "RECHECK_SECONDS", 0.05)
    monkeypatch.setattr(presence_hub, "VALIDATION_MAX_AGE_SECONDS", 0.3)
    ws, _ = _connect(one_loop, reader_state, "u1")
    assert _close_code(ws) == presence_hub.CLOSE_GONE


def test_lost_access_closes_the_socket_on_the_next_recheck(one_loop, reader_state, live, monkeypatch):
    monkeypatch.setattr(presence_hub, "RECHECK_SECONDS", 0.1)
    monkeypatch.setattr("app.artifacts.reader_auth.reader_level", _REAL_READER_LEVEL)
    reader_state["artifact"].update(visibility="public")
    ws, _ = _connect(one_loop, reader_state, "u1")
    reader_state["artifact"].update(visibility="instance")
    assert _close_code(ws) == presence_hub.CLOSE_GONE
    assert _ticket(one_loop, _token_without_check(reader_state)).status_code == 403


def _token_without_check(reader_state) -> str:
    return mint_presence_token(reader_state["artifact"], user_id="u1", version_number=1, page_id=None, binding=BINDING)


@pytest.mark.parametrize("change", [{"live_cursors": False}, {"reader_menu": False}])
def test_turning_the_setting_or_the_menu_off_closes_open_sockets(one_loop, reader_state, live, monkeypatch, change):
    monkeypatch.setattr(presence_hub, "RECHECK_SECONDS", 0.1)
    ws, _ = _connect(one_loop, reader_state, "u1")
    reader_state["artifact"].update(change)
    assert _close_code(ws) == presence_hub.CLOSE_GONE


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


def test_a_socket_is_renewed_after_its_life(one_loop, reader_state, live, monkeypatch):
    monkeypatch.setattr(presence_hub, "SOCKET_LIFE_SECONDS", 0.3)
    ws, _ = _connect(one_loop, reader_state, "u1")
    assert _close_code(ws) == presence_hub.CLOSE_RENEW


def test_a_reader_too_far_behind_is_closed(one_loop, reader_state, live, monkeypatch):
    monkeypatch.setattr(presence_hub, "MAX_PENDING_CHANGES", 0)
    live["prefs"].values.update(u1="visible", u2="visible")
    watcher, _ = _connect(one_loop, reader_state, "u1")
    mover, _ = _connect(one_loop, reader_state, "u2")
    try:
        assert _close_code(watcher) == presence_hub.CLOSE_BUSY
    finally:
        mover.__exit__(None, None, None)


def test_one_failing_room_does_not_stop_the_tick(one_loop, reader_state, live, monkeypatch):
    real = presence_hub.PresenceHub._deliver
    calls = {"n": 0}

    def _flaky(self, room):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("one bad tick")
        return real(self, room)

    monkeypatch.setattr(presence_hub.PresenceHub, "_deliver", _flaky)
    live["prefs"].values.update(u1="visible", u2="visible")
    watcher, _ = _connect(one_loop, reader_state, "u1")
    mover, _ = _connect(one_loop, reader_state, "u2")
    try:
        _cur(mover)
        _until(watcher, lambda f: f["t"] == "delta" and any(p["a"] == "#intro" for p in f["up"]))
    finally:
        mover.__exit__(None, None, None)
        watcher.__exit__(None, None, None)


def test_socket_limits_per_person_room_and_process(one_loop, reader_state, live, monkeypatch):
    limits = {**presence.LIMIT_DEFAULTS, "max_sockets_per_user": 1, "max_sockets_per_room": 2}
    monkeypatch.setattr(presence, "limits", lambda: limits)
    first, _ = _connect(one_loop, reader_state, "u1")
    try:
        ticket = _ticket(one_loop, _token(reader_state, "u1")).json()["ticket"]
        assert _close_code(_auth(one_loop, ticket)) == presence_hub.CLOSE_LIMIT
        second, _ = _connect(one_loop, reader_state, "u2")
        try:
            ticket = _ticket(one_loop, _token(reader_state, "u3")).json()["ticket"]
            assert _close_code(_auth(one_loop, ticket)) == presence_hub.CLOSE_LIMIT
        finally:
            second.__exit__(None, None, None)
        limits.update(max_sockets_per_room=300, max_sockets_per_process=1)
        ticket = _ticket(one_loop, _token(reader_state, "u3")).json()["ticket"]
        assert _close_code(_auth(one_loop, ticket)) == presence_hub.CLOSE_LIMIT
    finally:
        first.__exit__(None, None, None)


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now


class _ScriptedSocket:
    def __init__(self, clock: _Clock, frames: list[tuple[float, str]]) -> None:
        from starlette.websockets import WebSocketState

        self.clock = clock
        self.frames = list(frames)
        self.application_state = WebSocketState.CONNECTED
        self.closed: int | None = None

    async def receive(self) -> dict:
        if not self.frames:
            return {"type": "websocket.disconnect", "code": 1000}
        at, text = self.frames.pop(0)
        self.clock.now = at
        return {"type": "websocket.receive", "text": text}

    async def close(self, code: int, reason: str = "") -> None:
        self.closed = code


def _drive(monkeypatch, frames: list[tuple[float, str]]) -> tuple[_ScriptedSocket, list]:
    import asyncio
    from types import SimpleNamespace

    clock = _Clock()
    monkeypatch.setattr(presence_hub, "time", clock)
    ws = _ScriptedSocket(clock, frames)
    moves: list = []
    current = SimpleNamespace(move=lambda room, peer, state: moves.append(state))
    peer = SimpleNamespace(ws=ws, closing=False)
    asyncio.run(presence_hub._receive(current, None, peer))
    return ws, moves


def _frame(x: float) -> str:
    return json.dumps({"t": "cur", "a": "#intro", "x": x, "y": 0.5})


def test_frames_past_the_rate_limit_are_dropped_unread(monkeypatch):
    limit = presence_hub.MAX_FRAMES_PER_SECOND
    frames = [(1000.0, _frame(step / 100)) for step in range(limit)]
    frames += [(1000.0, "not json")] * 5
    frames.append((1002.0, _frame(0.99)))

    ws, moves = _drive(monkeypatch, frames)

    assert ws.closed is None
    assert len(moves) == limit + 1


def test_a_sustained_flood_closes_the_socket(monkeypatch):
    limit = presence_hub.MAX_FRAMES_PER_SECOND
    frames = [
        (1000.0 + second, _frame(step / 100))
        for second in range(presence_hub.MAX_RATE_STRIKES + 1)
        for step in range(limit + 2)
    ]

    ws, _moves = _drive(monkeypatch, frames)

    assert ws.closed == presence_hub.CLOSE_LIMIT


def test_a_short_burst_is_dropped_but_not_closed(monkeypatch):
    limit = presence_hub.MAX_FRAMES_PER_SECOND
    frames = [(1000.0, _frame(0.1))] * (limit + 5) + [(1001.5, _frame(0.2)), (1003.0, _frame(0.3))]

    ws, moves = _drive(monkeypatch, frames)

    assert ws.closed is None and len(moves) == limit + 2


def test_an_oversized_frame_closes_the_socket_at_once(one_loop, reader_state, live):
    ws, _ = _connect(one_loop, reader_state, "u1")
    ws.send_text(json.dumps({"t": "cur", "a": "#" + "a" * presence_hub.MAX_FRAME_BYTES, "x": 0.1, "y": 0.1}))
    assert _close_code(ws) == presence_hub.CLOSE_MALFORMED
