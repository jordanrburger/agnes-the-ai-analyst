from __future__ import annotations

import hashlib

import pytest
import sqlalchemy as sa

from src.repositories.artifact_search_sections_pg import SectionRow, index_stamp
from tests.db_pg.test_artifact_vectors_transition import _artifacts_env, _fingerprints  # noqa: F401
from tests.db_pg.test_artifacts_api_pg import _auth, _skip_unless_pg

pytestmark = pytest.mark.pg_only


def _make(seeded_app_both) -> str:
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    return c.post("/api/artifacts", json={"markdown": "# Doc\n\nbody", "title": "Doc"}, headers=me).json()["id"]


def _write(repo, artifact_id, fingerprint, texts, *, keep=None, dims=4):
    return repo.replace(
        artifact_id,
        version_number=1,
        fingerprint=fingerprint,
        generation=repo.next_generation(),
        sections=[
            SectionRow(
                page_id="", ordinal=i, heading_path="", text=text, embedding=[0.1 * (i + 1)] * dims, page_version=1
            )
            for i, text in enumerate(texts)
        ],
        stamp=index_stamp([]),
        current_fingerprint=lambda: fingerprint,
        keep_fingerprint=keep,
    )


def _docs(pg_engine, artifact_id):
    with pg_engine.connect() as conn:
        rows = conn.execute(
            sa.text(
                "SELECT source_id, content_hash FROM search_documents "
                "WHERE kind = 'artifact_section' AND owner_ref = :id ORDER BY source_id"
            ),
            {"id": artifact_id},
        )
        return {r.source_id: r.content_hash for r in rows}


def _vectors(pg_engine, artifact_id):
    with pg_engine.connect() as conn:
        rows = conn.execute(
            sa.text(
                "SELECT d.source_id, v.model FROM search_vectors v JOIN search_documents d ON d.id = v.doc_id "
                "WHERE d.kind = 'artifact_section' AND d.owner_ref = :id ORDER BY 1, 2"
            ),
            {"id": artifact_id},
        )
        return [(r.source_id, r.model) for r in rows]


def _hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


def test_a_write_reaches_the_mirror_with_a_vector_per_model_and_a_rewrite_replaces_it(
    state_backend, seeded_app_both, pg_engine
):
    _skip_unless_pg(state_backend)
    from src.repositories import artifact_search_sections_repo

    repo = artifact_search_sections_repo()
    made = _make(seeded_app_both)
    small, large = _fingerprints()

    assert _write(repo, made, small, ["alpha", "beta"])
    assert _docs(pg_engine, made) == {f"{made}/#0": _hash("alpha"), f"{made}/#1": _hash("beta")}
    assert _vectors(pg_engine, made) == [(f"{made}/#0", small), (f"{made}/#1", small)]

    assert _write(repo, made, large, ["alpha"], keep=small, dims=6)
    assert _vectors(pg_engine, made) == [(f"{made}/#0", large), (f"{made}/#0", small), (f"{made}/#1", small)]

    assert _write(repo, made, large, ["alpha changed"])
    assert _docs(pg_engine, made) == {f"{made}/#0": _hash("alpha changed")}
    assert _vectors(pg_engine, made) == [(f"{made}/#0", large)]


def test_a_delete_a_stale_mark_and_dropping_the_old_model_reach_the_mirror(state_backend, seeded_app_both, pg_engine):
    _skip_unless_pg(state_backend)
    from src.repositories import artifact_search_sections_repo

    repo = artifact_search_sections_repo()
    made = _make(seeded_app_both)
    small, large = _fingerprints()
    assert _write(repo, made, small, ["alpha"])
    assert _write(repo, made, large, ["alpha"], keep=small, dims=6)

    assert repo.drop_other_fingerprints(large, 10) == 1
    assert _vectors(pg_engine, made) == [(f"{made}/#0", large)]

    assert repo.delete(made, generation=repo.next_generation())
    assert _docs(pg_engine, made) == {}
    assert _vectors(pg_engine, made) == []


def test_the_reconcile_repairs_drift_and_removes_documents_of_a_deleted_artifact(
    state_backend, seeded_app_both, pg_engine
):
    _skip_unless_pg(state_backend)
    from src.repositories import artifact_search_sections_repo

    repo = artifact_search_sections_repo()
    made = _make(seeded_app_both)
    small, _ = _fingerprints()
    assert _write(repo, made, small, ["alpha", "beta"])
    assert repo.artifacts_out_of_sync_with_search_index(10) == []

    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM search_documents WHERE kind = 'artifact_section'"))
    assert repo.artifacts_out_of_sync_with_search_index(10) == [made]
    repo.sync_search_index([made])
    assert set(_docs(pg_engine, made)) == {f"{made}/#0", f"{made}/#1"}
    assert len(_vectors(pg_engine, made)) == 2

    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM search_vectors"))
        conn.execute(
            sa.text(
                "INSERT INTO search_documents (kind, source_id, owner_ref, content, content_hash, tsv) "
                "VALUES ('artifact_section', 'gone/#0', 'gone', 'x', 'h', to_tsvector('simple', 'x'))"
            )
        )
    assert sorted(repo.artifacts_out_of_sync_with_search_index(10)) == sorted([made, "gone"])
    repo.sync_search_index([made, "gone"])
    assert repo.artifacts_out_of_sync_with_search_index(10) == []
    assert len(_vectors(pg_engine, made)) == 2


