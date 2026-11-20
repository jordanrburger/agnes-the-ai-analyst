"""Contract: the optional legacy-domain redirect block in the main Caddyfile.

`DOMAIN_ALIAS` lets a deployment keep answering on the hostname it is
migrating away from — Caddy serves that name and 301s onto `DOMAIN` — so a
domain cutover doesn't break old bookmarks, `agnes` CLI configs, and MCP
connector URLs with a TLS handshake failure.

Two properties are easy to break by a well-meaning edit and fatal in
production, hence text assertions here (no Caddy binary needed):

1. The default address must stay NON-PUBLIC. Any resolvable default would make
   every Agnes deployment attempt an ACME issuance for someone else's name on
   each start.
2. The block must not inherit the primary site's cert-FILE default. A missing
   `/certs/fullchain.pem` is fatal at startup, so a cert-file fallback on a
   block nobody configured would take the primary site down with it.

The alias no longer redirects *everything*: the MCP connector/discovery/token
surface is proxied straight to the app (`@mcp` below) because a cross-host
redirect silently drops `Authorization` and some MCP SDKs refuse to follow a
cross-origin redirect at all. Only the OAuth *browser* leg (`/authorize`)
still 308s to the canonical host. The tests below cover that split; braces
inside any new comment must stay balanced — `_alias_block()` counts them too.
"""

from __future__ import annotations

import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_CADDYFILE = _ROOT / "Caddyfile"


def _alias_block(text: str) -> str:
    """Return the body of the `{$DOMAIN_ALIAS:...} { ... }` site block."""
    m = re.search(r"^\{\$DOMAIN_ALIAS:[^}]*\}\s*\{", text, re.MULTILINE)
    assert m, "expected a `{$DOMAIN_ALIAS:<default>} {` site block in the Caddyfile"
    depth = 1
    i = m.end()
    while i < len(text) and depth:
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
        i += 1
    return text[m.start() : i]


def _brace_slice(text: str, start: int) -> str:
    """Return text[start:end] spanning the `{...}` block whose `{` is the
    first one at or after `start` — same counting rule as `_alias_block`."""
    i = text.index("{", start)
    depth = 1
    j = i + 1
    while j < len(text) and depth:
        if text[j] == "{":
            depth += 1
        elif text[j] == "}":
            depth -= 1
        j += 1
    return text[start:j]


def test_alias_block_redirects_to_the_primary_domain():
    block = _alias_block(_CADDYFILE.read_text())
    assert "redir https://{$DOMAIN:localhost}{uri} 308" in block, (
        "the DOMAIN_ALIAS block must 301 onto {$DOMAIN} carrying {uri} (path + query) through unchanged"
    )


def test_only_browser_navigation_gets_the_notice_page():
    """The notice page is for people; machine clients must get the 301.

    Verified live: `Accept: text/html` GET → 200 HTML, default-Accept GET →
    301, and `POST` with `Accept: text/html` → 301 (so a state-changing call
    is never swallowed by an HTML page).
    """
    block = _alias_block(_CADDYFILE.read_text())
    matcher = re.search(r"@browser\s*\{(.*?)\}", block, re.DOTALL)
    assert matcher, "expected an @browser matcher scoping the notice page"
    body = matcher.group(1)
    assert re.search(r"^\s*method GET HEAD\s*$", body, re.MULTILINE), (
        "the notice page must be scoped to GET/HEAD — a POST answered with "
        "HTML instead of a redirect silently drops the request"
    )
    assert "header Accept *text/html*" in body, (
        "the split between the notice page and the 301 must key on Accept: "
        "text/html — browsers send it on navigation, API clients do not"
    )
    assert "handle @browser" in block and re.search(r"handle\s*\{", block), (
        "expected both branches: `handle @browser` (notice) and a bare `handle` (301 fallback for everything else)"
    )


def test_notice_page_has_no_css_braces_and_never_reflects_the_uri():
    """Two separate constraints on the `respond` body.

    `respond` substitutes placeholders, so a CSS rule's braces would read as
    placeholder syntax — every style must be inline.

    And `{uri}` must NOT appear: Go leaves the query string raw in
    `RequestURI()`, so reflecting it into an `href=`/`content=` attribute lets
    `?x="><…>` inject markup into a response served by the LEGACY hostname —
    an origin browsers still hold cookies for during the migration. The deep
    link is not worth a reflected-XSS vector there; the non-browser branch
    still carries `{uri}`, but in a Location header, where it cannot become
    markup (Devin Review on #1182).
    """
    block = _alias_block(_CADDYFILE.read_text())
    respond = block[block.find("respond <<HTML") :]
    assert "<style" not in respond, (
        "no <style> block in the notice page — Caddy substitutes placeholders "
        "in a respond body and CSS braces read as placeholder syntax; use "
        "inline style attributes"
    )
    html_end = respond.find("HTML 200")
    body = respond[:html_end] if html_end > 0 else respond
    assert "{uri}" not in body, (
        "the notice page reflects the request URI into HTML — the raw query "
        "string makes that a markup-injection vector on the legacy origin"
    )


