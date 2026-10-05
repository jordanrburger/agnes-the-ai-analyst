"""#3237 W2B-08 / W2B-10 / W2B-12: keyboard reach of the page chrome.

W2B-10  every app page opens with a "Skip to main content" link that lands on
        the page's ``<main>``.
W2B-12  the /login/password Sign In / Sign Up switch is a real tablist.
W2B-08  the primary button variant keeps a focus ring of its own.
"""

from __future__ import annotations

import re
import uuid
from html.parser import HTMLParser
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "app/web/templates"
STATIC = ROOT / "app/web/static"

FOCUSABLE = {"a", "button", "input", "select", "textarea", "summary"}


class _Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_body = False
        self.first_focusable: tuple[str, dict] | None = None
        self.focusable_before_skip = 0
        self.main: dict | None = None
        self.ids: set[str] = set()
        self.tabs: list[dict] = []
        self.tablists: list[dict] = []
        self.panels: list[dict] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get("id"):
            self.ids.add(a["id"])
        if tag == "body":
            self.in_body = True
        if not self.in_body:
            return
        focusable = (tag == "a" and "href" in a) or (tag in FOCUSABLE and tag != "a")
        if focusable and a.get("tabindex") != "-1" and self.first_focusable is None:
            self.first_focusable = (tag, a)
        if tag == "main" and self.main is None:
            self.main = a
        role = a.get("role")
        if role == "tab":
            self.tabs.append(a)
        elif role == "tablist":
            self.tablists.append(a)
        elif role == "tabpanel":
            self.panels.append(a)


def _parse(html: str) -> _Page:
    page = _Page()
    page.feed(html)
    return page


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _seed_package() -> str:
    from src.db import get_system_db
    from src.repositories.data_packages import DataPackagesRepository

    slug = f"p{uuid.uuid4().hex[:6]}"
    conn = get_system_db()
    pkg_id = DataPackagesRepository(conn).create(
        name="Sales bundle", slug=slug, description="d", icon=None, color=None, created_by="admin1"
    )
    everyone = conn.execute("SELECT id FROM user_groups WHERE name='Everyone'").fetchone()[0]
    conn.execute(
        "INSERT INTO user_group_members(user_id, group_id, source) VALUES ('analyst1', ?, 'test') ON CONFLICT DO NOTHING",
        [everyone],
    )
    conn.execute(
        "INSERT INTO resource_grants(id, group_id, resource_type, resource_id, requirement, assigned_at, assigned_by) "
        "VALUES (?, ?, 'data_package', ?, 'available', CURRENT_TIMESTAMP, 'test')",
        [str(uuid.uuid4()), everyone, pkg_id],
    )
    conn.close()
    return slug


def _assert_skip_link_leads(page: _Page, where: str) -> None:
    assert page.first_focusable is not None, f"{where}: no focusable element"
    tag, attrs = page.first_focusable
    assert tag == "a" and attrs.get("href") == "#main-content", (
        f"{where}: first tab stop is <{tag} {attrs}>, not the skip link"
    )
    assert "skip-link" in attrs.get("class", "")
    assert page.main is not None, f"{where}: no <main> landmark"
    assert page.main.get("id") == "main-content"
    assert page.main.get("tabindex") == "-1"


@pytest.mark.parametrize("path", ["/home", "/library", "/how-it-works", "/admin/users"])
def test_skip_link_is_the_first_tab_stop_on_rail_pages(seeded_app, path):
    r = seeded_app["client"].get(path, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text[:300]
    _assert_skip_link_leads(_parse(r.text), path)
    assert "Skip to main content" in r.text


def test_skip_link_on_the_package_page_which_still_extends_the_legacy_base(seeded_app):
    slug = _seed_package()
    r = seeded_app["client"].get(f"/catalog/p/{slug}", headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 200, r.text[:300]
    _assert_skip_link_leads(_parse(r.text), "package detail")


def test_skip_link_precedes_the_rail(seeded_app):
    r = seeded_app["client"].get("/home", headers=_auth(seeded_app["analyst_token"]))
    assert r.text.index('class="skip-link"') < r.text.index('<nav class="rail')


def _jinja_stripped(text: str) -> str:
    return re.sub(r"\{#.*?#\}", "", text, flags=re.S)


def test_every_main_landmark_under_a_rail_base_is_the_skip_target():
    offenders = []
    for path in sorted(TEMPLATES.glob("*.html")):
        if path.name in {"privacy.html"}:
            continue
        for tag in re.findall(r"<main\b[^>]*>", _jinja_stripped(path.read_text(encoding="utf-8"))):
            if 'id="main-content"' not in tag or 'tabindex="-1"' not in tag:
                offenders.append(f"{path.name}: {tag}")
    assert not offenders, offenders


def test_skip_link_is_hidden_until_focused_and_never_removed_from_layout():
    css = (STATIC / "css/components.css").read_text(encoding="utf-8")
    block = re.search(r"\.skip-link\s*\{([^}]*)\}", css)
    assert block, ".skip-link rule missing"
    assert "display: none" not in block.group(1) and "visibility: hidden" not in block.group(1)
    focused = re.search(r"\.skip-link:focus-visible\s*\{([^}]*)\}", css)
    assert focused and "transform: none" in focused.group(1)


def test_login_password_switch_is_a_tablist(seeded_app):
    r = seeded_app["client"].get("/login/password")
    assert r.status_code == 200, r.text[:300]
    page = _parse(r.text)
    assert len(page.tablists) == 1
    assert len(page.tabs) == 2
    assert [t.get("aria-selected") for t in page.tabs] == ["true", "false"]
    assert [t.get("tabindex") for t in page.tabs] == ["0", "-1"]
    assert len(page.panels) == 2
    panel_ids = {p["id"] for p in page.panels}
    for tab in page.tabs:
        assert tab["aria-controls"] in panel_ids
        assert tab["id"] in page.ids
    for panel in page.panels:
        assert panel["aria-labelledby"] in {t["id"] for t in page.tabs}


def test_login_password_tab_script_keeps_aria_in_sync_and_handles_arrow_keys():
    src = (TEMPLATES / "login_email.html").read_text(encoding="utf-8")
    assert "setAttribute('aria-selected'" in src
    assert "setAttribute('tabindex'" in src
    assert "'ArrowRight'" in src and "'ArrowLeft'" in src


def test_primary_buttons_keep_a_visible_focus_ring():
    css = (STATIC / "style-custom.css").read_text(encoding="utf-8")
    rule = re.search(r"\.btn-primary:focus-visible\s*\{([^}]*)\}", css)
    assert rule, ".btn-primary:focus-visible rule missing"
    assert "outline: var(--ds-focus-outline)" in rule.group(1)
    assert "outline: none" not in rule.group(1)
    assert css.index(rule.group(0)) > css.index(".btn:focus-visible { outline: none;")
