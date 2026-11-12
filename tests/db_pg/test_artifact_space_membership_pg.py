from dataclasses import replace

import pytest
import sqlalchemy as sa

from src.artifacts.errors import ArtifactError
from src.models.artifacts import Artifact
from tests.db_pg.test_artifact_space_reader_pg import space  # noqa: F401


def _full(principal, *ids):
    return replace(principal, intersection={"artifact": frozenset({"space", "visible", "hidden", *ids})})


def _add_artifact(svc, aid):
    with svc.repo.engine.begin() as conn:
        conn.execute(
            sa.insert(Artifact).values(
                id=aid, share_id=f"share-{aid}", title=aid, owner_user_id="curator", created_by_agent_id="curator-agent"
            )
        )


def test_members_and_spaces_report_how_many_the_viewer_cannot_open(space):  # noqa: F811
    svc, principal = space
    full = _full(principal)
    svc.put_member(user=full, artifact_id="space", member_artifact_id="visible")
    svc.put_member(user=full, artifact_id="space", member_artifact_id="hidden")
    rows, partial, locked = svc.list_members(user=principal, artifact_id="space")
    assert [row["id"] for row in rows] == ["visible"]
    assert (partial, locked) == (True, 1)
    rows, partial, locked = svc.list_members(user=full, artifact_id="space")
    assert (len(rows), partial, locked) == (2, False, 0)
    with svc.repo.engine.begin() as conn:
        conn.execute(sa.update(Artifact).where(Artifact.id == "hidden").values(status="trashed"))
    _rows, partial, locked = svc.list_members(user=principal, artifact_id="space")
    assert (partial, locked) == (True, 0)
    _rows, partial, locked = svc.list_spaces(user=principal, artifact_id="visible")
    assert (partial, locked) == (False, 0)


def test_a_space_cannot_go_inside_a_space_it_already_contains(space):  # noqa: F811
    svc, principal = space
    _add_artifact(svc, "outer")
    _add_artifact(svc, "inner")
    full = _full(principal, "outer", "inner")
    for aid in ("outer", "inner"):
        svc.enable(user=full, artifact_id=aid)
    svc.put_member(user=full, artifact_id="outer", member_artifact_id="space")
    svc.put_member(user=full, artifact_id="space", member_artifact_id="inner")
    for parent, child in (("space", "outer"), ("inner", "outer"), ("inner", "space")):
        with pytest.raises(ArtifactError) as refusal:
            svc.put_member(user=full, artifact_id=parent, member_artifact_id=child)
        assert (refusal.value.status, refusal.value.code) == (409, "space_loop")
        assert not svc.repo.has_member(parent, child)
    assert "is already inside" in str(refusal.value)
    svc.put_member(user=full, artifact_id="outer", member_artifact_id="inner")
    svc.put_member(user=full, artifact_id="outer", member_artifact_id="space", position=5)
    assert svc.repo.containing("inner", ["visible", "space", "outer"]) == ["space", "outer"]


def test_curation_refuses_a_loop_but_keeps_existing_members(space):  # noqa: F811
    svc, principal = space
    _add_artifact(svc, "outer")
    full = _full(principal, "outer")
    svc.enable(user=full, artifact_id="outer")
    svc.put_member(user=full, artifact_id="outer", member_artifact_id="space")
    state = svc.curation(user=full, artifact_id="space")
    with pytest.raises(ArtifactError) as refusal:
        svc.curate(
            user=full,
            artifact_id="space",
            base_revision=state["revision"],
            base_incarnation=state["incarnation"],
            home_mode="index",
            index_layout="list",
            members=[{"id": "outer", "group_label": None}],
        )
    assert (refusal.value.status, refusal.value.code) == (409, "space_loop")
    assert not svc.repo.has_member("space", "outer")


def test_undo_restores_a_removed_members_position_and_group_label(space):  # noqa: F811
    svc, principal = space
    full = _full(principal)
    state = svc.curation(user=full, artifact_id="space")
    _add_artifact(svc, "third")
    full = _full(principal, "third")
    svc.put_member(user=full, artifact_id="space", member_artifact_id="third")
    state = svc.curation(user=full, artifact_id="space")
    curated = svc.curate(
        user=full,
        artifact_id="space",
        base_revision=state["revision"],
        base_incarnation=state["incarnation"],
        home_mode="index",
        index_layout="list",
        members=[
            {"id": "visible", "group_label": "Methods"},
            {"id": "hidden", "group_label": "Methods"},
            {"id": "third", "group_label": "Results"},
        ],
    )
    before = svc.repo.list_members("space")
    removed = next(row for row in before if row["member_artifact_id"] == "visible")
    svc.remove_member(user=full, artifact_id="space", member_artifact_id="visible")
    svc.put_member(
        user=full,
        artifact_id="space",
        member_artifact_id="visible",
        position=removed["position"],
        group_label=removed["group_label"],
    )
    after = svc.curation(user=full, artifact_id="space")
    assert after["members"] == curated["members"]
    svc.put_member(user=full, artifact_id="space", member_artifact_id="visible")
    assert svc.curation(user=full, artifact_id="space")["members"] == curated["members"]
    with pytest.raises(ArtifactError) as long_label:
        svc.put_member(user=full, artifact_id="space", member_artifact_id="third", group_label="x" * 201)
    assert long_label.value.status == 400