def test_a_failing_mirror_never_fails_the_section_write(state_backend, seeded_app_both, pg_engine, monkeypatch):
    _skip_unless_pg(state_backend)
    from src.artifacts import search_mirror
    from src.repositories import artifact_search_sections_repo

    def broken(conn, *_args, **_kwargs):
        conn.execute(sa.text("SELECT 1 FROM no_such_table"))

    monkeypatch.setattr(search_mirror, "sync_artifacts", broken)
    repo = artifact_search_sections_repo()
    made = _make(seeded_app_both)
    small, _ = _fingerprints()

    assert _write(repo, made, small, ["alpha"])

    assert _docs(pg_engine, made) == {}
    with pg_engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT count(*) FROM artifact_search_sections WHERE artifact_id = :i"), {"i": made}
        ).scalar()
    assert rows == 1


def test_two_models_with_different_text_converge_and_the_newest_text_wins(state_backend, seeded_app_both, pg_engine):
    _skip_unless_pg(state_backend)
    from src.repositories import artifact_search_sections_repo

    repo = artifact_search_sections_repo()
    made = _make(seeded_app_both)
    small, large = _fingerprints()
    assert _write(repo, made, small, ["old text"])
    assert _write(repo, made, large, ["new text"], keep=small, dims=6)

    assert _docs(pg_engine, made) == {f"{made}/#0": _hash("new text")}
    assert _vectors(pg_engine, made) == [(f"{made}/#0", large)]
    assert repo.artifacts_out_of_sync_with_search_index(10) == []
    repo.sync_search_index([made])
    assert repo.artifacts_out_of_sync_with_search_index(10) == []


def test_a_stale_mark_keeps_live_sections_and_never_mirrors_its_tombstone(state_backend, seeded_app_both, pg_engine):
    _skip_unless_pg(state_backend)
    from src.repositories import artifact_search_sections_repo

    repo = artifact_search_sections_repo()
    made = _make(seeded_app_both)
    small, _ = _fingerprints()
    assert repo.replace(
        made,
        version_number=1,
        fingerprint=small,
        generation=repo.next_generation(),
        sections=[
            SectionRow(page_id="", ordinal=0, heading_path="", text="home", embedding=[0.1] * 4, page_version=1),
            SectionRow(
                page_id="p1",
                ordinal=0,
                heading_path="",
                text="page",
                embedding=[0.2] * 4,
                page_version=1,
                origin="page",
            ),
        ],
        stamp=index_stamp([]),
        current_fingerprint=lambda: small,
    )
    assert set(_docs(pg_engine, made)) == {f"{made}/#0", f"{made}/p1#0"}

    assert repo.mark_stale(made, generation=repo.next_generation())

    assert set(_docs(pg_engine, made)) == {f"{made}/p1#0"}
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM search_documents WHERE content = ''")).scalar() == 0
    assert repo.artifacts_out_of_sync_with_search_index(10) == []


def test_the_template_flag_reaches_the_mirror(state_backend, seeded_app_both, pg_engine):
    _skip_unless_pg(state_backend)
    from src.repositories import artifact_search_sections_repo

    repo = artifact_search_sections_repo()
    made = _make(seeded_app_both)
    small, _ = _fingerprints()
    assert _write(repo, made, small, ["boilerplate"])
    with pg_engine.connect() as conn:
        generation = conn.execute(
            sa.text("SELECT generation FROM artifact_search_sections WHERE artifact_id = :i"), {"i": made}
        ).scalar()

    assert repo.set_templates([made], [""], [0], [generation], [True]) == 1

    with pg_engine.connect() as conn:
        flag = conn.execute(
            sa.text("SELECT metadata ->> 'template' FROM search_documents WHERE owner_ref = :i"), {"i": made}
        ).scalar()
    assert flag == "true"


def test_the_sweep_hook_repairs_drift_and_never_raises(state_backend, seeded_app_both, pg_engine, monkeypatch):
    _skip_unless_pg(state_backend)
    from src.artifacts import links
    from src.repositories import artifact_search_sections_repo

    repo = artifact_search_sections_repo()
    made = _make(seeded_app_both)
    small, _ = _fingerprints()
    assert _write(repo, made, small, ["alpha"])
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM search_documents WHERE kind = 'artifact_section'"))

    links.sync_search_index(None)
    assert set(_docs(pg_engine, made)) == {f"{made}/#0"}

    def boom(*_args, **_kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr(type(repo), "artifacts_out_of_sync_with_search_index", boom)
    links.sync_search_index(None)


def _waits_on_an_advisory_lock(pg_engine) -> bool:
    import time

    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        with pg_engine.connect() as conn:
            waiting = conn.execute(
                sa.text(
                    "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND wait_event = 'advisory'"
                )
            ).scalar()
        if waiting:
            return True
        time.sleep(0.1)
    return False


def test_the_repair_waits_for_the_artifact_lock_of_a_writer(state_backend, seeded_app_both, pg_engine):
    import threading

    _skip_unless_pg(state_backend)
    from src.repositories import artifact_search_sections_repo

    repo = artifact_search_sections_repo()
    made = _make(seeded_app_both)
    small, _ = _fingerprints()
    assert _write(repo, made, small, ["alpha"])
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM search_documents WHERE kind = 'artifact_section'"))
    finished = threading.Event()

    def repair():
        repo.sync_search_index([made])
        finished.set()

    with pg_engine.begin() as writer:
        writer.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtext('artifact_search_sections:' || :id))"), {"id": made}
        )
        thread = threading.Thread(target=repair)
        thread.start()
        assert _waits_on_an_advisory_lock(pg_engine)
        assert not finished.is_set()
    assert finished.wait(60.0)
    thread.join()
    assert set(_docs(pg_engine, made)) == {f"{made}/#0"}


