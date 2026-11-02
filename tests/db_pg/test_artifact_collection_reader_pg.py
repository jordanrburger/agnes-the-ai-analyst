from dataclasses import replace

import pytest
import sqlalchemy as sa

from app.auth.session_principal import AgentPrincipal
from src.artifacts.collections import Collections, incarnation
from src.artifacts.errors import ArtifactError
from src.models.artifacts import Artifact
from src.repositories.artifact_collections_pg import ArtifactCollectionsPgRepository
from src.repositories.artifacts_pg import ArtifactsPgRepository


@pytest.fixture
def collection(pg_engine_with_schema, monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True})
    monkeypatch.setattr("app.switches.switch_value", lambda name, **kwargs: True)
    with pg_engine_with_schema.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email, created_at) VALUES ('curator', 'curator@example.com', now())")
        )
        for aid in ("collection", "visible", "hidden", "new-hidden"):
            conn.execute(
                sa.insert(Artifact).values(
                    id=aid,
                    share_id=f"share-{aid}",
                    title=aid,
                    owner_user_id="curator",
                    created_by_agent_id="curator-agent" if aid == "collection" else None,
                )
            )
    repo = ArtifactCollectionsPgRepository(pg_engine_with_schema)
    svc = Collections(repo, ArtifactsPgRepository(pg_engine_with_schema))
    principal = AgentPrincipal(
        session_id="curation-session",
        agent_id="curator-agent",
        owner_user_id="curator",
        owner_email="curator@example.com",
        intersection={"artifact": frozenset({"collection", "visible"})},
    )
    svc.enable(user=principal, artifact_id="collection")
    return svc, principal


def _change(svc, principal, state, members):
    return svc.curate(
        user=principal,
        artifact_id="collection",
        base_revision=state["revision"],
        base_incarnation=state["incarnation"],
        home_mode="index",
        index_layout="list",
        members=members,
    )


@pytest.mark.parametrize("status", ["draft", "final"])
def test_atomic_curation_rejects_stale_legacy_changes_and_preserves_noops(collection, status):
    svc, principal = collection
    with svc.repo.engine.begin() as conn:
        conn.execute(sa.update(Artifact).where(Artifact.id == "collection").values(status=status))
    before = svc.curation(user=principal, artifact_id="collection")
    svc.put_member(user=principal, artifact_id="collection", member_artifact_id="visible")
    current = svc.curation(user=principal, artifact_id="collection")
    assert current["revision"] == before["revision"] + 1
    svc.put_member(user=principal, artifact_id="collection", member_artifact_id="visible")
    assert svc.curation(user=principal, artifact_id="collection")["revision"] == current["revision"]
    with pytest.raises(ArtifactError) as stale:
        _change(svc, principal, before, [])
    assert (stale.value.status, stale.value.code) == (409, "collection_curation_conflict")
    changed = _change(svc, principal, current, [{"id": "visible", "group_label": "Methods"}])
    assert (changed["home_mode"], changed["index_layout"], changed["members"]) == (
        "index",
        "list",
        [{"id": "visible", "group_label": "Methods"}],
    )
    assert changed["revision"] == current["revision"] + 1
    assert _change(svc, principal, changed, changed["members"])["revision"] == changed["revision"]
    svc.remove_member(user=principal, artifact_id="collection", member_artifact_id="visible")
    assert svc.curation(user=principal, artifact_id="collection")["revision"] == changed["revision"] + 1
    assert svc.artifacts.get("collection")["status"] == status