def test_alias_default_is_not_a_public_hostname():
    text = _CADDYFILE.read_text()
    m = re.search(r"^\{\$DOMAIN_ALIAS:([^}]*)\}", text, re.MULTILINE)
    assert m, "expected `{$DOMAIN_ALIAS:<default>}` as the alias site address"
    default = m.group(1)
    host = default.rsplit(":", 1)[0] if ":" in default else default
    assert host in ("localhost", "127.0.0.1", "[::1]"), (
        f"DOMAIN_ALIAS default {default!r} must be a non-public address — a "
        "resolvable default makes every deployment attempt an ACME issuance "
        "for it on startup"
    )


def test_alias_block_has_no_explicit_tls_directive():
    """Verified live against caddy:2-alpine, both ways.

    An explicit `tls <email>` pins an ACME issuer for the site and overrides
    Caddy's per-name issuer choice, so the inert localhost default loops on
    "subject 'localhost' does not qualify for a public certificate" every 60 s
    — on every deployment that never set DOMAIN_ALIAS. Left implicit, the same
    run logs "certificate obtained successfully, issuer: local".
    """
    block = _alias_block(_CADDYFILE.read_text())
    # Comments in this block exist precisely to explain the absence — assert
    # against the directives only.
    directives = "\n".join(ln for ln in block.splitlines() if not ln.strip().startswith("#"))
    assert "CADDY_TLS" not in directives, (
        "the DOMAIN_ALIAS block must NOT carry a tls directive — inheriting "
        "{$CADDY_TLS} makes every alias-less deployment retry a public "
        "certificate for the localhost default once a minute, forever"
    )
    assert not re.search(r"^\s*tls\s", directives, re.MULTILINE), (
        "no explicit `tls` directive in the DOMAIN_ALIAS block — automatic "
        "HTTPS must pick the issuer per name (internal for the localhost "
        "default, public ACME for a real alias hostname)"
    )


def test_compose_defaults_domain_alias_so_an_empty_value_is_inert():
    """An operator retiring the alias by blanking the line must not break Caddy.

    This test previously asserted the OPPOSITE — a bare `- DOMAIN_ALIAS`
    passthrough — on the reasoning that any default would substitute an empty
    address. That confused two different substitution rules. Caddy's
    `{$VAR:default}` applies only when the variable is UNSET, so `DOMAIN_ALIAS=`
    in `.env` did reach Caddy as an empty site address and failed config
    parsing, taking the PRIMARY site down with it. Compose's `${VAR:-default}`
    (colon-dash) treats empty and unset alike, so spelling the default here
    closes that hole rather than documenting it (Devin Review on #1182).

    Verified against `docker compose config`: unset and empty both render
    `127.0.0.1:8081`; a real hostname passes through unchanged.
    """
    text = (_ROOT / "docker-compose.yml").read_text()
    assert re.search(r"^\s*- DOMAIN_ALIAS=\$\{DOMAIN_ALIAS:-[^}]+\}$", text, re.MULTILINE), (
        "docker-compose.yml's caddy service must default DOMAIN_ALIAS with "
        "Compose's `:-` form, so an empty-but-set value resolves to the same "
        "inert address as an absent one"
    )
    assert not re.search(r"^\s*- DOMAIN_ALIAS$", text, re.MULTILINE), (
        "the bare passthrough is the footgun this replaced — an empty value reached Caddy as an empty site address"
    )


