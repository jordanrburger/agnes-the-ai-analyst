"""Every text-like `instance` leaf reaches other people ESCAPED — except the ones the danger gate exists for.

`instance.*` is written from /admin/server-config (and `agnes admin config apply`) by an admin and read
back by resolvers that hand the value to templates. A leaf that lands in a page unescaped lets whoever can
write it run script for everybody who opens that page, the pre-auth /login page included. The danger gate
(`app/api/admin.py::_DANGER_FIELDS`) puts a confirmation in front of the leaves that are MEANT to be raw
markup; this module proves nothing else is.

It renders, it does not grep. Every text leaf is set to a markup canary in the instance overlay, the pages
that show them are fetched, and the HTML is read back: a canary that appears verbatim is a raw sink. A grep
for `| safe` misses a value that reaches one through string concatenation — `instance.brand` did, on three
hero subtitles, one of them open to any signed-in user. First the six pages known to show them, then EVERY
parameter-free HTML page, because a leaf can turn up on a page nobody thought of.

Escaping is not the whole story for three leaves, and each is tested on its own below: a `href` (the
scheme), a `<style>` declaration (a `<style>` element does not decode the entities escaping produces) and a
folder name pasted into a shell command (escaping is not shell quoting).
"""

from __future__ import annotations

import ast
import html as html_lib
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from app.api.admin import _DANGER_FIELDS

REPO_ROOT = Path(__file__).resolve().parents[1]

#: Leaves an operator types as text for a page to show.
TEXT_LEAVES = (
    "name",
    "brand",
    "brand_short",
    "subtitle",
    "copyright",
    "favicon",
    "logo_svg",
    "logo_mark_svg",
    "overview",
    "support",
)

#: Swept over every page as well, but not required to show up anywhere: text that reaches a prompt, not a page.
EXTRA_SWEPT_LEAVES = ("sync_interval", "custom_preamble")

#: Handed to templates as `config.INSTANCE_SUBTITLE`, but no template renders it, so the sweep cannot see it
#: on any page. It stays in the sweep so the day one does, an unescaped render is caught.
NOT_RENDERED_YET = {"subtitle"}

#: Every other `instance` leaf the app reads, with the reason it is outside the sweep. A NEW leaf must land in
#: TEXT_LEAVES or here (see `test_every_instance_leaf_is_classified`).
NOT_TEXT = {
    "id": "the instance slug; used in identifiers and in attributes the templates escape",
    "gws": "structured Google Workspace client settings, read server-side",
    "home": "structured home-page switches (booleans)",
    "home_route": "a path; get_home_route() accepts a single leading slash only",
    "workspace_dir": "a folder name pasted into a shell command: name-checked at write time and at render (below)",
    "workload_type": "an enum",
    "ui_layout": "an enum",
    "nav_style": "an enum",
    "theme": "an enum: the palette name",
    "sync_interval": "a duration string spliced into the generated CLAUDE.md that the agent reads; swept, never HTML",
    "experience": "an enum (preset)",
    "environment": "an enum",
    "hide_login_features": "a list of feature ids",
    "brand_file": "a path to a brand file on the server",
    "infra_repo_url": "read by the admin config-surface API as data; not rendered on a page",
    "privacy_policy_url": "an href: its scheme is checked at write time and at render (below)",
    "custom_scripts": "raw markup by design: listed in _DANGER_FIELDS (swept separately below)",
    "custom_preamble": "text prepended to the install prompt, not markup (see the note beside _DANGER_FIELDS)",
}

#: (path, token key in the `seeded_app` fixture, or None for a public page)
PAGES = (
    ("/login", None),
    ("/privacy", None),
    ("/_legacy/home", "analyst_token"),
    ("/mcp-connect", "analyst_token"),
    ("/_legacy/admin/data-sources", "admin_token"),
    ("/admin/mcp-sources", "admin_token"),
)

#: GET routes the walk leaves alone: JSON and API surfaces, static files, protocol endpoints.
WALK_SKIP_PREFIXES = (
    "/api/",
    "/static",
    "/uploads",
    "/openapi",
    "/docs",
    "/redoc",
    "/mcp",
    "/marketplace",
    "/cli",
    "/metrics",
    "/health",
    "/ws",
    "/.well-known",
    "/oauth",
    "/auth/",
)


@pytest.fixture(autouse=True)
def _forget_the_overlay_afterwards():
    yield
    import app.instance_config as ic

    ic._instance_config = None


def _canary(leaf: str) -> str:
    return f'<i data-c="CANARY_{leaf}">'