@pytest.mark.parametrize("unavailable", ["revoked", "trashed"])
def test_partial_curation_never_deletes_an_unreadable_existing_member(collection, unavailable):
    svc, principal = collection
    full = replace(principal, intersection={"artifact": frozenset({"collection", "visible", "hidden"})})
    svc.put_member(user=full, artifact_id="collection", member_artifact_id="hidden")
    complete = svc.curation(user=full, artifact_id="collection")
    complete_members = [{"id": "hidden", "group_label": "Methods"}]
    assert complete["members"] == [{"id": "hidden", "group_label": None}]
    if unavailable == "trashed":
        with svc.repo.engine.begin() as conn:
            conn.execute(sa.update(Artifact).where(Artifact.id == "hidden").values(status="trashed"))
    state = svc.curation(user=principal, artifact_id="collection")
    assert state["partial"] and state["members"] == []
    for members in ([], complete_members):
        with pytest.raises(ArtifactError) as refusal:
            _change(svc, principal, complete, members)
        assert (refusal.value.status, refusal.value.code) == (409, "collection_curation_conflict")
    assert svc.repo.has_member("collection", "hidden")
    for new_id in ("new-hidden", "not-a-real-artifact"):
        with pytest.raises(ArtifactError) as new_member:
            _change(svc, principal, complete, [{"id": new_id, "group_label": None}])
        assert (new_member.value.status, new_member.value.code) == (404, "not_found")


def test_disable_reenable_invalidates_revision_zero_even_in_one_transaction(collection):
    svc, principal = collection
    before = svc.curation(user=principal, artifact_id="collection")
    with svc.repo.engine.begin() as conn:
        svc.repo.disable("collection", conn=conn)
        recreated = svc.repo.enable("collection", "curator", conn=conn)
    assert recreated["revision"] == before["revision"] == 0
    assert incarnation(recreated) != before["incarnation"]
    with pytest.raises(ArtifactError) as refusal:
        _change(svc, principal, before, [])
    assert refusal.value.code == "collection_curation_conflict"


def test_index_batches_current_heads_and_keeps_a_bounded_knowledge_preview_above_cap(collection):
    from src.models.artifacts import ArtifactVersion

    svc, principal = collection
    ids = [f"batch-{number:04d}" for number in range(1001)]
    with svc.repo.engine.begin() as conn:
        conn.execute(
            sa.insert(Artifact),
            [
                {"id": key, "share_id": f"share-{key}", "title": key, "owner_user_id": "curator", "head_version": 1}
                for key in ids
            ],
        )
        conn.execute(
            sa.insert(ArtifactVersion),
            [
                {
                    "artifact_id": key,
                    "number": 1,
                    "title": key,
                    "source_type": "markdown",
                    "state": "live",
                    "html_key": f"{key}/v1.html",
                    "summary": f"Summary {key}",
                }
                for key in ids
            ],
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_collection_members (collection_artifact_id, member_artifact_id, position) VALUES ('collection', :id, :position)"
            ),
            [{"id": key, "position": number} for number, key in enumerate(ids[:1])],
        )
    reader = replace(principal, intersection={"artifact": frozenset({"collection", *ids[:1000]})})
    statements = []

    def query(_conn, _cursor, statement, _params, _context, _many):
        statements.append(statement)

    sa.event.listen(svc.repo.engine, "before_cursor_execute", query)
    try:
        single = svc.index(user=reader, artifact_id="collection", limit=1)
        first_count = len(statements)
        with svc.repo.engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_collection_members (collection_artifact_id, member_artifact_id, position) VALUES ('collection', :id, :position)"
                ),
                [{"id": key, "position": number} for number, key in enumerate(ids[1:1000], start=1)],
            )
        statements.clear()
        many = svc.index(user=reader, artifact_id="collection", limit=1)
        assert len(statements) == first_count
        assert single["groups"][0]["items"][0]["id"] == many["groups"][0]["items"][0]["id"] == ids[0]
        assert many["next_offset"] == 1
    finally:
        sa.event.remove(svc.repo.engine, "before_cursor_execute", query)
    svc.repo.put_member("collection", ids[1000], position=1000, created_by="curator")
    with pytest.raises(ArtifactError) as overcap:
        svc.index(user=reader, artifact_id="collection")
    assert (overcap.value.status, overcap.value.code) == (409, "collection_index_too_large")
    preview = svc.knowledge_index(user=reader, artifact_id="collection")
    assert preview["index_error"] == "collection_index_too_large" and preview["partial"]
    assert sum(len(group["items"]) for group in preview["groups"]) == 100
    assert preview["next_offset"] is None


