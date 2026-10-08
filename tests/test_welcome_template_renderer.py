"""Unit tests for the agent-setup-prompt renderer."""

import random
import re
import time

import pytest

from src.repositories.welcome_template import WelcomeTemplateRepository
from src.welcome_template import (
    _sanitize_banner_html,
    build_context,
    compute_default_agent_prompt,
    render_agent_prompt_banner,
)
from tests._system_db import migrated_system_db


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    db_path = tmp_path / "system.duckdb"
    c = migrated_system_db(str(db_path))
    yield c
    c.close()


def _user(email="alice@example.com"):
    return {
        "id": "u1",
        "email": email,
        "name": "Alice",
        "is_admin": False,
        "groups": ["Everyone"],
    }


# ---------------------------------------------------------------------------
# Default (no override) → live setup script, not empty string
# ---------------------------------------------------------------------------


def test_returns_default_script_when_no_override(conn):
    """When no override is set, render_agent_prompt_banner returns the live
    thin setup prompt (not an empty string). Every caller — admin or
    non-admin — sees the same four steps: the prompt has no per-caller
    branch left, because `agnes onboard` resolves plugins and connectors at
    run time off the live manifest.
    """
    out = render_agent_prompt_banner(conn, user=_user(), server_url="https://example.com")
    # Must be non-empty — the default IS the setup prompt
    assert out != ""
    # Thin layout: `agnes onboard` is the one orchestration call.
    assert "agnes onboard" in out
    # Superseded verbs are gone — `agnes onboard` subsumes them.
    assert "agnes init" not in out
    assert "agnes auth import-token" not in out
    assert "agnes auth whoami" not in out
    # No legacy verb anywhere in the rendered default
    assert "da analyst setup" not in out
    assert "da sync" not in out


def test_compute_default_returns_setup_script(conn):
    """compute_default_agent_prompt returns a non-empty string with the
    thin setup-prompt markers, including the {server_url} placeholder and
    the `agnes onboard` line.
    """
    out = compute_default_agent_prompt(conn, user=_user(), server_url="https://example.com")
    assert out != ""
    # {server_url} placeholder must survive (not replaced by Jinja2)
    assert "{server_url}" in out
    # Thin layout: install + onboard are always present.
    assert "agnes onboard" in out
    assert "uv tool install" in out
    # Superseded verbs replaced by `agnes onboard`.
    assert "agnes init" not in out
    assert "agnes auth import-token" not in out
    assert "agnes auth whoami" not in out
    # No legacy verb anywhere in the rendered default
    assert "da analyst setup" not in out


def test_compute_default_server_url_placeholder_survives(conn):
    """{server_url} is a single-brace JS placeholder. compute_default_agent_prompt
    must NOT replace it — it stays literal. The access token is delivered
    out-of-band (never a placeholder in the prompt body — see
    app/web/setup_instructions.py's module docstring), so `{token}` must
    never appear."""
    out = compute_default_agent_prompt(conn, user=_user(), server_url="https://example.com")
    assert "{server_url}" in out
    assert "{token}" not in out


def test_returns_empty_for_none_user_with_no_override(conn):
    """Anonymous visitor with no override → still returns the default script."""
    out = render_agent_prompt_banner(conn, user=None, server_url="https://example.com")
    # No override → default (non-empty bash script)
    assert out != ""


# ---------------------------------------------------------------------------
# Override renders correctly
# ---------------------------------------------------------------------------


def test_renders_override(conn):
    WelcomeTemplateRepository(conn).set(
        "<p>Welcome to {{ instance.name }}!</p>",
        updated_by="admin@example.com",
    )
    out = render_agent_prompt_banner(conn, user=_user(), server_url="https://example.com")
    assert "<p>Welcome to" in out
    # instance.name comes from instance_config — any non-empty string is fine
    assert "!" in out


def test_renders_user_placeholder(conn):
    WelcomeTemplateRepository(conn).set(
        "<p>Hello {{ user.email }}</p>",
        updated_by="admin@example.com",
    )
    out = render_agent_prompt_banner(conn, user=_user("bob@example.com"), server_url="https://example.com")
    assert "bob@example.com" in out


