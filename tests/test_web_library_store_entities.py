"""/library as the single source of truth for store entities.

The Library lists every store entity the caller is allowed to SEE, using the
store's own visibility rule (the same one `/api/marketplace` browse applies):

  * ``approved`` — readable by every authenticated user, i.e. shared with
    everyone, so it appears in every eligible user's Library; and
  * the caller's OWN entries whatever their review state, so a skill you are
    still drafting is in your Library and nobody else's.

Someone else's ``pending`` / ``hidden`` entry is NOT listed: an admin may be
able to read it, but a submission in review is not shared with anyone
(moderation lives at /admin/store).

Visibility and Stack membership are separate properties. Visibility decides who
can discover the entity; an install row decides whether the default agent
actually uses it. So authoring an entity does not put it in your Stack, and
Add/Remove from stack writes ``POST``/``DELETE
/api/store/entities/{id}/install`` — a different API from an artifact's, which
is why each row carries its own ``data-stack-endpoint``.

Agents and agent templates are not listed — they live under /agents.
"""

from __future__ import annotations

import re
import uuid

import pytest


@pytest.fixture(autouse=True)
def _rail_layout(monkeypatch):
    """This file exercises the RAIL redesign's unified /library. Topnav keeps
    the legacy collections page (the /catalog pattern) — guarded by
    tests/test_ui_layout_theme.py::TestDefaultContentParity."""
    monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")


@pytest.fixture(autouse=True)
def _paper_theme(monkeypatch):
    """Trust markers are opt-in to the paper theme (css/trustmark.css is scoped
    to it, and `mark()` renders nothing without `paper=True`), so the assertions
    in this file only hold under paper. A default blue instance keeps its own
    spelling — no markers on Library rows at all, which is the pre-v113
    behaviour and is asserted by
    tests/test_ui_layout_theme.py::test_default_instance_renders_no_ds_trust_marker.
    """
    monkeypatch.setenv("AGNES_INSTANCE_THEME", "paper")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _entity(*, owner: str, owner_name: str, etype: str, name: str, status: str) -> str:
    """Seed one store entity and return its id."""
    from src.db import get_system_db
    from src.repositories.store_entities import StoreEntitiesRepository

    eid = uuid.uuid4().hex
    StoreEntitiesRepository(get_system_db()).create(
        id=eid,
        owner_user_id=owner,
        owner_username=owner_name,
        type=etype,
        name=name,
        description=f"{name} description",
        category="Productivity",
        version="1.0.0",
        visibility_status=status,
    )
    return eid


def _install(entity_id: str, user_id: str) -> None:
    from src.db import get_system_db
    from src.repositories.user_store_installs import UserStoreInstallsRepository

    UserStoreInstallsRepository(get_system_db()).install(user_id=user_id, entity_id=entity_id)


def _row(text: str, title: str) -> str | None:
    """The one table row whose data-title is ``title``."""
    m = re.search(r'<tr class="lib-row[^"]*"[^>]*data-title="' + re.escape(title) + r'".*?</tr>', text, re.DOTALL)
    return m.group(0) if m else None


# ---------------------------------------------------------------------------
# What the Library contains
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Stack membership — a separate property, with its own API
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Trust markers — two chips in the Owner column (org / verified) plus the
# opt-in community indicator, which rides the item's NAME rather than the
# Owner column and is icon-only.
# ---------------------------------------------------------------------------


def _set_publisher_kind(entity_id: str, kind: str) -> None:
    from src.db import get_system_db

    get_system_db().execute(
        "UPDATE store_entities SET publisher_kind = ? WHERE id = ?",
        [kind, entity_id],
    )


# ---------------------------------------------------------------------------
# TEAG-128 — a `resource_grants` share on a store entity must repaint the
# Library badge/ownership too, not just the sharing dialog's own response.
# `PUT /api/sharing/store_entity/{id}` writes the grant and never touches
# `visibility_status` — a separate question, review approval rather than
# sharing — so the Library used to keep reading "Private"/"In review" off
# `visibility_status` alone on every reload after a share.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# A curated plugin is organization-published — on EVERY surface
# ---------------------------------------------------------------------------


def _granted_curated_plugin(*, marketplace_id: str, name: str, user_id: str) -> None:
    """Seed a curated plugin off an admin-registered marketplace, granted to a
    group ``user_id`` belongs to — the shape the Library lists it in."""
    from src.db import get_system_db
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    conn.execute(
        "INSERT INTO marketplace_registry (id, name, url) VALUES (?, 'Curated Co', 'https://example.com/r.git')",
        [marketplace_id],
    )
    conn.execute(
        "INSERT INTO marketplace_plugins (marketplace_id, name, description, is_system) "
        "VALUES (?, ?, 'A curated plugin', FALSE)",
        [marketplace_id, name],
    )
    groups = UserGroupsRepository(conn)
    grp = groups.get_by_name(f"grp-{name}") or groups.create(name=f"grp-{name}", description="t", created_by="t")
    UserGroupMembersRepository(conn).add_member(user_id, grp["id"], source="admin", added_by="t")
    ResourceGrantsRepository(conn).create(
        group_id=grp["id"],
        resource_type="marketplace_plugin",
        resource_id=f"{marketplace_id}/{name}",
        assigned_by="admin",
    )
    conn.close()
