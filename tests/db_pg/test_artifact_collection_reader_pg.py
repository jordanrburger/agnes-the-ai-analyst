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
