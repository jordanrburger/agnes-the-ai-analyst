from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from tests.db_pg import test_brain_pages_sync_pg as sync_tests

pytestmark = pytest.mark.pg

world = sync_tests.world

REPO_ROOT = Path(__file__).resolve().parents[2]
_PREV = "0675_brain_pages_for_people"
_THIS = "0676_brain_pages_brains"
_CONTENT = {"html": "<html><head><title>T</title></head><body><p>x</p></body></html>", "markdown_source": "x"}


def _create(actor: dict, **extra):
    from src.artifacts.service import service

    return service().create(
        actor=actor,
        title="T",
        content=_CONTENT,
        visibility="instance",
        instance_audience="shared",
        reader_menu=True,
        password=None,
        design_system_ref=None,
        **extra,
    )


def test_brain_user_creates_with_brain_origin(world):
    from src.brain_pages.publish import Publisher
    from src.brain_pages.sync import _brain_actor

    created = Publisher(_brain_actor()).create("Revenue", "# Revenue\n")
    assert created["origin"] == "brain" and created["instance_audience"] == "shared"
    assert not created.get("keywords")


def test_other_actor_cannot_set_brain_origin(world):
    from src.artifacts.errors import ArtifactError

    person = {"id": "fin1", "email": "fin1@example.com", "is_admin": True}
    with pytest.raises(ArtifactError) as raised:
        _create(person, system_origin="brain")
    assert raised.value.code == "origin_not_allowed"
    assert raised.value.status == 403


def test_import_refuses_brain_origin():
    from src.artifacts.errors import ArtifactError
    from src.artifacts.transfer import _check_origin

    manifest = SimpleNamespace(artifact=SimpleNamespace(origin="brain"), required_capabilities={"origin"})
    with pytest.raises(ArtifactError) as raised:
        _check_origin(manifest)
    assert raised.value.code == "origin_not_allowed"


def test_is_brain_artifact_reads_origin_not_owner(world):
    from app.auth.system_users import brain_user_id, ensure_brain_user, is_brain_artifact

    ensure_brain_user()
    brain = brain_user_id()
    assert is_brain_artifact({"origin": "brain", "owner_user_id": "someone"}) is True
    assert is_brain_artifact({"origin": "person", "owner_user_id": brain}) is False
    assert is_brain_artifact({}) is False


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def test_backfill_marks_brain_owned_rows(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO users (id, email, created_at) VALUES "
                "('b1', 'brain@system.local', now()), ('u1', 'u1@example.com', now())"
            )
        )
        for pid, owner in (("p1", "b1"), ("p2", "u1")):
            conn.execute(
                sa.text(
                    "INSERT INTO artifacts (id, share_id, owner_user_id, title, created_at, updated_at) "
                    f"VALUES ('{pid}', '{pid}', '{owner}', 'T', now(), now())"
                )
            )
        conn.execute(
            sa.text(
                "INSERT INTO brain_areas (id, slug, title, audience_key) VALUES ('a1', 'fin', 'Fin', 'domain:md_fin')"
            )
        )
        conn.execute(
            sa.text("INSERT INTO brain_topics (id, area_slug, slug, title) VALUES ('t1', 'fin', 'rev', 'Rev')")
        )
        conn.execute(
            sa.text("INSERT INTO brain_assignments (item_id, topic_id, section_key) VALUES ('m1', 't1', 'm1')")
        )
    command.upgrade(cfg, _THIS)
    with pg_engine.connect() as conn:
        origins = dict(conn.execute(sa.text("SELECT id, origin FROM artifacts")).all())
        assert origins == {"p1": "brain", "p2": "person"}
        assert conn.execute(sa.text("SELECT audience_key FROM brain_assignments")).scalar() == "domain:md_fin"
        assert conn.execute(sa.text("SELECT closed_at IS NOT NULL FROM brain_topics")).scalar() is True
        assert conn.execute(sa.text("SELECT closed_at IS NOT NULL FROM brain_areas")).scalar() is True
    keys = sa.inspect(pg_engine).get_pk_constraint("brain_assignments")["constrained_columns"]
    assert sorted(keys) == ["audience_key", "item_id"]
    command.downgrade(cfg, _PREV)
    assert sa.inspect(pg_engine).get_pk_constraint("brain_assignments")["constrained_columns"] == ["item_id"]
