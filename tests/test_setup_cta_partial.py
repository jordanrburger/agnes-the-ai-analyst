"""``_claude_setup_cta.jinja`` — shared "Setup a new Claude Code" partial.

Both /dashboard and /home (not-onboarded) include the partial so the
clipboard payload, error reporting, and fallback modal stay in lockstep.
These tests pin that contract: a marker change on one page that doesn't
appear on the other usually means the partial was forked instead of
shared.
"""

from __future__ import annotations

import tempfile
import uuid

import pytest


@pytest.fixture
def fresh_db(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("DATA_DIR", tmp)
        monkeypatch.setenv("TESTING", "1")
        monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-key-minimum-32-chars!!")
        yield tmp


def _make_user_and_session(conn, email="u@example.com"):
    from src.repositories.users import UserRepository
    from app.auth.jwt import create_access_token

    uid = str(uuid.uuid4())
    UserRepository(conn).create(id=uid, email=email, name=email.split("@")[0])
    return uid, create_access_token(user_id=uid, email=email)


def _client():
    from fastapi.testclient import TestClient
    from app.main import app

    return TestClient(app)


# Markers from the shared partial that MUST appear on every page that
# wires up the one-click setup flow.
_PARTIAL_MARKERS = (
    "SETUP_INSTRUCTIONS_TEMPLATE",  # JS template array from _claude_setup_instructions.jinja
    "renderSetupInstructions",  # JS renderer function
    "function setupNewClaude",  # async fn the button click invokes
    "function showSetupFallback",  # clipboard-blocked modal
    ".setup-fallback-modal",  # modal CSS
    "fetch('/auth/tokens'",  # token-mint endpoint
    "__setupCtaWired",  # IIFE re-include guard
)


def _assert_partial_present(body: str) -> None:
    missing = [m for m in _PARTIAL_MARKERS if m not in body]
    assert not missing, "Shared setup-CTA markers missing from rendered body: %r" % missing


# Step 4 ("launch Claude" / "save your login token") markers — /home's
# not-onboarded view is currently the only consumer of the mint-then-mask
# flow (dashboard doesn't render a Step 4). Kept separate from
# `_PARTIAL_MARKERS` (which pins what's shared across every consumer of
# the partial) since this is /home-specific markup, not partial markup.
_LAUNCH_STEP_MARKERS = (
    "function mintAccessToken",  # shared token-mint helper, moved out of setupNewClaude
    "function launchClaudeWithToken",  # Step 4's own click handler
    "install-cmd-masked",  # non-selectable masked command span
    "data-cmd-template=",  # real command shape, {TOKEN} marker only
)


# `test_dashboard_includes_setup_cta_partial` was here. /dashboard was one of
# two pages including the shared setup-CTA partial; Wave 0 (2026-08) turned it
# into an unconditional redirect and deleted dashboard.html, so it has no body
# to include anything. The partial's own contract is unchanged and still
# covered by the /home consumer below (and by /install, via
# tests/test_welcome_template_api.py).
def test_home_not_onboarded_includes_setup_cta_partial(fresh_db):
    """The new /home wiring renders the same partial markers as dashboard."""
    from src.db import get_system_db, close_system_db

    conn = get_system_db()
    try:
        _, sess = _make_user_and_session(conn)
        # Default onboarded=FALSE → not-onboarded view.
    finally:
        conn.close()
        close_system_db()

    c = _client()
    resp = c.get("/home", cookies={"access_token": sess})
    assert resp.status_code == 200
    _assert_partial_present(resp.text)
    assert 'id="setupClaudeBtn"' in resp.text
    # Button label was relabeled to read as the action it performs.
    assert "Copy install script to clipboard" in resp.text


def test_home_renders_preview_under_manual_fallback(fresh_db):
    """The collapsed 'Or paste manually' details exposes the same
    `setup-preview-pre` block that /setup uses, so users can read the
    payload without committing to the one-click flow. The preview no
    longer carries a token placeholder — the script itself has no
    `{token}` to substitute (the PAT is delivered out-of-band via
    Step 4's launch/save-token command instead)."""
    from src.db import get_system_db, close_system_db

    conn = get_system_db()
    try:
        _, sess = _make_user_and_session(conn)
    finally:
        conn.close()
        close_system_db()

    c = _client()
    resp = c.get("/home", cookies={"access_token": sess})
    assert resp.status_code == 200
    body = resp.text
    assert "manual-fallback" in body
    assert "setup-preview-pre" in body
    assert "placeholder-token" not in body
    assert "{token}" not in body
    assert "eyJ" not in body


def test_home_not_onboarded_renders_launch_step_markers(fresh_db):
    """Step 4 ("Launch Claude — we'll hand it your login first" /
    "Save your login token") wires up its own mint-then-mask JS contract,
    distinct from Step 5's now-token-free setupNewClaude()."""
    from src.db import get_system_db, close_system_db

    conn = get_system_db()
    try:
        _, sess = _make_user_and_session(conn)
    finally:
        conn.close()
        close_system_db()

    c = _client()
    resp = c.get("/home", cookies={"access_token": sess})
    assert resp.status_code == 200
    body = resp.text
    missing = [m for m in _LAUNCH_STEP_MARKERS if m not in body]
    assert not missing, "Step 4 launch markers missing from rendered body: %r" % missing
    assert 'id="launchClaudeBtn"' in body
    assert 'onclick="launchClaudeWithToken(this)"' in body


def test_home_not_onboarded_body_has_no_leaked_token(fresh_db):
    """AC: the rendered /home HTML must contain no JWT-shaped string and
    no `{token}` placeholder anywhere — the login token is delivered
    out-of-band by Step 4's masked shell command, minted only in memory
    at click time, never written into the page markup."""
    from src.db import get_system_db, close_system_db

    conn = get_system_db()
    try:
        _, sess = _make_user_and_session(conn)
    finally:
        conn.close()
        close_system_db()

    c = _client()
    resp = c.get("/home", cookies={"access_token": sess})
    assert resp.status_code == 200
    body = resp.text
    assert "eyJ" not in body
    assert "{token}" not in body
    assert "{TOKEN}" in body  # the non-secret format marker IS expected


def test_home_not_onboarded_masked_command_is_non_selectable(fresh_db):
    """AC: the masked command block carries the CSS class that turns off
    selection (home.css wires `user-select: none` on `.install-cmd-masked`)
    plus the page-level copy/cut suppression hook."""
    from src.db import get_system_db, close_system_db

    conn = get_system_db()
    try:
        _, sess = _make_user_and_session(conn)
    finally:
        conn.close()
        close_system_db()

    c = _client()
    resp = c.get("/home", cookies={"access_token": sess})
    assert resp.status_code == 200
    body = resp.text
    assert 'class="multiline install-cmd-masked"' in body
    assert 'draggable="false"' in body
    # Page-level copy/cut suppression hook (belt-and-braces on top of the
    # CSS user-select: none — see home_not_onboarded.html's inline script).
    assert "install-cmd-masked" in body
    assert "addEventListener('copy'" in body
    assert "addEventListener('cut'" in body

    from pathlib import Path

    css = (Path("app") / "web" / "static" / "css" / "home.css").read_text(encoding="utf-8")
    assert ".install-cmd-masked" in css
    assert "user-select: none" in css


# ── /how-it-works#connect — the OTHER consumer of the mint-then-mask flow ──
# This page is the one surface in the navigation that shows the install
# prompt, so it is where a new analyst actually starts (#2328). It used to
# fork `setupNewClaude()` locally and call the shared renderer with a
# second `token` argument the renderer does not take — the mint happened,
# the token was dropped, and the pasted script then stopped on a missing
# `~/.agnes/token`. These tests pin BOTH halves of the repair: the page
# consumes the shared partial rather than forking it, and it renders a
# real credential step of its own.
def test_how_it_works_includes_setup_cta_partial(fresh_db):
    from src.db import get_system_db, close_system_db

    conn = get_system_db()
    try:
        _, sess = _make_user_and_session(conn)
    finally:
        conn.close()
        close_system_db()

    c = _client()
    resp = c.get("/how-it-works", cookies={"access_token": sess})
    assert resp.status_code == 200
    _assert_partial_present(resp.text)
    assert 'id="setupClaudeBtn"' in resp.text
    assert "Copy install script to clipboard" in resp.text


def test_how_it_works_renders_the_credential_step(fresh_db):
    """The token hand-off lives on this page, not only on /home: the
    masked command markup + the shared Step-4 click handler."""
    from src.db import get_system_db, close_system_db

    conn = get_system_db()
    try:
        _, sess = _make_user_and_session(conn)
    finally:
        conn.close()
        close_system_db()

    c = _client()
    resp = c.get("/how-it-works", cookies={"access_token": sess})
    assert resp.status_code == 200
    body = resp.text
    missing = [m for m in _LAUNCH_STEP_MARKERS if m not in body]
    assert not missing, "credential-step markers missing from /how-it-works: %r" % missing
    assert 'id="launchClaudeBtn"' in body
    assert 'onclick="launchClaudeWithToken(this)"' in body
    # The command must write the file the pasted script's pre-check reads.
    assert "~/.agnes/token" in body
    # Both OS shapes are offered, and exactly one panel starts visible.
    assert 'data-os-panel="unix"' in body
    assert 'data-os-panel="windows"' in body


def test_how_it_works_does_not_fork_the_mint_flow(fresh_db):
    """Regression guard for the dropped-token bug: the page must not
    define its own `setupNewClaude`, and must never call the shared
    renderer with a token argument (it takes only a server URL)."""
    from pathlib import Path

    tpl = (Path("app") / "web" / "templates" / "how_it_works.html").read_text(encoding="utf-8")
    assert "window.setupNewClaude = async function" not in tpl
    assert "renderSetupInstructions(window.location.origin, data.token)" not in tpl
    assert '{% include "_claude_setup_cta.jinja" %}' in tpl


def test_how_it_works_body_has_no_leaked_token(fresh_db):
    """Same AC as /home: no JWT-shaped string, no `{token}` placeholder —
    only the non-secret `{TOKEN}` format marker."""
    from src.db import get_system_db, close_system_db

    conn = get_system_db()
    try:
        _, sess = _make_user_and_session(conn)
    finally:
        conn.close()
        close_system_db()

    c = _client()
    resp = c.get("/how-it-works", cookies={"access_token": sess})
    assert resp.status_code == 200
    body = resp.text
    assert "eyJ" not in body
    assert "{token}" not in body
    assert "{TOKEN}" in body


def test_how_it_works_credential_step_survives_onboarding(fresh_db):
    """The second-machine case (#2328). /home hides its whole install hero
    behind `{% if not onboarded %}`, so an analyst setting up a laptop #2
    had to mark themselves offboarded to see the login step again. The
    guide's copy of that step must NOT branch on `onboarded`."""
    from src.db import get_system_db, close_system_db

    conn = get_system_db()
    try:
        uid, sess = _make_user_and_session(conn)
        conn.execute("UPDATE users SET onboarded = TRUE WHERE id = ?", [uid])
    finally:
        conn.close()
        close_system_db()

    c = _client()
    resp = c.get("/how-it-works", cookies={"access_token": sess})
    assert resp.status_code == 200
    body = resp.text
    assert 'id="launchClaudeBtn"' in body
    assert "install-cmd-masked" in body
    assert "~/.agnes/token" in body


def test_nothing_sends_a_user_to_home_for_the_token():
    """Regression guard for the dead end itself: /home is not linked from
    any template (verified in #2328), so no user-visible surface may point
    a reader there to get their credential. The nav-reachable install guide
    is the canonical destination."""
    import re
    from pathlib import Path

    offenders = []
    roots = [Path("app") / "web" / "templates", Path("app") / "web" / "setup_instructions.py"]
    files = []
    for root in roots:
        files.extend(sorted(root.rglob("*"))) if root.is_dir() else files.append(root)
    for f in files:
        if not f.is_file() or f.suffix not in (".html", ".jinja", ".py"):
            continue
        text = f.read_text(encoding="utf-8")
        for m in re.finditer(r"/home\s+step|step\s+\d+\s+of\s+the\s+/home", text):
            line = text[: m.start()].count("\n") + 1
            offenders.append(f"{f}:{line}")
    assert not offenders, (
        "these surfaces still route a user to /home for the login token, a page "
        "no template links to — point at /how-it-works#cli instead: %r" % offenders
    )