def test_bulk_authority_keeps_read_grants_and_delegated_intersection(collection, monkeypatch):
    from app.artifacts.access import effective_levels
    from src.models.artifacts import ArtifactGrant, ArtifactUserGrant
    from src.models.rbac import ResourceGrant, UserGroup, UserGroupMember
    from src.repositories.user_group_members_pg import UserGroupMembersPgRepository

    svc, principal = collection
    with svc.repo.engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email, created_at) VALUES ('batch-reader', 'reader@example.com', now())")
        )
        conn.execute(
            sa.insert(UserGroup),
            [{"id": "member-group", "name": "Members"}, {"id": "carrier-group", "name": "Carrier"}],
        )
        conn.execute(sa.insert(UserGroupMember).values(user_id="batch-reader", group_id="member-group", source="admin"))
        conn.execute(
            sa.insert(ResourceGrant),
            [
                {
                    "id": "read-group",
                    "group_id": "member-group",
                    "resource_type": "artifact",
                    "resource_id": "visible",
                    "scope": None,
                },
                {
                    "id": "read-everyone",
                    "group_id": "carrier-group",
                    "resource_type": "artifact",
                    "resource_id": "hidden",
                    "scope": "everyone",
                },
            ],
        )
        conn.execute(
            sa.insert(ArtifactUserGrant).values(artifact_id="new-hidden", user_id="batch-reader", level="read")
        )
    membership = UserGroupMembersPgRepository(svc.repo.engine)
    monkeypatch.setattr("src.repositories.user_group_members_repo", lambda: membership)
    metadata = svc.artifacts.get_many(["collection", "visible", "hidden", "new-hidden"])
    reader = {"id": "batch-reader", "is_admin": False}
    assert effective_levels(reader, metadata, repo=svc.artifacts) == {
        "collection": None,
        "visible": "read",
        "hidden": "read",
        "new-hidden": "read",
    }
    assert effective_levels(principal, metadata, repo=svc.artifacts) == {
        "collection": "owner",
        "visible": "read",
        "hidden": None,
        "new-hidden": None,
    }
    with svc.repo.engine.begin() as conn:
        conn.execute(sa.insert(ArtifactGrant).values(artifact_id="new-hidden", group_id="member-group", level="manage"))
    assert effective_levels(reader, metadata, repo=svc.artifacts)["new-hidden"] == "manage"


def test_compact_curation_preserves_omitted_navigation_preference(collection):
    svc, principal = collection
    state = svc.curation(user=principal, artifact_id="collection")
    assert state["navigation_enabled"] is True
    changed = svc.curate(
        user=principal,
        artifact_id="collection",
        base_revision=state["revision"],
        base_incarnation=state["incarnation"],
        home_mode="index",
        index_layout="compact",
        members=[],
        navigation_enabled=False,
    )
    assert (changed["index_layout"], changed["navigation_enabled"], changed["revision"]) == (
        "compact",
        False,
        state["revision"] + 1,
    )
    legacy = _change(svc, principal, changed, [])
    assert legacy["navigation_enabled"] is False
    unchanged = _change(svc, principal, legacy, [])
    assert unchanged["revision"] == legacy["revision"]


def test_navigation_pages_migration_downgrade_preserves_markdown_companions(pg_engine):
    from pathlib import Path

    from alembic import command
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    from tests.db_pg._schema_replay import migrate_to_head

    root = Path(__file__).resolve().parents[2]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email) VALUES ('nav-migration-owner', 'nav-migration@example.com')")
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, title, owner_user_id) VALUES ('nav-migration-artifact', 'nav-migration-share', 'Migration', 'nav-migration-owner')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_collections (artifact_id, index_layout, navigation_enabled) VALUES ('nav-migration-artifact', 'compact', false)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_pages (id, artifact_id, title) VALUES ('nav-migration-page', 'nav-migration-artifact', 'HTML')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_page_versions (page_id, number, title, html_key, source_key, source_type) VALUES ('nav-migration-page', 1, 'HTML', 'page/index.html', 'page/source.md', 'html')"
            )
        )
    navigation_revision = ScriptDirectory.from_config(cfg).get_revision("0457_artifact_navigation_pages")
    assert navigation_revision is not None
    parent_revision = navigation_revision.down_revision
    assert isinstance(parent_revision, str)
    command.downgrade(cfg, parent_revision)
    with pg_engine.connect() as conn:
        assert (
            conn.execute(
                sa.text("SELECT index_layout FROM artifact_collections WHERE artifact_id = 'nav-migration-artifact'")
            ).scalar_one()
            == "cards"
        )
        assert (
            conn.execute(
                sa.text("SELECT source_key FROM artifact_page_versions WHERE page_id = 'nav-migration-page'")
            ).scalar_one()
            == "page/source.md"
        )
    command.upgrade(cfg, "head")
    with pg_engine.connect() as conn:
        row = conn.execute(
            sa.text(
                "SELECT index_layout, navigation_enabled FROM artifact_collections WHERE artifact_id = 'nav-migration-artifact'"
            )
        ).one()
        assert tuple(row) == ("cards", True)
        assert (
            conn.execute(
                sa.text("SELECT source_type FROM artifact_page_versions WHERE page_id = 'nav-migration-page'")
            ).scalar_one()
            == "markdown"
        )


