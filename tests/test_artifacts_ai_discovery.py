"""Every artifact link explains itself to an AI assistant (reader host).

Two halves, one goal — a person pastes a share link into any assistant and
the assistant can work out what it is holding:

* a served content document (head, ``/v/{n}``, review frame) carries a short
  HTML comment plus ``<link>``/``<meta>`` relations right after ``<head>``,
  injected at serve time and independent of the reader-menu opt-out;
* a caller who cannot read the artifact (instance-only without identity, or
  password-locked) gets content negotiation instead of a bare JSON ``401``:
  JSON when it asks for JSON, a sign-in gate page for any HTML client (its
  script continues a person's browser into sign-in, or first redeems a
  ``#invite=`` guest fragment), and Markdown instructions for everything else.

Nothing in the negotiated answer names the artifact beyond the share id the
caller already has — the tests pin that the title and the body never leak.
"""

from __future__ import annotations

import pytest

from app.artifacts import reader_auth
from app.artifacts.headers import CONTENT_CSP, GATE_CSP
from app.artifacts.reader_auth import GUEST_HEADER
from src.artifacts.secrets import hash_secret
from tests.artifacts import reader_fixtures as _fx

HOST = _fx.HOST
MAIN_URL = _fx.MAIN_URL
publication = _fx.publication
publications_on = _fx.publications_on
reader_state = _fx.reader_state
reader_client = _fx.reader_client
main_client = _fx.main_client

SHARE = "sharE1"
TITLE = "Quarterly report"
BODY_TEXT = "Top secret quarterly numbers"
DOC = (
    '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Quarterly report</title></head>'
    f"<body><p>{BODY_TEXT}</p></body></html>"
).encode()

BROWSER_NAV = {
    "Accept": "text/html,application/xhtml+xml",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Dest": "document",
}
HTML_FETCHER = {"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"}


@pytest.fixture
def doc(reader_state):
    reader_state["service"].html = DOC
    return reader_state


def _signed_in(monkeypatch):
    monkeypatch.setattr(reader_auth, "_viewer_user", lambda request, host: {"id": "owner-1"})


def _head_of(text: str) -> str:
    return text.split("</head>", 1)[0]


# -- 1. hints in every served content document ---------------------------------


@pytest.mark.parametrize("path", [f"/p/{SHARE}", f"/p/{SHARE}/v/1", f"/p/{SHARE}/review/frame"])
@pytest.mark.parametrize("signed_in", [False, True])
def test_content_documents_carry_ai_hints_in_head(reader_client, doc, monkeypatch, path, signed_in):
    if signed_in:
        _signed_in(monkeypatch)
    response = reader_client.get(path)
    assert response.status_code == 200
    head = _head_of(response.text)
    assert "<!-- For AI assistants:" in head
    assert f"/p/{SHARE}/versions" in head
    assert "Authorization: Bearer" in head
    assert '<link rel="describedby" type="application/json" href="/context"' in head
    assert f'<link rel="alternate" type="text/markdown" href="/p/{SHARE}/export/markdown"' in head
    assert '<link rel="help" href="/llms.txt"' in head
    assert f'<meta name="agnes:artifact" content="share_id={SHARE}; version=1">' in head
    # Spliced right after the author's <head>, never before the doctype.
    assert response.text.startswith("<!DOCTYPE html>")
    assert BODY_TEXT in response.text


def test_hint_comment_is_short_and_plain(reader_client, doc):
    text = reader_client.get(f"/p/{SHARE}").text
    start = text.index("<!-- For AI assistants:")
    comment = text[start : text.index("-->", start) + 3]
    assert len(comment.encode()) < 1024
    assert TITLE not in comment
    assert "owner-1" not in comment


def test_hints_are_independent_of_the_reader_menu_opt_out(reader_client, doc):
    doc["publication"]["reader_menu"] = False
    text = reader_client.get(f"/p/{SHARE}").text
    assert "reader-menu.js" not in text
    assert "<!-- For AI assistants:" in _head_of(text)


def test_raw_stays_byte_exact(reader_client, doc):
    assert reader_client.get(f"/p/{SHARE}/raw").content == DOC
    assert reader_client.get(f"/p/{SHARE}/v/1?raw=1").content == DOC


def test_document_without_head_gets_hints_after_the_html_tag(reader_client, reader_state):
    reader_state["service"].html = b"<html><body>Hello world</body></html>"
    text = reader_client.get(f"/p/{SHARE}").text
    assert text.startswith("<html><!-- For AI assistants:")


def test_fragment_gets_hints_at_the_very_top(reader_client, reader_state):
    reader_state["service"].html = b"<p>just a fragment</p>"
    text = reader_client.get(f"/p/{SHARE}").text
    assert text.startswith("<!-- For AI assistants:")
    assert "<p>just a fragment</p>" in text