def test_renders_server_placeholder(conn):
    WelcomeTemplateRepository(conn).set(
        "<p>Server: {{ server.url }}</p>",
        updated_by="admin@example.com",
    )
    out = render_agent_prompt_banner(conn, user=_user(), server_url="https://myserver.example.com")
    assert "https://myserver.example.com" in out


# ---------------------------------------------------------------------------
# Anonymous user (user=None)
# ---------------------------------------------------------------------------


def test_renders_with_anonymous_user(conn):
    WelcomeTemplateRepository(conn).set(
        "{% if user %}<p>Hi {{ user.email }}</p>{% else %}<p>Please sign in.</p>{% endif %}",
        updated_by="admin@example.com",
    )
    out = render_agent_prompt_banner(conn, user=None, server_url="https://example.com")
    assert "Please sign in." in out
    assert "Hi" not in out


# ---------------------------------------------------------------------------
# Build context shape
# ---------------------------------------------------------------------------


def test_context_exposes_documented_keys():
    ctx = build_context(user=_user(), server_url="https://example.com")
    for key in ("instance", "server", "user", "now", "today"):
        assert key in ctx, f"missing context key: {key}"
    assert "tables" not in ctx
    assert "metrics" not in ctx
    assert "marketplaces" not in ctx
    assert "sync_interval" not in ctx
    assert "data_source" not in ctx


def test_context_user_none():
    ctx = build_context(user=None, server_url="https://example.com")
    assert ctx["user"] is None


def test_context_instance_keys():
    ctx = build_context(user=_user(), server_url="https://example.com")
    assert "name" in ctx["instance"]
    assert "subtitle" in ctx["instance"]


def test_context_server_keys():
    ctx = build_context(user=_user(), server_url="https://example.com")
    assert ctx["server"]["url"] == "https://example.com"
    assert ctx["server"]["hostname"] == "example.com"


# ---------------------------------------------------------------------------
# HTML sanitization
# ---------------------------------------------------------------------------


def test_sanitize_strips_script_tag():
    html = '<p>Hello</p><script>alert("xss")</script>'
    result = _sanitize_banner_html(html)
    assert "<script>" not in result
    assert "alert" not in result
    assert "<p>Hello</p>" in result


def test_sanitize_strips_script_with_attributes():
    html = '<script type="text/javascript">evil()</script><p>ok</p>'
    result = _sanitize_banner_html(html)
    assert "evil" not in result
    assert "<p>ok</p>" in result


def test_sanitize_strips_iframe():
    html = '<p>text</p><iframe src="https://evil.example.com"></iframe>'
    result = _sanitize_banner_html(html)
    assert "<iframe" not in result
    assert "<p>text</p>" in result


def test_sanitize_strips_event_handlers():
    html = '<button onclick="evil()">Click me</button>'
    result = _sanitize_banner_html(html)
    assert "onclick" not in result
    assert "evil" not in result
    assert "Click me" in result


def test_sanitize_strips_onload_on_img():
    html = '<img src="x" onload="steal()" alt="test">'
    result = _sanitize_banner_html(html)
    assert "onload" not in result
    assert "steal" not in result


def test_sanitize_strips_javascript_uri():
    html = '<a href="javascript:alert(1)">click</a>'
    result = _sanitize_banner_html(html)
    assert "javascript:" not in result


def test_sanitize_allows_safe_html():
    html = "<p>VPN required. Contact <a href='https://support.example.com'>support</a>.</p>"
    result = _sanitize_banner_html(html)
    assert "<p>" in result
    assert "<a href" in result
    assert "support" in result


