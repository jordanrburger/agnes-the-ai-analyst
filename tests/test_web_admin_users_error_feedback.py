"""How /admin/users reports a refusal, and how modal copy wraps.

Two defects that share a shape — a detail the page HAD and failed to present:

  * #1172 — five handlers interpolated the raw response body into the toast,
    so a duplicate email surfaced as
    `Failed: {"detail":"User with this email already exists"}`. The message was
    right there in `detail`; nothing read it.
  * #1171 — `white-space: pre-wrap` was applied to every `.modal-card` heading
    and sub-line to preserve `\\n` in helper-supplied messages. Unscoped, it
    also hit STATIC template copy, where newlines and indentation are source
    formatting — so a helper paragraph written across three template lines
    rendered as three jaggedly-indented lines.

Layer 1 asserts the wiring against the rendered page and the shipped assets;
layer 2 executes `errorText` under node against the response shapes it has to
survive, since that is where "shows the message, never the envelope" actually
lives.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

@pytest.fixture
def web_client(tmp_path, monkeypatch, shared_app):
    """Same shape as the one in ``test_web_ui`` — declared here rather than
    imported, because importing a fixture by name trips ruff's F811 on every
    test that takes it as a parameter."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-min-32-characters!!")
    (tmp_path / "state").mkdir()
    (tmp_path / "analytics").mkdir()
    (tmp_path / "extracts").mkdir()
    from src.db import close_system_db

    close_system_db()

    app = shared_app
    yield TestClient(app)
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


# ─────────────────────────────── 1. contract ────────────────────────────────


def test_no_handler_dumps_the_raw_response_body(web_client, admin_cookie):
    """The defect itself: `toast("Failed: " + await r.text())`.

    Asserted on the rendered page rather than the file so a re-introduction
    through an include is caught too.
    """
    html = web_client.get("/_legacy/admin/users", cookies=admin_cookie).text
    assert "r.text()" not in html, "a handler is dumping the raw response body into a toast again"


def test_modal_newline_preservation_is_opt_in(web_client):
    """The rule must name an opt-in, not every `.modal-card` on the instance."""
    css = web_client.get("/static/style-custom.css").text
    assert ".modal-card h3, .modal-card p.sub { white-space: pre-wrap; }" not in css, (
        "the unscoped pre-wrap rule is back — it reformats static modal copy (#1171)"
    )
    assert ".modal-card[data-preserve-newlines] h3," in css
    assert ".modal-card[data-preserve-newlines] p.sub { white-space: pre-wrap; }" in css


def test_the_dialogs_that_need_newlines_opt_in(web_client):
    """`alertModal` / `confirmModal` / `promptModal` replace the native dialogs,
    which DID render `\\n` as line breaks — they are the reason the rule exists,
    so they must carry the attribute that now gates it."""
    js = web_client.get("/static/js/modal.js").text
    assert "card.dataset.preserveNewlines = '1';" in js


# ───────────────────────────── 2. executable ─────────────────────────────────

