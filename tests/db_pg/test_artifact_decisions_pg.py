from __future__ import annotations

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from src.artifacts.errors import Finalized, InsufficientLevel, InvalidContent, InvalidState, NotFound
from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_api_pg import _skip_unless_pg

pytestmark = pytest.mark.pg_only

OWNER = "dc-owner"
READER = "dc-reader"
COMMENTER = "dc-commenter"


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def svc(state_backend, pg_engine):
    _skip_unless_pg(state_backend)
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    for uid in (OWNER, READER, COMMENTER):
        users_repo().create(id=uid, email=f"{uid}@example.com", name=uid.title())
        user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    from src.artifacts.service import service

    return service()


def _artifact(svc):
    return svc.create(
        actor={"id": OWNER},
        title="Travel policy",
        content={"markdown": "# Travel policy\n\nEconomy class under 6 hours.\n"},
        visibility="instance",
        instance_audience="everyone",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )


def _editor(level="manage"):
    return {"id": OWNER, "level": level}


def _reader(user=READER, level="read"):
    return {"id": user, "level": level}


def _add(svc, pub, **over):
    kwargs = {"title": "Economy under 6 hours", "statement": "Economy class.", "rationale": "Cost."}
    kwargs.update(over)
    return svc.decisions.create_decision(actor=_editor(), artifact_id=pub["id"], **kwargs)


def test_an_editor_records_a_decision_and_a_reader_sees_it(svc):
    pub = _artifact(svc)
    made = _add(svc, pub, outcome="accepted", decided_by_name="CEO", version_number=1)
    assert made["id"].startswith("adc_") and made["outcome"] == "accepted"
    assert made["decided_by_name"] == "CEO" and made["version_number"] == 1
    assert made["recorded_by"] == OWNER and made["recorded_by_name"] == OWNER.title()
    assert made["superseded"] is False and made["source_threads"] == []

    seen = svc.decisions.list_decisions(actor=_reader(), artifact_id=pub["id"])
    assert [d["id"] for d in seen["data"]] == [made["id"]]
    assert seen["may_manage"] is False
    assert svc.decisions.list_decisions(actor=_editor(), artifact_id=pub["id"])["may_manage"] is True
    assert svc.decisions.get_decision(actor=_reader(), artifact_id=pub["id"], decision_id=made["id"])["title"]


def test_a_reader_and_a_commenter_cannot_write(svc):
    pub = _artifact(svc)
    made = _add(svc, pub)
    for level in ("read", "contribute"):
        actor = _reader(level=level)
        with pytest.raises(InsufficientLevel):
            svc.decisions.create_decision(actor=actor, artifact_id=pub["id"], title="x")
        with pytest.raises(InsufficientLevel):
            svc.decisions.update_decision(actor=actor, artifact_id=pub["id"], decision_id=made["id"], title="y")
        with pytest.raises(InsufficientLevel):
            svc.decisions.delete_decision(actor=actor, artifact_id=pub["id"], decision_id=made["id"])


def test_a_final_artifact_still_takes_decisions_but_the_bin_does_not(svc):
    pub = _artifact(svc)
    svc.update_settings(actor=_editor("owner"), artifact_id=pub["id"], status="final")
    made = _add(svc, pub, title="Decided after freezing")
    updated = svc.decisions.update_decision(
        actor=_editor(), artifact_id=pub["id"], decision_id=made["id"], outcome="deferred"
    )
    assert updated["outcome"] == "deferred"
    with pytest.raises(Finalized):
        svc.submit_version(
            actor=_editor("owner"),
            artifact_id=pub["id"],
            content={"markdown": "# changed"},
            base_version=1,
            note=None,
            title=None,
            design_system_ref=None,
        )
    svc.repo.update_settings(pub["id"], status="trashed")
    with pytest.raises(InvalidState):
        _add(svc, pub)


def test_update_changes_only_what_is_sent(svc):
    pub = _artifact(svc)
    made = _add(svc, pub, decided_by_name="CEO")
    changed = svc.decisions.update_decision(
        actor=_editor(), artifact_id=pub["id"], decision_id=made["id"], statement="Business class over 6 hours."
    )
    assert changed["statement"] == "Business class over 6 hours."
    assert changed["title"] == made["title"] and changed["decided_by_name"] == "CEO"
    cleared = svc.decisions.update_decision(
        actor=_editor(), artifact_id=pub["id"], decision_id=made["id"], decided_by_name=None
    )
    assert cleared["decided_by_name"] is None


