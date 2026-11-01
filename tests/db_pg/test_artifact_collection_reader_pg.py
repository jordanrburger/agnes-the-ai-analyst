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


def test_atomic_curation_rejects_stale_legacy_changes_and_preserves_noops(collection):
    svc, principal = collection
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