def _map_repositories(collection, monkeypatch):
    from src.models.artifacts import ArtifactVersion
    from src.repositories.artifact_pages_pg import ArtifactPagesPgRepository

    svc, principal = collection
    with svc.repo.engine.begin() as conn:
        conn.execute(sa.update(Artifact).values(head_version=1))
        conn.execute(
            sa.insert(ArtifactVersion),
            [
                {
                    "artifact_id": aid,
                    "number": 1,
                    "title": aid,
                    "source_type": "markdown",
                    "state": "live",
                    "html_key": f"{aid}/v1.html",
                }
                for aid in ("collection", "visible", "hidden", "new-hidden")
            ],
        )
    pages = ArtifactPagesPgRepository(svc.repo.engine)
    monkeypatch.setattr("src.repositories.artifact_collections_repo", lambda: svc.repo)
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: svc.artifacts)
    monkeypatch.setattr("src.repositories.artifact_pages_repo", lambda: pages)
    monkeypatch.setattr("app.artifacts.access._group_ids", lambda user_id: [])
    return svc, principal, pages


def test_map_locked_title_is_terminal_and_duplicate_paths_survive(collection, monkeypatch):
    from src.artifacts.collection_map import MapAccess, snapshot

    svc, _, pages = _map_repositories(collection, monkeypatch)
    svc.repo.enable("visible", "curator")
    svc.repo.enable("hidden", "curator")
    for parent, child in (
        ("collection", "visible"),
        ("collection", "hidden"),
        ("collection", "new-hidden"),
        ("visible", "new-hidden"),
        ("visible", "collection"),
        ("hidden", "new-hidden"),
    ):
        svc.repo.put_member(parent, child, position=0, created_by="curator")
    visited = []
    original_members = svc.repo.navigation_members
    original_pages = pages.navigation_pages

    def members(artifact_id, **kwargs):
        visited.append(("members", artifact_id))
        return original_members(artifact_id, **kwargs)

    def page_rows(artifact_id, **kwargs):
        visited.append(("pages", artifact_id))
        return original_pages(artifact_id, **kwargs)

    monkeypatch.setattr(svc.repo, "navigation_members", members)
    monkeypatch.setattr(pages, "navigation_pages", page_rows)
    result = snapshot(
        user=None,
        root=svc.artifacts.get("collection"),
        authorize=lambda rows: {
            key: MapAccess(
                key != "hidden", "Reader" if key != "hidden" else None, "no_access" if key == "hidden" else None
            )
            for key in rows
        },
        current_path=["share-collection", "share-visible", "share-new-hidden"],
    )
    locked = next(node for node in result["nodes"] if node["artifact_id"] == "hidden")
    assert locked["title"] == "hidden" and locked["locked"] and locked["role"] is None
    assert locked["access_url"] is None and locked["action_label"] is None
    assert locked["request_access_url"] is None and "/p/share-hidden?" in locked["url"]
    readable = next(node for node in result["nodes"] if node["artifact_id"] == "visible")
    assert readable["role"] == "Reader" and not readable["locked"] and "/p/share-visible?" in readable["url"]
    assert not locked["has_more"] and locked["explore_url"] is None
    assert ("members", "hidden") not in visited and ("pages", "hidden") not in visited
    assert sum(node["artifact_id"] == "new-hidden" for node in result["nodes"]) == 2
    assert any(node["cycle"] for node in result["nodes"])
    assert next(node for node in result["nodes"] if node["current"])["id"] == result["current_id"]
    assert "share-hidden/share-new-hidden" not in str(result)