def _write_overlay(tmp_path, monkeypatch, instance: dict, extra: dict | None = None) -> None:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "instance.yaml").write_text(yaml.dump({"instance": instance, **(extra or {})}))
    import app.instance_config as ic

    ic._instance_config = None


def _get(seeded_app, path: str, who: str | None) -> str:
    c = seeded_app["client"]
    if who:
        c.cookies.set("access_token", seeded_app[who])
    try:
        resp = c.get(path, headers={"Accept": "text/html"}, follow_redirects=True)
    finally:
        c.cookies.clear()
    assert resp.status_code == 200, f"{path} answered {resp.status_code}"
    return resp.text


def test_text_leaves_are_escaped_unless_they_are_the_raw_markup_ones(seeded_app, tmp_path, monkeypatch):
    instance = {leaf: _canary(leaf) for leaf in TEXT_LEAVES}
    instance["custom_scripts"] = [
        {
            "name": "canary",
            "enabled": True,
            "placement": "body_end",
            "html": _canary("custom_scripts"),
        }
    ]
    _write_overlay(tmp_path, monkeypatch, instance)

    raw: set[str] = set()
    rendered: set[str] = set()
    for path, who in PAGES:
        html = _get(seeded_app, path, who)
        for leaf in (*TEXT_LEAVES, "custom_scripts"):
            if f"CANARY_{leaf}" in html:
                rendered.add(leaf)
            if _canary(leaf) in html:
                raw.add(leaf)

    unexpected = sorted(raw - set(_DANGER_FIELDS["instance"]))
    assert not unexpected, (
        f"instance leaf(s) {unexpected} come out UNESCAPED on a page other people open, but are not in "
        "app/api/admin.py::_DANGER_FIELDS. Escape the sink (`{% set x %}…{{ leaf }}…{% endset %}` rather than a "
        "`~` concat that is then `| safe`), or, if the leaf is meant to be raw markup, add it to the gate."
    )
    # The sweep must be able to see a raw sink, or a clean result proves nothing.
    assert {"logo_svg", "support", "overview", "custom_scripts"} <= raw, sorted(raw)
    blind = sorted(set(TEXT_LEAVES) - NOT_RENDERED_YET - rendered)
    assert not blind, f"leaf(s) {blind} are rendered on none of the tested pages — add a page that shows them"


def _html_get_routes(app) -> list[str]:
    paths: set[str] = set()
    for route in app.routes:
        methods = getattr(route, "methods", None) or set()
        path = getattr(route, "path", "")
        if "GET" not in methods or "{" in path or path.startswith(WALK_SKIP_PREFIXES):
            continue
        paths.add(path)
    return sorted(paths)


def test_no_page_renders_a_text_leaf_unescaped(seeded_app, tmp_path, monkeypatch):
    """The six pages above are the ones somebody knew about. This walks every parameter-free HTML page that
    renders under the test fixture (most of them: `/chat` and `/chats` need the chat config the lifespan sets
    and answer 500 here), as an admin and as an anonymous visitor, so a leaf that turns up somewhere nobody
    looked is caught too (a `{{ instance_brand | safe }}` on /how-it-works left the six-page sweep green)."""
    leaves = (*TEXT_LEAVES, *EXTRA_SWEPT_LEAVES)
    _write_overlay(tmp_path, monkeypatch, {leaf: _canary(leaf) for leaf in leaves})
    from fastapi.testclient import TestClient

    # A page that needs something this fixture lacks answers 500 here instead of raising into the test: that page
    # is not what this test is about, so it is skipped with the other non-200 answers.
    client = TestClient(seeded_app["client"].app, raise_server_exceptions=False)

    raw: dict[str, set[str]] = {}
    rendered = 0
    for who in ("admin_token", None):
        for path in _html_get_routes(client.app):
            if who:
                client.cookies.set("access_token", seeded_app[who])
            try:
                resp = client.get(path, headers={"Accept": "text/html"}, follow_redirects=True)
            finally:
                client.cookies.clear()
            if resp.status_code != 200 or "html" not in resp.headers.get("content-type", ""):
                continue
            rendered += 1
            for leaf in leaves:
                if _canary(leaf) in resp.text:
                    raw.setdefault(leaf, set()).add(path)

    assert rendered > 20, f"the walk reached only {rendered} pages: the route filter is too tight to prove anything"
    unexpected = {leaf: sorted(paths)[:5] for leaf, paths in raw.items() if leaf not in _DANGER_FIELDS["instance"]}
    assert not unexpected, (
        f"instance leaf(s) {unexpected} come out UNESCAPED on a page (first pages shown). Escape the sink, or, if the "
        "leaf is meant to be raw markup, add it to app/api/admin.py::_DANGER_FIELDS."
    )