def test_decided_by_user_fills_the_display_name(svc):
    pub = _artifact(svc)
    made = _add(svc, pub, decided_by_user_id=READER)
    assert made["decided_by_user_id"] == READER and made["decided_by_name"] == READER.title()
    with pytest.raises(InvalidContent):
        _add(svc, pub, decided_by_user_id="nobody")


def test_validation(svc):
    pub = _artifact(svc)
    for bad in (
        {"title": "  "},
        {"outcome": "maybe"},
        {"decided_at": "yesterday-ish"},
        {"version_number": 99},
        {"source_thread_ids": ["pct_missing"]},
        {"title": "x" * 201},
    ):
        with pytest.raises(InvalidContent):
            _add(svc, pub, **bad)
    with pytest.raises(NotFound):
        svc.decisions.get_decision(actor=_reader(), artifact_id=pub["id"], decision_id="adc_nope")


def test_superseding_marks_the_old_one_and_deleting_the_new_one_frees_it(svc):
    pub = _artifact(svc)
    old = _add(svc, pub, title="Economy")
    new = _add(svc, pub, title="Business", supersedes_id=old["id"])
    listed = {d["id"]: d for d in svc.decisions.list_decisions(actor=_reader(), artifact_id=pub["id"])["data"]}
    assert listed[old["id"]]["superseded"] is True and listed[old["id"]]["superseded_by_id"] == new["id"]
    assert listed[new["id"]]["superseded"] is False and listed[new["id"]]["supersedes_id"] == old["id"]

    with pytest.raises(InvalidState):
        _add(svc, pub, title="Third", supersedes_id=old["id"])
    with pytest.raises(InvalidContent):
        svc.decisions.update_decision(
            actor=_editor(), artifact_id=pub["id"], decision_id=old["id"], supersedes_id=new["id"]
        )
    with pytest.raises(InvalidContent):
        svc.decisions.update_decision(
            actor=_editor(), artifact_id=pub["id"], decision_id=new["id"], supersedes_id=new["id"]
        )

    svc.decisions.delete_decision(actor=_editor(), artifact_id=pub["id"], decision_id=new["id"])
    freed = svc.decisions.get_decision(actor=_reader(), artifact_id=pub["id"], decision_id=old["id"])
    assert freed["superseded"] is False


def test_only_an_accepted_decision_can_be_superseded(svc):
    pub = _artifact(svc)
    rejected = _add(svc, pub, outcome="rejected")
    with pytest.raises(InvalidContent):
        _add(svc, pub, supersedes_id=rejected["id"])


def test_a_decision_of_another_artifact_cannot_be_superseded(svc):
    pub, other = _artifact(svc), _artifact(svc)
    theirs = _add(svc, other)
    with pytest.raises(InvalidContent):
        _add(svc, pub, supersedes_id=theirs["id"])


def test_a_private_source_thread_shows_as_unavailable_to_a_viewer_who_cannot_see_it(svc):
    pub = _artifact(svc)
    svc.repo.update_settings(pub["id"], comments_visible=False)
    thread = svc.create_comment(
        actor=_reader(COMMENTER, "contribute"),
        artifact_id=pub["id"],
        body="Please allow business class.",
        selector=None,
        version_number=1,
        title="Business class",
    )
    made = _add(svc, pub, source_thread_ids=[thread["id"]])
    assert made["source_threads"][0]["available"] is True
    assert made["source_threads"][0]["id"] == thread["id"]

    seen_by_reader = svc.decisions.list_decisions(actor=_reader(), artifact_id=pub["id"])["data"][0]
    assert seen_by_reader["title"] == made["title"] and seen_by_reader["statement"] == made["statement"]
    assert seen_by_reader["source_threads"] == [{"available": False}]
    assert "source_thread_ids" not in seen_by_reader

    seen_by_author = svc.decisions.list_decisions(actor=_reader(COMMENTER, "contribute"), artifact_id=pub["id"])
    assert seen_by_author["data"][0]["source_threads"][0]["id"] == thread["id"]

    svc.repo.update_settings(pub["id"], comments_visible=True)
    open_to_all = svc.decisions.list_decisions(actor=_reader(), artifact_id=pub["id"])["data"][0]
    assert open_to_all["source_threads"][0]["available"] is True