def test_map_branch_continuation_and_current_page_version(collection, monkeypatch):
    from urllib.parse import parse_qs, urlsplit

    from src.artifacts.collection_map import MapAccess, snapshot
    from src.models.artifacts import ArtifactPage, ArtifactPageVersion

    svc, _, _ = _map_repositories(collection, monkeypatch)
    for position, aid in enumerate(("visible", "hidden", "new-hidden")):
        svc.repo.put_member("collection", aid, position=position, created_by="curator")
    with svc.repo.engine.begin() as conn:
        conn.execute(
            sa.insert(ArtifactPage).values(id="ap_current", artifact_id="visible", title="Latest title", head_version=2)
        )
        conn.execute(
            sa.insert(ArtifactPageVersion),
            [
                {
                    "page_id": "ap_current",
                    "number": number,
                    "title": title,
                    "state": "live",
                    "source_key": f"p{number}.md",
                    "html_key": f"p{number}.html",
                }
                for number, title in ((1, "Shown title"), (2, "Latest title"))
            ],
        )
        conn.execute(
            sa.insert(ArtifactPage),
            [
                {
                    "id": f"ap_mixed_{number}",
                    "artifact_id": "collection",
                    "title": f"Mixed {number}",
                    "position": number,
                    "head_version": 1,
                }
                for number in range(5)
            ],
        )
        conn.execute(
            sa.insert(ArtifactPageVersion),
            [
                {
                    "page_id": f"ap_mixed_{number}",
                    "number": 1,
                    "title": f"Mixed {number}",
                    "state": "live",
                    "source_key": f"mixed{number}.md",
                    "html_key": f"mixed{number}.html",
                }
                for number in range(5)
            ],
        )
    result = snapshot(
        user=None,
        root=svc.artifacts.get("collection"),
        limit=1,
        current_path=["share-collection", "share-visible"],
        current_page_id="ap_current",
        current_version=1,
        authorize=lambda rows: {key: MapAccess(True, "Reader") for key in rows},
    )
    current = next(node for node in result["nodes"] if node["current"])
    assert current["title"] == "Shown title" and current["kind"] == "page"
    assert "/pages/ap_current/v/1?" in current["url"]
    assert result["has_more"] and "offset=1" in result["next_url"]
    root = next(node for node in result["nodes"] if node["parent_id"] is None)
    assert root["has_more"] and "offset=1" in root["explore_url"]
    seen_pages = set()
    seen_members = set()
    offset = 0
    offsets = []
    while True:
        offsets.append(offset)
        assert len(offsets) <= 5
        batch = snapshot(
            user=None,
            root=svc.artifacts.get("collection"),
            limit=1,
            offset=offset,
            authorize=lambda rows: {key: MapAccess(True, "Reader") for key in rows},
        )
        direct = [node for node in batch["nodes"] if node["parent_id"] == "share-collection"]
        seen_pages.update(node["page_id"] for node in direct if node["page_id"] is not None)
        seen_members.update(node["artifact_id"] for node in direct if node["page_id"] is None)
        if batch["next_url"] is None:
            assert not batch["has_more"]
            break
        offset = int(parse_qs(urlsplit(batch["next_url"]).query)["offset"][0])
    assert offsets == [0, 1, 2, 3, 4]
    assert seen_pages == {f"ap_mixed_{number}" for number in range(5)}
    assert seen_members == {"visible", "hidden", "new-hidden"}
    with pytest.raises(ArtifactError):
        snapshot(
            user=None,
            root=svc.artifacts.get("collection"),
            current_path=["share-collection", "share-new-hidden", "share-visible"],
            authorize=lambda rows: {key: MapAccess(True, "Reader") for key in rows},
        )