def test_every_instance_leaf_is_classified():
    read = _instance_leaves_read_by_the_app()
    classified = set(TEXT_LEAVES) | set(NOT_TEXT)
    new = sorted(read - classified)
    assert not new, (
        f"the app now reads instance leaf(s) {new}: add each to TEXT_LEAVES if a template can show it as text "
        "(the sweep above then covers it) or to NOT_TEXT with the reason it cannot."
    )
    stale = sorted(classified - read)
    assert not stale, f"leaf(s) {stale} are classified here but no longer read anywhere; remove them."


def _instance_leaves_read_by_the_app() -> set[str]:
    leaves: set[str] = set()
    for top in ("app", "src", "services", "connectors", "cli"):
        for path in (REPO_ROOT / top).rglob("*.py"):
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"))
            except (SyntaxError, UnicodeDecodeError):
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or len(node.args) < 2:
                    continue
                name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                first, second = node.args[0], node.args[1]
                if (
                    name == "get_value"
                    and isinstance(first, ast.Constant)
                    and first.value == "instance"
                    and isinstance(second, ast.Constant)
                    and isinstance(second.value, str)
                ):
                    leaves.add(second.value)
    return leaves


@pytest.mark.parametrize(
    "value",
    [
        "javascript:alert(document.domain)",
        "JaVaScRiPt:alert(1)",
        " javascript:alert(1)",
        "java\tscript:alert(1)",
        "java\nscript:alert(1)",
        "\x01javascript:alert(1)",
        "\u00a0javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "vbscript:msgbox(1)",
        "file:///etc/passwd",
        # `/privacy` redirects to this value and a crawler cannot follow these
        "mailto:privacy@example.com",
        "ftp://files.example/privacy",
        "tel:+420123456789",
    ],
)
def test_a_privacy_policy_url_that_is_not_http_or_relative_from_the_environment_is_not_rendered_as_a_link(
    value, seeded_app, monkeypatch
):
    monkeypatch.setenv("AGNES_PRIVACY_POLICY_URL", value)
    import app.instance_config as ic

    assert ic.get_privacy_policy_url() == ""
    html = _get(seeded_app, "/login", None)
    assert 'href="/privacy"' in html, "the in-app privacy link should be the fallback"
    assert "javascript:" not in html.lower().replace("java\tscript:", "").replace("java\nscript:", "")


