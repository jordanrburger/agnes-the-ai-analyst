"""Text-assertion contract for the root `Caddyfile`'s clickjacking header.

`app/middleware/security_headers.py` deliberately SKIPS its framing headers
for proxied Data App content (`_DATA_APP_PROXY_PATH_RE`, `^/apps/[^/]+/`):
a hosted app is user-authored content that legitimately relies on being
embedded, and the in-chat preview pane frames exactly that path.

That skip was inert in production. The primary site block set
`X-Frame-Options "DENY"` for the whole site, and Caddy's `header` SETS the
value — so the edge re-added what the app had left off on purpose, and the
preview iframe rendered "<host> refused to connect" on every deployment
behind this proxy. Two layers, opposite decisions, the stricter one winning
silently.

Same style as tests/test_caddyfile_metrics_deny.py: no Caddy binary or Docker
dependency, structural assertions so a future edit cannot silently re-broaden
the header or drop the exemption.
"""

from __future__ import annotations

import re
from pathlib import Path

_CADDYFILE = Path(__file__).resolve().parent.parent / "Caddyfile"
_MIDDLEWARE = Path(__file__).resolve().parent.parent / "app" / "middleware" / "security_headers.py"
_ALIAS_MARKER = "{$DOMAIN_ALIAS"


def _text() -> str:
    return _CADDYFILE.read_text()


def _primary_site_block(text: str) -> str:
    return text.split(_ALIAS_MARKER)[0]


def _alias_site_block(text: str) -> str:
    return text.split(_ALIAS_MARKER, 1)[1]


def test_primary_block_scopes_the_frame_header_to_a_matcher():
    """The header must be matcher-scoped, not set for the whole site."""
    primary = _primary_site_block(_text())

    assert "X-Frame-Options" in primary, "the primary site must still deny framing somewhere"
    for line in primary.splitlines():
        if "X-Frame-Options" not in line or line.lstrip().startswith("#"):
            continue
        assert "@" in line, (
            "X-Frame-Options must be attached to a named matcher that excludes proxied "
            f"Data App content; found an unscoped directive: {line.strip()!r}"
        )


def test_the_exemption_matches_the_middlewares_own_path_rule():
    """One rule, stated twice — so assert the two spellings agree.

    If the middleware's regex ever changes, this fails rather than letting the
    edge and the app drift back into disagreeing about which paths may be
    framed.
    """
    middleware_re = re.search(
        r"_DATA_APP_PROXY_PATH_RE\s*=\s*re\.compile\(r?[\"']([^\"']+)[\"']\)",
        _MIDDLEWARE.read_text(),
    )
    assert middleware_re, "could not find _DATA_APP_PROXY_PATH_RE in the middleware"
    pattern = middleware_re.group(1)

    primary = _primary_site_block(_text())
    assert f"path_regexp {pattern}" in primary, (
        f"the Caddy exemption must use the middleware's own pattern ({pattern!r}) so the "
        "edge and the app cannot disagree about which paths may be framed"
    )


def test_the_exemption_covers_app_content_but_not_the_agnes_owned_pages():
    """Three segments are app content; one and two are Agnes' own pages."""
    middleware_re = re.search(
        r"_DATA_APP_PROXY_PATH_RE\s*=\s*re\.compile\(r?[\"']([^\"']+)[\"']\)",
        _MIDDLEWARE.read_text(),
    )
    assert middleware_re
    rx = re.compile(middleware_re.group(1))

    assert rx.match("/apps/ceo-scorecard/"), "app content must be exempt"
    assert rx.match("/apps/ceo-scorecard/assets/main.js"), "app sub-resources must be exempt"
    assert not rx.match("/apps"), "the Agnes-owned list page keeps the header"
    assert not rx.match("/apps/ceo-scorecard"), "the Agnes-owned detail page keeps the header"


def test_the_alias_block_still_denies_framing_outright():
    """The legacy alias host serves a notice page, the MCP surface and a
    redirect — no Data App content — so it has nothing to exempt and must not
    acquire this loosening by copy-paste."""
    alias = _alias_site_block(_text())

    assert 'X-Frame-Options "DENY"' in alias
    assert "@not_data_app" not in alias, "the alias host serves no app content; it needs no exemption"