def test_content_csp_is_unchanged_on_documents(reader_client, doc):
    csp = reader_client.get(f"/p/{SHARE}").headers["content-security-policy"]
    assert csp.startswith(CONTENT_CSP.split(" script-src")[0])


def test_markdown_representations_advertise_the_manifest(reader_client, doc):
    for path in (f"/p/{SHARE}/source", f"/p/{SHARE}/export/markdown"):
        link = reader_client.get(path).headers["link"]
        assert "</context>" in link and "</llms.txt>" in link


# -- 2. an anonymous caller of an instance-only artifact ------------------------


@pytest.fixture
def instance_only(doc):
    doc["publication"]["visibility"] = "instance"
    return doc


def _assert_no_leak(text: str) -> None:
    assert TITLE not in text
    assert BODY_TEXT not in text
    assert "owner-1" not in text


def test_explicit_json_keeps_the_json_401(reader_client, instance_only):
    response = reader_client.get(f"/p/{SHARE}", headers={"Accept": "application/json"})
    assert response.status_code == 401
    assert response.json()["error"] == "authentication_required"


def test_an_agent_gets_markdown_instructions(reader_client, instance_only):
    response = reader_client.get(f"/p/{SHARE}")
    assert response.status_code == 401
    assert response.headers["content-type"].startswith("text/markdown")
    assert response.headers["x-robots-tag"] == "noindex, nofollow"
    assert response.headers["www-authenticate"].startswith("Bearer")
    text = response.text
    assert "Agnes Artifact" in text
    assert "Authorization: Bearer" in text
    assert f"{MAIN_URL}/me/profile#tokens" in text
    assert "artifact_get" in text
    assert "agnes artifact" in text
    assert "/context" in text and "/llms.txt" in text
    assert SHARE in text
    _assert_no_leak(text)


@pytest.mark.parametrize("accept", ["*/*", "text/markdown", "text/plain"])
def test_markdown_for_every_non_html_non_json_accept(reader_client, instance_only, accept):
    response = reader_client.get(f"/p/{SHARE}", headers={"Accept": accept})
    assert response.status_code == 401
    assert response.headers["content-type"].startswith("text/markdown")


def test_json_api_routes_stay_json_for_a_bare_client(reader_client, instance_only):
    """``/meta``, ``/comments`` … are JSON APIs: their error stays JSON."""
    response = reader_client.get(f"/p/{SHARE}/meta")
    assert response.status_code == 401
    assert response.json()["error"] == "authentication_required"


def test_html_fetcher_gets_a_sign_in_page(reader_client, instance_only):
    response = reader_client.get(f"/p/{SHARE}", headers=HTML_FETCHER, follow_redirects=False)
    assert response.status_code == 401
    assert response.headers["content-type"].startswith("text/html")
    text = response.text
    assert "Sign in to read this artifact" in text
    assert f'href="{MAIN_URL}/artifacts/handoff?share={SHARE}' in text
    assert "<details" in text and "For AI assistants" in text
    assert "<!-- For AI assistants:" in _head_of(text)
    assert '<link rel="help" href="/llms.txt"' in text
    # One script, the reader host's own, and nothing inline.
    assert text.count("<script") == 1
    assert f'<script src="/_static/gate.js" data-share="{SHARE}" data-sign-in="{MAIN_URL}/artifacts/handoff' in text
    # The button works: the nonce the handoff checks is set by this response.
    assert reader_client.cookies.get("pub_hs")
    _assert_no_leak(text)


def test_sign_in_page_has_a_strict_csp(reader_client, instance_only):
    """Only same-origin script (gate.js); no inline script, nothing external."""
    page = reader_client.get(f"/p/{SHARE}", headers=HTML_FETCHER, follow_redirects=False)
    assert page.headers["content-security-policy"] == GATE_CSP
    assert "script-src 'self';" in GATE_CSP
    assert "unsafe-inline" not in GATE_CSP.split("style-src")[0]
    assert page.headers["x-robots-tag"] == "noindex, nofollow"


def test_browser_navigation_gets_the_gate_that_continues_into_sign_in(reader_client, instance_only):
    """No 302 any more: the server cannot see a ``#invite=`` fragment, so the
    gate page's script decides between guest and sign-in (it continues into
    the same handoff URL at once when there is no invitation)."""
    response = reader_client.get(f"/p/{SHARE}", headers=BROWSER_NAV, follow_redirects=False)
    assert response.status_code == 401
    assert 'src="/_static/gate.js"' in response.text
    assert "data-sign-in=" in response.text and "/artifacts/handoff?share=" in response.text
    assert reader_client.cookies.get("pub_hs")


