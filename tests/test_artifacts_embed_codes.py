"""One-time embed codes: the compare modal's side-by-side preview without
reader-host cookies.

The modal on the MAIN origin frames ``https://<reader host>/p/{s}/v/{n}/embed``.
A browser does not send the reader host's ``pub_session`` cookie into a frame
whose top-level page is another site, so an instance-only artifact could only
ever show the embed gate there. The main origin therefore mints, per version,
a single-use 120-second code bound to (artifact, version, user, host), and the
embed route redeems it instead of a cookie.

What is pinned here: the code is single-use, expires, is bound to its version,
its user's CURRENT access and this host; a plain reader cannot get a code for
somebody else's proposal; a trashed artifact redeems nothing; the redeemed
embed sets no cookie and keeps its CSP; and every failure is the same framable
gate a signed-out frame gets (no 500, no existence oracle).
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.artifacts.reader_auth import EMBED_CODE_TTL_SECONDS, VIEWER_COOKIE
from src.artifacts.secrets import embed_code_key
from tests.artifacts import reader_fixtures as _fx

# The reader host is served over https in these tests, where every reader-host
# cookie travels under its `__Host-` name (see reader_auth.cookie_name).
VIEWER_COOKIE = "__Host-" + VIEWER_COOKIE

HOST = _fx.HOST
BASE_URL = _fx.BASE_URL
MAIN_URL = _fx.MAIN_URL
artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state

SHARE = "sharE1"
PUB = "pub_1"
OWNER = "analyst1"
HTML = {"Accept": "text/html,application/xhtml+xml"}


@pytest.fixture
def instance_artifact(artifact):
    artifact["visibility"] = "instance"
    artifact["instance_audience"] = "shared"
    artifact["owner_user_id"] = OWNER
    # Opted in to "Ask Agnes" so the ask-mode tests below can mint; the gate
    # test flips it off. A plain (compare) code never looks at it.
    artifact["chat_enabled"] = True
    return artifact


@pytest.fixture(autouse=True)
def chat_switch(monkeypatch):
    """The instance switch `artifacts.chat.enabled`, read per call by the
    ask gate; on for this module unless a test turns it off."""
    state = {"on": True}
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: state["on"])
    return state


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
def coordination_reset():
    from app.coordination.factory import reset_coordination_for_tests

    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


@pytest.fixture
def hosts(shared_app, seeded_app, artifacts_on, reader_state, instance_artifact, coordination_reset):
    token = seeded_app["analyst_token"]
    return {
        "reader": TestClient(shared_app, base_url=BASE_URL),
        "main": TestClient(shared_app, base_url=MAIN_URL, headers={"Authorization": f"Bearer {token}"}),
    }


def _mint(main: TestClient, versions: list[int]):
    return main.post(f"/api/artifacts/{PUB}/embed-codes", json={"versions": versions})


def _code(main: TestClient, number: int = 1) -> str:
    response = _mint(main, [number])
    assert response.status_code == 200, response.text
    return response.json()["codes"][str(number)]


def _session_issued_seconds_ago(token: str, seconds: int) -> str:
    from datetime import datetime, timedelta

    import app.auth.jwt as jwt_module

    claims = jwt_module.verify_token(token)

    class _Earlier(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) - timedelta(seconds=seconds)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(jwt_module, "datetime", _Earlier)
        return jwt_module.create_access_token(claims["sub"], claims["email"])


def _sign_in_with_an_older_session(main: TestClient) -> None:
    token = main.headers["Authorization"].removeprefix("Bearer ")
    main.headers["Authorization"] = f"Bearer {_session_issued_seconds_ago(token, 2)}"


def _is_gate(response) -> bool:
    return response.status_code == 401 and 'src="/_static/embed-gate.js"' in response.text


# -- minting (main origin) ----------------------------------------------------


def test_mint_returns_one_code_per_version_and_stores_only_a_hash(hosts, reader_state):
    from app.coordination.factory import coordination
    from tests.artifacts.reader_fixtures import make_version

    reader_state["repo"].versions.append(make_version(2))
    response = _mint(hosts["main"], [1, 2])
    assert response.status_code == 200, response.text
    codes = response.json()["codes"]
    assert set(codes) == {"1", "2"}
    assert codes["1"] != codes["2"]
    assert response.headers["cache-control"] == "no-store"
    stored = json.loads(coordination().kv_get(embed_code_key(codes["1"])))
    binding = stored.pop("binding")
    assert stored == {
        "artifact_id": PUB,
        "share_id": SHARE,
        "number": 1,
        "user_id": OWNER,
        "host": HOST,
        "read_only": True,
        "purpose": "embed",
    }
    # Bound to the minting credential (the analyst's session JWT here), its
    # issue time and whose view-as governs it.
    assert binding["origin"]["k"] == "session"
    assert binding["admin"] == OWNER
    assert binding["issued_ms"] > 0
    # Hashed at rest: the code itself is not the key.
    assert coordination().kv_get(codes["1"]) is None


def test_mint_refuses_more_than_two_versions_and_an_empty_list(hosts):
    assert _mint(hosts["main"], [1, 1, 1]).status_code == 422
    assert _mint(hosts["main"], []).status_code == 422


def test_mint_refuses_unknown_and_reserved_versions(hosts, reader_state):
    from tests.artifacts.reader_fixtures import make_version

    assert _mint(hosts["main"], [9]).status_code == 404
    reader_state["repo"].versions.append(make_version(2, state="reserved"))
    assert _mint(hosts["main"], [2]).status_code == 404


def test_mint_refuses_a_trashed_or_unreadable_artifact(hosts, instance_artifact):
    instance_artifact["status"] = "trashed"
    assert _mint(hosts["main"], [1]).status_code == 404
    instance_artifact["status"] = "draft"
    instance_artifact["owner_user_id"] = "somebody-else"
    assert _mint(hosts["main"], [1]).status_code == 404


# -- redeeming (reader host) --------------------------------------------------


def test_code_renders_the_embed_without_any_cookie(hosts):
    reader, code = hosts["reader"], _code(hosts["main"])
    # Without a code the frame gets the gate: no reader-host session exists.
    assert _is_gate(reader.get(f"/p/{SHARE}/v/1/embed", headers=HTML))

    response = reader.get(f"/p/{SHARE}/v/1/embed?c={code}", headers=HTML)
    assert response.status_code == 200, response.text
    assert b"Hello world" in response.content
    assert "set-cookie" not in response.headers
    assert VIEWER_COOKIE not in reader.cookies
    csp = response.headers["content-security-policy"]
    assert csp.startswith("sandbox allow-scripts")
    assert "allow-same-origin" not in csp
    assert "connect-src 'none'" in csp
    assert f"frame-ancestors {MAIN_URL}" in csp
    assert "x-frame-options" not in response.headers
    assert response.headers["referrer-policy"] == "no-referrer"
    # A preview, not a reading session.
    assert b"data-token" not in response.content
    assert b"reader-menu.js" not in response.content


def test_code_is_single_use(hosts):
    reader, code = hosts["reader"], _code(hosts["main"])
    assert reader.get(f"/p/{SHARE}/v/1/embed?c={code}", headers=HTML).status_code == 200
    assert _is_gate(reader.get(f"/p/{SHARE}/v/1/embed?c={code}", headers=HTML))


def test_code_expires(hosts, monkeypatch):
    from app.coordination.factory import coordination

    code = _code(hosts["main"])
    backend = coordination()
    now = backend._now()
    monkeypatch.setattr(backend, "_now", lambda: now + EMBED_CODE_TTL_SECONDS + 1)
    assert _is_gate(hosts["reader"].get(f"/p/{SHARE}/v/1/embed?c={code}", headers=HTML))


def test_code_is_bound_to_its_version(hosts, reader_state):
    from tests.artifacts.reader_fixtures import make_version

    reader_state["repo"].versions.append(make_version(2))
    code = _code(hosts["main"], 1)
    assert _is_gate(hosts["reader"].get(f"/p/{SHARE}/v/2/embed?c={code}", headers=HTML))
    # ...and the mismatch spent it: it does not work for v1 afterwards either.
    assert _is_gate(hosts["reader"].get(f"/p/{SHARE}/v/1/embed?c={code}", headers=HTML))


def test_code_is_bound_to_its_share_and_host(hosts, coordination_reset):
    from app.coordination.factory import coordination

    reader = hosts["reader"]
    payload = {"artifact_id": PUB, "share_id": SHARE, "number": 1, "user_id": OWNER, "read_only": True}
    coordination().kv_set(embed_code_key("other-host"), json.dumps({**payload, "host": "hub.other.example"}), ttl_s=60)
    assert _is_gate(reader.get(f"/p/{SHARE}/v/1/embed?c=other-host", headers=HTML))
    coordination().kv_set(embed_code_key("other-share"), json.dumps({**payload, "host": HOST}), ttl_s=60)
    assert _is_gate(reader.get("/p/zzzother/v/1/embed?c=other-share", headers=HTML))


def test_code_rechecks_the_users_current_access(hosts, instance_artifact):
    code = _code(hosts["main"])
    instance_artifact["owner_user_id"] = "somebody-else"
    refused = hosts["reader"].get(f"/p/{SHARE}/v/1/embed?c={code}", headers=HTML)
    assert refused.status_code == 404
    assert 'data-reason="no_access"' in refused.text


def test_code_for_a_trashed_artifact_redeems_nothing(hosts, instance_artifact):
    code = _code(hosts["main"])
    instance_artifact["status"] = "trashed"
    assert _is_gate(hosts["reader"].get(f"/p/{SHARE}/v/1/embed?c={code}", headers=HTML))


def test_unknown_code_on_an_unknown_share_is_the_same_gate(hosts):
    """No existence oracle: a bogus code answers identically for a real and a
    made-up share id."""
    real = hosts["reader"].get(f"/p/{SHARE}/v/1/embed?c=bogus", headers=HTML)
    fake = hosts["reader"].get("/p/doesNotExist/v/1/embed?c=bogus", headers=HTML)
    assert _is_gate(real) and _is_gate(fake)
    assert real.status_code == fake.status_code


def test_code_does_not_count_as_a_read(hosts, reader_state, monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(reader_state["service"], "record_read", lambda **kw: calls.append(kw), raising=False)
    code = _code(hosts["main"])
    assert hosts["reader"].get(f"/p/{SHARE}/v/1/embed?c={code}", headers=HTML).status_code == 200
    assert calls == []


# -- a code is bound to the credential, issue time and view-as it was minted under


def test_code_minted_before_a_session_revocation_opens_nothing(hosts, monkeypatch):
    from datetime import UTC, datetime

    from src.repositories import users_repo

    _sign_in_with_an_older_session(hosts["main"])
    code = _code(hosts["main"])
    real = users_repo()
    floor = datetime.now(UTC)

    class _Revoked:
        def __getattr__(self, name):
            return getattr(real, name)

        def get_by_id(self, user_id):
            row = real.get_by_id(user_id)
            if row is not None and user_id == OWNER:
                row = {**row, "session_revoked_before": floor}
            return row

    monkeypatch.setattr("src.repositories.users_repo", lambda: _Revoked())
    assert _is_gate(hosts["reader"].get(f"/p/{SHARE}/v/1/embed?c={code}", headers=HTML))


def test_code_minted_before_a_view_as_change_opens_nothing(hosts):
    from app.artifacts.reader_auth import note_view_as_change

    code = _code(hosts["main"])
    note_view_as_change(OWNER)
    assert _is_gate(hosts["reader"].get(f"/p/{SHARE}/v/1/embed?c={code}", headers=HTML))


def test_an_unbound_code_opens_nothing(hosts, coordination_reset):
    """A code without the credential binding (hand-made, or minted before the
    binding existed) fails closed."""
    from app.coordination.factory import coordination

    coordination().kv_set(
        embed_code_key("unbound"),
        json.dumps(
            {"artifact_id": PUB, "share_id": SHARE, "number": 1, "user_id": OWNER, "host": HOST, "read_only": True}
        ),
        ttl_s=60,
    )
    assert _is_gate(hosts["reader"].get(f"/p/{SHARE}/v/1/embed?c=unbound", headers=HTML))


# -- ask mode: a code minted for the companion page ---------------------------
#
# ``purpose="ask"`` codes open ``/v/{n}/embed?c=<code>&ask=1`` as the reading
# page would open ``/v/{n}``: the live-data helper and this reader's data
# token are appended, ``connect-src`` names the reader host, and the frame
# carries the selection helper that posts to the main origin. Everything else
# about a code — single use, TTL, version/share/host binding, the credential
# binding — is unchanged, and a code that was not minted for ``ask`` (or an
# ``ask`` code opened without ``ask=1``) is the plain read-only preview.


def _mint_ask(main: TestClient, versions: list[int]):
    return main.post(f"/api/artifacts/{PUB}/embed-codes", json={"versions": versions, "purpose": "ask"})


def _ask_code(main: TestClient, number: int = 1) -> str:
    response = _mint_ask(main, [number])
    assert response.status_code == 200, response.text
    return response.json()["codes"][str(number)]


def _ask(reader: TestClient, code: str, number: int = 1):
    return reader.get(f"/p/{SHARE}/v/{number}/embed?c={code}&ask=1", headers=HTML)


def _assert_plain_embed(response) -> None:
    assert response.status_code == 200, response.text
    csp = response.headers["content-security-policy"]
    assert "connect-src 'none'" in csp
    assert f"connect-src https://{HOST}" not in csp
    assert b"ask-helper.js" not in response.content
    assert b"agnes-artifact.js" not in response.content
    assert b"review-helper.js" not in response.content
    assert b"data-token" not in response.content


@pytest.fixture
def live_artifact(instance_artifact, hosts, monkeypatch):
    """The artifact has shared live data, and the data routes answer through
    a double (the reader host is a routing surface; what a query DOES is
    tested elsewhere)."""
    from app.api import artifacts_reader

    class _Live:
        def manifest_for(self, artifact, *, viewer=None):
            return {"mode": "shared", "queries": [], "generation": 1, "viewer_id": (viewer or {}).get("id")}

    instance_artifact.update(data_mode="shared", data_identity_user_id=OWNER, share_generation=0, status="published")
    monkeypatch.setattr("src.artifacts.audience.require_audience", lambda *a, **k: None)
    app = hosts["reader"].app
    app.dependency_overrides[artifacts_reader.live_data_dependency] = lambda: _Live()
    try:
        yield instance_artifact
    finally:
        app.dependency_overrides.pop(artifacts_reader.live_data_dependency, None)


def _data_token(body: bytes) -> str:
    import re

    match = re.search(rb'data-token="([^"]+)"', body)
    assert match, "the ask frame carried no data token"
    return match.group(1).decode()


def test_mint_stores_the_purpose(hosts):
    from app.coordination.factory import coordination

    code = _ask_code(hosts["main"])
    stored = json.loads(coordination().kv_get(embed_code_key(code)))
    assert stored["purpose"] == "ask"
    assert stored["read_only"] is True
    # The default is today's compare-modal code, spelled out rather than absent.
    plain = _code(hosts["main"])
    assert json.loads(coordination().kv_get(embed_code_key(plain)))["purpose"] == "embed"


def test_mint_refuses_an_unknown_purpose(hosts):
    response = hosts["main"].post(f"/api/artifacts/{PUB}/embed-codes", json={"versions": [1], "purpose": "pick"})
    assert response.status_code == 422


def test_ask_mint_takes_exactly_one_version(hosts, reader_state):
    """The companion page frames ONE version; two ask codes at once is a
    request no page makes, so it is refused rather than half-honoured."""
    from tests.artifacts.reader_fixtures import make_version

    reader_state["repo"].versions.append(make_version(2))
    response = _mint_ask(hosts["main"], [1, 2])
    assert response.status_code == 422
    assert response.json()["detail"]["error"] == "ask_embed_one_version"
    assert _mint(hosts["main"], [1, 2]).status_code == 200


@pytest.mark.parametrize("purpose", ["ask", "embed"])
def test_a_restricted_principal_gets_no_code_of_either_purpose(hosts, shared_app, purpose):
    """An agent (or a co-session, or a data-app viewer) would be redeemed as
    its HUMAN on the reader host — and in ask mode that human's data token
    would ride in the frame. Refused before the purpose is even looked at."""
    from app.auth.dependencies import get_current_user
    from app.auth.session_principal import AgentPrincipal

    principal = AgentPrincipal(
        session_id="sess-1",
        agent_id="agent-1",
        owner_user_id=OWNER,
        owner_email="analyst@example.com",
        intersection={"artifact": frozenset({PUB})},
        caller_user_id=OWNER,
        caller_email="analyst@example.com",
    )
    shared_app.dependency_overrides[get_current_user] = lambda: principal
    try:
        response = hosts["main"].post(f"/api/artifacts/{PUB}/embed-codes", json={"versions": [1], "purpose": purpose})
    finally:
        shared_app.dependency_overrides.pop(get_current_user, None)
    assert response.status_code == 403, response.text
    assert response.json()["detail"]["error"] == "embed_codes_interactive_only"


def test_ask_mint_needs_the_switch_but_not_the_artifacts_opt_in(hosts, instance_artifact, chat_switch):
    """``_ask_embed_allowed`` is the ONE place the ask gate lives: the
    instance switch ``artifacts.chat.enabled``. The artifact's own
    ``chat_enabled`` does NOT gate the frame — a reader who can read the
    artifact may dock it live beside a conversation (#2983, PM decision 2).
    Switch off → ``409 artifact_chat_disabled``; a plain (compare) code is
    never touched by it."""
    from app.api import artifacts as artifacts_api

    instance_artifact["chat_enabled"] = False
    response = _mint_ask(hosts["main"], [1])
    assert response.status_code == 200, response.text
    assert artifacts_api._ask_embed_allowed(instance_artifact, {"id": OWNER}) is True

    instance_artifact["chat_enabled"] = True
    chat_switch["on"] = False
    response = _mint_ask(hosts["main"], [1])
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["error"] == "artifact_chat_disabled"
    assert _mint(hosts["main"], [1]).status_code == 200

    chat_switch["on"] = True
    response = _mint_ask(hosts["main"], [1])
    assert response.status_code == 200, response.text
    assert artifacts_api._ask_embed_allowed(instance_artifact, {"id": OWNER}) is True
    assert _mint(hosts["main"], [1]).status_code == 200


def test_ask_code_renders_ask_mode(hosts, live_artifact):
    reader, code = hosts["reader"], _ask_code(hosts["main"])
    response = _ask(reader, code)
    assert response.status_code == 200, response.text
    body = response.content
    assert b"Hello world" in body
    # The reading page's live-data tail: helper + this reader's data token...
    assert b'src="/_static/agnes-artifact.js"' in body
    assert b"data-token" in body
    # ...and the selection helper, bound to the MAIN origin (the companion
    # page), so a nested embedding elsewhere receives nothing.
    assert f'<script src="/_static/ask-helper.js" data-origin="{MAIN_URL}"></script>'.encode() in body
    # Still a frame, not a reading session: no reader menu.
    assert b"reader-menu.js" not in body
    # Appended AFTER the author's bytes, like every other tail.
    assert body.index(b"</html>") < body.index(b"ask-helper.js")
    csp = response.headers["content-security-policy"]
    assert csp.startswith("sandbox allow-scripts")
    assert "allow-same-origin" not in csp
    # `/p/{s}` parity: the document may call its OWN host's `/data` routes.
    assert f"connect-src https://{HOST}" in csp
    assert "connect-src 'none'" not in csp
    assert f"frame-ancestors {MAIN_URL}" in csp
    assert "x-frame-options" not in response.headers
    assert "set-cookie" not in response.headers
    assert response.headers["referrer-policy"] == "no-referrer"


def test_ask_mode_without_live_data_gets_the_helper_and_no_token(hosts):
    response = _ask(hosts["reader"], _ask_code(hosts["main"]))
    assert response.status_code == 200
    assert b"ask-helper.js" in response.content
    assert b"agnes-artifact.js" not in response.content
    assert b"data-token" not in response.content
    # The channel is open for parity with the reading page, whether or not
    # this artifact has anything to send over it.
    assert f"connect-src https://{HOST}" in response.headers["content-security-policy"]


def test_an_ask_code_without_the_flag_is_a_plain_embed(hosts, live_artifact):
    """Both halves must agree: the URL asks for ask mode AND the code was
    minted for it. Either one alone renders today's read-only preview."""
    code = _ask_code(hosts["main"])
    _assert_plain_embed(hosts["reader"].get(f"/p/{SHARE}/v/1/embed?c={code}", headers=HTML))


def test_the_flag_with_a_plain_code_is_a_plain_embed(hosts, live_artifact):
    _assert_plain_embed(_ask(hosts["reader"], _code(hosts["main"])))


@pytest.mark.parametrize("ask", ["", "0", "true", "yes", "2"])
def test_only_ask_equals_one_turns_ask_mode_on(hosts, live_artifact, ask):
    code = _ask_code(hosts["main"])
    _assert_plain_embed(hosts["reader"].get(f"/p/{SHARE}/v/1/embed?c={code}&ask={ask}", headers=HTML))


def test_the_flag_without_a_code_is_a_plain_embed(hosts, live_artifact):
    """A reader-host session (or a public link) never gets ask mode: only a
    code minted for it does, so the main-origin mint is the one gate."""
    live_artifact["visibility"] = "public"
    _assert_plain_embed(hosts["reader"].get(f"/p/{SHARE}/v/1/embed?ask=1", headers=HTML))


def test_ask_code_is_single_use(hosts):
    reader, code = hosts["reader"], _ask_code(hosts["main"])
    assert _ask(reader, code).status_code == 200
    assert _is_gate(_ask(reader, code))


def test_ask_code_is_bound_to_its_version(hosts, reader_state):
    from tests.artifacts.reader_fixtures import make_version

    reader_state["repo"].versions.append(make_version(2))
    code = _ask_code(hosts["main"], 1)
    assert _is_gate(_ask(hosts["reader"], code, number=2))
    assert _is_gate(_ask(hosts["reader"], code, number=1))


def test_ask_code_rechecks_the_users_current_access(hosts, instance_artifact):
    code = _ask_code(hosts["main"])
    instance_artifact["owner_user_id"] = "somebody-else"
    assert _ask(hosts["reader"], code).status_code == 404


def test_ask_mode_does_not_count_as_a_read(hosts, reader_state, monkeypatch):
    """Parity with the plain embed: the frame is one half of the companion
    page, and what the page records about the reader is the page's business."""
    calls: list[dict] = []
    monkeypatch.setattr(reader_state["service"], "record_read", lambda **kw: calls.append(kw), raising=False)
    assert _ask(hosts["reader"], _ask_code(hosts["main"])).status_code == 200
    assert calls == []


# -- the ask frame's data token is bound to the code's credential -------------


def test_ask_mode_data_token_is_read_only_and_bound_to_the_code(hosts, live_artifact):
    from app.auth.jwt import verify_token

    claims = verify_token(_data_token(_ask(hosts["reader"], _ask_code(hosts["main"])).content))
    assert claims["vas"] is True
    binding = claims["bnd"]
    assert binding["sb"] == "code"
    assert binding["cms"] > 0
    assert binding["cadm"] == OWNER
    assert binding["org"]["k"] == "session"


def test_ask_mode_data_token_reads(hosts, live_artifact):
    token = _data_token(_ask(hosts["reader"], _ask_code(hosts["main"])).content)
    fresh = TestClient(hosts["reader"].app, base_url=BASE_URL)
    assert fresh.get(f"/p/{SHARE}/data", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    renewed = fresh.post(f"/p/{SHARE}/data/token", headers={"Authorization": f"Bearer {token}"})
    assert renewed.status_code == 200, renewed.text
    assert renewed.json()["token"]


def test_ask_mode_data_token_dies_with_a_view_as_change(hosts, live_artifact):
    from app.artifacts.reader_auth import note_view_as_change

    token = _data_token(_ask(hosts["reader"], _ask_code(hosts["main"])).content)
    note_view_as_change(OWNER)
    fresh = TestClient(hosts["reader"].app, base_url=BASE_URL)
    response = fresh.get(f"/p/{SHARE}/data", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 403
    assert response.json()["error"] == "invalid_data_token"


def test_ask_mode_data_token_dies_with_a_session_revocation(hosts, live_artifact, monkeypatch):
    from datetime import UTC, datetime

    from src.repositories import users_repo

    _sign_in_with_an_older_session(hosts["main"])
    token = _data_token(_ask(hosts["reader"], _ask_code(hosts["main"])).content)
    real = users_repo()
    floor = datetime.now(UTC)

    class _Revoked:
        def __getattr__(self, name):
            return getattr(real, name)

        def get_by_id(self, user_id):
            row = real.get_by_id(user_id)
            if row is not None and user_id == OWNER:
                row = {**row, "session_revoked_before": floor}
            return row

    monkeypatch.setattr("src.repositories.users_repo", lambda: _Revoked())
    fresh = TestClient(hosts["reader"].app, base_url=BASE_URL)
    assert fresh.get(f"/p/{SHARE}/data", headers={"Authorization": f"Bearer {token}"}).status_code == 403


def test_ask_mode_data_token_dies_with_the_account(hosts, live_artifact):
    from src.repositories import users_repo

    token = _data_token(_ask(hosts["reader"], _ask_code(hosts["main"])).content)
    users_repo().update(OWNER, active=False)
    try:
        fresh = TestClient(hosts["reader"].app, base_url=BASE_URL)
        assert fresh.get(f"/p/{SHARE}/data", headers={"Authorization": f"Bearer {token}"}).status_code == 403
    finally:
        users_repo().update(OWNER, active=True)


def test_code_binding_holds_exactly_like_code_redemption(hosts, monkeypatch):
    """``_binding_holds``'s ``code`` branch is ``code_binding_user`` on the
    claims copy: it needs the issue time and the originating credential, and
    fails closed without either."""
    import time

    from app.artifacts import reader_auth

    seen: list[tuple] = []

    def _live(user_id, admin, issued_ms, *, origin=None):
        seen.append((user_id, admin, issued_ms, origin))
        return {"id": user_id}

    monkeypatch.setattr(reader_auth, "live_session_user", _live)
    now_ms = int(time.time() * 1000)
    origin = {"k": "session", "iat": 1, "exp": 0}
    good = {"bnd": {"sb": "code", "cms": now_ms, "cadm": "admin-1", "org": origin}}
    assert reader_auth._binding_holds(good, OWNER) is True
    assert seen == [(OWNER, "admin-1", now_ms, origin)]
    # No admin recorded: the subject governs their own view-as epoch.
    assert reader_auth._binding_holds({"bnd": {"sb": "code", "cms": now_ms, "org": origin}}, OWNER) is True
    assert seen[-1][1] is None
    for broken in (
        {"sb": "code", "org": origin},
        {"sb": "code", "cms": 0, "org": origin},
        {"sb": "code", "cms": "soon", "org": origin},
        {"sb": "code", "cms": now_ms},
        {"sb": "code", "cms": now_ms, "org": "session"},
    ):
        assert reader_auth._binding_holds({"bnd": broken}, OWNER) is False, broken


# -- who may mint an ask code (C3) ------------------------------------------
#
# The companion page and the companion binding both admit a signed-in reader
# who reaches a PUBLIC artifact through its CURRENT share id with no grant of
# their own (``agent_read_level``). The ask mint used to gate on
# ``_require_read`` — internal id + effective level — and answered that same
# reader 404, so the page rendered and the frame never opened. For
# ``purpose: "ask"`` the mint now authorises by the same rule the page does;
# a plain ``embed`` code keeps the narrower rule exactly as it was.


@pytest.fixture
def public_link(instance_artifact):
    """A public artifact owned by somebody else: the analyst holds no grant
    and reaches it only by the current share id."""
    instance_artifact["visibility"] = "public"
    instance_artifact["status"] = "published"
    instance_artifact["owner_user_id"] = "somebody-else"
    return instance_artifact


def _mint_by(main: TestClient, ref: str, purpose: str):
    return main.post(f"/api/artifacts/{ref}/embed-codes", json={"versions": [1], "purpose": purpose})


def test_a_public_link_reader_can_mint_an_ask_code_by_the_current_share_id(hosts, public_link):
    from app.coordination.factory import coordination

    response = _mint_by(hosts["main"], SHARE, "ask")
    assert response.status_code == 200, response.text
    code = response.json()["codes"]["1"]
    stored = json.loads(coordination().kv_get(embed_code_key(code)))
    # Bound to the artifact's real id and share id, whatever ref minted it.
    assert stored["artifact_id"] == PUB and stored["share_id"] == SHARE and stored["purpose"] == "ask"


def test_a_public_link_reader_cannot_mint_an_ask_code_by_the_internal_id(hosts, public_link):
    response = _mint_by(hosts["main"], PUB, "ask")
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["error"] == "artifact_not_found"


def test_a_rotated_link_mints_nothing(hosts, public_link):
    assert _mint_by(hosts["main"], SHARE, "ask").status_code == 200
    public_link["share_id"] = "sharE2"
    assert _mint_by(hosts["main"], SHARE, "ask").status_code == 404
    assert _mint_by(hosts["main"], "sharE2", "ask").status_code == 200


def test_a_plain_embed_code_keeps_the_narrower_rule(hosts, public_link):
    """The compare modal's code is unchanged: internal id + a level of the
    caller's own, so a grantless public-link reader gets none either way."""
    assert _mint_by(hosts["main"], SHARE, "embed").status_code == 404
    assert _mint_by(hosts["main"], PUB, "embed").status_code == 404


def test_an_ask_code_by_share_id_needs_the_switch_not_the_opt_in(hosts, public_link, chat_switch):
    public_link["chat_enabled"] = False
    assert _mint_by(hosts["main"], SHARE, "ask").status_code == 200
    public_link["chat_enabled"] = True
    chat_switch["on"] = False
    assert _mint_by(hosts["main"], SHARE, "ask").status_code == 409


def test_a_granted_reader_keeps_minting_ask_codes_by_either_ref(hosts, instance_artifact):
    """The owner (or any grant holder) is unaffected: both refs work for
    ``ask``, as the internal id always did."""
    assert _mint_by(hosts["main"], PUB, "ask").status_code == 200
    assert _mint_by(hosts["main"], SHARE, "ask").status_code == 200


# -- an outstanding ask code after chat was turned off --------------------


def test_an_ask_code_minted_before_chat_was_turned_off_opens_a_plain_embed(hosts, live_artifact, chat_switch):
    """A code lives 120 s and is checked at redemption: the instance switch
    is re-read then, and off renders the plain read-only preview — no data
    tail, no selection helper — exactly as a request that never asked for
    ask mode. The artifact's own chat opt-in is not a gate on the frame
    (#2983, PM decision 2): turning it off keeps the live frame."""
    code = _ask_code(hosts["main"])
    live_artifact["chat_enabled"] = False
    response = _ask(hosts["reader"], code)
    assert response.status_code == 200 and b"ask-helper.js" in response.content

    live_artifact["chat_enabled"] = True
    code = _ask_code(hosts["main"])
    chat_switch["on"] = False
    _assert_plain_embed(_ask(hosts["reader"], code))

    chat_switch["on"] = True
    code = _ask_code(hosts["main"])
    response = _ask(hosts["reader"], code)
    assert response.status_code == 200 and b"ask-helper.js" in response.content


def _view_code(main: TestClient, number: int = 1) -> str:
    response = main.post(f"/api/artifacts/{PUB}/embed-codes", json={"versions": [number], "purpose": "view"})
    assert response.status_code == 200, response.text
    return response.json()["codes"][str(number)]


def test_view_code_renders_live_data_and_counts_as_a_read(hosts, live_artifact, reader_state, monkeypatch, chat_switch):
    calls: list[dict] = []
    monkeypatch.setattr(reader_state["service"], "record_read", lambda **kw: calls.append(kw), raising=False)
    chat_switch["on"] = False
    response = hosts["reader"].get(
        f"/p/{SHARE}/v/1/embed?c={_view_code(hosts['main'])}&view=1&scheme=light", headers=HTML
    )
    assert response.status_code == 200, response.text
    body = response.content
    assert b"data-token" in body
    assert body.index(b"<script") == body.index(b"<script data-share=")
    assert body.index(b"__agnesDataStart") < body.index(b"/_static/preview-scheme.js")
    assert b"ask-helper.js" not in body
    assert b"reader-menu.js" not in body
    assert (
        f'<script src="/_static/review-helper.js" data-origin="{MAIN_URL}" data-mode="viewer"></script>'.encode()
        in body
    )
    csp = response.headers["content-security-policy"]
    assert "allow-same-origin" not in csp
    assert f"connect-src https://{HOST}" in csp
    assert [c["user_id"] for c in calls] == [OWNER]


def test_view_code_data_token_reads_as_the_reader_not_as_view_as(hosts, live_artifact):
    from app.api import artifacts_reader
    from app.auth.jwt import verify_token
    from src.source_access.principal import is_view_as

    response = hosts["reader"].get(f"/p/{SHARE}/v/1/embed?c={_view_code(hosts['main'])}&view=1", headers=HTML)
    token = _data_token(response.content)
    claims = verify_token(token)
    assert "vas" not in claims
    assert claims["bnd"]["sb"] == "code" and claims["bnd"]["cadm"] == OWNER

    readers: list[dict] = []

    class _Recording:
        def manifest_for(self, artifact, *, viewer=None):
            readers.append(viewer)
            return {"mode": "shared", "queries": [], "generation": 1}

    app = hosts["reader"].app
    app.dependency_overrides[artifacts_reader.live_data_dependency] = lambda: _Recording()
    fresh = TestClient(app, base_url=BASE_URL)
    assert fresh.get(f"/p/{SHARE}/data", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert [r["id"] for r in readers] == [OWNER] and not is_view_as(readers[0])


def test_view_code_of_a_version_readers_do_not_see_keeps_form_responses(hosts, live_artifact):
    live_artifact.update(data_mode="viewer", form_responses=True)
    code = _view_code(hosts["main"])
    live_artifact["head_version"] = 2
    response = hosts["reader"].get(f"/p/{SHARE}/v/1/embed?c={code}&view=1", headers=HTML)
    assert response.status_code == 200
    assert b'data-form-responses="1"' in response.content


def test_view_code_of_an_older_version_keeps_shared_data(hosts, live_artifact):
    code = _view_code(hosts["main"])
    live_artifact["head_version"] = 2
    response = hosts["reader"].get(f"/p/{SHARE}/v/1/embed?c={code}&view=1", headers=HTML)
    assert response.status_code == 200
    assert _data_token(response.content)


def test_view_code_without_the_flag_and_flag_without_view_code_are_plain(hosts, live_artifact):
    _assert_plain_embed(hosts["reader"].get(f"/p/{SHARE}/v/1/embed?c={_view_code(hosts['main'])}", headers=HTML))
    _assert_plain_embed(hosts["reader"].get(f"/p/{SHARE}/v/1/embed?c={_code(hosts['main'])}&view=1", headers=HTML))


def test_view_codes_need_the_viewer_switch(hosts, live_artifact, viewer_switch):
    code = _view_code(hosts["main"])
    viewer_switch["on"] = False
    _assert_plain_embed(hosts["reader"].get(f"/p/{SHARE}/v/1/embed?c={code}&view=1", headers=HTML))
    response = hosts["main"].post(f"/api/artifacts/{PUB}/embed-codes", json={"versions": [1], "purpose": "view"})
    assert response.status_code == 409
    assert response.json()["detail"]["error"] == "artifact_viewer_disabled"


def _view(reader: TestClient, code: str, number: int = 1):
    return reader.get(f"/p/{SHARE}/v/{number}/embed?c={code}&view=1", headers=HTML)


def _as_view_as(code: str, admin: str = "admin1") -> str:
    from app.coordination.factory import coordination

    key = embed_code_key(code)
    ticket = json.loads(coordination().kv_get(key))
    ticket["binding"]["admin"] = admin
    coordination().kv_set(key, json.dumps(ticket), ttl_s=60)
    return code


def _connect_src(response) -> str:
    policy = response.headers["content-security-policy"]
    return next(part.strip() for part in policy.split(";") if part.strip().startswith("connect-src"))


@pytest.fixture
def cursors(monkeypatch):
    import app.switches

    state = {"on": False}
    real = app.switches.switch_value
    monkeypatch.setattr(
        "app.switches.switch_value", lambda name: state["on"] if name == "artifact_live_cursors" else real(name)
    )
    return state


@pytest.fixture
def measured_visits(hosts, instance_artifact, monkeypatch):
    from tests.test_artifacts_engagement import _NamedVisits

    visits = _NamedVisits()
    monkeypatch.setattr("src.artifacts.engagement._on_postgres", lambda: True)
    monkeypatch.setattr("src.repositories.artifact_visits_repo", lambda: visits)
    monkeypatch.setattr("app.api.artifacts_reader._under_limit", lambda *args: True)
    instance_artifact.update(readership_enabled=True, share_generation=0)
    return visits


def _engagement_token(body: bytes) -> str | None:
    from tests.test_artifacts_engagement import _TAG, _attr

    tag = _TAG.search(body)
    return _attr(tag.group(0), "data-token") if tag else None


def test_a_view_code_of_ones_own_is_measured_by_name_and_says_so(hosts, measured_visits):
    from tests.test_artifacts_engagement import _post

    body = _view(hosts["reader"], _view_code(hosts["main"])).content
    assert b'<script src="/_static/read-notice.js" data-named="1"></script>' in body
    token = _engagement_token(body)
    assert token is not None
    [admitted] = measured_visits.admitted
    assert admitted["user_id"] == OWNER and admitted["page_id"] is None and admitted["version_number"] == 1
    assert admitted["reader_binding"]["sb"] == "code" and admitted["reader_binding"]["cadm"] == OWNER

    assert _post(hosts["reader"], token).status_code == 204
    assert [report["insert"] for report in measured_visits.reports] == [False]
    assert len(measured_visits.rows) == 1


@pytest.mark.parametrize("lapse", ["view_as_change", "access_lost"])
def test_a_view_frames_named_visit_stops_taking_reports_after_a_lapse(hosts, measured_visits, instance_artifact, lapse):
    from app.artifacts.reader_auth import note_view_as_change
    from tests.test_artifacts_engagement import _post

    token = _engagement_token(_view(hosts["reader"], _view_code(hosts["main"])).content)
    assert token is not None
    if lapse == "view_as_change":
        note_view_as_change(OWNER)
    else:
        instance_artifact["owner_user_id"] = "somebody-else"

    assert _post(hosts["reader"], token).status_code == 204
    assert measured_visits.reports == []


def test_a_view_as_code_is_neither_measured_nor_counted(
    hosts, live_artifact, measured_visits, reader_state, monkeypatch
):
    from app.auth.jwt import verify_token

    calls: list[dict] = []
    monkeypatch.setattr(reader_state["service"], "record_read", lambda **kw: calls.append(kw), raising=False)
    response = _view(hosts["reader"], _as_view_as(_view_code(hosts["main"])))
    assert response.status_code == 200, response.text
    assert verify_token(_data_token(response.content))["vas"] is True
    assert _engagement_token(response.content) is None
    assert b"read-notice.js" not in response.content
    assert calls == [] and measured_visits.admitted == []


def test_plain_and_ask_codes_are_not_measured(hosts, measured_visits):
    plain = hosts["reader"].get(f"/p/{SHARE}/v/1/embed?c={_code(hosts['main'])}", headers=HTML)
    ask = _ask(hosts["reader"], _ask_code(hosts["main"]))
    for response in (plain, ask):
        assert response.status_code == 200
        assert _engagement_token(response.content) is None
        assert b"read-notice.js" not in response.content
    assert measured_visits.admitted == []


def test_a_view_code_redeemed_after_the_viewer_switch_went_off_has_only_plain_authority(
    hosts, live_artifact, measured_visits, reader_state, monkeypatch, viewer_switch
):
    calls: list[dict] = []
    monkeypatch.setattr(reader_state["service"], "record_read", lambda **kw: calls.append(kw), raising=False)
    code = _view_code(hosts["main"])
    viewer_switch["on"] = False
    response = _view(hosts["reader"], code)
    _assert_plain_embed(response)
    assert _engagement_token(response.content) is None
    assert calls == [] and measured_visits.admitted == []


@pytest.mark.parametrize("live_cursors", [False, True])
def test_embed_connect_src_names_the_socket_only_beside_a_presence_tag(hosts, live_artifact, cursors, live_cursors):
    cursors["on"] = live_cursors
    plain = hosts["reader"].get(f"/p/{SHARE}/v/1/embed?c={_code(hosts['main'])}", headers=HTML)
    view = _view(hosts["reader"], _view_code(hosts["main"]))
    ask = _ask(hosts["reader"], _ask_code(hosts["main"]))
    assert _connect_src(plain) == "connect-src 'none'"
    assert _connect_src(ask) == f"connect-src https://{HOST}"
    if live_cursors:
        assert b"/_static/presence.js" in view.content
        assert _connect_src(view) == f"connect-src https://{HOST} wss://{HOST}"
    else:
        assert b"/_static/presence.js" not in view.content
        assert _connect_src(view) == f"connect-src https://{HOST}"


def test_a_view_code_a_password_blocks_names_the_password(hosts, instance_artifact):
    code = _view_code(hosts["main"])
    instance_artifact.update(visibility="public", password_hash="set", owner_user_id="somebody-else")
    response = _view(hosts["reader"], code)
    assert response.status_code == 401
    assert 'data-reason="password"' in response.text


def test_a_view_read_is_counted_for_its_reader_not_folded_into_anonymous(hosts, monkeypatch):
    seen: list[tuple[str, dict]] = []
    monkeypatch.setattr("src.product_events.emit.record", lambda event, **kw: seen.append((event, kw)))
    assert _view(hosts["reader"], _view_code(hosts["main"])).status_code == 200
    keys = [kw["source_ref"][1] for event, kw in seen if event == "artifact.opened"]
    assert len(keys) == 1 and ":anon:" not in keys[0]


def _personal_token_main(hosts) -> TestClient:
    import hashlib
    import uuid

    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(OWNER, "analyst@test.com", token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id=OWNER,
        name="viewer-frame-pat",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
    )
    return TestClient(hosts["main"].app, base_url=MAIN_URL, headers={"Authorization": f"Bearer {token}"})


def test_a_view_code_minted_with_a_personal_token_is_a_read_only_preview(
    hosts, live_artifact, measured_visits, reader_state, monkeypatch
):
    from app.auth.jwt import verify_token

    calls: list[dict] = []
    events: list[str] = []
    monkeypatch.setattr(reader_state["service"], "record_read", lambda **kw: calls.append(kw), raising=False)
    monkeypatch.setattr("src.product_events.emit.record", lambda event, **kw: events.append(event))
    response = _view(hosts["reader"], _view_code(_personal_token_main(hosts)))
    assert response.status_code == 200, response.text
    claims = verify_token(_data_token(response.content))
    assert claims["vas"] is True and claims["bnd"]["org"]["k"] == "pat"
    assert _engagement_token(response.content) is None
    assert b"read-notice.js" not in response.content
    assert calls == [] and measured_visits.admitted == [] and "artifact.opened" not in events


BRIDGE = (
    f'<script src="/_static/view-bridge.js" data-origin="{MAIN_URL}" data-reader="https://{HOST}"></script>'.encode()
)


def _presenter(body: bytes) -> str | None:
    import re

    match = re.search(rb'<script src="/_static/present.js"[^>]*>', body)
    return match.group(0).decode() if match else None


@pytest.mark.parametrize("presentation", ["available", "start", "off"])
def test_a_view_frame_carries_the_bridge_and_a_presenter_only_the_viewer_starts(hosts, instance_artifact, presentation):
    instance_artifact["presentation"] = presentation
    body = _view(hosts["reader"], _view_code(hosts["main"])).content
    assert BRIDGE in body
    assert b'<script src="/_static/slide-model.js"' in body
    tag = _presenter(body)
    shown = "available" if presentation == "start" else presentation
    assert tag is not None and f'data-presentation="{shown}"' in tag and 'data-entry="parent"' in tag
    assert body.index(b"/_static/present.js") < body.index(b"/_static/view-bridge.js")


def test_plain_ask_and_switched_off_view_frames_carry_no_bridge_or_presenter(hosts, viewer_switch):
    plain = hosts["reader"].get(f"/p/{SHARE}/v/1/embed?c={_code(hosts['main'])}", headers=HTML)
    ask = _ask(hosts["reader"], _ask_code(hosts["main"]))
    code = _view_code(hosts["main"])
    viewer_switch["on"] = False
    off = _view(hosts["reader"], code)
    for response in (plain, ask, off):
        assert response.status_code == 200
        assert b"view-bridge.js" not in response.content and b"present.js" not in response.content


def test_a_view_as_frame_keeps_the_bridge(hosts):
    response = _view(hosts["reader"], _as_view_as(_view_code(hosts["main"])))
    assert response.status_code == 200, response.text
    assert BRIDGE in response.content


def test_the_bridge_is_served_from_the_reader_host(hosts):
    response = hosts["reader"].get("/_static/view-bridge.js")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/javascript")


@pytest.fixture
def frame_presence(hosts, cursors, monkeypatch):
    from tests.test_artifacts_presence import _Preferences

    preferences = _Preferences()
    cursors["on"] = True
    monkeypatch.setattr("src.repositories.user_preferences_repo", lambda: preferences)
    monkeypatch.setattr("src.artifacts.audience.audience_covers", lambda art, *a, **k: True)
    monkeypatch.setattr("app.api.artifacts_reader._under_limit", lambda *args: True)
    return preferences


def _presence_token(body: bytes) -> str | None:
    import re
    from html import unescape

    match = re.search(rb'<script src="/_static/presence\.js"[^>]*data-token="([^"]+)"', body)
    return unescape(match.group(1).decode()) if match else None


def _presence_ticket(reader: TestClient, token: str):
    return reader.post(f"/p/{SHARE}/presence/ticket", headers={"authorization": f"Bearer {token}", "origin": "null"})


def test_a_view_frame_of_ones_own_joins_presence_but_cannot_show_its_reader(hosts, frame_presence):
    response = _view(hosts["reader"], _view_code(hosts["main"]))
    assert response.status_code == 200, response.text
    token = _presence_token(response.content)
    assert token is not None
    assert _connect_src(response) == f"connect-src https://{HOST} wss://{HOST}"
    ticket = _presence_ticket(hosts["reader"], token)
    assert ticket.status_code == 200, ticket.text
    assert ticket.json()["visibility"] == "unset"
    shown = hosts["reader"].post(
        f"/p/{SHARE}/presence/visibility",
        headers={"authorization": f"Bearer {token}", "origin": "null", "content-type": "application/json"},
        content=json.dumps({"visibility": "visible"}),
    )
    assert (shown.status_code, shown.json()["error"]) == (403, "consent_required")
    assert frame_presence.values == {}


def test_a_frame_presence_token_dies_with_a_view_as_change(hosts, frame_presence):
    from app.artifacts.reader_auth import note_view_as_change

    token = _presence_token(_view(hosts["reader"], _view_code(hosts["main"])).content)
    assert token is not None
    note_view_as_change(OWNER)
    refused = _presence_ticket(hosts["reader"], token)
    assert (refused.status_code, refused.json()["error"]) == (403, "access_ended")


def test_frames_that_do_not_read_as_their_person_get_no_presence(hosts, frame_presence):
    responses = [
        _view(hosts["reader"], _as_view_as(_view_code(hosts["main"]))),
        _view(hosts["reader"], _view_code(_personal_token_main(hosts))),
        _ask(hosts["reader"], _ask_code(hosts["main"])),
        hosts["reader"].get(f"/p/{SHARE}/v/1/embed?c={_code(hosts['main'])}", headers=HTML),
    ]
    for response in responses:
        assert response.status_code == 200, response.text
        assert b"/_static/presence.js" not in response.content
        assert "wss:" not in _connect_src(response)


@pytest.mark.parametrize("setting", ["reader_menu", "live_cursors"])
def test_a_view_frame_gets_no_presence_when_the_author_turned_it_off(hosts, frame_presence, instance_artifact, setting):
    instance_artifact[setting] = False
    response = _view(hosts["reader"], _view_code(hosts["main"]))
    assert response.status_code == 200, response.text
    assert b"/_static/presence.js" not in response.content
    assert _connect_src(response) == f"connect-src https://{HOST}"


def test_a_view_frame_never_follows_the_artifact(hosts, monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr("src.artifacts.follows.follow_on_open", lambda **kw: calls.append(kw))
    assert _view(hosts["reader"], _view_code(hosts["main"])).status_code == 200
    assert calls == []
