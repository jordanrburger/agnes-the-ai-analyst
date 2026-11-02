"""The rail's onboarding card paints in its RESOLVED state, not a placeholder.

Regression, measured on a 1440x900 viewport: navigating between rail pages
(Library → Agents → …) made Library · Agents · Admin flash 62px too HIGH and
then drop into place. The analyst onboarding card (`#railGetStarted`) sits in
the rail foot, whose height positions every row above it, and the server
rendered it VISIBLE on every page while `chat_onboarding.js` hid it only after
`/api/chat/journey` resolved (`.is-complete`, rail.css `display: none`). So a
caller who had finished onboarding got the card for one paint on every page
load, and the bottom zone jumped up and back down with it. A caller mid-way
got a smaller version of the same thing (6px): the "N of 3 steps complete"
line rendered empty, then filled in, and the row grew.

The admin setup chain beside it never had the problem because it is rendered
server-side — count, arc and steps — for exactly this reason ("rendering it
blank first would invent a flash that has no cause"). This card now gets the
same treatment: the server already knows the caller's journey, so the first
paint carries the class, the title, the count and the arc that the script
would otherwise write a few milliseconds later. The script still owns every
later change (a step landing, "Start over onboarding"); it just has nothing to
change on load.
"""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from tests._page_refusal import page_bootstrap

ONBOARDING_JS = Path("app/web/static/js/chat_onboarding.js")

ALL_STEPS = {
    "first_asked": True,
    "explored_stack": True,
    "stack_setup_done": True,
    "catalog_discovered": True,
    "use_anywhere": True,
    "agent_created": True,
}


@pytest.fixture
def web_client(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-min-32-characters!!")
    (tmp_path / "state").mkdir()
    (tmp_path / "analytics").mkdir()
    (tmp_path / "extracts").mkdir()
    from src.db import close_system_db

    close_system_db()
    yield TestClient(shared_app)
    close_system_db()


@pytest.fixture
def admin_cookie(web_client):
    from argon2 import PasswordHasher

    from src.db import get_system_db
    from src.repositories.users import UserRepository
    from tests.helpers.auth import grant_admin

    password = "AdminPass1!"
    conn = get_system_db()
    UserRepository(conn).create(
        id="admin1",
        email="admin@test.com",
        name="Admin",
        password_hash=PasswordHasher().hash(password),
    )
    grant_admin(conn, "admin1")
    conn.close()
    resp = web_client.post("/auth/token", json={"email": "admin@test.com", "password": password})
    assert resp.status_code == 200, f"Bootstrap failed: {resp.text}"
    return {"access_token": resp.json()["access_token"]}


@pytest.fixture
def chat_rail(web_client, monkeypatch):
    """`can_chat` true (chat enabled + an explicit grant — admin god-mode does
    not short-circuit `has_explicit_grant`), and the admin setup chain stood
    down so the analyst card is the slot's only occupant, the state every
    member is in and every admin reaches once the instance is set up."""
    import app.auth.access as access
    import app.web.router as _router

    monkeypatch.setattr(access, "has_explicit_grant", lambda *a, **k: True)
    web_client.app.state.chat_config = SimpleNamespace(enabled=True)
    monkeypatch.setitem(_router.templates.env.globals, "admin_setup_rail", lambda: None)
    return web_client


def _seed_journey(**flags):
    from src.repositories import user_journey_repo

    user_journey_repo().update("admin1", **flags)


def _js_step_keys():
    js = ONBOARDING_JS.read_text(encoding="utf-8")
    block = js.split("const STEP_KEYS = [", 1)[1].split("];", 1)[0]
    return re.findall(r'"([a-z_]+)"', block)


def test_the_server_counts_the_same_steps_the_script_does():
    """`complete` is "every step done", and which flags are steps is the
    script's `STEP_KEYS` — THREE of the journey's booleans now (the list was
    cut from six; see JOURNEY_STEP_KEYS for why, and note the retired flags are
    still written, just not counted). The server has to agree exactly, in order,
    or it retires a card the script would bring straight back (or the
    reverse), which is the flash this exists to remove, in a new place."""
    from app.services.journey import JOURNEY_STEP_KEYS

    assert list(JOURNEY_STEP_KEYS) == _js_step_keys()


def _journey_done(client, cookie, path="/library"):
    journey = page_bootstrap(client, path, cookies=cookie)["nav"]["journey"]
    assert journey is not None, "the analyst onboarding card has no journey to paint"
    return journey["done"]


@pytest.mark.parametrize(
    ("flags", "path", "done"),
    [
        (ALL_STEPS, "/library", 3),
        ({"first_asked": True, "stack_setup_done": True, "explored_stack": True}, "/library", 2),
        ({}, "/agents", 0),
    ],
    ids=["finished", "in-progress", "untouched"],
)
def test_the_rail_gets_the_journey_it_paints_first(chat_rail, admin_cookie, flags, path, done):
    if flags:
        _seed_journey(**flags)
    assert _journey_done(chat_rail, admin_cookie, path) == done


def test_an_unreadable_journey_is_unknown_not_done(chat_rail, admin_cookie, monkeypatch):
    """A failed read is "we could not check", never "you are done"."""
    import app.web.rail_model as rail_model

    monkeypatch.setattr(rail_model, "journey_rail", lambda user_id: None)
    _seed_journey(**ALL_STEPS)
    assert _journey_done(chat_rail, admin_cookie) is None


def test_the_journey_is_read_once_per_page(chat_rail, admin_cookie, monkeypatch):
    import app.web.rail_model as rail_model

    calls = []

    def spy(user_id):
        calls.append(user_id)
        return {"done": 0, "total": 3, "complete": False}

    monkeypatch.setattr(rail_model, "journey_rail", spy)
    _journey_done(chat_rail, admin_cookie)
    assert calls == ["admin1"]