@pytest.mark.parametrize(
    "value",
    [
        "https://example.com/legal/privacy",
        "http://intranet.example/policy",
        "//cdn.example.com/policy",
        "/legal/privacy",
        "www.example.com/privacy",
    ],
)
def test_an_http_or_relative_privacy_policy_url_is_rendered_as_the_link(value, seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_PRIVACY_POLICY_URL", value)
    html = _get(seeded_app, "/login", None)
    assert f'href="{value}"' in html


def test_an_unsafe_theme_value_that_is_already_stored_is_not_rendered(seeded_app, tmp_path, monkeypatch):
    """Stored before the write-time check existed, or written outside the editor. Includes the value that
    injects a declaration through the entity a quote is escaped to (`&#39;` ends it at the `;`)."""
    _write_overlay(
        tmp_path,
        monkeypatch,
        {},
        extra={
            "theme": {
                "primary": "red;}body{background:url(https://evil.example/x)}:root{--a:b",
                "primary_dark": "' display:none",
                "primary_light": '" visibility:hidden',
                "font_primary": "'Inter', system-ui, sans-serif",
                "text_primary": "#1A253C",
            }
        },
    )
    import app.instance_config as ic

    overrides = ic.get_theme_css_overrides()
    assert not {"--primary", "--ds-primary", "--primary-dark", "--primary-light", "--font-primary"} & set(overrides)
    assert overrides.get("--text-primary") == "#1A253C"
    html = _get(seeded_app, "/login", None)
    assert "evil.example" not in html
    assert "display:none;" not in html.split("<style>", 1)[-1].split("</style>", 1)[0]
    assert "visibility:hidden" not in html


def test_a_theme_value_is_rendered_as_the_declaration_it_is(seeded_app, tmp_path, monkeypatch):
    """The render itself, not only the resolver: what goes into the <style> block is the plain value. A
    trailing `;` (a common copy-paste from a stylesheet, harmless before) is dropped, not refused."""
    _write_overlay(
        tmp_path,
        monkeypatch,
        {},
        extra={"theme": {"primary": "#0073D1;", "font_primary": "Inter, system-ui, sans-serif", "radius": "6px"}},
    )
    import app.instance_config as ic

    overrides = ic.get_theme_css_overrides()
    assert overrides["--primary"] == "#0073D1"
    assert overrides["--font-primary"] == "Inter, system-ui, sans-serif"
    html = _get(seeded_app, "/login", None)
    assert "--primary: #0073D1;" in html
    assert "--font-primary: Inter, system-ui, sans-serif;" in html


#: The trailing `;` is dropped BEFORE the value is checked, so whatever is left either stays inside its declaration
#: or is refused: no spelling of "a `;` at the end" ends the declaration early. A zero-width character is not
#: whitespace, so in the `​` and `﻿` rows the `;` is not trailing and is still refused.
TRAILING_SEMICOLON_VARIANTS = [
    ("#0073D1;", "#0073D1"),
    ("#0073D1 ;", "#0073D1"),
    ("#0073D1;;", "#0073D1"),
    ("#0073D1; ;", "#0073D1"),
    ("#0073D1;\n", "#0073D1"),
    ("#0073D1;\r\n\t ", "#0073D1"),
    ("#0073D1; ", "#0073D1"),
    ("#0073D1; ", "#0073D1"),
    ("#0073D1;\u200b", None),
    ("#0073D1;﻿", None),
    ("#0073D1;;a", None),
    (";#0073D1", None),
    ("#0073D1;/**/", None),
    ("#0073D1;}", None),
]


@pytest.mark.parametrize(("raw", "expected"), TRAILING_SEMICOLON_VARIANTS)
def test_a_trailing_semicolon_is_dropped_before_the_value_is_checked(raw, expected):
    import app.instance_config as ic

    assert ic.clean_css_value(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"), [variant for variant in TRAILING_SEMICOLON_VARIANTS if variant[1] is not None]
)
def test_a_theme_value_with_a_trailing_semicolon_renders_as_one_declaration_per_variable(
    raw, expected, seeded_app, tmp_path, monkeypatch
):
    """What the page emits, not only what the resolver returns: `--primary`, `--ds-primary` and the label
    and hover that follow the fill (`--ds-primary-ink`, `--ds-primary-hover`) are four declarations, so the
    rule holds exactly four `;` however the value was spelled."""
    _write_overlay(tmp_path, monkeypatch, {}, extra={"theme": {"primary": raw}})
    html = _get(seeded_app, "/login", None)

    block = html.split("Operator `theme:` colour override", 1)[1].split("</style>", 1)[0]
    body = block.rsplit("{", 1)[1].split("}", 1)[0]
    assert body.count(";") == 4, body
    assert [declaration.strip() for declaration in body.split(";") if declaration.strip()] == [
        f"--primary: {expected}",
        f"--ds-primary: {expected}",
        "--ds-primary-ink: #ffffff",
        f"--ds-primary-hover: color-mix(in srgb, {expected} 90%, #000000)",
    ]


#: Names the resolver must never honour: the guide prints the folder UNQUOTED in `mkdir -p ~/<name>`, `cd ~/<name>`
#: and a `yolo()` function appended to ~/.zshrc, where a space splits the word and shell syntax runs.
HOSTILE_WORKSPACE_DIRS = [
    "x'; touch /tmp/pwned; echo '",
    "a;b",
    "a&b",
    "a|b",
    "a`id`",
    'a"b',
    "../x",
    "x/y",
    "$(id)",
    "-rf",
    ".hidden",
    "x" * 65,
    "a b",
    "My Team AI",
    "Team (Prod)",
    # zsh runs code from a glob qualifier on a word like `.`: `(e<delim>code<delim>)`
    "a .(e0marker pwned0)",
    "a .(e:marker pwned:)",
    # ASCII only: the launcher word keeps ASCII alphanumerics, so these would leave it blank
    "東京",
    "Účetnictví",
    "_x",
    "a =(marker)",
    "a <(marker)",
    "a\nb",
]


@pytest.mark.parametrize("value", HOSTILE_WORKSPACE_DIRS)
def test_a_workspace_dir_that_the_guides_unquoted_commands_cannot_carry_is_not_used(
    value, seeded_app, tmp_path, monkeypatch
):
    """HTML escaping does not make a shell command safe, so the resolver falls back to the name derived from the
    brand instead of honouring the override."""
    _write_overlay(tmp_path, monkeypatch, {"brand": "Acme", "workspace_dir": value})
    import app.instance_config as ic

    assert ic.get_workspace_dir_name() == "Acme"
    html = _get(seeded_app, "/_legacy/home", "analyst_token")
    assert "touch /tmp/pwned" not in html
    assert f"~/{value}" not in html


@pytest.mark.parametrize("value", ["FoundryAI", "agnes-workspace", "a.b_c-d"])
def test_a_plain_workspace_dir_is_used_as_given(value, tmp_path, monkeypatch):
    _write_overlay(tmp_path, monkeypatch, {"brand": "Acme", "workspace_dir": value})
    import app.instance_config as ic

    assert ic.get_workspace_dir_name() == value


def _guide_command(page: str, element_id: str) -> str:
    match = re.search(rf'id="{element_id}">(.*?)</(?:span|pre)>', page, re.DOTALL)
    assert match, f"{element_id} is not on the page"
    return html_lib.unescape(match.group(1)).strip()


@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_the_guides_command_cannot_run_code_whatever_workspace_dir_says(shell, seeded_app, tmp_path, monkeypatch):
    """The name reaches a real shell here, not a regex: the command the page prints is run for every hostile
    name (and one fine one) with a `marker` executable on PATH that leaves a file behind if it is ever run. The
    zsh case is the one the first allowlist failed: `.(e0marker pwned0)` is a glob qualifier that runs code."""
    if shutil.which(shell) is None:
        pytest.skip(f"{shell} is not installed")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    ran = tmp_path / "marker-ran"
    marker = bin_dir / "marker"
    marker.write_text(f"#!/bin/sh\ntouch '{ran}'\n")
    marker.chmod(0o755)
    monkeypatch.setenv("AGNES_INSTANCE_BRAND", "Acme")
    for index, name in enumerate([*HOSTILE_WORKSPACE_DIRS, "Acme-Data.2026_x"]):
        monkeypatch.setenv("AGNES_WORKSPACE_DIR_NAME", name)
        command = _guide_command(_get(seeded_app, "/_legacy/home", "analyst_token"), "install-cmd-mkdir-unix")
        home = tmp_path / f"home{index}"
        home.mkdir()
        subprocess.run(
            [shell, "-c", command],
            cwd=home,
            env={"HOME": str(home), "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"},
            capture_output=True,
            text=True,
            check=False,
        )
        assert not ran.exists(), f"{shell} ran code from workspace_dir={name!r}: {command!r}"
        assert len(list(home.iterdir())) == 1, f"{command!r} made {sorted(p.name for p in home.iterdir())}"


#: Values that could look like a script scheme to a browser: a digit or symbol before the word, invisible characters,
#: entities, odd spellings. Some the check refuses, some it accepts as relative links; NONE it accepts may resolve
#: to anything but http(s) in a real URL parser.
TRICKY_LINKS = [
    "1javascript:alert(1)",
    "0javascript:alert(1)",
    "-javascript:alert(1)",
    ".javascript:alert(1)",
    "+javascript:alert(1)",
    "_javascript:alert(1)",
    "\uff4aavascript:alert(1)",  # fullwidth j
    "java\u200bscript:alert(1)",  # zero-width space
    "\ufeffjavascript:alert(1)",  # byte order mark
    "\u2028javascript:alert(1)",
    "\u00a0javascript:alert(1)",
    "java&#115;cript:alert(1)",
    "java%73cript:alert(1)",
    "javascript&colon;alert(1)",
    "JaVaScRiPt:alert(1)",
    " \tjavascript:alert(1)",
    "\x01javascript:alert(1)",
    "java\nscript:alert(1)",
    "data:text/html,<script>1</script>",
    "vbscript:msgbox(1)",
    "file:///etc/passwd",
    "blob:https://example.com/x",
    "//evil.example/x",
    "/\\evil.example/x",
    "/\t/evil.example/x",
    "https://ok.example/p",
    "/legal/privacy",
    "www.example.com/privacy",
    "?q=1",
    "#anchor",
]


def test_no_link_the_check_accepts_is_a_script_scheme_to_a_real_url_parser():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    import json

    import app.instance_config as ic

    # What the page renders is the value the resolver returns: stripped, and only when the check accepts it.
    rendered = [(value, value.strip()) for value in TRICKY_LINKS]
    script = (
        'const base = "https://agnes.example.com/login";\n'
        f"const values = {json.dumps([stripped for _, stripped in rendered])};\n"
        "process.stdout.write(JSON.stringify(values.map((v) => { try { return new URL(v, base).protocol; }"
        ' catch (e) { return "invalid"; } })));\n'
    )
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    protocols = json.loads(result.stdout)

    accepted = 0
    for (value, stripped), protocol in zip(rendered, protocols):
        if not ic.is_safe_link_href(stripped):
            continue
        accepted += 1
        assert protocol in ("http:", "https:", "invalid"), f"{value!r} is accepted but a browser reads it as {protocol}"
    assert 8 <= accepted < len(TRICKY_LINKS), f"the corpus should mix accepted and refused values, got {accepted}"
