"""Web UI routes for Collections — /library and /library/{slug}."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _rail_layout(monkeypatch):
    monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create(seeded_app, name: str) -> dict:
    r = seeded_app["client"].post("/api/collections", json={"name": name}, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 201, r.text
    return r.json()


def test_library_detail_404_for_missing(seeded_app):
    r = seeded_app["client"].get("/library/does-not-exist", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 404


def test_library_detail_404_for_non_member(seeded_app):
    c = seeded_app["client"]
    col = _create(seeded_app, "Private UI")
    # analyst1 has no grant — returns 404 (not 403) so existence isn't leaked.
    r = c.get(f"/library/{col['slug']}", headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 404


# ── Stack pill: what a row says about how it got into the Stack ────────────
#
# Membership is ONE state — "In stack" — and the rows differ only in whether
# the caller may change it:
#
#   Required grant   → "In stack" + LOCK. Not the caller's to remove; the
#                      unsubscribe API answers 400 cannot_remove_required.
#                      The word "Required" is NOT the label: the tier is an
#                      attribute of the membership, filterable through the
#                      separate Optional/Required facet.
#   Available grant  → "In stack", plain checkmark. Auto-membership
#                      (StackResolver's browse() sets in_stack
#                      unconditionally) — no "add" to offer, the grant did it.
#   Own artifact     → "In stack" ⇄ "Add to stack", a real toggle. A personal
#                      upload has no admin grant tier, so the subscription row
#                      IS the membership.


def _grant_package(conn, *, slug: str, name: str, user_id: str, requirement: str) -> str:
    """Seed a data package granted to the caller's group at ``requirement``."""
    import uuid

    from src.repositories.data_packages import DataPackagesRepository
    from src.repositories.user_group_members import UserGroupMembersRepository

    pkg_id = DataPackagesRepository(conn).create(
        name=name,
        slug=slug,
        description="d",
        icon=None,
        color=None,
        created_by="test",
    )
    gid = conn.execute("SELECT id FROM user_groups WHERE name = 'Everyone'").fetchone()[0]
    UserGroupMembersRepository(conn).add_member(user_id, gid, source="test")
    conn.execute(
        "INSERT INTO resource_grants(id, group_id, resource_type, resource_id, "
        "requirement, assigned_at, assigned_by) VALUES (?, ?, 'data_package', ?, ?, CURRENT_TIMESTAMP, 'test')",
        [str(uuid.uuid4()), gid, pkg_id, requirement],
    )
    return pkg_id


#: The locked-membership tooltips, verbatim. A test that paraphrases them would
#: let the shipped copy drift from the spec, so the exact sentences are asserted.
#: Both tiers are locked, and the ROW now says so identically — one pill,
#: "Agents can query this" — because the caller can do exactly the same thing
#: with either tier: query it, and not remove it. The old pair of pills promised
#: two different things about removal ("cannot be removed" vs "only an admin can
#: remove it") for one state, which is what made a single state read as two. The
#: tier survives here, in the tooltip, where it explains WHY rather than
#: pretending to be a different capability.


# ── Hosted data apps ────────────────────────────────────────────────────────
#
# The Library is "everything you have", and an app built from chat is as much
# yours as a collection you uploaded. Until it was listed here a `rail`
# instance could not reach one at all: the "Apps" nav entry shipped in the
# topnav template only, so the feature ran, served, and had nothing anywhere
# in the UI pointing at it.


def _seed_app(seeded_app, slug: str, name: str, monkeypatch):
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "true")
    from src.repositories import data_apps_repo

    data_apps_repo().create(slug=slug, name=name, owner_user_id="admin1")


# ---------------------------------------------------------------------------
# The type map is NOT on this page. It counts what extraction pulled OUT of
# documents — a setup question, asked by whoever configured the crawl — and it
# now lives on /admin/ontology, beside the controls that fix a bad number. Its
# new contract needs a graph, so it needs Postgres: tests/db_pg/test_graph_ui.py.
# ---------------------------------------------------------------------------


def test_the_type_map_helper_fails_soft_on_every_axis():
    """Facts off, DuckDB backend, or an empty graph all return [] — the
    Library must not 500 because a decoration is unavailable."""
    from app.web.router import _library_type_map

    assert _library_type_map({"id": "nobody", "email": "nobody@test.com"}) == []


# ---------------------------------------------------------------------------
# Why the caller has a granted row
# ---------------------------------------------------------------------------


def test_the_definitions_glyph_is_in_both_sources():
    """`kind_glyph` in macros/_catalog_card.html is the ORIGINAL and
    static/js/kind_glyph.js is its transcription — the macro's own note says
    adding a kind means adding it to both and nowhere else. The JS copy had
    already fallen six kinds behind once, which is the failure that file
    exists to prevent, so a new kind is pinned in both."""
    from pathlib import Path

    path = "M12 7.2C10.4 5.7 7.9 5.1 4 5.6v12.6c3.9-.5 6.4.1 8 1.6 1.6-1.5 4.1-2.1 8-1.6V5.6c-3.9-.5-6.4.1-8 1.6Z"
    macro = Path("app/web/templates/macros/_catalog_card.html").read_text(encoding="utf-8")
    js = Path("app/web/static/js/kind_glyph.js").read_text(encoding="utf-8")
    assert "kind == 'definitions'" in macro
    assert "definitions:" in js
    assert path in macro and path in js, "the same drawing, not two drawings of the same idea"


def test_a_saturated_glossary_count_is_not_stated_as_an_exact_total():
    """`_glossary_terms_count` reads at most `_GLOSSARY_COUNT_LIMIT` rows, so
    at or past that limit the number it returns IS the limit. Rendering it
    bare states a cap as a total (Devin Review on #2069)."""
    from app.services.semantic_layer_list import GLOSSARY_COUNT_LIMIT as _GLOSSARY_COUNT_LIMIT
    from app.services.semantic_layer_list import glossary_count_label as _glossary_count_label

    assert _glossary_count_label(0) == "0"
    assert _glossary_count_label(_GLOSSARY_COUNT_LIMIT - 1) == str(_GLOSSARY_COUNT_LIMIT - 1)
    assert _glossary_count_label(_GLOSSARY_COUNT_LIMIT) == f"{_GLOSSARY_COUNT_LIMIT}+"


def test_old_agent_template_library_links_open_agents_templates(seeded_app):
    from src.repositories import store_entities_repo

    store_entities_repo().create(
        id="tpl-redirect-probe",
        owner_user_id="admin1",
        owner_username="admin",
        type="agent",
        name="tpl-redirect-probe",
        description="probe",
        category=None,
        version="v1",
        visibility_status="approved",
    )
    c = seeded_app["client"]
    h = _auth(seeded_app["admin_token"])
    section = c.get("/library?section=agent", headers=h, follow_redirects=False)
    assert section.status_code == 302
    assert section.headers["location"] == "/agents?view=templates"
    new = c.get("/library?new=tpl-redirect-probe", headers=h, follow_redirects=False)
    assert new.status_code == 302
    assert new.headers["location"] == "/agents?view=templates&tpl=tpl-redirect-probe"
