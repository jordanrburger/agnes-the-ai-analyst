"""Signing in returns you to the URL you asked for, query string included.

The HTML 401 handler (``app/main.py``) builds ``/login?next=…`` from
``request.url.path`` alone, so every query param was dropped on the way to the
sign-in page. ``safe_next_path`` (``app/auth/_common.py``) has always accepted
``/foo?bar=baz``, so the truncation was here and not at the far end.

That is invisible on a page whose whole state is its path, and it is the
DEFAULT case for a page reached by link: ``/me/issues?report=42`` from a
notification, ``/chat?session=…`` from a bookmark, ``/chat?agent=…`` from an
agent card. A cold browser followed the link, signed in, and landed on the
unfiltered page with the one thing the link was for silently gone.

The open-redirect guard is unaffected: what travels is still a path on this
origin, and ``safe_next_path`` still rejects ``//evil``, a scheme, or anything
not starting with ``/``.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def web_client(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-min-32-characters!!")
    for sub in ("state", "analytics", "extracts"):
        (tmp_path / sub).mkdir()
    from src.db import close_system_db

    close_system_db()
    yield TestClient(shared_app)
    close_system_db()


def _next_of(resp) -> str:
    assert resp.status_code == 302, resp.text
    loc = urlparse(resp.headers["location"])
    assert loc.path == "/login"
    return parse_qs(loc.query)["next"][0]


def test_the_query_string_survives_the_bounce_to_login(web_client):
    resp = web_client.get("/me/issues?report=42", follow_redirects=False)
    assert _next_of(resp) == "/me/issues?report=42"


def test_a_path_with_no_query_is_unchanged(web_client):
    """No stray "?" on the common case."""
    resp = web_client.get("/me/issues", follow_redirects=False)
    assert _next_of(resp) == "/me/issues"


def test_the_far_end_accepts_what_this_end_sends(web_client):
    """The two halves have to agree: a `next` the handler emits and the login
    flow then discards would land the reader on the home route instead, which
    is the same silent loss by a different route."""
    from app.auth._common import safe_next_path

    sent = _next_of(web_client.get("/me/issues?report=42", follow_redirects=False))
    assert safe_next_path(sent, default="/dashboard") == sent


def test_a_hostile_query_is_still_only_a_path_on_this_origin(web_client):
    """Nothing in a query string can make the target cross-origin, and the
    guard that decides so is unchanged — this pins that carrying the query
    did not open a door."""
    from app.auth._common import safe_next_path

    sent = _next_of(web_client.get("/me/issues?report=//evil.example/x", follow_redirects=False))
    assert sent.startswith("/me/issues?")
    assert safe_next_path(sent, default="/dashboard") == sent
    assert safe_next_path("//evil.example/x", default="/dashboard") == "/dashboard"


def test_every_client_side_bounce_carries_the_whole_location():
    """The same truncation, in the browser — and one the server cannot fix.

    Three places build `/login?next=` client-side when a fetch comes back 401.
    Two setup partials sent the path alone; `chat.js` sent path + query. None
    sent the FRAGMENT, and that one is only theirs to send: `#connect` never
    reaches the server at all, so the handler in `app/main.py` cannot carry it
    however it is written. A reader whose session expires on
    `/how-it-works#connect` comes back to the page with the section they were
    in collapsed again. (Devin Review.)

    A source rule rather than a per-file test because this is a class: it was
    fixed in one place and left in two once already, which is how it came
    back."""
    import re

    root = Path(__file__).resolve().parents[1]
    want = re.compile(
        r"location\.pathname\s*\+\s*(window\.)?location\.search\s*\+\s*(window\.)?location\.hash"
    )
    # Scoped per FILE, not per line. `chat.js` assembles `next` on one line and
    # uses it on another, so a rule keyed on both markers appearing together
    # simply never inspected it — it passed vacuously on one of the three sites
    # it claims to cover, which a mutation of that file exposed.
    checked, offenders = [], []
    for path in [*root.glob("app/web/templates/**/*"), *root.glob("app/web/static/**/*.js")]:
        if not path.is_file() or path.suffix not in {".html", ".jinja", ".js"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "/login?next=" not in text:
            continue
        for line in text.splitlines():
            # The line that BUILDS the `next` value — not every `pathname` use
            # in the file. `_agent_setup.jinja` also redirects to
            # `pathname + '?installed=1'` after an install, which is not a
            # sign-in bounce and has no business carrying a fragment.
            if "location.pathname" not in line or "next" not in line:
                continue
            checked.append(f"{path.relative_to(root)}")
            if not want.search(line):
                offenders.append(f"{path.relative_to(root)}: {line.strip()}")
    assert not offenders, (
        "build `next` from pathname + search + hash, or the link's own state is lost:\n" + "\n".join(offenders)
    )
    # A rule that inspects nothing passes for the wrong reason. These are the
    # three client-side bounces that exist; if one is renamed away, this fails
    # and asks for the list to be rechecked rather than quietly covering two.
    assert sorted(set(checked)) == [
        "app/web/static/js/chat.js",
        "app/web/templates/_agent_setup.jinja",
        "app/web/templates/_claude_setup_cta.jinja",
    ], f"the sites this rule covers changed: {sorted(set(checked))}"