# ---------------------------------------------------------------------------
# _sanitize_banner_html is linear (ReDoS hardening)
# ---------------------------------------------------------------------------
#
# `_RE_SCRIPT` (`<script[\s\S]*?</script>`), `_RE_IFRAME`
# (`<iframe[\s\S]*?(?:</iframe>|/>)`), and the old `_RE_ON_EVENT`
# (`\s+on\w+\s*=\s*...`) all went quadratic on ordinary content: every
# occurrence of an opener/leading-whitespace-run triggers a fresh backtrack
# to the end of the document (or, for `_RE_ON_EVENT`, to the run's own end)
# before the whole match attempt fails, and `.sub()` retries at the next
# occurrence -- or, for a whitespace run, at every position WITHIN it,
# before moving on. `render_agent_prompt_banner` runs this on EVERY
# anonymous `GET /setup` request (`Depends(get_optional_user)`) whenever an
# admin has saved an "install prompt" override, and that override's only
# validation is a 200,000-character length cap (`app/api/prompts.py`
# `ContentField`) -- no shape check. `re` holds the GIL for the whole match,
# so a worker thread does not help.
#
# `_RE_ON_EVENT`'s replacement, `_strip_on_event_attrs`, was reached only
# after an earlier "measured safe, left as a regex" call on this same
# pattern turned out to be wrong: that measurement tested `\w+` (many "on"
# occurrences with no whitespace) but never the pattern's OWN leading `\s+`
# on a run of whitespace that never leads to "on" at all -- the identical
# shape, just one token earlier in the pattern.
#
# `_RE_JS_URI` was measured (many separate hostile units, up to the
# 200,000-char cap) and stays in the millisecond range: every `\s*`/`\s+` in
# it sits directly next to a required literal on both sides, the same
# bounded shape as the closer patterns in selectors.py/designs.py. Left as
# a regex.

_N = 200_000  # a repetition COUNT, not a character count -- most of the
# hostile strings below repeat a multi-character token this many times, so
# the actual payload is several times the system's 200,000-character
# override-length cap (`app/api/prompts.py` `ContentField`); proving
# linearity at a larger size than the cap is a strictly stronger check, not
# a weaker one.


class TestSanitizeBannerHtmlIsLinear:
    def test_many_unclosed_script_tags_stay_linear(self):
        started = time.monotonic()
        result = _sanitize_banner_html("<script " * _N)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == "<script " * _N

    def test_many_unclosed_iframe_tags_stay_linear(self):
        started = time.monotonic()
        result = _sanitize_banner_html("<iframe " * _N)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == "<iframe " * _N

    def test_a_real_script_tag_after_many_unclosed_ones_is_still_caught_and_stays_linear(self):
        # The first unclosed "<script " has no tag-nesting awareness, so its
        # own (lazy, DOTALL) body extends all the way to the ONE real
        # "</script>" at the very end, swallowing the real tag along with
        # everything before it -- same as the old regex, confirmed at small
        # scale. Not a design endorsement, just the behaviour to preserve.
        started = time.monotonic()
        result = _sanitize_banner_html("<script " * _N + "<script>evil()</script>tail")
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == "tail"

    def test_a_long_run_of_whitespace_with_no_on_event_anywhere_stays_linear(self):
        # `\s+on\w+...`'s OWN leading `\s+`, not just the `\w+` after "on":
        # a long run of whitespace that never leads to "on" makes `.search()`
        # retry the backtrack at every starting position within the run
        # before giving up on each one -- quadratic, independent of `\w+`.
        started = time.monotonic()
        result = _sanitize_banner_html(" " * _N)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == " " * _N

    def test_a_real_event_handler_after_a_long_run_of_whitespace_is_still_caught_and_stays_linear(self):
        # The N leading spaces and the pattern's own leading space are ONE
        # continuous run, so `\s+` (greedy) consumes all of it in a single
        # match together with "onclick=x" -- confirmed at small scale.
        started = time.monotonic()
        result = _sanitize_banner_html(" " * _N + " onclick=x tail")
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"{elapsed:.1f}s"
        assert result == " tail"


# ---------------------------------------------------------------------------
# The replacement sanitizes exactly as the old regexes did
# ---------------------------------------------------------------------------

