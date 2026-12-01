"""GET /api/library/{kind}/{item_id} — the detail model the web hero renders
(spec §5.1 `show`, §3.3 detail sheet fields)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime

import pytest

from app.auth.jwt import create_access_token


@pytest.fixture
def client(tmp_path, monkeypatch, seeded_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
    for name in ("Fixture Collection One",):
        r = seeded_app["client"].post(
            "/api/collections",
            json={"name": name},
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
        )
        assert r.status_code == 201, r.text
    return seeded_app


def _mint_agent_pat(user_id: str, email: str, agent_id: str) -> str:
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    jwt_token = create_access_token(
        user_id=user_id, email=email, token_id=token_id, typ="agent_pat", extra_claims={"agent_id": agent_id}
    )
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="test-agent-pat",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        agent_id=agent_id,
    )
    return jwt_token


def _seed_curated_grant(*, user_id: str, marketplace: str, plugin: str) -> None:
    """Mirror of tests/test_marketplace_api.py's helper of the same name —
    a curated plugin row + a resource_grants row for the caller's group."""
    from src.db import get_system_db
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    try:
        existing = conn.execute("SELECT 1 FROM marketplace_registry WHERE id = ?", [marketplace]).fetchone()
        if not existing:
            conn.execute(
                "INSERT INTO marketplace_registry (id, name, url, registered_at) VALUES (?, ?, ?, ?)",
                [marketplace, marketplace.upper(), f"https://example.test/{marketplace}.git", datetime.now(UTC)],
            )
        meta = {"name": plugin, "version": "1.2.0", "description": "desc"}
        conn.execute(
            "INSERT INTO marketplace_plugins "
            "(marketplace_id, name, description, version, category, raw, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            [marketplace, plugin, meta["description"], meta["version"], None, json.dumps(meta), datetime.now(UTC)],
        )
        gid = UserGroupsRepository(conn).create(name=f"G-{user_id}-{marketplace}-{plugin}")["id"]
        UserGroupMembersRepository(conn).add_member(user_id, gid, source="admin")
        ResourceGrantsRepository(conn).create(
            group_id=gid, resource_type="marketplace_plugin", resource_id=f"{marketplace}/{plugin}"
        )
    finally:
        conn.close()


def _rows(listing: dict) -> list[dict]:
    return [r for t in listing["tabs"] for s in t["sections"] for r in s["rows"]]


def _seed_full_library(user_id: str) -> dict[str, str]:
    """One reachable row of every `_DETAIL_BUILDERS` kind for `user_id`,
    following the exact repository calls `tests/test_library_model.py`'s
    `_seed_rows` already uses for the same fixtures (data package + group
    grant, store entities) plus a memory domain, a recipe, and a data app —
    so a change to the seeding contract breaks that file's tests too.
    Returns the ids keyed by kind, for the caller to build `show` URLs.
    """
    from src.db import get_system_db
    from src.repositories import data_packages_repo, memory_domains_repo, recipes_repo, store_entities_repo
    from src.repositories.data_apps import DataAppsRepository
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    ids: dict[str, str] = {}
    conn = get_system_db()
    try:
        groups = UserGroupsRepository(conn)
        grp = groups.get_by_name("show-fixture-group") or groups.create(
            name="show-fixture-group", description="fixture", created_by="admin1"
        )
        UserGroupMembersRepository(conn).add_member(user_id, grp["id"], source="admin", added_by="admin1")

        pkg_id = data_packages_repo().create(
            name="Show Fixture Package",
            slug="show-fixture-package",
            description="fixture",
            icon=None,
            color=None,
            created_by="admin1",
        )
        ResourceGrantsRepository(conn).create(
            group_id=grp["id"],
            resource_type="data_package",
            resource_id=pkg_id,
            assigned_by="admin1",
        )
        ids["data_package"] = pkg_id

        dom_id = memory_domains_repo().create(
            name="Show Fixture Domain",
            slug="show-fixture-domain",
            description="fixture",
            icon=None,
            color=None,
            created_by="admin1",
        )
        ResourceGrantsRepository(conn).create(
            group_id=grp["id"],
            resource_type="memory_domain",
            resource_id=dom_id,
            assigned_by="admin1",
            # A domain with known-zero content is hidden from the Library
            # unless required (`app/library_model.py`'s `dom_counts`
            # handling) — this fixture domain has no items, so it must be
            # granted at the required tier to stay visible.
            requirement="required",
        )
        ids["memory_domain"] = dom_id

        recipe_id = recipes_repo().create(
            slug="show-fixture-recipe",
            title="Show Fixture Recipe",
            description="fixture",
            icon=None,
            color=None,
            sql_template=None,
            related_table_ids=None,
            created_by="admin1",
        )
        ResourceGrantsRepository(conn).create(
            group_id=grp["id"],
            resource_type="recipe",
            resource_id=recipe_id,
            assigned_by="admin1",
        )
        ids["recipe"] = recipe_id

        DataAppsRepository(conn).create(
            slug="show-fixture-app",
            name="Show Fixture App",
            owner_user_id=user_id,
            description="fixture",
        )
        ids["data_app"] = "show-fixture-app"

        for etype, name in (("skill", "Show Fixture Skill"),):
            entity_id = f"show-fixture-{etype}"
            store_entities_repo().create(
                id=entity_id,
                owner_user_id="admin1",
                owner_username="admin",
                type=etype,
                name=name,
                description="fixture",
                category=None,
                version="v1",
                visibility_status="approved",
            )
            ids[etype] = entity_id
    finally:
        conn.close()
    return ids


