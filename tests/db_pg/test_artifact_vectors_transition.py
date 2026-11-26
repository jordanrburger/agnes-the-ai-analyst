from __future__ import annotations

import pytest

from src.artifacts.search_models import builtin_config_for
from src.ingest import embeddings as emb
from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_api_pg import _auth, _skip_unless_pg

pytestmark = pytest.mark.pg_only


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    monkeypatch.setattr(emb, "embedding_extra_installed", lambda: True)
    monkeypatch.setattr("app.switches.switch_value", lambda name, *a, **k: name == "better_search")


def _fingerprints():
    return builtin_config_for("bge-small").fingerprint, builtin_config_for("bge-m3").fingerprint


def _write(repo, artifact_id, fingerprint, *, keep=None, dims=384, generation=None, ignore=None):
    from src.repositories.artifact_search_sections_pg import SectionRow, index_stamp

    return repo.replace(
        artifact_id,
        version_number=1,
        fingerprint=fingerprint,
        generation=generation or repo.next_generation(),
        sections=[
            SectionRow(page_id="", ordinal=0, heading_path="", text="hello", embedding=[0.1] * dims, page_version=1)
        ],
        stamp=index_stamp([]),
        current_fingerprint=lambda: fingerprint,
        keep_fingerprint=keep,
        ignore_fingerprint=ignore,
    )


def _rows(pg_engine, artifact_id):
    import sqlalchemy as sa

    with pg_engine.connect() as conn:
        return sorted(
            r[0]
            for r in conn.execute(
                sa.text("SELECT model_fingerprint FROM artifact_search_sections WHERE artifact_id = :id"),
                {"id": artifact_id},
            )
        )


def test_the_target_vectors_are_built_beside_the_serving_ones_and_the_old_ones_go_after_the_flip(
    state_backend, seeded_app_both, pg_engine
):
    _skip_unless_pg(state_backend)
    from src.repositories import artifact_search_sections_repo

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    made = c.post("/api/artifacts", json={"markdown": "# Doc\n\nbody", "title": "Doc"}, headers=me).json()["id"]
    repo = artifact_search_sections_repo()
    small, large = _fingerprints()

    assert _write(repo, made, small)
    assert repo.stored_models() == {"bge-small"}
    assert repo.has_missing_embeddings("bge-m3") is True

    assert _write(repo, made, large, keep=small, dims=1024)
    assert _rows(pg_engine, made) == sorted([small, large])
    assert repo.stale_ids(small, 10) == []
    assert repo.has_missing_embeddings("bge-m3") is False
    assert repo.stored_models() == {"bge-small", "bge-m3"}

    assert repo.drop_other_fingerprints(large, 100) == 1
    assert _rows(pg_engine, made) == [large]


def test_a_write_without_a_kept_fingerprint_replaces_every_row_as_before(state_backend, seeded_app_both, pg_engine):
    _skip_unless_pg(state_backend)
    from src.repositories import artifact_search_sections_repo

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    made = c.post("/api/artifacts", json={"markdown": "# Doc\n\nbody", "title": "Doc"}, headers=me).json()["id"]
    repo = artifact_search_sections_repo()
    small, large = _fingerprints()
    _write(repo, made, small)
    _write(repo, made, large, keep=small, dims=1024)

    assert _write(repo, made, small)
    assert _rows(pg_engine, made) == [small]


def test_the_index_job_builds_the_target_rows_beside_the_serving_ones_and_drops_the_old_ones_after_the_flip(
    state_backend, seeded_app_both, pg_engine, monkeypatch
):
    _skip_unless_pg(state_backend)
    from src.artifacts.links import run_index_job

    serving = {"key": "bge-small"}
    monkeypatch.setattr("src.artifacts.links._resting", lambda: False)
    monkeypatch.setattr(emb, "transition_enabled", lambda: True)
    monkeypatch.setattr(emb, "serving_model_key", lambda: serving["key"])
    monkeypatch.setattr(emb, "target_model_key", lambda: "bge-m3")
    monkeypatch.setattr("src.artifacts.links.embeddings_config", lambda: builtin_config_for(serving["key"]))
    monkeypatch.setattr(
        "src.artifacts.links.embed", lambda config, texts, **kw: [[0.1] * config.dimensions for _ in texts]
    )
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    made = c.post("/api/artifacts", json={"markdown": "# Doc\n\nbody", "title": "Doc"}, headers=me).json()["id"]
    small, large = _fingerprints()

    run_index_job({})
    assert _rows(pg_engine, made) == sorted([small, large])

    serving["key"] = "bge-m3"
    run_index_job({})
    assert _rows(pg_engine, made) == [large]


def test_a_serving_write_is_not_rejected_by_a_newer_target_write(state_backend, seeded_app_both, pg_engine):
    _skip_unless_pg(state_backend)
    from src.repositories import artifact_search_sections_repo

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    made = c.post("/api/artifacts", json={"markdown": "# Doc\n\nbody", "title": "Doc"}, headers=me).json()["id"]
    repo = artifact_search_sections_repo()
    small, large = _fingerprints()
    base = repo.next_generation()
    assert _write(repo, made, small, generation=base)
    assert _write(repo, made, large, keep=small, dims=1024, generation=base + 20)

    assert not _write(repo, made, small, generation=base + 10)
    assert _write(repo, made, small, generation=base + 10, ignore=large)
    assert _rows(pg_engine, made) == [small]
    assert not _write(repo, made, small, generation=base + 5, ignore=large)