def test_map_preference_preserves_omitted_value_and_enforces_rollout(collection, monkeypatch):
    svc, principal = collection
    before = svc.curation(user=principal, artifact_id="collection")
    opened = svc.curate(
        user=principal,
        artifact_id="collection",
        base_revision=before["revision"],
        base_incarnation=before["incarnation"],
        home_mode=before["home_mode"],
        index_layout=before["index_layout"],
        members=[],
        map_initially_open=True,
    )
    assert opened["map_initially_open"] and opened["revision"] == before["revision"] + 1
    assert _change(svc, principal, opened, [])["map_initially_open"]
    monkeypatch.setattr("app.switches.switch_value", lambda name, **kwargs: name != "artifact_collection_map")
    state = svc.curation(user=principal, artifact_id="collection")
    assert not state["map_enabled"] and state["map_initially_open"]
    with pytest.raises(ArtifactError) as disabled:
        svc.curate(
            user=principal,
            artifact_id="collection",
            base_revision=state["revision"],
            base_incarnation=state["incarnation"],
            home_mode=state["home_mode"],
            index_layout=state["index_layout"],
            members=[],
            map_initially_open=False,
        )
    assert disabled.value.code == "artifact_collection_map_disabled"


def test_map_occurrence_cap_keeps_current_path_and_explicit_continuations(collection, monkeypatch):
    from src.artifacts.collection_map import MapAccess, snapshot
    from src.models.artifacts import ArtifactVersion

    svc, _, _ = _map_repositories(collection, monkeypatch)
    branches = [f"branch-{number:03d}" for number in range(100)]
    ids = [*branches, *[f"leaf-{number:03d}" for number in range(5)]]
    with svc.repo.engine.begin() as conn:
        conn.execute(
            sa.insert(Artifact),
            [
                {"id": aid, "share_id": f"share-{aid}", "title": aid, "owner_user_id": "curator", "head_version": 1}
                for aid in ids
            ],
        )
        conn.execute(
            sa.insert(ArtifactVersion),
            [
                {
                    "artifact_id": aid,
                    "number": 1,
                    "title": aid,
                    "source_type": "markdown",
                    "state": "live",
                    "html_key": f"{aid}.html",
                }
                for aid in ids
            ],
        )
    for position, branch in enumerate(branches):
        svc.repo.enable(branch, "curator")
        svc.repo.put_member("collection", branch, position=position, created_by="curator")
        for leaf in ids[-5:]:
            svc.repo.put_member(branch, leaf, position=0, created_by="curator")
    result = snapshot(
        user=None,
        root=svc.artifacts.get("collection"),
        limit=100,
        current_path=["share-collection", "share-branch-099", "share-leaf-004"],
        authorize=lambda rows: {key: MapAccess(True, "Reader") for key in rows},
    )
    assert len(result["nodes"]) == 400 and result["partial"]
    assert any(node["current"] for node in result["nodes"])
    assert any(node["has_more"] and node["explore_url"] for node in result["nodes"])
    assert len({node["id"] for node in result["nodes"]}) == 400


def test_map_default_authority_retains_delegated_intersection(collection, monkeypatch):
    from src.artifacts.collection_map import snapshot

    svc, principal, _ = _map_repositories(collection, monkeypatch)
    svc.repo.put_member("collection", "visible", position=0, created_by="curator")
    svc.repo.put_member("collection", "hidden", position=1, created_by="curator")
    result = snapshot(user=principal, root=svc.artifacts.get("collection"))
    roles = {node["artifact_id"]: (node["role"], node["locked"]) for node in result["nodes"]}
    assert roles == {"collection": ("Owner", False), "visible": ("Reader", False), "hidden": (None, True)}
    assert result["root"]["settings_url"] is None
    with pytest.raises(ArtifactError) as refused:
        snapshot(user={"id": "someone-else", "is_admin": True}, root=svc.artifacts.get("collection"))
    assert refused.value.status == 404