def _seed_store_plugin(user_id: str) -> str:
    """A store-published plugin — the class of `plugin` Library row C-1
    concerns: a bare store-entity id (never a marketplace_id/plugin_name
    path), the only plugin kind a non-admin can author."""
    from src.repositories import store_entities_repo

    entity_id = "show-fixture-store-plugin"
    store_entities_repo().create(
        id=entity_id,
        owner_user_id=user_id,
        owner_username="analyst",
        type="plugin",
        name="Show Fixture Store Plugin",
        description="fixture",
        category=None,
        version="v1",
        visibility_status="approved",
    )
    return entity_id


def test_unknown_kind_is_a_typed_404_with_a_hint(client):
    r = client["client"].get("/api/library/nonesuch/x", headers={"Authorization": f"Bearer {client['analyst_token']}"})
    assert r.status_code == 404
    body = r.json()["detail"]
    assert body["error"] == "not_found"
    assert "agnes library list" in body["message"]


def test_unknown_id_of_a_known_kind_is_also_not_found(client):
    r = client["client"].get(
        "/api/library/data_package/does-not-exist",
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 404
    assert r.json()["detail"]["error"] == "not_found"


def test_detail_carries_the_row_and_the_access_block(client):
    listing = (
        client["client"].get("/api/library", headers={"Authorization": f"Bearer {client['analyst_token']}"}).json()
    )
    rows = _rows(listing)
    assert rows, "fixture must produce at least one Library row"
    row = rows[0]
    r = client["client"].get(
        f"/api/library/{row['kind']}/{row['id']}",
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["row"]["key"] == row["key"]
    assert body["access"] == row["access"]
    assert isinstance(body["detail"], dict)


def test_plugin_detail_keeps_the_marketplace_detail_fields(client):
    _seed_curated_grant(user_id="analyst1", marketplace="mkt-x", plugin="alpha")
    r = client["client"].get(
        "/api/library/plugin/mkt-x/alpha",
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 200, r.text
    detail = r.json()["detail"]
    for field in ("version", "tagline", "use_cases", "skills", "agents", "commands", "mcps"):
        assert field in detail, f"`agnes marketplace detail` shows {field}; `library show` must not lose it"


def test_hidden_id_is_not_found_never_403(client):
    """A row that exists but this caller cannot reach must 404 exactly like
    a genuinely unknown id — never 403, which would leak that the id names
    something real (spec §5.1's RBAC-hidden-row rule)."""
    _seed_curated_grant(user_id="viewer1", marketplace="mkt-y", plugin="beta")
    r = client["client"].get(
        "/api/library/plugin/mkt-y/beta",
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 404
    assert r.json()["detail"]["error"] == "not_found"


def test_agent_pat_is_refused_401_not_a_scoped_read(client):
    """Same posture as `GET /api/library` (task-2-rereview NEW-1): an agent
    PAT never becomes a scope-intersected `AgentPrincipal`, so it must be
    refused rather than answered with the owner's whole Library."""
    from src.repositories import agents_repo

    agent = agents_repo().get_or_create_default("analyst1")
    token = _mint_agent_pat("analyst1", "analyst@test.com", agent["id"])
    r = client["client"].get("/api/library/data_package/x", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401, r.text
    assert r.json()["detail"] == "Agent token not valid on this surface"


def test_store_plugin_bare_id_falls_back_to_entity_detail(client):
    """C-1 (task-3-review, Critical): a `plugin` row published in the store
    (bare entity id, no `/`) must NOT dispatch to the curated marketplace
    builder — that always partitions on `/` and returns `None` for a bare
    id, which used to 404 the only plugin class a non-admin can author."""
    entity_id = _seed_store_plugin("analyst1")
    r = client["client"].get(
        f"/api/library/plugin/{entity_id}",
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 200, r.text
    detail = r.json()["detail"]
    # Store entity detail shape (app/api/store.py::_entity_to_response) —
    # not the marketplace curated shape's version/tagline/use_cases.
    assert detail["id"] == entity_id
    assert detail["type"] == "plugin"


def test_curated_plugin_still_dispatches_to_the_curated_builder(client):
    """The other half of C-1: a curated (marketplace_id/plugin_name) id
    must still resolve through the curated builder, not fall through to
    the store lookup (which would 404 on a composite id)."""
    _seed_curated_grant(user_id="analyst1", marketplace="mkt-c1", plugin="gamma")
    r = client["client"].get(
        "/api/library/plugin/mkt-c1/gamma",
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 200, r.text
    detail = r.json()["detail"]
    assert "version" in detail and "tagline" in detail


def test_skill_detail_from_the_store(client):
    ids = _seed_full_library("analyst1")
    for kind, field_id in (("skill", ids["skill"]),):
        r = client["client"].get(
            f"/api/library/{kind}/{field_id}",
            headers={"Authorization": f"Bearer {client['analyst_token']}"},
        )
        assert r.status_code == 200, r.text
        detail = r.json()["detail"]
        assert detail["id"] == field_id
        assert detail["type"] == "skill"


def test_data_package_detail_has_tables_with_synced_state(client):
    """I-2 (task-3-review): `last_synced_at` must read the real column
    (`sync_state.last_sync`), not the nonexistent `last_synced_at` — a
    synced table must report a non-null value, not silently stay null
    forever."""
    from src.db import get_system_db
    from src.repositories import sync_state_repo, table_registry_repo

    ids = _seed_full_library("analyst1")
    table_id = "show_fixture_table"
    upload_id = "collection_col_fixture_quarterly_sales_ab12cd34"
    table_registry_repo().register(
        id=table_id,
        name=table_id,
        source_type="local",
        bucket="fixture",
        source_table="fixture",
    )
    table_registry_repo().register(
        id=upload_id,
        name=upload_id,
        source_type="collection",
        bucket="col_fixture",
        source_table=upload_id,
        description="Uploaded file quarterly_sales in collection col_fixture",
    )
    conn = get_system_db()
    try:
        for member in (table_id, upload_id):
            conn.execute(
                "INSERT INTO data_package_tables (package_id, table_id) VALUES (?, ?)",
                [ids["data_package"], member],
            )
    finally:
        conn.close()
    sync_state_repo().update_sync(table_id, rows=1, file_size_bytes=1, hash="fixturehash", status="ok")

    r = client["client"].get(
        f"/api/library/data_package/{ids['data_package']}",
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 200, r.text
    detail = r.json()["detail"]
    tables = {t["id"]: t for t in detail["tables"]}
    assert table_id in tables
    assert tables[table_id]["last_synced_at"] is not None, "last_synced_at must read sync_state.last_sync"
    assert [(t["id"], t["display_name"]) for t in detail["tables"]] == [
        (upload_id, "quarterly_sales"),
        (table_id, table_id),
    ]


def test_memory_domain_detail_has_items_key(client):
    ids = _seed_full_library("analyst1")
    r = client["client"].get(
        f"/api/library/memory_domain/{ids['memory_domain']}",
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 200, r.text
    detail = r.json()["detail"]
    assert (detail["slug"], detail["requirement"], detail["in_stack"], detail["items"]) == (
        "show-fixture-domain",
        "required",
        True,
        [],
    )


def test_data_app_detail_has_state_and_url(client):
    ids = _seed_full_library("analyst1")
    r = client["client"].get(
        f"/api/library/data_app/{ids['data_app']}",
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 200, r.text
    detail = r.json()["detail"]
    assert (detail["slug"], detail["state"], detail["state_label"], detail["url"]) == (
        "show-fixture-app",
        "created",
        "not deployed",
        "/apps/show-fixture-app/",
    )


def test_data_app_hidden_id_is_not_found_never_403(client):
    """I-4: the mirror rejection for a kind whose builder has its own
    visibility logic — an app owned by someone else must 404, not 403."""
    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        DataAppsRepository(conn).create(
            slug="other-owner-app",
            name="Other Owner App",
            owner_user_id="viewer1",
            description="fixture",
        )
    finally:
        conn.close()
    r = client["client"].get(
        "/api/library/data_app/other-owner-app",
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 404
    assert r.json()["detail"]["error"] == "not_found"


def test_recipe_detail_shape(client):
    ids = _seed_full_library("analyst1")
    r = client["client"].get(
        f"/api/library/recipe/{ids['recipe']}",
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 200, r.text
    detail = r.json()["detail"]
    assert detail.get("title") == "Show Fixture Recipe" or detail.get("id") == ids["recipe"]


def test_files_collection_detail_has_files_and_formats(client):
    listing = (
        client["client"].get("/api/library", headers={"Authorization": f"Bearer {client['analyst_token']}"}).json()
    )
    files_row = next(r for r in _rows(listing) if r["kind"] == "files")
    r = client["client"].get(
        f"/api/library/files/{files_row['id']}",
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 200, r.text
    detail = r.json()["detail"]
    assert "files" in detail and "files_total" in detail


def test_files_hidden_id_is_not_found_never_403(client):
    """I-4: the mirror rejection for `files`, the other kind whose builder
    carries its own visibility logic — a collection this caller has no
    grant on must 404, not leak via a 403."""
    r = client["client"].post(
        "/api/collections",
        json={"name": "Someone Else's Collection"},
        headers={"Authorization": f"Bearer {client['viewer_token']}"},
    )
    assert r.status_code == 201, r.text
    other_collection_id = r.json()["id"]
    r = client["client"].get(
        f"/api/library/files/{other_collection_id}",
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 404
    assert r.json()["detail"]["error"] == "not_found"


def _agent_session_token(
    owner_user_id: str, owner_email: str, *, knowledge: list[tuple[str, str]] | None = None
) -> str:
    """A live `agent_session` JWT — the credential an in-sandbox agent turn
    actually holds (`app/auth/access.py::mint_agent_session_jwt`), which
    resolves to an `AgentPrincipal`, not a dict. Unlike a durable
    `agent_pat` (refused on `/api/library*` by
    `_AGENT_PAT_ALLOWED_PREFIXES`), this token DOES reach these routes —
    the `library_show` MCP tool is exactly that call."""
    from app.auth.access import mint_agent_session_jwt
    from app.chat.types import Surface
    from src.repositories import agents_repo, chat_session_repo

    agent_id = str(uuid.uuid4())
    repo = agents_repo()
    knowledge_mode = "all" if knowledge is None else "selected"
    repo.create(
        id=agent_id,
        owner_user_id=owner_user_id,
        name="Library Show Agent",
        slug=f"library-show-agent-{uuid.uuid4().hex[:8]}",
        plugins_mode="all",
        connections_mode="all",
        tables_mode=knowledge_mode,
        memory_mode=knowledge_mode,
    )
    if knowledge:
        repo.set_scope(agent_id, knowledge, granted_by=owner_user_id)
    session = chat_session_repo().create_session(user_email=owner_email, surface=Surface.WEB, agent_id=agent_id)
    return mint_agent_session_jwt(session.id)


def test_agent_session_lists_only_scoped_packages_and_memory_domains(client):
    from src.repositories import data_packages_repo, memory_domains_repo, resource_grants_repo, user_groups_repo

    ids = _seed_full_library("analyst1")
    scoped = {
        ("data_package", ids["data_package"]): "available",
        ("memory_domain", ids["memory_domain"]): "required",
    }
    group = user_groups_repo().get_by_name("show-fixture-group")
    assert group is not None
    all_granted = dict(scoped)
    for kind, repo in (("data_package", data_packages_repo()), ("memory_domain", memory_domains_repo())):
        item_id = repo.create(
            name=f"Demonstration {kind}",
            slug=f"show-excluded-{kind.replace('_', '-')}",
            description="fixture",
            icon=None,
            color=None,
            created_by="admin1",
        )
        resource_grants_repo().create(
            group_id=group["id"],
            resource_type=kind,
            resource_id=item_id,
            assigned_by="admin1",
            requirement="required",
        )
        all_granted[(kind, item_id)] = "required"

    http = client["client"]
    credentials = (
        (client["analyst_token"], all_granted),
        (_agent_session_token("analyst1", "analyst@test.com", knowledge=list(scoped)), scoped),
        (_agent_session_token("analyst1", "analyst@test.com", knowledge=[]), {}),
    )
    for token, expected_rows in credentials:
        headers = {"Authorization": f"Bearer {token}"}
        listing = http.get("/api/library", headers=headers)
        assert listing.status_code == 200, listing.text
        visible = {
            (row["kind"], row["id"]): row["access"]["requirement"]
            for row in _rows(listing.json())
            if (row["kind"], row["id"]) in all_granted
        }
        assert visible == expected_rows
        for kind, item_id in all_granted:
            detail = http.get(f"/api/library/{kind}/{item_id}", headers=headers)
            expected_status = 200 if (kind, item_id) in expected_rows else 404
            assert detail.status_code == expected_status, detail.text


def test_agent_session_show_never_500s_on_any_visible_kind(client):
    """Devin #2529 (SECURITY/BUG): `get_library_item` used to hand the raw
    `AgentPrincipal` to owner-oriented, dict-only detail builders
    (`entity_detail_payload`, `recipe_detail_payload`, `app_detail_payload`,
    `curated_detail_payload`), which subscript `user["id"]` on a frozen
    dataclass — an unhandled 500 for every skill/plugin/recipe/data-app row
    an agent session can see, and, for any builder deriving access from that
    human identity, a read wider than the agent's own intersection.

    Every kind an agent session can list must answer 200 (detail possibly
    withheld), never 500."""
    _seed_full_library("analyst1")
    _seed_store_plugin("analyst1")
    _seed_curated_grant(user_id="analyst1", marketplace="mkt-agent", plugin="delta")
    token = _agent_session_token("analyst1", "analyst@test.com")
    listing = client["client"].get("/api/library", headers={"Authorization": f"Bearer {token}"})
    assert listing.status_code == 200, listing.text
    rows = _rows(listing.json())
    assert rows, "the agent session must see at least one Library row"
    for row in rows:
        r = client["client"].get(
            f"/api/library/{row['kind']}/{row['id']}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r.status_code == 200, f"{row['kind']}/{row['id']} -> {r.status_code}: {r.text}"


def test_agent_session_show_withholds_owner_scoped_detail(client):
    """The other half: a builder that cannot honour an `AgentPrincipal`
    must return the row WITHOUT detail rather than re-deriving access from
    the agent owner's human identity. `detail` is `None` (and `row`/`access`
    are the agent's own scope-intersected values), never the owner's
    detail model."""
    ids = _seed_full_library("analyst1")
    token = _agent_session_token("analyst1", "analyst@test.com")
    r = client["client"].get(
        f"/api/library/skill/{ids['skill']}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["detail"] is None
    assert body["row"]["id"] == ids["skill"]


def _seed_many_skills(user_id: str, count: int) -> list[str]:
    """`count` approved store skills, newest last — enough to cross the
    repository's own page size."""
    from src.repositories import store_entities_repo

    repo = store_entities_repo()
    ids = []
    repo.conn.execute("BEGIN TRANSACTION")
    try:
        for i in range(count):
            entity_id = f"bulk-skill-{i:05d}"
            repo.create(
                id=entity_id,
                owner_user_id=user_id,
                owner_username="analyst",
                type="skill",
                name=f"Bulk Skill {i:05d}",
                description="fixture",
                category=None,
                version="v1",
                visibility_status="approved",
            )
            ids.append(entity_id)
        repo.conn.execute("COMMIT")
    except BaseException:
        repo.conn.execute("ROLLBACK")
        raise
    return ids


def test_every_store_entity_is_listed_past_the_repository_page_size(client):
    """Devin #2529 round 13: the sweep took ONE page of 1 000 and dropped the
    repository's `total`, so on a bigger instance the rest were in no
    listing at all."""
    from app.library_model import _STORE_PAGE_SIZE

    total = _STORE_PAGE_SIZE + 1
    seeded = set(_seed_many_skills("analyst1", total))
    # Through the model rather than the route: the API caps `limit` at 200
    # per page, and what this pins is that the SWEEP sees every row, not how
    # many of them one page carries.
    from app.auth_context import build_auth_context
    from app.library_model import LibraryQuery, build_library_model

    auth = build_auth_context({"id": "analyst1", "email": "analyst@test.com"})
    model = build_library_model(auth, LibraryQuery(section="skill", limit=0), conn=None)
    listed = {str(row.wire["id"]) for row in model["rows"] if row.wire["kind"] == "skill"}
    assert seeded <= listed, f"{len(seeded - listed)} skills missing from the Library"


def test_show_and_membership_work_for_an_entity_past_the_page_size(client):
    """The same cap made `show`/`add`/`remove` answer "not found" for those
    rows, because `_resolve_row` rebuilds the same list."""
    from app.library_model import _STORE_PAGE_SIZE

    ids = _seed_many_skills("analyst1", _STORE_PAGE_SIZE + 1)
    last = ids[-1]
    auth = {"Authorization": f"Bearer {client['analyst_token']}"}

    shown = client["client"].get(f"/api/library/skill/{last}", headers=auth)
    assert shown.status_code == 200, shown.text
    assert shown.json()["row"]["id"] == last

    added = client["client"].post(f"/api/library/skill/{last}/membership", headers=auth)
    assert added.status_code in (200, 201), added.text
    removed = client["client"].delete(f"/api/library/skill/{last}/membership", headers=auth)
    assert removed.status_code == 200, removed.text


def test_a_single_row_lookup_does_not_sweep_the_other_sections(client, monkeypatch):
    """Devin #2529 round 13: `show` rebuilt the caller's WHOLE Library —
    including the store sweep, which now pages to exhaustion — to answer
    about one id. A single-row lookup sweeps only its own section."""
    import app.library_model as model

    ids = _seed_many_skills("analyst1", 3)
    _seed_full_library("analyst1")
    auth = {"Authorization": f"Bearer {client['analyst_token']}"}

    calls: list[str] = []
    real = model._all_store_entities
    monkeypatch.setattr(
        model,
        "_all_store_entities",
        lambda etype, uid, granted=frozenset(): calls.append(etype) or real(etype, uid, granted),
    )

    r = client["client"].get(f"/api/library/skill/{ids[0]}", headers=auth)
    assert r.status_code == 200, r.text
    assert calls == ["skill"], f"a skill lookup swept {calls}"

    calls.clear()
    listing = client["client"].get("/api/library", headers=auth)
    assert listing.status_code == 200
    assert calls == ["skill", "plugin"], "a LISTING still sweeps everything (counts are whole-Library)"


def _seed_private_entity_granted_to(user_id: str, *, entity_id: str, owner: str = "viewer1") -> None:
    """A PRIVATE store skill somebody else owns, shared with a group
    `user_id` belongs to — the third visibility leg (`store_entity` grant)
    the Store's own listing honours."""
    from src.db import get_system_db
    from src.repositories import store_entities_repo
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    store_entities_repo().create(
        id=entity_id,
        owner_user_id=owner,
        owner_username="viewer",
        type="skill",
        name="Shared Private Skill",
        description="fixture",
        category=None,
        version="v1",
        # NOT approved: `hidden` is the private-but-shareable state the
        # `store_entity` grant exists for — private means "not everyone",
        # not "nobody but me" (app/api/store.py::_is_granted).
        visibility_status="hidden",
    )
    conn = get_system_db()
    try:
        gid = UserGroupsRepository(conn).create(name=f"store-grant-{entity_id}")["id"]
        UserGroupMembersRepository(conn).add_member(user_id, gid, source="admin")
        ResourceGrantsRepository(conn).create(group_id=gid, resource_type="store_entity", resource_id=entity_id)
    finally:
        conn.close()


def test_a_privately_shared_store_entity_is_in_the_library(client):
    """Devin #2529 round 14: the sweep asked for approved-or-owned only, so
    an item shared with the caller's group was absent from the Library while
    its own detail and install guards accepted that group's members."""
    entity_id = "granted-private-skill"
    _seed_private_entity_granted_to("analyst1", entity_id=entity_id)
    auth = {"Authorization": f"Bearer {client['analyst_token']}"}

    listing = client["client"].get("/api/library", params={"section": "skill"}, headers=auth)
    assert listing.status_code == 200, listing.text
    assert entity_id in {r["id"] for r in _rows(listing.json())}


def test_a_privately_shared_store_entity_resolves_for_show_and_membership(client):
    entity_id = "granted-private-skill-2"
    _seed_private_entity_granted_to("analyst1", entity_id=entity_id)
    auth = {"Authorization": f"Bearer {client['analyst_token']}"}

    shown = client["client"].get(f"/api/library/skill/{entity_id}", headers=auth)
    assert shown.status_code == 200, shown.text
    assert shown.json()["row"]["id"] == entity_id

    added = client["client"].post(f"/api/library/skill/{entity_id}/membership", headers=auth)
    assert added.status_code in (200, 201), added.text
    removed = client["client"].delete(f"/api/library/skill/{entity_id}/membership", headers=auth)
    assert removed.status_code == 200, removed.text


def test_a_private_entity_nobody_granted_stays_invisible(client):
    """The other half of the rule: the grant is what makes it visible, not
    the mere fact that it is private."""
    from src.repositories import store_entities_repo

    store_entities_repo().create(
        id="ungranted-private-skill",
        owner_user_id="viewer1",
        owner_username="viewer",
        type="skill",
        name="Nobody's Business",
        description="fixture",
        category=None,
        version="v1",
        visibility_status="pending",
    )
    auth = {"Authorization": f"Bearer {client['analyst_token']}"}
    listing = client["client"].get("/api/library", params={"section": "skill"}, headers=auth)
    assert "ungranted-private-skill" not in {r["id"] for r in _rows(listing.json())}
    assert client["client"].get("/api/library/skill/ungranted-private-skill", headers=auth).status_code == 404


# ---------------------------------------------------------------------------
# TEAG-128 — the API row's own `sharing.kind` must follow a `resource_grants`
# share on a store entity, not just `visibility_status`. The sharing dialog's
# own PUT/GET response already got this right; the Library row (this file's
# whole reason to exist) did not, and repainted "Private" on the very next
# poll.
# ---------------------------------------------------------------------------


def test_a_privately_shared_store_entity_reads_shared_with_me_not_private(client):
    """The recipient's row must say `shared_with_me`, not fall back to the
    unapproved entity's own `visibility_status` default of private."""
    entity_id = "granted-private-skill-sharing-kind"
    _seed_private_entity_granted_to("analyst1", entity_id=entity_id)
    auth = {"Authorization": f"Bearer {client['analyst_token']}"}

    listing = client["client"].get("/api/library", params={"section": "skill"}, headers=auth)
    assert listing.status_code == 200, listing.text
    row = next(r for r in _rows(listing.json()) if r["id"] == entity_id)
    assert row["sharing"]["kind"] == "shared_with_me", row["sharing"]


def test_an_everyone_shared_store_entity_reads_everyone_on_the_owners_own_row(client):
    """Sharing the caller's OWN unapproved entity with Everyone via the real
    sharing endpoint must repaint the API row too — the exact regression:
    the badge read "Private" again on the very next `/api/library` poll,
    even though the PUT's own response already said `workspace`."""
    from src.grant_scopes import EVERYONE_TARGET_ID
    from src.repositories import store_entities_repo

    entity_id = "owner-everyone-shared-skill"
    store_entities_repo().create(
        id=entity_id,
        owner_user_id="analyst1",
        owner_username="analyst1",
        type="skill",
        name="Owner Everyone Shared",
        description="fixture",
        category=None,
        version="v1",
        visibility_status="hidden",
    )
    auth = {"Authorization": f"Bearer {client['analyst_token']}"}
    put = client["client"].put(
        f"/api/sharing/store_entity/{entity_id}", json={"group_ids": [EVERYONE_TARGET_ID]}, headers=auth
    )
    assert put.status_code == 200, put.text

    listing = client["client"].get("/api/library", params={"section": "skill"}, headers=auth)
    assert listing.status_code == 200, listing.text
    row = next(r for r in _rows(listing.json()) if r["id"] == entity_id)
    assert row["sharing"]["kind"] == "everyone", row["sharing"]