def test_converting_the_column_clears_the_mirror_and_a_later_sync_fills_it(state_backend, seeded_app_both, pg_engine):
    _skip_unless_pg(state_backend)
    from src.repositories import artifact_search_sections_repo

    repo = artifact_search_sections_repo()
    made = _make(seeded_app_both)
    small, _ = _fingerprints()
    assert _write(repo, made, small, ["alpha"])
    if repo.vector_enabled() or not repo.enable_vector():
        pytest.skip("the column is already a vector, or the test database offers no pgvector extension")

    assert _docs(pg_engine, made) == {}
    assert _write(repo, made, small, ["alpha"])
    assert len(_vectors(pg_engine, made)) == 1


def test_purging_an_artifact_takes_its_text_and_vectors_out_of_the_mirror(state_backend, seeded_app_both, pg_engine):
    _skip_unless_pg(state_backend)
    from src.repositories import artifact_search_sections_repo, artifacts_repo

    repo = artifact_search_sections_repo()
    made = _make(seeded_app_both)
    small, _ = _fingerprints()
    assert _write(repo, made, small, ["secret words"])
    assert _docs(pg_engine, made) and _vectors(pg_engine, made)

    with pg_engine.begin() as conn:
        artifacts_repo().delete_in(conn, made)

    assert _docs(pg_engine, made) == {}
    assert _vectors(pg_engine, made) == []


def test_a_template_flag_and_a_surplus_vector_left_behind_are_found_and_repaired(
    state_backend, seeded_app_both, pg_engine
):
    _skip_unless_pg(state_backend)
    from src.repositories import artifact_search_sections_repo

    repo = artifact_search_sections_repo()
    made = _make(seeded_app_both)
    small, _ = _fingerprints()
    assert _write(repo, made, small, ["alpha"])
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifact_search_sections SET template = true WHERE artifact_id = :i"), {"i": made})
    assert repo.artifacts_out_of_sync_with_search_index(10) == [made]
    repo.sync_search_index([made])
    assert repo.artifacts_out_of_sync_with_search_index(10) == []

    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO search_vectors (doc_id, model, embedding) "
                "SELECT id, 'a retired model', ARRAY[0.5]::real[] FROM search_documents WHERE owner_ref = :i"
            ),
            {"i": made},
        )
    assert repo.artifacts_out_of_sync_with_search_index(10) == [made]
    repo.sync_search_index([made])
    assert [m for _, m in _vectors(pg_engine, made)] == [small]
    assert repo.artifacts_out_of_sync_with_search_index(10) == []


def test_a_full_batch_of_drift_queues_the_next_sweep_and_a_drifted_mirror_queues_the_first(
    state_backend, seeded_app_both, pg_engine, monkeypatch
):
    _skip_unless_pg(state_backend)
    from src.artifacts import links, semantic_search
    from src.repositories import artifact_search_sections_repo

    repo = artifact_search_sections_repo()
    small, _ = _fingerprints()
    first, second = _make(seeded_app_both), _make(seeded_app_both)
    for made in (first, second):
        assert _write(repo, made, small, ["alpha"])
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM search_documents WHERE kind = 'artifact_section'"))
    queued = []
    monkeypatch.setattr(links, "enqueue_index", lambda *args, **kwargs: queued.append(kwargs))
    monkeypatch.setattr(links, "SWEEP_BATCH", 1)
    monkeypatch.setattr(links, "_resting", lambda: False)
    monkeypatch.setattr(links, "semantic_indexing", lambda: None)
    monkeypatch.setattr(links, "repair_vector_column", lambda: None)

    class _NoStale:
        def stale_index_ids(self, *_args, **_kwargs):
            return []

        def has_stale_index(self):
            return False

    semantic_search._next_mirror_check = 0.0
    semantic_search.refresh_stale_index(_NoStale())
    assert queued and queued[-1].get("strict") is True

    queued.clear()
    monkeypatch.setattr(links, "SWEEP_BATCH", 1)

    class _Svc:
        repo = _NoStale()

    monkeypatch.setattr("src.artifacts.service.service", lambda: _Svc())
    links.run_index_job({})
    assert queued and queued[-1].get("continuation") is True