def test_compose_hands_domain_alias_to_the_app_service_too():
    """Caddy and the app must read ONE source for the alias.

    Compose interpolation accepts the shell or `--env-file` as well as `.env`,
    so `DOMAIN_ALIAS=old.example.com docker compose up` reaches the caddy
    service's `${DOMAIN_ALIAS:-…}` but not a service that only has
    `env_file: .env`. Caddy would then proxy the MCP surface from the old host
    while the app kept advertising the canonical `resource` — the exact
    connector failure the passthrough exists to remove. The app service
    therefore carries the same interpolated value explicitly; empty resolves
    to "no alias" there, like unset.
    """
    import yaml

    compose = yaml.safe_load((_ROOT / "docker-compose.yml").read_text())
    app_env = compose["services"]["app"]["environment"]
    assert any(isinstance(entry, str) and entry.startswith("DOMAIN_ALIAS=${DOMAIN_ALIAS:-") for entry in app_env), (
        "the app service must receive the interpolated DOMAIN_ALIAS, not rely on env_file alone"
    )


def test_startup_script_omits_the_env_line_when_unset():
    """The module must not write `DOMAIN_ALIAS=` for a VM without an alias."""
    tpl = (_ROOT / "infra" / "modules" / "customer-instance" / "startup-script.sh.tpl").read_text()
    assert 'DOMAIN_ALIAS_LINE=""' in tpl and 'if [ -n "$DOMAIN_ALIAS" ]; then' in tpl, (
        "startup-script.sh.tpl must guard the DOMAIN_ALIAS .env line on a "
        "non-empty value — Caddy's `{$DOMAIN_ALIAS:default}` fallback applies "
        "only when the variable is UNSET"
    )
    assert "$DOMAIN_ALIAS_LINE" in tpl, "the guarded line must reach the .env heredoc"


def test_the_redirect_preserves_method_and_body():
    """A 301 on a POST is re-issued by clients as a GET with the body dropped.
    This feature exists to keep `agnes push` and MCP JSON-RPC — both POSTs —
    working through a domain cutover, so a 301 would break exactly what it
    promises to carry. 308 is equally permanent and preserves both
    (Devin Review on #1182)."""
    from pathlib import Path

    caddy = Path("Caddyfile").read_text(encoding="utf-8")
    assert "{uri} 308" in caddy, "the alias redirect must be 308, not 301/permanent"
    assert "{uri} permanent" not in caddy, "301 drops POST bodies"


def test_the_alias_cannot_be_set_equal_to_the_domain():
    """Two site blocks with the same address make Caddy refuse to parse its
    config, which takes the PRIMARY site down on the next reload — so this is
    rejected at plan time, and again in the startup script for a value that
    reached the instance another way."""
    from pathlib import Path

    tf = Path("infra/modules/customer-instance/variables.tf").read_text(encoding="utf-8")
    assert tf.count("domain_alias must differ from") >= 1
    # both carriers of the field are covered
    assert "var.prod_instance.domain_alias" in tf
    assert "for i in var.dev_instances" in tf

    sh = Path("infra/modules/customer-instance/startup-script.sh.tpl").read_text(encoding="utf-8")
    assert '[ "$DOMAIN_ALIAS" != "$DOMAIN" ]' in sh, "startup script writes the line without checking"


# --- MCP connector passthrough -------------------------------------------
#
# A cross-host redirect silently drops `Authorization` (Fetch standard,
# whatwg/fetch#1544) and some MCP SDKs no longer follow a cross-origin
# redirect at all, so the 308 that works for every other API call would just
# break MCP connectors configured with the old hostname. The MCP connector,
# discovery and token surface is therefore proxied straight to the app; only
# the OAuth *browser* leg (`/authorize` — login, session cookie, consent form)
# still 308s to the canonical host.

_EXPECTED_MCP_PATHS = [
    "/api/mcp/http",
    "/api/mcp/http/*",
    "/api/mcp/sse",
    "/api/mcp/messages/*",
    "/.well-known/oauth-authorization-server",
    "/.well-known/oauth-authorization-server/*",
    "/.well-known/oauth-protected-resource",
    "/.well-known/oauth-protected-resource/*",
    "/.well-known/openid-configuration",
    "/.well-known/openid-configuration/*",
]


def _mcp_matcher_body(block: str) -> str:
    m = re.search(r"@mcp\s*\{(.*?)\}", block, re.DOTALL)
    assert m, "expected an @mcp matcher in the DOMAIN_ALIAS block"
    return m.group(1)