_OLD_RE_SCRIPT = re.compile(r"<script[\s\S]*?</script>", re.IGNORECASE)
_OLD_RE_IFRAME = re.compile(r"<iframe[\s\S]*?(?:</iframe>|/>)", re.IGNORECASE)
_OLD_RE_ON_EVENT = re.compile(r"\s+on\w+\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s>]+)", re.IGNORECASE)
_OLD_RE_JS_URI = re.compile(r"""(?:href|src|action)\s*=\s*(?:"|')(javascript:|data:)""", re.IGNORECASE)


def _old_sanitize_banner_html(html: str) -> str:
    html = _OLD_RE_SCRIPT.sub("", html)
    html = _OLD_RE_IFRAME.sub("", html)
    html = _OLD_RE_ON_EVENT.sub("", html)
    html = _OLD_RE_JS_URI.sub(lambda m: m.group(0).replace(m.group(1), "#"), html)
    return html


_SANITIZE_EDGE_CASES = [
    "",
    "<script></script>",
    "<script>x</script>",
    "<script>x</SCRIPT>",
    "<SCRIPT>x</script>",
    "<script type='text/javascript'>x</script>",
    "<script",
    "<script>",
    "<script>x",
    "</script>",
    "<scriptx>x</scriptx>",
    "<script>a</script>b<script>c</script>",
    "<iframe></iframe>",
    "<iframe src='x'></iframe>",
    "<iframe src='x'/>",
    "<iframe src='x' />",
    "<iframe src='x'>",
    "<iframe",
    "<iframe>",
    "<iframe>x",
    "</iframe>",
    "<iframe><iframe></iframe></iframe>",
    "<iframe/><script>x</script>",
    "<script><iframe></iframe></script>",
    "<iframe><script>x</script></iframe>",
    # Crossed/overlapping tags (not valid HTML, but valid as flat text): the
    # stripping order genuinely changes the result, since each pass's
    # closer search does not know it is "inside" the other tag. Locks in
    # script-then-iframe, the order both the old code and this fix use.
    "<script><iframe></script></iframe>",
    "<iframe><script></iframe></script>",
    '<button onclick="evil()">Click</button>',
    "<img onload=steal() alt=x>",
    '<a href="javascript:alert(1)">x</a>',
    "<a href='data:text/html,x'>x</a>",
    "<p>ordinary safe html</p>",
    "no tags at all",
]


class TestSanitizeBannerHtmlMatchesTheOldRegexes:
    """Removing the unbounded `[\\s\\S]*?` bodies was a change of algorithm,
    not of behaviour, so the OLD patterns are the oracle: the edge cases
    above, plus 10,000 mostly-well-formed documents (real script/iframe/
    event-handler/URI shapes, sometimes left unclosed or corrupted) and
    4,000 pure-soup ones."""

    def test_sanitize_matches_the_old_regexes(self):
        rng = random.Random(60117)
        structured = [_sanitize_candidate(rng) for _ in range(10_000)]
        soup_alphabet = ["<", ">", "script", "iframe", "on", "href", "=", "'", '"', " ", "/", "click", "x"]
        soup = ["".join(rng.choice(soup_alphabet) for _ in range(rng.randint(0, 25))) for _ in range(4_000)]

        changed = 0
        for html in _SANITIZE_EDGE_CASES + structured + soup:
            expected = _old_sanitize_banner_html(html)
            changed += expected != html
            assert _sanitize_banner_html(html) == expected, repr(html)
        assert changed > 500, "the generator stopped producing sanitizable html; the comparison proves little"


