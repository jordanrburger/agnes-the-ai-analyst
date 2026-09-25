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
    return artifact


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


def test_ttl_is_two_minutes():
    assert EMBED_CODE_TTL_SECONDS == 120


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
    assert _is_gate(hosts["reader"].get(f"/p/{SHARE}/v/1/embed?c={code}", headers=HTML))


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
    import time
    from datetime import UTC, datetime

    from src.repositories import users_repo

    time.sleep(1.05)  # the main session JWT's whole-second iat is now < the floor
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
    import time

    from app.artifacts.reader_auth import note_view_as_change

    code = _code(hosts["main"])
    time.sleep(0.002)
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