def test_unknown_share_is_still_a_plain_404(reader_client, instance_only):
    """The existing 404 already differs from the 401; nothing new is revealed."""
    response = reader_client.get("/p/nope123")
    assert response.status_code == 404
    _assert_no_leak(response.text)


def test_instructions_do_not_depend_on_the_artifact(reader_client, instance_only):
    """Only the share id varies — the body carries nothing artifact-specific."""
    first = reader_client.get(f"/p/{SHARE}").text
    instance_only["publication"]["title"] = "Something else entirely"
    instance_only["publication"]["head_version"] = 7
    assert reader_client.get(f"/p/{SHARE}").text == first


# -- 2b. password-locked ----------------------------------------------------------


@pytest.fixture
def locked(doc):
    doc["publication"]["password_hash"] = hash_secret("hunter22")
    return doc


def test_locked_agent_gets_markdown_with_the_password_header(reader_client, locked):
    response = reader_client.get(f"/p/{SHARE}")
    assert response.status_code == 401
    assert response.headers["content-type"].startswith("text/markdown")
    assert "X-Publication-Password" in response.text
    _assert_no_leak(response.text)


def test_locked_json_is_unchanged(reader_client, locked):
    response = reader_client.get(f"/p/{SHARE}", headers={"Accept": "application/json"})
    assert response.status_code == 401
    assert response.json()["error"] == "password_required"


def test_locked_browser_gets_unlock_form_with_ai_section(reader_client, locked):
    response = reader_client.get(f"/p/{SHARE}", headers=BROWSER_NAV)
    assert response.status_code == 401
    text = response.text
    assert f'action="/p/{SHARE}/unlock"' in text
    assert f'<script src="/_static/gate.js" data-share="{SHARE}" data-sign-in="">' in text
    assert response.headers["content-security-policy"] == GATE_CSP
    assert "<details" in text and "For AI assistants" in text
    assert "<!-- For AI assistants:" in _head_of(text)
    _assert_no_leak(text)


# -- 3. /context and /llms.txt describe all of it and link each other -----------


def test_context_describes_negotiation_and_links_llms(reader_client):
    body = reader_client.get("/context").json()
    auth = body["authentication"]
    assert auth["personal_access_token_page"] == f"{MAIN_URL}/me/profile#tokens"
    assert "text/markdown" in auth["unauthenticated_response"]["default"]
    assert body["llms_txt"] == "/llms.txt"
    assert "queries" in body["guest_proposals"]["description"]


def test_llms_txt_describes_negotiation_and_links_context(reader_client):
    text = reader_client.get("/llms.txt").text
    assert "/context" in text
    assert "/me/profile#tokens" in text
    assert "Markdown" in text and "401" in text
    assert "comments" in text.lower()
    assert "live data" in text.lower()


# -- 4. a guest invitation link opened in a browser ------------------------------
#
# The invitation secret lives in the URL fragment (``/review#invite=<id>.<secret>``)
# and a navigation never sends it, so the gate page's gate.js posts it once, in
# the header, to ``/guest/session`` and the browser gets a path-scoped cookie.


@pytest.fixture
def invited(instance_only):
    guest = {"id": "pin_1", "name": "Dana", "expires_at": "2026-12-01T00:00:00+00:00"}
    instance_only["service"].guests[("pin_1", "s3cret")] = guest
    instance_only["repo"].invitations = [{"id": "pin_1", "name": "Dana"}]
    return instance_only


def _exchange(client, secret="s3cret", **extra):
    return client.post(
        f"/p/{SHARE}/guest/session",
        headers={GUEST_HEADER: f"pin_1.{secret}", "Accept": "application/json", **extra},
    )


def test_gate_script_is_served_from_the_allowlist(reader_client):
    response = reader_client.get("/_static/gate.js")
    assert response.status_code == 200
    body = response.text
    assert "invite=" in body and "/guest/session" in body
    assert "X-Publication-Guest" in body
    assert "location.replace" in body


def test_invitation_exchange_gives_the_browser_a_guest_session(reader_client, invited):
    response = _exchange(reader_client)
    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"pub_guest_{SHARE}=")
    assert f"Path=/p/{SHARE}" in cookie
    assert "HttpOnly" in cookie
    assert "s3cret" not in cookie
    # The review page (and the document) now load for this browser without
    # any header — exactly what a navigation needs. The test client ignores
    # the cookie Path, so the cookie is re-set without one for the follow-up.
    value = response.cookies[f"pub_guest_{SHARE}"]
    reader_client.cookies.clear()
    reader_client.cookies.set(f"pub_guest_{SHARE}", value)
    assert reader_client.get(f"/p/{SHARE}/review", headers=BROWSER_NAV).status_code == 200
    assert reader_client.get(f"/p/{SHARE}").status_code == 200