def _sanitize_candidate(rng: random.Random) -> str:
    """A mix of script/iframe/event-handler/js-uri shapes, sometimes
    well-formed, sometimes unclosed or corrupted, sometimes nested."""
    kind = rng.choice(["script", "iframe", "on_event", "js_uri", "plain"])
    if kind == "script":
        content = "".join(rng.choice(["a", "<iframe>", "</iframe>", " "]) for _ in range(rng.randint(0, 4)))
        closer = "</script>" if rng.random() < 0.8 else rng.choice(["", "</scriptx>"])
        return f"<script{rng.choice(['', ' type=x'])}>{content}{closer}"
    if kind == "iframe":
        content = "".join(rng.choice(["a", "<script>", "</script>", " "]) for _ in range(rng.randint(0, 4)))
        closer = rng.choice(["</iframe>", "/>", " />", "", "</iframex>"])
        return f"<iframe{rng.choice(['', ' src=x'])}>{content}{closer}"
    if kind == "on_event":
        pad = rng.choice([" ", "  ", "\t"])
        word = rng.choice(["click", "load", "error", ""])
        val = rng.choice(['"x"', "'x'", "x", ""])
        eq = "=" if rng.random() < 0.7 else ""
        return f"<a{pad}on{word}{pad}{eq}{pad}{val}>"
    if kind == "js_uri":
        attr = rng.choice(["href", "src", "action"])
        scheme = rng.choice(["javascript:", "data:", "https:", ""])
        quote = rng.choice(['"', "'"])
        return f"<a {attr}={quote}{scheme}x{quote}>"
    return "".join(rng.choice(["a", "b", " ", "<p>", "</p>"]) for _ in range(rng.randint(0, 6)))


# ---------------------------------------------------------------------------
# Render failure → empty string (not exception)
# ---------------------------------------------------------------------------


def test_render_failure_falls_back_to_default_not_exception(conn):
    # StrictUndefined: referencing an unknown variable raises at render time.
    WelcomeTemplateRepository(conn).set("{{ does_not_exist }}", updated_by="admin@example.com")
    out = render_agent_prompt_banner(conn, user=_user(), server_url="https://example.com")
    # Must not raise — falls back to the live default script (non-empty)
    assert out != ""
    # Thin layout: `agnes onboard` is the bootstrap step regardless of role.
    assert "agnes onboard" in out
    assert "uv tool install" in out


def test_sanitize_applied_after_render(conn):
    """A template that produces <script> output is sanitized before return."""
    WelcomeTemplateRepository(conn).set(
        "<script>evil()</script><p>safe content</p>",
        updated_by="admin@example.com",
    )
    out = render_agent_prompt_banner(conn, user=_user(), server_url="https://example.com")
    assert "<script>" not in out
    assert "evil" not in out
    assert "<p>safe content</p>" in out


def test_a_stored_override_with_the_retired_token_placeholder_is_ignored(conn, caplog):
    """The save-time guards only inspect NEW writes. An override saved before
    the PAT handoff moved to `--token-file` still carries `{token}`, and Jinja2
    leaves a single-brace token alone — so it would render literally and the
    user would save the string `{token}` as their credential. Stored content is
    never re-validated, so the render seam is where this has to be caught
    (Devin Review on #1139).
    """
    WelcomeTemplateRepository(conn).set(
        "mkdir -p ~/.agnes && cat > ~/.agnes/token <<'AGNES_PAT'\n{token}\nAGNES_PAT\n",
        updated_by="admin@example.com",
    )

    out = render_agent_prompt_banner(conn, user=_user(), server_url="https://example.com")

    assert "{token}" not in out, "served an override that writes a literal placeholder as the credential"
    # Fell back to the live default, which is the bash bootstrap script.
    assert "agnes" in out
    assert any("retired" in r.message.lower() or "retired" in str(r.msg).lower() for r in caplog.records), (
        "the operator gets no log line explaining why their override was ignored"
    )


def test_a_stored_override_with_a_bare_server_url_placeholder_still_resolves(conn):
    """The save-time guard (`_reject_bare_server_url_placeholder`) only
    inspects NEW writes — an override saved before that guard shipped, or
    authored by hand, can still carry the single-brace `{server_url}` the
    live default substitutes outside Jinja. Jinja2 only processes `{{ }}`,
    so left alone the reader would get the literal placeholder instead of a
    URL. Unlike the retired `{token}` placeholder this isn't unsafe to serve
    — it's just wrong — so the fix is to substitute it, not fall back to the
    default and discard the admin's content."""
    WelcomeTemplateRepository(conn).set(
        "Server: {server_url}\n",
        updated_by="admin@example.com",
    )

    out = render_agent_prompt_banner(conn, user=_user(), server_url="https://example.com")

    assert "{server_url}" not in out
    assert "Server: https://example.com" in out
