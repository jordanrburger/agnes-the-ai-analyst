"""Every text-like `instance` leaf reaches other people ESCAPED — except the ones the danger gate exists for.

`instance.*` is written from /admin/server-config (and `agnes admin config apply`) by an admin and read
back by resolvers that hand the value to templates. A leaf that lands in a page unescaped lets whoever can
write it run script for everybody who opens that page, the pre-auth /login page included. The danger gate
(`app/api/admin.py::_DANGER_FIELDS`) puts a confirmation in front of the leaves that are MEANT to be raw
markup; this module proves nothing else is.

It renders, it does not grep. Every text leaf is set to a markup canary in the instance overlay, the pages
that show them are fetched, and the HTML is read back: a canary that appears verbatim is a raw sink. A grep
for `| safe` misses a value that reaches one through string concatenation — `instance.brand` did, on three
hero subtitles, one of them open to any signed-in user.
"""

from __future__ import annotations

import ast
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
    "workspace_dir": "a directory name used server-side",
    "workload_type": "an enum",
    "ui_layout": "an enum",
    "nav_style": "an enum",
    "theme": "an enum: the palette name",
    "sync_interval": "a number",
    "experience": "an enum (preset)",
    "environment": "an enum",
    "hide_login_features": "a list of feature ids",
    "brand_file": "a path to a brand file on the server",
    "infra_repo_url": "read by the admin config-surface API as data; not rendered on a page",
    "privacy_policy_url": "an href: refused unless http(s) or site-relative (tested below)",
    "custom_scripts": "raw markup by design: listed in _DANGER_FIELDS (swept separately below)",
    "custom_preamble": "text prepended to the install prompt, not markup (see the note beside _DANGER_FIELDS)",
}

#: (path, token key in the `seeded_app` fixture, or None for a public page)
PAGES = (
    ("/login", None),
    ("/privacy", None),
    ("/home", "analyst_token"),
    ("/mcp-connect", "analyst_token"),
    ("/admin/data-sources", "admin_token"),
    ("/admin/mcp-sources", "admin_token"),
)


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
        "data:text/html,<script>alert(1)</script>",
        "//evil.example/policy",
        "vbscript:msgbox(1)",
    ],
)
def test_an_unsafe_privacy_policy_url_from_the_environment_is_not_rendered_as_a_link(value, seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_PRIVACY_POLICY_URL", value)
    import app.instance_config as ic

    assert ic.get_privacy_policy_url() == ""
    html = _get(seeded_app, "/login", None)
    assert 'href="/privacy"' in html, "the in-app privacy link should be the fallback"
    assert "javascript:" not in html.lower().replace("java\tscript:", "")


@pytest.mark.parametrize(
    "value",
    [
        "https://example.com/legal/privacy",
        "http://intranet.example/policy",
        "/legal/privacy",
    ],
)
def test_a_safe_privacy_policy_url_is_rendered_as_the_link(value, seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_PRIVACY_POLICY_URL", value)
    html = _get(seeded_app, "/login", None)
    assert f'href="{value}"' in html


def test_an_unsafe_theme_value_that_is_already_stored_is_not_rendered(seeded_app, tmp_path, monkeypatch):
    """Stored before the write-time check existed, or written outside the editor."""
    _write_overlay(
        tmp_path,
        monkeypatch,
        {},
        extra={
            "theme": {
                "primary": "red;}body{background:url(https://evil.example/x)}:root{--a:b",
                "text_primary": "#1A253C",
            }
        },
    )
    import app.instance_config as ic

    overrides = ic.get_theme_css_overrides()
    assert "--primary" not in overrides and "--ds-primary" not in overrides
    assert overrides.get("--text-primary") == "#1A253C"
    assert "evil.example" not in _get(seeded_app, "/login", None)
