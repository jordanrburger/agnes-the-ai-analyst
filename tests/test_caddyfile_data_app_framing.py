"""Clickjacking header vs. proxied Data App content, in the root `Caddyfile`.

`app/middleware/security_headers.py` deliberately SKIPS its framing headers for
proxied app content (`_DATA_APP_PROXY_PATH_RE`, `^/apps/[^/]+/`): a hosted app
is user-authored content that legitimately relies on being embedded, and the
in-chat preview pane frames exactly that path. The edge has to agree, or the
preview iframe renders "<host> refused to connect".

**Why the exemption is a REMOVAL and not a narrower set.** The obvious spelling

    @not_data_app not path_regexp ^/apps/[^/]+/
    header @not_data_app X-Frame-Options "DENY"

adapts, in this config, to a single UNMATCHED headers handler: Caddy folds the
matcher-scoped set into the site's `header` block and the exemption vanishes.
It survives in a minimal Caddyfile, which is what makes it a trap — `caddy
validate` passes, the file reads correctly, and production still sends the
header on every path. That shipped once. The text assertions below therefore
pin the removal form AND reject the trap; `test_adapted_config_*` (opt-in,
needs Docker) is the one that checks what Caddy actually BUILDS, which is the
only thing that would have caught it.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
_CADDYFILE = REPO / "Caddyfile"
_MIDDLEWARE = REPO / "app" / "middleware" / "security_headers.py"
_ALIAS_MARKER = "{$DOMAIN_ALIAS"
CADDY_IMAGE = "caddy:2-alpine"


def _text() -> str:
    return _CADDYFILE.read_text()


def _primary_site_block(text: str) -> str:
    return text.split(_ALIAS_MARKER)[0]


def _alias_site_block(text: str) -> str:
    return text.split(_ALIAS_MARKER, 1)[1]


def _directives_only(block: str) -> str:
    """The block with comment lines dropped — the trap detector below must not
    fire on the comment that documents the trap."""
    return "\n".join(ln for ln in block.splitlines() if not ln.lstrip().startswith("#"))


def _middleware_pattern() -> str:
    m = re.search(
        r"_DATA_APP_PROXY_PATH_RE\s*=\s*re\.compile\(r?[\"']([^\"']+)[\"']\)",
        _MIDDLEWARE.read_text(),
    )
    assert m, "could not find _DATA_APP_PROXY_PATH_RE in the middleware"
    return m.group(1)


# --------------------------------------------------------------------------
# Text contract — runs everywhere
# --------------------------------------------------------------------------


def test_primary_block_removes_the_header_for_app_content():
    primary = _primary_site_block(_text())
    pattern = _middleware_pattern()

    assert f"path_regexp {pattern}" in primary, (
        f"the exemption must use the middleware's own pattern ({pattern!r}) so the edge "
        "and the app cannot disagree about which paths may be framed"
    )
    assert "-X-Frame-Options" in primary, "the exemption must be expressed as a header REMOVAL"


def test_the_trap_spelling_is_not_reintroduced():
    """A matcher-scoped SET folds into the site's header block here."""
    primary = _directives_only(_primary_site_block(_text()))

    assert not re.search(r"header\s+@\S+\s+X-Frame-Options\s", primary), (
        "a matcher-scoped `header @name X-Frame-Options ...` adapts to an UNMATCHED "
        "handler in this config — the exemption disappears while validate still passes. "
        "Express it as `header @data_app -X-Frame-Options` instead."
    )


def test_the_exemption_covers_app_content_but_not_the_agnes_owned_pages():
    rx = re.compile(_middleware_pattern())

    assert rx.match("/apps/ceo-scorecard/"), "app content must be exempt"
    assert rx.match("/apps/ceo-scorecard/assets/main.js"), "app sub-resources must be exempt"
    assert not rx.match("/apps"), "the Agnes-owned list page keeps the header"
    assert not rx.match("/apps/ceo-scorecard"), "the Agnes-owned detail page keeps the header"


def test_the_alias_block_still_denies_framing_outright():
    """The legacy alias host serves a notice page, the MCP surface and a
    redirect — no Data App content — so it has nothing to exempt."""
    alias = _alias_site_block(_text())

    assert 'X-Frame-Options "DENY"' in alias
    assert "-X-Frame-Options" not in alias, "the alias host serves no app content; it needs no exemption"


# --------------------------------------------------------------------------
# What Caddy actually BUILDS — opt-in, needs Docker
#
#   AGNES_CADDY_VALIDATE=1 .venv/bin/pytest tests/test_caddyfile_data_app_framing.py -m docker -q
#
# Same gate as tests/test_caddyfile_apps_subdomain_docker.py: excluded from CI
# and the default local suite by pytest.ini's addopts.
# --------------------------------------------------------------------------

_needs_caddy = pytest.mark.skipif(
    not os.environ.get("AGNES_CADDY_VALIDATE") or shutil.which("docker") is None,
    reason="set AGNES_CADDY_VALIDATE=1 and install Docker to run",
)


def _adapt() -> dict:
    """The real Caddyfile, through Caddy's own adapter."""
    proc = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "-i",
            CADDY_IMAGE,
            "caddy",
            "adapt",
            "--config",
            "/dev/stdin",
            "--adapter",
            "caddyfile",
        ],
        input=_text(),
        capture_output=True,
        text=True,
        timeout=180,
        check=False,  # the assertion below reports caddy's own stderr
    )
    assert proc.returncode == 0, f"caddy adapt failed:\n{proc.stderr}"
    return json.loads(proc.stdout)


def _frame_header_routes(config: dict) -> list[tuple[str, list]]:
    """`(kind, match-chain)` for every headers handler touching the header."""
    found: list[tuple[str, list]] = []

    def walk(node, chain):
        if isinstance(node, dict):
            for route in node.get("routes", []) or []:
                sub = chain + ([route["match"]] if route.get("match") else [])
                for handler in route.get("handle", []) or []:
                    if handler.get("handler") == "headers":
                        response = handler.get("response") or {}
                        if "X-Frame-Options" in (response.get("set") or {}):
                            found.append(("set", sub))
                        if "X-Frame-Options" in (response.get("delete") or []):
                            found.append(("delete", sub))
                    walk(handler, sub)
                walk(route, sub)
            for key, value in node.items():
                if key not in ("routes", "handle"):
                    walk(value, chain)
        elif isinstance(node, list):
            for value in node:
                walk(value, chain)

    walk(config, [])
    return found


def _has_path_regexp(chain: list) -> bool:
    return "path_regexp" in json.dumps(chain)


@pytest.mark.docker
@_needs_caddy
def test_adapted_config_removes_the_header_under_a_path_matcher():
    routes = _frame_header_routes(_adapt())

    deletes = [chain for kind, chain in routes if kind == "delete"]
    assert deletes, "no handler removes X-Frame-Options — the exemption did not survive adaptation"
    assert any(_has_path_regexp(chain) for chain in deletes), (
        f"the removal carries no path matcher, so it would strip the header everywhere: {deletes}"
    )


@pytest.mark.docker
@_needs_caddy
def test_adapted_config_still_sets_the_header_unconditionally():
    routes = _frame_header_routes(_adapt())

    sets = [chain for kind, chain in routes if kind == "set"]
    assert sets, "nothing sets X-Frame-Options any more — clickjacking protection is gone"
    assert any(not _has_path_regexp(chain) for chain in sets), (
        f"every set is path-scoped; the site-wide default is missing: {sets}"
    )
