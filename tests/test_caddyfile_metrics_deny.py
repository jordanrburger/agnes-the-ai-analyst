"""Text-assertion contract for the root `Caddyfile`'s `/metrics` deny rule.

`GET /metrics` (app/observability/metrics.py) is an unauthenticated,
internal-scrape-only surface — docs/observability.md: "Operators must not
expose this endpoint publicly." The mtier proxy (deploy/caddy/Caddyfile.mtier)
has denied it since wave 2D, but the single-VM TLS proxy — the root
`Caddyfile`, used by every `tls_mode=caddy` deployment — forwarded it to the
app along with everything else, publishing queue depth, worker-lane occupancy,
replica hostname:pid, and per-route latency histograms to the open internet.

Same test style as tests/test_caddyfile_mtier.py: no Caddy binary/Docker
dependency, lightweight structure assertions so a future edit can't silently
drop the deny rule.
"""

from __future__ import annotations

import re
from pathlib import Path

_CADDYFILE = Path(__file__).resolve().parent.parent / "Caddyfile"


def _text() -> str:
    return _CADDYFILE.read_text()


def _primary_site_block(text: str) -> str:
    """The first site block only — the deny must live in the primary block.

    The legacy DOMAIN_ALIAS block still 308-redirects most traffic to the
    primary domain, so a deny there would be dead config for those paths —
    but it also proxies a narrow MCP-connector surface (`@mcp`) straight to
    the app, which is why that passthrough carries its own `/metrics`
    exclusion, asserted separately below. Slicing before the marker keeps
    THIS test honest about where the primary-block rule sits.
    """
    marker = "{$DOMAIN_ALIAS"
    return text.split(marker)[0]


def _alias_text(text: str) -> str:
    """Text from the `{$DOMAIN_ALIAS` marker onward — the alias site block."""
    marker = "{$DOMAIN_ALIAS"
    parts = text.split(marker, 1)
    assert len(parts) == 2, "expected a DOMAIN_ALIAS site block"
    return marker + parts[1]


def test_metrics_denied_with_404_in_primary_site_block():
    block = _primary_site_block(_text())
    assert "@metrics path /metrics" in block
    assert "respond @metrics 404" in block


def test_health_probes_stay_reachable():
    # /healthz + /readyz leak only status and double as LB/uptime probes —
    # the deny must stay scoped to /metrics alone (mirrors Caddyfile.mtier).
    text = _text()
    assert "path /healthz" not in text
    assert "path /readyz" not in text


def test_app_reverse_proxy_untouched():
    block = _primary_site_block(_text())
    assert "reverse_proxy {$AGNES_API_UPSTREAM:app:8000}" in block


def test_metrics_not_reachable_via_alias_mcp_passthrough():
    """The alias's `@mcp` matcher proxies a connector/discovery/token surface
    straight to the app (docs/DEPLOYMENT.md's "Migrating to a new domain") —
    unlike the rest of the alias, which just 308s. `/metrics` staying out of
    that matcher is the alias-side half of the same deny this module tests
    for the primary block; the two must be verified independently since
    neither implies the other.
    """
    alias = _alias_text(_text())
    matcher = re.search(r"@mcp\s*\{(.*?)\}", alias, re.DOTALL)
    assert matcher, "expected an @mcp matcher in the DOMAIN_ALIAS block"
    assert "/metrics" not in matcher.group(1), (
        "the alias's @mcp passthrough must not include /metrics — that would "
        "expose the unauthenticated observability payload through the new "
        "reverse_proxy leg the same way the primary site's deny rule prevents"
    )