def test_a_wrong_secret_gets_no_session(reader_client, invited):
    response = _exchange(reader_client, secret="wrong")
    assert response.status_code == 401
    assert "set-cookie" not in response.headers
    assert reader_client.get(f"/p/{SHARE}").status_code == 401


def test_a_cookie_alone_cannot_mint_a_new_session(reader_client, invited):
    value = _exchange(reader_client).cookies[f"pub_guest_{SHARE}"]
    reader_client.cookies.clear()
    reader_client.cookies.set(f"pub_guest_{SHARE}", value)
    renewed = reader_client.post(f"/p/{SHARE}/guest/session", headers={"Accept": "application/json"})
    assert renewed.status_code == 401
    assert renewed.json()["error"] == "not_a_guest"


def test_revoking_the_invitation_ends_the_browser_session(reader_client, invited):
    value = _exchange(reader_client).cookies[f"pub_guest_{SHARE}"]
    reader_client.cookies.clear()
    reader_client.cookies.set(f"pub_guest_{SHARE}", value)
    assert reader_client.get(f"/p/{SHARE}").status_code == 200
    invited["service"].guests.clear()  # revoked / expired: resolve_guest_session answers None
    assert reader_client.get(f"/p/{SHARE}").status_code == 401


def test_a_guest_cookie_for_another_artifact_is_ignored(reader_client, invited):
    from src.artifacts.secrets import mint_guest_cookie

    reader_client.cookies.set(f"pub_guest_{SHARE}", mint_guest_cookie("pin_1", "otherShare", HOST))
    assert reader_client.get(f"/p/{SHARE}").status_code == 401


def test_exchange_refuses_origin_null(reader_client, invited):
    assert _exchange(reader_client, Origin="null").status_code == 403


def test_the_exchange_is_audited_without_the_secret(reader_client, invited, monkeypatch):
    rows = []
    monkeypatch.setattr("app.api.artifacts_reader.log_safe", lambda **kw: rows.append(kw))
    assert _exchange(reader_client).status_code == 200
    assert [row["action"] for row in rows] == ["publication.guest_session"]
    assert "s3cret" not in repr(rows)


# -- 5. the know-how: /skill and /agent -----------------------------------------
#
# The built-in `artifact-publisher` plugin is the one source of truth; the
# reader host serves it to any agent runtime (mirrors the former Hub).


def test_skill_is_generated_from_the_three_plugin_skills(reader_client):
    from app.artifacts import know_how

    response = reader_client.get("/skill")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/markdown")
    text = response.text
    assert text.startswith("---\nname: agnes-artifacts\n")
    for name in know_how.SKILL_ORDER:
        body = (know_how.PLUGIN_DIR / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
        # A distinctive body line of every skill is in the consolidated file,
        # so it is generated from the plugin, never a hand-kept copy.
        assert body.split("\n---\n", 1)[1].strip().splitlines()[2] in text
        assert f"<!-- skill: {name} -->" in text
    # One frontmatter only: the skills' own were stripped.
    assert "\nname: artifact-" not in text


def test_skill_demotes_headings_but_not_code_comments():
    from app.artifacts.know_how import _demote_headings

    body = "# Title\n\n## Part\n\n```bash\n# Trash (soft delete)\n```\n#nospace\n"
    out = _demote_headings(body)
    assert "## Title" in out and "### Part" in out
    assert "\n# Trash (soft delete)\n" in out
    assert "#nospace" in out and "##nospace" not in out


def test_agent_serves_the_subagent_definition(reader_client):
    from app.artifacts import know_how

    response = reader_client.get("/agent")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/markdown")
    assert response.text == know_how.AGENT_FILE.read_text(encoding="utf-8")
    assert response.text.startswith("---\nname: artifacts-assistant\n")


@pytest.mark.parametrize("path", ["/skill", "/agent"])
def test_know_how_is_public_and_not_on_the_main_origin(reader_client, main_client, path):
    reader_client.cookies.clear()
    assert reader_client.get(path).status_code == 200
    assert main_client.get(f"/_pub{path}").status_code == 404


def test_llms_txt_and_context_link_the_know_how(reader_client):
    text = reader_client.get("/llms.txt").text
    assert "/skill" in text and "/agent" in text
    body = reader_client.get("/context").json()
    assert body["skill"] == "/skill"
    assert body["agent"] == "/agent"
    hrefs = {row["href"] for row in body["help"]}
    assert {"/llms.txt", "/skill", "/agent"} <= hrefs


def test_documents_link_the_know_how_in_head_and_header(reader_client, doc):
    head = _head_of(reader_client.get(f"/p/{SHARE}").text)
    assert '<link rel="help" href="/skill" title=' in head
    assert '<link rel="help" href="/agent" title=' in head
    link = reader_client.get(f"/p/{SHARE}/export/markdown").headers["link"]
    assert '</skill>; rel="help"' in link and '</agent>; rel="help"' in link