@pytest.mark.parametrize("terminal_collection", [False, True])
def test_map_depth_boundary_page_continuation_is_reachable(collection, monkeypatch, terminal_collection):
    from urllib.parse import parse_qs, urlsplit

    from src.artifacts.collection_map import MapAccess, parse_path, snapshot
    from src.models.artifacts import ArtifactPage, ArtifactPageVersion, ArtifactVersion

    svc, _, _ = _map_repositories(collection, monkeypatch)
    ids = [f"depth-{number}" for number in range(1, 8)]
    with svc.repo.engine.begin() as conn:
        conn.execute(
            sa.insert(Artifact),
            [
                {"id": aid, "share_id": f"share-{aid}", "title": aid, "owner_user_id": "curator", "head_version": 1}
                for aid in ids
            ],
        )
        conn.execute(
            sa.insert(ArtifactVersion),
            [
                {
                    "artifact_id": aid,
                    "number": 1,
                    "title": aid,
                    "source_type": "markdown",
                    "state": "live",
                    "html_key": f"{aid}.html",
                }
                for aid in ids
            ],
        )
        conn.execute(
            sa.insert(ArtifactPage),
            [
                {
                    "id": f"ap_depth_{number}",
                    "artifact_id": ids[-1],
                    "title": f"Page {number}",
                    "position": number,
                    "head_version": 1,
                }
                for number in range(6)
            ],
        )
        conn.execute(
            sa.insert(ArtifactPageVersion),
            [
                {
                    "page_id": f"ap_depth_{number}",
                    "number": 1,
                    "title": f"Page {number}",
                    "state": "live",
                    "source_key": f"page{number}.md",
                    "html_key": f"page{number}.html",
                }
                for number in range(6)
            ],
        )
    for aid in ids[:-1]:
        svc.repo.enable(aid, "curator")
    if terminal_collection:
        svc.repo.enable(ids[-1], "curator")
        svc.repo.put_member(ids[-1], "visible", position=0, created_by="curator")
    for parent, child in zip(["collection", *ids[:-1]], ids, strict=True):
        svc.repo.put_member(parent, child, position=0, created_by="curator")

    def authorize(rows):
        return {key: MapAccess(True, "Reader") for key in rows}

    result = snapshot(user=None, root=svc.artifacts.get("collection"), authorize=authorize)
    terminal = next(node for node in result["nodes"] if node["artifact_id"] == ids[-1] and node["page_id"] is None)
    assert terminal["has_more"]
    url = urlsplit(terminal["explore_url"])
    query = parse_qs(url.query)
    root_share = url.path.split("/")[2]
    assert root_share == (f"share-{ids[-1]}" if terminal_collection else "share-collection")
    continued = snapshot(
        user=None,
        root=svc.artifacts.get_by_share_id(root_share),
        authorize=authorize,
        focus_path=parse_path(query.get("focus_path", [""])[0]),
        current_path=parse_path(query.get("current_path", [""])[0]),
        offset=int(query.get("offset", ["0"])[0]),
        limit=int(query.get("limit", ["50"])[0]),
    )
    assert any(node["page_id"] == "ap_depth_5" for node in continued["nodes"])
    exhausted = snapshot(
        user=None,
        root=svc.artifacts.get("collection"),
        authorize=authorize,
        focus_path=["share-collection", *[f"share-{aid}" for aid in ids]],
        offset=6,
    )
    assert not exhausted["has_more"] and exhausted["next_url"] is None
    boundary = next(node for node in exhausted["nodes"] if node["artifact_id"] == ids[-1] and node["page_id"] is None)
    assert boundary["has_more"] is terminal_collection
    if terminal_collection:
        assert urlsplit(boundary["explore_url"]).path == f"/p/share-{ids[-1]}/map"


def test_members_are_never_editable_for_a_non_person_principal(collection):
    svc, principal = collection
    svc.put_member(user=principal, artifact_id="collection", member_artifact_id="visible")
    agent_rows, _ = svc.list_members(user=principal, artifact_id="collection")
    assert [row["id"] for row in agent_rows] == ["visible"] and agent_rows[0]["can_edit"] is False
    person = {"id": "curator", "email": "curator@example.com", "is_admin": False}
    person_rows, _ = svc.list_members(user=person, artifact_id="collection")
    assert person_rows[0]["can_edit"] is True
