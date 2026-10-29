from __future__ import annotations

import pytest
import sqlalchemy as sa

from src.artifacts.errors import ArtifactError
from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_pg import _upgrade

OWNER = "fr-owner"
EDITOR = "fr-editor"


@pytest.fixture
def svc(pg_engine):
    from app.instance_config import artifacts_limits
    from src.artifacts.service import ArtifactsService
    from src.repositories.artifact_comments_pg import ArtifactCommentsPgRepository
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        for uid in (OWNER, EDITOR):
            conn.execute(
                sa.text("INSERT INTO users (id, email, created_at) VALUES (:id, :e, now()) ON CONFLICT DO NOTHING"),
                {"id": uid, "e": f"{uid}@example.com"},
            )
    return ArtifactsService(
        repo=ArtifactsPgRepository(pg_engine),
        comments_repo=ArtifactCommentsPgRepository(pg_engine),
        store=FakeObjectStore(),
        limits=artifacts_limits(),
        config={"enabled": True, "host": "hub.agnes.example.com", "external_access": "allow"},
    )


@pytest.fixture
def artifact(svc):
    return svc.create(
        actor={"id": OWNER},
        title=None,
        content={"markdown": "# Survey\n\nPlease answer.\n"},
        visibility="instance",
        instance_audience="shared",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )


def test_form_responses_defaults_false_and_is_settable_by_editor(svc, artifact):
    assert artifact["form_responses"] is False
    updated = svc.update_settings(
        actor={"id": EDITOR, "level": "manage"}, artifact_id=artifact["id"], form_responses=True
    )
    assert updated["form_responses"] is True
    assert (
        svc.update_settings(actor={"id": EDITOR, "level": "manage"}, artifact_id=artifact["id"], form_responses=False)[
            "form_responses"
        ]
        is False
    )


def test_create_comment_default_origin_is_comment(svc, artifact):
    thread = svc.create_comment(actor={"id": OWNER, "level": "owner"}, artifact_id=artifact["id"], body="hello")
    assert thread["origin"] == "comment"


def test_create_comment_form_origin_persisted_and_listed(svc, artifact):
    actor = {"id": OWNER, "level": "owner"}
    plain = svc.create_comment(actor=actor, artifact_id=artifact["id"], body="plain")
    form = svc.create_comment(actor=actor, artifact_id=artifact["id"], body="answer", origin="form")
    assert form["origin"] == "form"
    only_form = svc.list_comments(actor=actor, artifact_id=artifact["id"], origin="form")["data"]
    assert [t["id"] for t in only_form] == [form["id"]]
    everything = svc.list_comments(actor=actor, artifact_id=artifact["id"])["data"]
    assert {t["id"] for t in everything} == {plain["id"], form["id"]}


def test_create_comment_rejects_unknown_origin(svc, artifact):
    with pytest.raises(ArtifactError) as err:
        svc.create_comment(actor={"id": OWNER, "level": "owner"}, artifact_id=artifact["id"], body="x", origin="x")
    assert err.value.code == "invalid_origin" and err.value.status == 422


def test_form_response_limit_default(svc):
    assert svc.limits["form_response_max_bytes"] == 32768
