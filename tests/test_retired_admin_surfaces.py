"""The five surfaces the admin cleanup retired: Studio (with its suggestions
queue), news, the maintained-digests admin page, contribute-a-skill, and the
Moderation & Trust hub.

All five are HIDDEN, not deleted. The pages, templates and APIs are intact and
each surface comes back with one flag, so what this module pins is the two
halves of "hidden":

  1. no ENTRY POINT is drawn — the admin sidebar rows, the rail's News item,
     the command-palette rows;
  2. the ROUTES do not answer — every one redirects home, including
     `/admin/contribute-skill`, because an external "Load skill to Agnes"
     button that still points at a hidden page must not be able to publish
     past it.

Both halves matter separately: hiding only the row leaves a bookmarked URL
working, and gating only the route leaves the column advertising a redirect.

The flags' resolution (env spellings, yaml, precedence) is covered in
tests/test_feature_flags.py and tests/test_switches.py; this module is about
what the product shows.
"""

from __future__ import annotations

import pytest

from tests._page_refusal import closed_guard, page_bootstrap

# label in the admin sidebar → (env var that re-exposes it, a page whose GET
# must stop answering while it is hidden)
SURFACES = {
    # "News editor" is the SIDEBAR label (the page authors news; /news reads it
    # — see admin_nav.py). The key here is the row text this module asserts on.
    "News editor": ("AGNES_NEWS_ENABLED", "/admin/news"),
    "Knowledge digests": ("AGNES_KNOWLEDGE_DIGESTS_ENABLED", "/admin/knowledge-digests"),
    "Contribute a skill": ("AGNES_CONTRIBUTE_SKILL_ENABLED", "/admin/contribute-skill"),
    "Studio": ("AGNES_STUDIO_ENABLED", "/admin/studio"),
    "Store moderation": ("AGNES_STORE_MODERATION_ENABLED", "/admin/store"),
}


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _rows(client, token: str) -> set[str]:
    admin = page_bootstrap(client, "/admin", headers=_auth(token))["nav"]["admin"]
    return {entry["label"] for section in admin["sections"] for entry in (section, *section["tabs"], *section["items"])}


# --- 1. no entry point ------------------------------------------------------


@pytest.mark.parametrize("label", sorted(SURFACES))
def test_sidebar_row_is_absent_by_default(seeded_app, label):
    """The rows stay in `admin_nav.py`'s inventory (it is what
    test_web_admin_nav.py walks to prove every admin page has a home in the
    column) — they just must not RENDER. So this asserts on the nav the page serves,
    not on the inventory."""
    assert label not in _rows(seeded_app["client"], seeded_app["admin_token"])


@pytest.mark.usefixtures("server_rail")
@pytest.mark.parametrize("label", sorted(SURFACES))
def test_sidebar_row_comes_back_with_its_flag(seeded_app, monkeypatch, label):
    """The other direction, which is what makes the test above mean anything:
    each row is one flag away, and it is the flag named here that brings back
    that row and no other."""
    env_var, _ = SURFACES[label]
    monkeypatch.setenv(env_var, "1")
    rows = _rows(seeded_app["client"], seeded_app["admin_token"])
    assert label in rows

    # ...and only that row: the four are independent switches, not one.
    for other, (_, _page) in SURFACES.items():
        if other != label:
            assert other not in rows, f"{env_var} also exposed {other!r}"


@pytest.mark.usefixtures("server_rail")
def test_studio_suggestions_row_follows_the_studio_flag(seeded_app, monkeypatch):
    """The moderation queue reads `get_studio_enabled()` on its own route, so
    an unconditional row would have become a link to a redirect the moment
    Studio's default flipped."""
    c, token = seeded_app["client"], seeded_app["admin_token"]
    assert "Studio suggestions" not in _rows(c, token)

    monkeypatch.setenv("AGNES_STUDIO_ENABLED", "1")
    assert "Studio suggestions" in _rows(c, token)


@pytest.mark.usefixtures("server_rail")
def test_news_has_no_user_facing_entry_point(seeded_app, monkeypatch):
    c = seeded_app["client"]
    page, headers = "/library", _auth(seeded_app["analyst_token"])

    resp = c.get(page, headers=headers)
    assert resp.status_code == 200
    assert page_bootstrap(c, page, headers=headers)["nav"]["can"]["can_news"] is False
    assert '"href": "/news"' not in resp.text

    monkeypatch.setenv("AGNES_NEWS_ENABLED", "1")
    resp = c.get(page, headers=headers)
    assert page_bootstrap(c, page, headers=headers)["nav"]["can"]["can_news"] is True
    assert '"href": "/news"' in resp.text


def test_store_moderation_has_no_search_entry(seeded_app, monkeypatch):
    c, headers = seeded_app["client"], _auth(seeded_app["admin_token"])

    resp = c.get("/admin", headers=headers)
    assert resp.status_code == 200
    assert '"href": "/admin/store"' not in resp.text
    assert "'v': '/admin/store'" not in resp.text

    monkeypatch.setenv("AGNES_STORE_MODERATION_ENABLED", "1")
    resp = c.get("/admin", headers=headers)
    assert '"href": "/admin/store"' in resp.text
    assert "'v': '/admin/store'" in resp.text


def test_admin_dashboard_signals_do_not_point_at_the_hidden_hub(seeded_app):
    """Both `/admin` dashboard cards that link to the hub — store verification
    and the C6 agent-share queue — must stop resolving while it is hidden.
    A count is an invitation to act, and the page it sends you to redirects."""
    from app.web import admin_signals

    assert admin_signals._resolve_store_verification() is None
    assert admin_signals._resolve_agent_share_requests() is None


# --- 2. the routes do not answer -------------------------------------------


@pytest.mark.parametrize("label", sorted(SURFACES))
def test_page_redirects_home_by_default(seeded_app, label):
    _, page = SURFACES[label]
    assert closed_guard(seeded_app["client"], page, headers=_auth(seeded_app["admin_token"])), page


@pytest.mark.parametrize("label", sorted(SURFACES))
def test_page_answers_again_with_its_flag(seeded_app, monkeypatch, label):
    env_var, page = SURFACES[label]
    monkeypatch.setenv(env_var, "1")
    resp = seeded_app["client"].get(page, headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 200, f"{page}: {resp.status_code}"


def test_news_reader_redirects_too(seeded_app):
    """Not just the admin editor: /news is the reader half of the same
    surface, and its content source is the editor."""
    assert closed_guard(seeded_app["client"], "/news", headers=_auth(seeded_app["analyst_token"])) == "news"