def test_a_deleted_source_thread_becomes_unavailable(svc):
    pub = _artifact(svc)
    thread = svc.create_comment(
        actor=_reader(COMMENTER, "contribute"),
        artifact_id=pub["id"],
        body="Note",
        selector=None,
        version_number=1,
        title=None,
    )
    made = _add(svc, pub, source_thread_ids=[thread["id"]])
    svc.delete_thread(actor=_editor(), artifact_id=pub["id"], thread_id=thread["id"])
    shown = svc.decisions.get_decision(actor=_editor(), artifact_id=pub["id"], decision_id=made["id"])
    assert shown["source_threads"] == [{"available": False}]


def test_purging_the_artifact_drops_its_decisions(svc, pg_engine):
    pub = _artifact(svc)
    _add(svc, pub)
    svc.trash(actor=_editor("owner"), artifact_id=pub["id"])
    svc.purge(actor=_editor("owner"), artifact_id=pub["id"])
    with pg_engine.connect() as conn:
        left = conn.execute(
            sa.text("SELECT count(*) FROM artifact_decisions WHERE artifact_id = :id"), {"id": pub["id"]}
        ).scalar_one()
    assert left == 0


def test_a_superseded_decision_must_stay_accepted(svc):
    pub = _artifact(svc)
    old = _add(svc, pub, title="Economy")
    new = _add(svc, pub, title="Business", supersedes_id=old["id"])
    with pytest.raises(InvalidState) as raised:
        svc.decisions.update_decision(actor=_editor(), artifact_id=pub["id"], decision_id=old["id"], outcome="rejected")
    assert "“Business”" in raised.value.hint and new["id"] not in raised.value.hint
    assert raised.value.extra == {"superseded_by_id": new["id"]}
    svc.decisions.delete_decision(actor=_editor(), artifact_id=pub["id"], decision_id=new["id"])
    freed = svc.decisions.update_decision(
        actor=_editor(), artifact_id=pub["id"], decision_id=old["id"], outcome="rejected"
    )
    assert freed["outcome"] == "rejected"


def test_the_database_refuses_two_successors_of_one_decision(svc):
    from src.repositories.artifact_decisions_pg import SupersedeConflict

    pub = _artifact(svc)
    old = _add(svc, pub, title="Economy")
    fields = {
        "title": "Business",
        "statement": "",
        "rationale": "",
        "outcome": "accepted",
        "decided_by_user_id": None,
        "decided_by_name": None,
        "decided_at": datetime.now(UTC),
        "version_number": None,
        "source_thread_ids": [],
        "supersedes_id": old["id"],
        "recorded_by": OWNER,
    }
    svc.decisions.repo.create(pub["id"], **fields)
    with pytest.raises(SupersedeConflict):
        svc.decisions.repo.create(pub["id"], **fields)


def _publish(svc, pub, text, base):
    return svc.submit_version(
        actor=_editor("owner"),
        artifact_id=pub["id"],
        content={"markdown": text},
        base_version=base,
        note=None,
        title=None,
        design_system_ref=None,
    )


def test_deleting_a_version_clears_it_from_the_decisions_that_cite_it(svc):
    pub = _artifact(svc)
    _publish(svc, pub, "# v2", 1)
    _publish(svc, pub, "# v3", 2)
    cited = _add(svc, pub, version_number=2)
    other = _add(svc, pub, title="Other", version_number=3)
    svc.delete_live_version(actor=_editor("owner"), artifact_id=pub["id"], number=2)
    assert (
        svc.decisions.get_decision(actor=_editor(), artifact_id=pub["id"], decision_id=cited["id"])["version_number"]
        is None
    )
    assert (
        svc.decisions.get_decision(actor=_editor(), artifact_id=pub["id"], decision_id=other["id"])["version_number"]
        == 3
    )
