"""Brandable product name — a rebranded instance (`instance.brand` /
`AGNES_INSTANCE_BRAND`) must show its own name in PROSE across the web UI,
with no hardcoded "Agnes" leaking through on a representative page set.

Renders chat, home (not-onboarded), login, and how-it-works with a custom
brand and asserts:
  (a) the custom brand appears in the rendered prose;
  (b) the literal "Agnes" does NOT appear in that prose.

"Prose" excludes `<script>`, `<style>`, `<code>`, and `<pre>` content — CLI
examples, JS identifiers (`window.AgnesTime`), asset paths
(`agnes-orb.png`), and the setup-script clipboard payload (a separate,
intentionally CLI-flavored surface, always rendered inside <pre>/<code> or a
<script> array — see `_claude_setup_instructions.jinja`) are not product-name
prose and are exempt by construction, not by name-matching.

A companion test pins the opposite invariant: a page documenting CLI usage
must still show the lowercase `agnes` command untouched — the sweep must not
have clobbered a technical identifier while chasing prose.
"""

from __future__ import annotations

import re

import pytest

CUSTOM_BRAND = "Zenith Analytics"

_CODE_LIKE_RE = re.compile(r"<(script|style|code|pre)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)


def _prose(html: str) -> str:
    """Strip script/style/code/pre content AND HTML comments, leaving only
    rendered prose. HTML comments (e.g. `_app_scripts.html`'s `<!-- window.
    AgnesTime ... -->` doc header) are never visible to a page reader —
    same exemption as a Jinja `{# ... #}` comment, just a different
    delimiter that survives into the response body."""
    return _HTML_COMMENT_RE.sub("", _CODE_LIKE_RE.sub("", html))


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def branded(seeded_app, monkeypatch):
    """`seeded_app` + a custom brand + an explicit chat grant for Admin.

    The grant matters beyond RBAC: the rail's "Set up {brand}" onboarding
    widget (`_app_rail.html`) only renders when the viewer holds an
    EXPLICIT chat grant (`can_chat`), not merely admin god-mode — see
    `_compute_can_chat`'s docstring. Granting it here is what actually
    exercises that widget's brand-templated title/aria-label on `/chat`,
    instead of silently skipping it.
    """
    monkeypatch.setenv("AGNES_INSTANCE_BRAND", CUSTOM_BRAND)
    monkeypatch.delenv("AGNES_INSTANCE_BRAND_SHORT", raising=False)

    from types import SimpleNamespace

    from src.db import SYSTEM_ADMIN_GROUP, get_system_db
    from src.repositories.resource_grants import ResourceGrantsRepository

    conn = get_system_db()
    try:
        admin_gid = conn.execute("SELECT id FROM user_groups WHERE name = ?", [SYSTEM_ADMIN_GROUP]).fetchone()[0]
        ResourceGrantsRepository(conn).create(admin_gid, "chat", "chat", assigned_by="test")
    finally:
        conn.close()

    # `seeded_app`'s TestClient is never used as a context manager, so the
    # app's lifespan (which normally sets app.state.chat_config) never runs —
    # same workaround as tests/test_chat_page_no_grant.py.
    seeded_app["client"].app.state.chat_config = SimpleNamespace(enabled=True)

    return seeded_app


def _representative_pages(branded) -> dict:
    """One rendered response per representative page.

    ``/login`` needs ``?error=deactivated``: its brand-templated copy lives
    in a conditional error banner (`{% if _err and _err_messages.get(_err)
    %}`) — the plain unauthenticated page renders neither the brand nor the
    literal "Agnes" anywhere in prose (the hero H1 deliberately shows
    ``instance_name``, the deployment label, not the product brand — see
    ``get_instance_name`` vs. ``get_instance_brand``'s docstrings), so
    hitting it without an error would test nothing.
    """
    client = branded["client"]
    return {
        "chat": client.get("/chat", headers=_auth(branded["admin_token"])),
        "home_not_onboarded": client.get("/home", headers=_auth(branded["analyst_token"])),
        "login": client.get("/login?error=deactivated"),
        "how_it_works": client.get("/how-it-works", headers=_auth(branded["analyst_token"])),
    }


@pytest.mark.parametrize(
    "page_name",
    ["chat", "home_not_onboarded", "login", "how_it_works"],
)
def test_custom_brand_appears_in_prose(branded, page_name):
    resp = _representative_pages(branded)[page_name]
    assert resp.status_code == 200, resp.text
    assert CUSTOM_BRAND in _prose(resp.text)


@pytest.mark.parametrize(
    "page_name",
    ["chat", "home_not_onboarded", "login", "how_it_works"],
)
def test_no_literal_agnes_in_prose(branded, page_name):
    resp = _representative_pages(branded)[page_name]
    assert resp.status_code == 200, resp.text
    prose = _prose(resp.text)
    assert "Agnes" not in prose, (
        f"literal 'Agnes' leaked into rendered prose on /{page_name} with AGNES_INSTANCE_BRAND={CUSTOM_BRAND!r} set"
    )


def test_cli_command_examples_survive_the_brand_sweep(branded):
    """The lowercase `agnes` binary name in a CLI example is a technical
    identifier, not the product name — the prose sweep must not have
    touched it. `/how-it-works` documents `agnes catalog` inside a
    `<pre>` block."""
    resp = branded["client"].get("/how-it-works", headers=_auth(branded["analyst_token"]))
    assert resp.status_code == 200
    assert "agnes catalog" in resp.text


def test_rail_hands_the_resolved_brand_to_the_onboarding_script(branded, monkeypatch):
    """The rail's onboarding card is branded server-side AND rewritten by
    `chat_onboarding.js` once `/api/chat/journey` resolves, so the resolved
    brand has to reach the script — otherwise a rebranded instance shows its
    own name for one frame and then has "Agnes" written over it.

    The seam is `data-brand-short` on `#railGetStarted` (read by
    `brandShort()`); this pins that the attribute is emitted with the
    operator's value, not the fallback.

    The analyst card stands down for an admin whose setup chain is unfinished
    — two six-step journeys must not share one slot — and that rule reaches
    EVERY page now, not just /chat as when this test was written. Reading on
    /library is no longer an escape hatch, so the chain is stood down here
    instead: this test is about the brand seam, and it should fail when the
    brand stops reaching the script, not when an unrelated rule about which
    card owns the slot changes underneath it."""
    import app.web.router as _router

    monkeypatch.setitem(_router.templates.env.globals, "admin_setup_rail", lambda: None)
    resp = branded["client"].get("/library", headers=_auth(branded["admin_token"]))
    assert resp.status_code == 200, resp.text
    assert 'id="railGetStarted"' in resp.text, "rail onboarding card did not render — the widget under test is absent"
    assert f'data-brand-short="{CUSTOM_BRAND}"' in resp.text, (
        "the rail does not hand the resolved brand to chat_onboarding.js, so the script's "
        f"rewrite will replace {CUSTOM_BRAND!r} with the literal fallback"
    )


def test_onboarding_script_reads_the_brand_seam_for_the_copy_it_rewrites():
    """pytest cannot execute the module, so this pins the source shape of the
    three strings that overwrite server-rendered branded text: the rail card
    title, the popover heading, and the replay tooltip in that same header.

    Deliberately narrow. The module's other product-name literals (step
    `why` copy, the first-visit greeting) are pre-existing prose that nothing
    server-side contradicts — see `brandShort()`'s comment for what is and
    is not in this seam's reach."""
    from pathlib import Path

    src = Path("app/web/static/js/chat_onboarding.js").read_text()
    # Comment lines mention the old copy on purpose (they explain the flip to
    # "Continue setup"); only executable lines are under test.
    code = "\n".join(line for line in src.splitlines() if not line.strip().startswith("//"))

    # The rail card title and the popover heading are BOTH the fixed string
    # "Getting started" now, so neither carries a brand to protect. That is a
    # narrowing of this seam rather than a hole in it: the hazard being guarded
    # is a literal "Agnes" overwriting an operator's rebrand, and a title with
    # no product name in it cannot do that. The two absence assertions at the
    # bottom of this test are what keep it honest, and the replay tooltip below
    # is still a live consumer.
    assert '"Getting started"' in code, "the rail card and popover share one fixed title"
    assert "`Replay the ${brand} tour`" in code or "Replay the ${brand} tour" in code, (
        "replay tooltip no longer reads the brand seam"
    )
    assert '"Set up Agnes"' not in code, "a hardcoded product name is back in the onboarding copy"
    assert "Replay Agnes's" not in code, "a hardcoded product name is back in the replay tooltip"


# ── #2596/TEAG-217: no hardcoded "Agnes" in JS surfaces with no per-request
#    Jinja fallback of their own ─────────────────────────────────────────────
#
# The guided tour (tour.js) and the rail's onboarding checklist
# (chat_onboarding.js) are what a first-time user meets before anything else
# — the coach-mark tour, the rail's "Take Agnes to your tools" entry, the
# first chat greeting. chat.js is the live chat surface itself — the question
# card, the outage/interruption notices, the transcript export. All three
# render copy as plain JS strings with no per-request Jinja fallback of their
# own, so a literal "Agnes" there is invisible to the template-level
# `{{ instance_brand or 'Agnes' }}` pattern that covers everything else —
# exactly how the tour, the rail, and (TEAG-217) the question card each ended
# up introducing a white-labelled instance as a different company's product.
#
# Deliberately scoped to these three files, not the whole static/template
# tree: a bare `{{ ... or 'Agnes' }}` Jinja fallback is the brand SEAM itself
# and appears correctly all over the template layer — sweeping that too would
# be nothing but false positives. These files have no such per-request
# fallback, which is exactly why a literal here is a real bug and not the
# designed escape hatch. chat.js's own seam is `_brandName()`, whose `||
# "Agnes"` final fallback is exempted below the same way `brandShort()`'s is.
_BRAND_SWEEP_JS_FILES = (
    "app/web/static/js/tour.js",
    "app/web/static/js/chat_onboarding.js",
    "app/web/static/js/chat.js",
)
# The brandShort()/_brandName() seams' own final fallback — `... || "Agnes"`
# / `... || 'Agnes'` — is the ONE place the literal product name may
# legitimately appear in any of these files: it is what every OTHER string in
# that file now reads through, for a DOM/window state with nothing configured
# at all.
_SEAM_FALLBACK_RE = re.compile(r"""\|\|\s*['"]Agnes['"]""")
# A namespaced JS global — `window.AgnesMarkdown`, `window.AgnesTime` — is a
# technical identifier, never copy a reader sees: the product name runs
# straight into an uppercase letter, which no rendered sentence does ("Agnes
# has a question", "Agnes couldn't be reached"). Stripped before the sweep so
# the shared modules can keep the one `Agnes*` namespace every other global
# uses instead of each swept file inventing a brand-free alias.
_NAMESPACED_IDENTIFIER_RE = re.compile(r"\bAgnes[A-Z][A-Za-z0-9_]*")


def _strip_js_comments(src: str) -> str:
    """Drop `/* ... */` block comments and `//` comments, both full-line and
    trailing (`code, // comment`). Comments may say "Agnes" freely —
    explaining history, or the seam mechanism itself — only executable
    strings are copy a user reads.

    A blind `//...$` truncation mis-fires on a `://` inside a URL literal
    (chat.js has a few — the SVG namespace URI, the WebSocket URL — truncating
    those lines after the scheme), but none of those lines also carries
    "Agnes", so it never swallows a real hit; this stays a safe heuristic for
    this narrow sweep rather than a general JS comment stripper."""
    without_blocks = re.sub(r"/\*.*?\*/", "", src, flags=re.DOTALL)
    return "\n".join(re.sub(r"//.*$", "", line) for line in without_blocks.splitlines())


@pytest.mark.parametrize("relpath", _BRAND_SWEEP_JS_FILES)
def test_no_hardcoded_product_name_outside_brand_seam(relpath):
    from pathlib import Path

    code = _strip_js_comments(Path(relpath).read_text())
    without_seam_fallback = _NAMESPACED_IDENTIFIER_RE.sub("", _SEAM_FALLBACK_RE.sub("", code))
    assert "Agnes" not in without_seam_fallback, (
        f"{relpath} names the product directly in rendered copy outside the brand seam — "
        "a white-labelled instance's tour/rail/chat surface would introduce itself as Agnes (#2596, TEAG-217)"
    )


def test_every_page_stamps_the_resolved_brand_as_a_window_global():
    """tour.js has no server-rendered DOM element of its own to read a brand
    attribute off (unlike chat_onboarding.js's `#railGetStarted`), so it
    needs a window-level stamp — set unconditionally, on EVERY page, before
    either script can possibly load.

    Which is why it belongs in `_app_scripts.html` and not in a base: that
    partial is included from `base.html` and `base_ds.html` alike, and it is
    a classic non-deferred script rather than a module. Stamped in
    `base_ds.html` alone, the three pages still extending the legacy base
    (the catalog detail views) carried no brand at all, and the rail's
    checklist can launch the tour from any of them — so a white-labelled
    instance still read "Agnes is showing you around" there. That is the bug
    #2596 exists to fix, surviving on three pages, which is exactly what this
    test's location now pins. The onboarding kill switch beside it was
    centralised for the same reason and its comment says so.
    """
    from pathlib import Path

    shared = Path("app/web/templates/_app_scripts.html").read_text()
    assert "window._agBrandShort" in shared, (
        "_app_scripts.html no longer stamps window._agBrandShort — tour.js's brandShort() "
        "has no seam to read on a page that does not extend base_ds.html"
    )
    assert "instance_brand_short" in shared.split("window._agBrandShort", 1)[1][:200], (
        "window._agBrandShort is not fed from instance_brand_short"
    )
    # Both bases must pull the partial in, or "every page" is not true.
    for base in ("base.html", "base_ds.html"):
        assert "_app_scripts.html" in Path(f"app/web/templates/{base}").read_text(), (
            f"{base} no longer includes _app_scripts.html — pages built on it lose the brand stamp"
        )
