"""GET /home — state-aware landing page.

The boolean ``users.onboarded`` drives template selection. No
auto-transition: the not-onboarded view stays put until the user reloads
(the brainstorm called this out explicitly — quiet UI is preferable to a
surprise redirect mid-setup).

See origin: docs/brainstorms/home-page-requirements.md.
"""

from __future__ import annotations

import tempfile
import uuid

import pytest

from tests._template_assertions import assert_element


@pytest.fixture
def fresh_db(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("DATA_DIR", tmp)
        monkeypatch.setenv("TESTING", "1")
        monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-key-minimum-32-chars!!")
        yield tmp


def _make_user_and_session(conn, email="u@example.com", onboarded=False):
    from src.repositories.users import UserRepository
    from app.auth.jwt import create_access_token

    uid = str(uuid.uuid4())
    UserRepository(conn).create(id=uid, email=email, name=email.split("@")[0])
    if onboarded:
        conn.execute("UPDATE users SET onboarded = TRUE WHERE id = ?", [uid])
    return uid, create_access_token(user_id=uid, email=email)


def _client(follow_redirects: bool = True):
    from fastapi.testclient import TestClient
    from app.main import app

    return TestClient(app, follow_redirects=follow_redirects)


def test_home_unauth_redirects_to_login(fresh_db):
    """Non-API HTML routes redirect 401→/login per app.main's
    StarletteHTTPException handler. /home follows that contract."""
    c = _client(follow_redirects=False)
    resp = c.get("/home")
    assert resp.status_code == 302
    assert resp.headers["location"].startswith("/login")


def test_home_not_onboarded_user_sees_setup_view(fresh_db):
    """A FALSE-onboarded user gets the install/setup template, identifiable
    by its 'Install Claude Code' heading and the self-mark button."""
    from src.db import get_system_db, close_system_db

    conn = get_system_db()
    try:
        _, sess = _make_user_and_session(conn, onboarded=False)
    finally:
        conn.close()
        close_system_db()

    c = _client()
    resp = c.get("/home", cookies={"access_token": sess})
    assert resp.status_code == 200
    body = resp.text
    assert "Install Claude Code" in body  # step 1 label
    assert "Pick a folder for" in body  # step 2 label
    assert "self-mark-btn" in body  # self-acknowledged escape hatch
    assert "setupClaudeBtn" in body  # primary one-click CTA from shared partial


def test_home_not_onboarded_hero_title_html_renders_unescaped(fresh_db, monkeypatch):
    """Regression: PR #375's `{% set _brand = instance_brand | e %}` +
    `{% set hero_title_html = _brand ~ \"…<span>…\" %}` Jinja idiom silently
    escaped the literal `<span class=\"accent\">` because `Markup ~ str`
    autoescapes the str operand. The `| safe` in `_home_hero_intro.html`
    can't undo that — by then the chars are already `&lt;span&gt;`.

    Pin: the rendered hero title MUST contain the LITERAL `<span class=\"accent\">`
    tag (so the accent styling applies) AND must NOT contain the escaped
    `&lt;span` variant. Operator-controlled `instance_brand` must still
    be autoescaped — covered by `test_home_not_onboarded_hero_title_html_escapes_brand`.
    """
    monkeypatch.setenv("AGNES_INSTANCE_BRAND", "Acme")
    from src.db import get_system_db, close_system_db

    conn = get_system_db()
    try:
        _, sess = _make_user_and_session(conn, onboarded=False)
    finally:
        conn.close()
        close_system_db()
    body = _client().get("/home", cookies={"access_token": sess}).text
    assert 'Acme is your team\'s <span class="accent">AI workspace.</span>' in body
    assert "&lt;span class=" not in body, (
        "literal `<span>` chars are HTML-encoded — the Markup~str concat "
        "anti-pattern is back; use `{% set hero_title_html %}…{% endset %}` "
        "block form instead."
    )


def test_home_not_onboarded_hero_title_html_escapes_brand(fresh_db, monkeypatch):
    """XSS guard: operator-set `instance_brand` must be autoescaped before
    being spliced into the hero title (which contains literal HTML the
    partial renders with `| safe`). The previous `instance_brand | e` +
    `~` concat got this right at the cost of breaking literal HTML — the
    new `{% set %}…{% endset %}` block must preserve the escape guarantee."""
    monkeypatch.setenv("AGNES_INSTANCE_BRAND", "<script>alert(1)</script>EvilCo")
    from src.db import get_system_db, close_system_db

    conn = get_system_db()
    try:
        _, sess = _make_user_and_session(conn, onboarded=False)
    finally:
        conn.close()
        close_system_db()
    body = _client().get("/home", cookies={"access_token": sess}).text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;EvilCo" in body
    assert "<script>alert(1)</script>EvilCo" not in body


def test_home_hero_short_brand_is_escaped(fresh_db, monkeypatch):
    """XSS guard for the short brand: it is operator-controlled and spliced
    into `hero_title_html` (rendered with `| safe`), so it must be
    autoescaped exactly like the full brand."""
    monkeypatch.setenv("AGNES_INSTANCE_BRAND", "Acme Data Analyst")
    monkeypatch.setenv("AGNES_INSTANCE_BRAND_SHORT", "<script>alert(1)</script>EvilCo")
    from src.db import get_system_db, close_system_db

    conn = get_system_db()
    try:
        _, sess = _make_user_and_session(conn, onboarded=False)
    finally:
        conn.close()
        close_system_db()
    body = _client().get("/home", cookies={"access_token": sess}).text
    assert "Call me &lt;script&gt;alert(1)&lt;/script&gt;EvilCo." in body
    assert "<script>alert(1)</script>EvilCo" not in body


def test_home_reads_onboarded_through_repo_factory_not_raw_duckdb(fresh_db, monkeypatch):
    """/home must read `onboarded` through `users_repo()`, not a raw
    `conn.execute` against DuckDB.

    Regression: on a Postgres-backed instance (db-state-machine CLOUD /
    SIDE_CAR state) POST /api/me/onboarded writes the flag to Postgres via
    `users_repo()`, but /home was reading it back with a raw DuckDB query
    on the request `conn`. The DuckDB row stays frozen at its pre-migration
    value, so the "Mark me as onboarded" button flips Postgres yet /home
    renders the setup view forever — independent of any browser cache.

    Simulate the split without a live Postgres: the DuckDB row says
    onboarded=FALSE, but the repo factory reports TRUE (the real backend).
    /home must honor the repo (show the nav hub), proving it no longer
    reads the stale raw-DuckDB value."""
    from src.db import get_system_db, close_system_db

    conn = get_system_db()
    try:
        uid, sess = _make_user_and_session(conn, onboarded=False)
    finally:
        conn.close()
        close_system_db()

    import app.web.router as router

    class _FakeUsersRepo:
        def get_by_id(self, user_id):
            # Mirrors the active (e.g. Postgres) backend's truth, which
            # diverges from the stale DuckDB row.
            return {"id": user_id, "email": "u@example.com", "onboarded": True}

    monkeypatch.setattr(router, "users_repo", lambda: _FakeUsersRepo())

    resp = _client().get("/home", cookies={"access_token": sess})
    assert resp.status_code == 200
    # Honors the repo (onboarded=True) → nav-hub view, not the stale
    # DuckDB FALSE → setup view.
    assert_element(resp.text, "div", class_="offboard-strip")
    assert 'class="install-block"' not in resp.text


# ── GWS Email-admin button render tests (admin_email knob coverage) ────────


def test_home_hides_email_admin_button_when_admin_email_unset(fresh_db, monkeypatch):
    """When ``instance.admin_email`` is unset, the GWS connector tile
    must NOT render the mailto link (template guards on truthiness;
    empty resolver value cleanly hides). Defends against a `mailto:?`
    link sneaking out as a render-time artifact."""
    monkeypatch.delenv("AGNES_INSTANCE_ADMIN_EMAIL", raising=False)
    monkeypatch.delenv("AGNES_GWS_CLIENT_ID", raising=False)
    monkeypatch.delenv("AGNES_GWS_CLIENT_SECRET", raising=False)
    from src.db import get_system_db, close_system_db

    conn = get_system_db()
    try:
        _, sess = _make_user_and_session(conn)
    finally:
        conn.close()
        close_system_db()
    body = _client().get("/home", cookies={"access_token": sess}).text
    # No "Email admin" CTA, no mailto: link in the body.
    assert "Email admin" not in body
    assert "mailto:?" not in body  # specifically, no broken empty mailto


def test_home_no_longer_shows_email_admin_button(fresh_db, monkeypatch):
    """The Email-admin mailto CTA used to live inside the /home GWS
    connector tile. With the dedicated `<details data-section="connectors">`
    block removed (see test_connectors_section_removed_from_home above),
    the button has no rendering site even when admin_email is set + GWS
    is unconfigured. The escalation path lives inside the install
    script's GWS step now — Claude prompts the user with the admin
    email when the connector setup hits an OAuth gating wall, so the
    affordance moves to the surface where it's actually useful."""
    monkeypatch.setenv("AGNES_INSTANCE_ADMIN_EMAIL", "ops@example.com")
    monkeypatch.delenv("AGNES_GWS_CLIENT_ID", raising=False)
    monkeypatch.delenv("AGNES_GWS_CLIENT_SECRET", raising=False)
    from src.db import get_system_db, close_system_db

    conn = get_system_db()
    try:
        _, sess = _make_user_and_session(conn)
    finally:
        conn.close()
        close_system_db()
    body = _client().get("/home", cookies={"access_token": sess}).text
    assert "Email admin" not in body
    assert "mailto:ops@example.com" not in body


def test_home_hides_email_admin_button_when_gws_configured(fresh_db, monkeypatch):
    """Even with admin_email set, when GWS OAuth is operator-provisioned
    (gws_oauth.configured = True), the Email-admin CTA is redundant —
    user can just connect. Template gates on `not gws_oauth.configured`."""
    monkeypatch.setenv("AGNES_INSTANCE_ADMIN_EMAIL", "ops@example.com")
    monkeypatch.setenv("AGNES_GWS_CLIENT_ID", "abc.apps.googleusercontent.com")
    monkeypatch.setenv("AGNES_GWS_CLIENT_SECRET", "GOCSPX-secret")
    from src.db import get_system_db, close_system_db

    conn = get_system_db()
    try:
        _, sess = _make_user_and_session(conn)
    finally:
        conn.close()
        close_system_db()
    body = _client().get("/home", cookies={"access_token": sess}).text
    assert "Email admin" not in body


# `test_home_renders_connector_prompts_from_shared_module` was dropped here
# alongside the removal of the /home `<details data-section="connectors">`
# block. The test pinned source-of-truth parity between the home tile
# `<code id="*-prompt">` blocks and the shared connector-prompt module.
# /home renders no connector prompt at all any more: the install prompt
# went thin, so the only surface that serves a wizard body is
# `GET /api/connectors/{slug}/prompt`, pulled up after setup when the user
# asks for that connector — and that endpoint has its own tests. No second
# surface, no drift risk → the parity test is redundant. If one ever
# reappears, restore a parity test scoped to that new consumer.


# ── Setup section header + Overview + Usage modes ────────────────────────


def test_step2_windows_command_is_single_line(fresh_db):
    """FAI-50 regression: Step 2 "Pick a folder" Windows/PowerShell command
    must be ONE physical line so a single paste both creates the folder and
    `cd`s into it. Previously it was two newline-separated statements; on
    paste, the embedded newline submitted only the first line (`New-Item`)
    and left `Set-Location` unsent in the PowerShell input buffer — the
    shell never entered the new folder. The two statements are joined with
    `;` (works in Windows PowerShell 5.1 and pwsh 7; `&&` would parse-fail
    on 5.1), mirroring the macOS/Linux tab's single-line `mkdir … && cd …`."""
    import re

    from src.db import get_system_db, close_system_db

    conn = get_system_db()
    try:
        _, sess = _make_user_and_session(conn, email="fai50-step2@example.com", onboarded=False)
    finally:
        conn.close()
        close_system_db()

    body = _client().get("/home", cookies={"access_token": sess}).text

    m = re.search(r'id="install-cmd-mkdir-windows">(.*?)</span>', body, re.DOTALL)
    assert m, "Step 2 Windows command span not found"
    cmd = m.group(1)

    # Both statements present, joined by a semicolon on one line.
    assert "New-Item -ItemType Directory" in cmd
    assert "Set-Location" in cmd
    assert "| Out-Null; Set-Location" in cmd
    # The regression guard: no newline anywhere inside the command — a
    # multi-line paste is exactly what broke PowerShell execution.
    assert "\n" not in cmd.strip()


def test_release_smoke_gate_assertions_hold_against_the_shipped_page(fresh_db):
    """Pin the two things `scripts/smoke-test.sh` step 11 greps for.

    That gate runs only *after* a merge to `main`, against the freshly
    built image — so when the page's contract changes underneath it, the
    first sign is a failed release plus an automatic `:stable` rollback,
    not a red PR. That is exactly what happened in 0.83.86: the thin
    install prompt removed the connector tiles and the finale roll-call
    (deliberately, pinned by `test_connectors_section_removed_from_home`
    directly above), the smoke gate still required both, and two
    consecutive releases rolled back before anyone read the smoke log.

    This test moves that gate's assertions into the pre-merge suite so
    the same drift fails on the PR instead. Keep it in step with
    `scripts/smoke-test.sh` step 11 — if you change one, change both.
    """
    from src.db import get_system_db, close_system_db

    conn = get_system_db()
    try:
        _, sess = _make_user_and_session(conn, onboarded=False)
    finally:
        conn.close()
        close_system_db()

    c = _client()
    body = c.get("/home", cookies={"access_token": sess}).text
    assert body.strip(), "/home rendered empty — the smoke gate reads this as a renderer crash"
    for name in ("Asana", "Google Workspace", "Atlassian"):
        assert name in body, (
            f"/home no longer names {name!r}; scripts/smoke-test.sh step 11 greps for it "
            "and will fail the release with an automatic :stable rollback"
        )

    # Where the connector roll-call moved: `agnes onboard` step 6 reads
    # this endpoint (cli/commands/onboard.py::_fetch_connectors).
    # Bearer header, not a cookie — that is how scripts/smoke-test.sh
    # authenticates, and this guard is only worth having if it exercises
    # the same path the release gate does.
    resp = c.get("/api/connectors/manifest", headers={"Authorization": f"Bearer {sess}"})
    assert resp.status_code == 200, resp.text
    connectors = resp.json().get("connectors")
    assert isinstance(connectors, list) and connectors, (
        "the bundled connector manifest is empty — `agnes onboard` would tell the "
        "operator this instance offers nothing to set up"
    )