def test_mcp_matcher_lists_exactly_the_connector_and_discovery_paths():
    block = _alias_block(_CADDYFILE.read_text())
    body = _mcp_matcher_body(block)
    path_line = re.search(r"^\s*path\s+(.+)$", body, re.MULTILINE)
    assert path_line, "expected a `path ...` line inside the @mcp matcher"
    paths = path_line.group(1).split()
    assert sorted(paths) == sorted(_EXPECTED_MCP_PATHS), (
        f"@mcp must match exactly the connector/discovery/token surface, got {paths!r}"
    )
    for forbidden in ("/metrics", "/api/mcp/oauth", "/login", "/auth"):
        assert forbidden not in paths, (
            f"@mcp must not include {forbidden!r} — only the connector, "
            "discovery and token surface is proxied; everything else keeps "
            "the notice page / 308 behavior"
        )


def test_handle_mcp_redirects_the_authorize_leg_and_proxies_the_rest():
    block = _alias_block(_CADDYFILE.read_text())
    start = block.index("handle @mcp {")
    handle_mcp = _brace_slice(block, start)
    assert "@authorize path /api/mcp/http/authorize" in handle_mcp, (
        "the OAuth browser leg (login, session cookie, consent form) must stay scoped to the canonical host"
    )
    assert "redir @authorize https://{$DOMAIN:localhost}{uri} 308" in handle_mcp, (
        "the authorize leg must 308 to DOMAIN, carrying the query string ({uri}) through unchanged"
    )
    assert "reverse_proxy {$AGNES_API_UPSTREAM:app:8000}" in handle_mcp
    for line in (
        "header_up X-Forwarded-Proto https",
        "header_up X-Forwarded-Host {host}",
        "header_up X-Forwarded-For {remote_host}",
        "flush_interval -1",
        "lb_try_duration 5s",
    ):
        assert line in handle_mcp, f"handle @mcp's reverse_proxy must carry {line!r}, same as the primary proxy"


def test_mcp_handler_is_ordered_before_browser_and_the_catch_all():
    """Caddy keeps written order for same-named directives with non-path
    matchers, and a matcher-less `handle` always sorts last — so `@mcp` must
    be written first or an MCP request opened in a browser (Accept:
    text/html) would be swallowed by the notice page instead of reaching the
    app."""
    block = _alias_block(_CADDYFILE.read_text())
    idx_mcp = block.index("handle @mcp {")
    idx_browser = block.index("handle @browser {")
    idx_bare = block.index("handle {")
    assert idx_mcp < idx_browser < idx_bare, (
        "expected written order handle @mcp, then handle @browser, then the bare catch-all handle"
    )


def test_alias_proxies_only_the_mcp_and_otlp_surfaces():
    block = _alias_block(_CADDYFILE.read_text())
    # Directive lines only — a comment is free to mention `reverse_proxy` by
    # name (e.g. explaining directive-ordering within the subroute) without
    # that counting as a second proxy.
    directives = "\n".join(ln for ln in block.splitlines() if not ln.strip().startswith("#"))
    outside = directives
    for name in ("@mcp", "@otlp"):
        handled = _brace_slice(directives, directives.index(f"handle {name} {{"))
        assert "reverse_proxy {$AGNES_API_UPSTREAM:app:8000}" in handled
        outside = outside.replace(handled, "")
    assert "reverse_proxy" not in outside, (
        "the alias block must proxy only the MCP and OTLP surfaces, whose clients "
        "cannot follow a redirect; another reverse_proxy would widen what's served instead of redirected"
    )
    assert "@otlp path /api/otlp/*" in directives
    mcp_handle = _brace_slice(directives, directives.index("handle @mcp {"))
    assert "@mcp_sse path /api/mcp/sse /api/mcp/messages/*\n" in mcp_handle
    sse_proxy = next(ln.strip() for ln in mcp_handle.splitlines() if "reverse_proxy @mcp_sse " in ln)
    assert sse_proxy == "reverse_proxy @mcp_sse {$AGNES_GATEWAY_UPSTREAM:app:8000} {"
    assert mcp_handle.index("reverse_proxy @mcp_sse ") < mcp_handle.index("reverse_proxy {$AGNES_API_UPSTREAM:app:8000}")


def test_alias_block_has_its_own_security_header_stanza():
    block = _alias_block(_CADDYFILE.read_text())
    m = re.search(r"^\t*header\s*\{(.*?)^\t*\}", block, re.DOTALL | re.MULTILINE)
    assert m, "expected a `header { ... }` stanza — headers are site-scoped, like `log`"
    body = m.group(1)
    for expected in (
        "Strict-Transport-Security",
        'X-Frame-Options "DENY"',
        'X-Content-Type-Options "nosniff"',
        "Referrer-Policy",
        "-Server",
    ):
        assert expected in body, f"the alias's security header stanza must carry {expected!r}, same as the primary site"
