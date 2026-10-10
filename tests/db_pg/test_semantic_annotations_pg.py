from __future__ import annotations

import pytest

pytestmark = pytest.mark.pg


def _repo(pg_engine, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine.url))
    from src import db_pg
    from src.models.semantic_annotations import SemanticAnnotation

    db_pg.dispose()
    engine = db_pg.get_engine()
    SemanticAnnotation.__table__.create(engine, checkfirst=True)
    from src.repositories.semantic_annotations_pg import SemanticAnnotationsPgRepository

    return SemanticAnnotationsPgRepository(engine)


def _create(repo, *, address="git/repo-a/retail#dataset:orders/ai_context", op="append_caveat", text="caveat"):
    return repo.create(
        model_id="git/repo-a/retail",
        model_source="git",
        model_source_ref="repo-a",
        model_slug="retail",
        address=address,
        upstream_id=None,
        op=op,
        text=text,
        base_text="",
        base_hash="h0",
        proposal_id="prop_1",
        created_by="u1",
    )


def test_create_and_get_round_trip(pg_engine, monkeypatch):
    repo = _repo(pg_engine, monkeypatch)
    row = _create(repo)
    assert row["id"].startswith("sann_")
    assert row["status"] == "active"
    assert repo.get(row["id"])["text"] == "caveat"


def test_live_by_model_groups_active_rows_only(pg_engine, monkeypatch):
    repo = _repo(pg_engine, monkeypatch)
    kept = _create(repo, text="one")
    gone = _create(repo, text="two")
    assert repo.set_status(gone["id"], status="retired", reason="test") is True
    grouped = repo.live_by_model(["git/repo-a/retail", "other"])
    assert [r["id"] for r in grouped["git/repo-a/retail"]] == [kept["id"]]
    assert "other" not in grouped


def test_set_status_only_moves_live_rows(pg_engine, monkeypatch):
    repo = _repo(pg_engine, monkeypatch)
    row = _create(repo)
    assert repo.set_status(row["id"], status="retired") is True
    assert repo.set_status(row["id"], status="suspended") is False


def test_one_live_replace_per_address(pg_engine, monkeypatch):
    from sqlalchemy.exc import IntegrityError

    repo = _repo(pg_engine, monkeypatch)
    address = "git/repo-a/retail#dataset:orders/description"
    _create(repo, address=address, op="replace_text", text="a")
    assert repo.has_live_replace(address) is True
    with pytest.raises(IntegrityError):
        _create(repo, address=address, op="replace_text", text="b")


def test_one_live_replace_per_address_ignores_case(pg_engine, monkeypatch):
    from sqlalchemy.exc import IntegrityError

    repo = _repo(pg_engine, monkeypatch)
    _create(repo, address="git/repo-a/retail#dataset:orders/description", op="replace_text", text="a")
    assert repo.has_live_replace("git/repo-a/retail#dataset:Orders/description") is True
    with pytest.raises(IntegrityError) as exc:
        _create(repo, address="git/repo-a/retail#dataset:Orders/description", op="replace_text", text="b")
    assert "uq_semantic_annotations_live_replace" in str(exc.value.orig)


def test_live_for_scope_matches_source_and_ref(pg_engine, monkeypatch):
    repo = _repo(pg_engine, monkeypatch)
    row = _create(repo)
    assert [r["id"] for r in repo.live_for_scope("git", "repo-a")] == [row["id"]]
    assert repo.live_for_scope("git", None) == []
    assert repo.live_for_scope("upload", "repo-a") == []


def test_unknown_op_is_rejected_by_the_table(pg_engine, monkeypatch):
    from sqlalchemy.exc import IntegrityError

    repo = _repo(pg_engine, monkeypatch)
    with pytest.raises(IntegrityError):
        _create(repo, op="delete_everything")
