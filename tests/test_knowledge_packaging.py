"""knowledge packaging (K3, #798) — per-corpus knowledge.duckdb artifacts.

TCRD-296 synthesis C.15: bounded reads (never a whole corpus's chunks in
memory at once) and a checkpointed, deadline-aware pass (the
``knowledge-packaging`` worker job kind's time budget — see
``app/worker/kinds.py`` and ``tests/test_worker_kinds.py``).
"""

from unittest.mock import patch

import duckdb
import pytest

CHUNKS = [
    {
        "id": "ck1",
        "corpus_id": "col_a",
        "file_id": "f1",
        "ordinal": 0,
        "text": "invoices are monthly",
        "embedding": None,
        "section_path": None,
        "page": None,
        "bbox": None,
        "metadata": None,
        "created_at": None,
    },
    {
        "id": "ck2",
        "corpus_id": "col_a",
        "file_id": "f1",
        "ordinal": 1,
        "text": "in EUR only",
        "embedding": [0.1] * 384,
        "section_path": "Billing",
        "page": None,
        "bbox": None,
        "metadata": None,
        "created_at": None,
    },
]
FILES = [{"id": "f1", "filename": "billing.md"}]
CORPORA = [{"id": "col_a", "name": "Handbook"}]


@pytest.fixture(autouse=True)
def _data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))


def _list_chunk_batch_fake(chunks):
    """Build a `_list_chunk_batch(corpus_id, *, after_id, limit)` fake that
    pages through a fixed, id-sorted list — same keyset-pagination contract
    the real repo method honors (see src/repositories/corpus_chunks.py)."""
    ordered = sorted(chunks, key=lambda c: str(c.get("id") or ""))

    def _fake(corpus_id, *, after_id, limit, **_):
        page = [c for c in ordered if after_id is None or str(c["id"]) > str(after_id)]
        return page[:limit]

    return _fake


def _patched(chunks=CHUNKS):
    return (
        patch("src.knowledge_packaging._list_chunk_batch", _list_chunk_batch_fake(chunks)),
        patch("src.knowledge_packaging._list_files", lambda cid: list(FILES)),
        patch("src.knowledge_packaging._list_corpora", lambda: list(CORPORA)),
    )


def test_fingerprint_is_stable_across_batch_sizes():
    """The fingerprint must not depend on how many pages the walk takes —
    a batch_size of 1 (worst case: one chunk per round trip) must hash to
    the same value as a batch_size covering everything in one page."""
    from src.knowledge_packaging import corpus_fingerprint

    p1, p2, p3 = _patched()
    with p1, p2, p3:
        one_page = corpus_fingerprint("col_a", batch_size=500)
        many_pages = corpus_fingerprint("col_a", batch_size=1)
    assert one_page == many_pages


def test_the_fingerprint_flips_when_a_chunk_is_written_again_under_the_same_id():
    from src.knowledge_packaging import corpus_fingerprint

    seen = []
    for written in ("2026-01-01 00:00:00", "2026-01-02 00:00:00"):
        p1, p2, p3 = _patched([{**chunk, "created_at": written} for chunk in CHUNKS])
        with p1, p2, p3:
            seen.append(corpus_fingerprint("col_a"))
    assert seen[0] != seen[1]


def test_build_artifact_writes_chunks_filename_and_meta(tmp_path):
    from src.knowledge_packaging import artifacts_dir, build_artifact

    p1, p2, p3 = _patched()
    with p1, p2, p3:
        info = build_artifact("col_a")
    path = artifacts_dir() / "col_a.duckdb"
    assert path.exists()
    assert info["chunks"] == 2 and info["md5"] and info["size_bytes"] > 0
    con = duckdb.connect(str(path), read_only=True)
    try:
        rows = con.execute("SELECT id, filename, text, embedding FROM chunks ORDER BY ordinal").fetchall()
        meta = dict(con.execute("SELECT key, value FROM artifact_meta").fetchall())
    finally:
        con.close()
    assert rows[0][1] == "billing.md"  # filename denormalized
    assert rows[0][3] is None  # NULL embedding survives
    assert len(rows[1][3]) == 384  # vector survives round-trip
    assert meta["kind"] == "chunks" and meta["corpus_id"] == "col_a"
    assert meta["format_version"] == "1"
    assert not list(artifacts_dir().glob("*.tmp"))  # atomic promotion, no debris


def test_build_artifact_follows_the_active_embedding_model(monkeypatch):
    from src.knowledge_packaging import artifacts_dir, build_artifact

    monkeypatch.setattr("src.knowledge_packaging.embedding_dimension", lambda: 1024)
    monkeypatch.setattr("src.knowledge_packaging.embedding_model_name", lambda: "BAAI/bge-m3")
    chunks = [dict(CHUNKS[0], embedding=[0.1] * 1024), dict(CHUNKS[1], embedding=[0.1] * 384)]
    p1, p2, p3 = _patched(chunks)
    with p1, p2, p3:
        build_artifact("col_a")
    con = duckdb.connect(str(artifacts_dir() / "col_a.duckdb"), read_only=True)
    try:
        rows = con.execute("SELECT embedding FROM chunks ORDER BY ordinal").fetchall()
        meta = dict(con.execute("SELECT key, value FROM artifact_meta").fetchall())
    finally:
        con.close()
    assert len(rows[0][0]) == 1024
    assert rows[1][0] is None
    assert (meta["embed_dim"], meta["embed_model"]) == ("1024", "BAAI/bge-m3")


def test_build_artifact_pages_through_chunks_in_bounded_batches(tmp_path):
    """A batch_size smaller than the corpus's chunk count must still
    produce a complete, correct artifact — proves the paging loop, not
    just a single-page happy path."""
    from src.knowledge_packaging import artifacts_dir, build_artifact

    p1, p2, p3 = _patched()
    with p1, p2, p3:
        info = build_artifact("col_a", batch_size=1)
    assert info["chunks"] == 2
    con = duckdb.connect(str(artifacts_dir() / "col_a.duckdb"), read_only=True)
    try:
        n = con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    finally:
        con.close()
    assert n == 2


def test_pass_builds_then_skips_unchanged_then_rebuilds():
    from src.knowledge_packaging import run_packaging_pass

    p1, p2, p3 = _patched()
    with p1, p2, p3:
        first = run_packaging_pass()
        second = run_packaging_pass()
    assert first["built"] == ["col_a"] and second["built"] == []
    assert second["skipped"] == ["col_a"]
    assert first["interrupted_reason"] is None
    changed = [dict(CHUNKS[0], text="edited"), CHUNKS[1]]
    p1, p2, p3 = _patched(changed)
    with p1, p2, p3:
        third = run_packaging_pass()
    assert third["built"] == ["col_a"]


def test_pass_prunes_artifact_for_deleted_corpus():
    from src.knowledge_packaging import artifacts_dir, load_state, run_packaging_pass

    p1, p2, p3 = _patched()
    with p1, p2, p3:
        run_packaging_pass()
    with (
        patch("src.knowledge_packaging._list_chunk_batch", _list_chunk_batch_fake([])),
        patch("src.knowledge_packaging._list_files", lambda cid: []),
        patch("src.knowledge_packaging._list_corpora", list),
    ):
        summary = run_packaging_pass()
    assert summary["pruned"] == ["col_a"]
    assert not (artifacts_dir() / "col_a.duckdb").exists()
    assert "col_a" not in load_state()


def test_empty_corpus_builds_empty_artifact_not_error():
    from src.knowledge_packaging import build_artifact

    with (
        patch("src.knowledge_packaging._list_chunk_batch", _list_chunk_batch_fake([])),
        patch("src.knowledge_packaging._list_files", lambda cid: []),
        patch("src.knowledge_packaging._list_corpora", lambda: list(CORPORA)),
    ):
        info = build_artifact("col_a")
    assert info["chunks"] == 0


def test_pass_skips_a_corpus_over_the_chunk_cap_and_withdraws_its_artifact():
    from src.knowledge_packaging import artifacts_dir, load_state, run_packaging_pass

    calls: list[str] = []
    paged = _list_chunk_batch_fake(CHUNKS)

    def counting(corpus_id, *, after_id, limit, **_):
        calls.append(corpus_id)
        return paged(corpus_id, after_id=after_id, limit=limit)

    cap = {"n": 10}
    with (
        patch("src.knowledge_packaging._list_chunk_batch", counting),
        patch("src.knowledge_packaging._list_files", lambda cid: list(FILES)),
        patch("src.knowledge_packaging._list_corpora", lambda: list(CORPORA)),
        patch("src.knowledge_packaging._count_chunks", lambda cid, **_: len(CHUNKS)),
        patch("src.knowledge_packaging.max_chunks", lambda: cap["n"]),
    ):
        first = run_packaging_pass()
        assert first["built"] == ["col_a"]
        assert (artifacts_dir() / "col_a.duckdb").exists()

        cap["n"] = 1
        calls.clear()
        second = run_packaging_pass()

    assert second["skipped_too_large"] == ["col_a"]
    assert second["built"] == [] and second["errors"] == []
    assert not (artifacts_dir() / "col_a.duckdb").exists()
    entry = load_state()["col_a"]
    assert entry["skipped_reason"] == "too_large"
    assert entry["chunks_at_least"] == len(CHUNKS)
    assert "md5" not in entry
    assert calls == []


def test_a_corpus_back_under_the_cap_is_built_again():
    from src.knowledge_packaging import artifacts_dir, load_state, run_packaging_pass

    cap = {"n": 1}
    with (
        patch("src.knowledge_packaging._list_chunk_batch", _list_chunk_batch_fake(CHUNKS)),
        patch("src.knowledge_packaging._list_files", lambda cid: list(FILES)),
        patch("src.knowledge_packaging._list_corpora", lambda: list(CORPORA)),
        patch("src.knowledge_packaging._count_chunks", lambda cid, **_: len(CHUNKS)),
        patch("src.knowledge_packaging.max_chunks", lambda: cap["n"]),
    ):
        assert run_packaging_pass()["skipped_too_large"] == ["col_a"]
        cap["n"] = 10
        summary = run_packaging_pass()

    assert summary["built"] == ["col_a"]
    assert (artifacts_dir() / "col_a.duckdb").exists()
    assert "skipped_reason" not in load_state()["col_a"]


def test_an_artifact_over_the_byte_cap_is_withdrawn_after_the_build():
    from src.knowledge_packaging import artifacts_dir, load_state, run_packaging_pass

    with (
        patch("src.knowledge_packaging._list_chunk_batch", _list_chunk_batch_fake(CHUNKS)),
        patch("src.knowledge_packaging._list_files", lambda cid: list(FILES)),
        patch("src.knowledge_packaging._list_corpora", lambda: list(CORPORA)),
        patch("src.knowledge_packaging._count_chunks", lambda cid, **_: len(CHUNKS)),
        patch("src.knowledge_packaging._MAX_ARTIFACT_BYTES", 10),
    ):
        summary = run_packaging_pass()

    assert summary["skipped_too_large"] == ["col_a"]
    assert summary["built"] == [] and summary["errors"] == []
    assert not (artifacts_dir() / "col_a.duckdb").exists()
    entry = load_state()["col_a"]
    assert entry["skipped_reason"] == "too_large"
    assert entry["size_bytes"] > 10
    assert "md5" not in entry


def test_an_artifact_withdrawn_for_size_is_not_rebuilt_while_the_corpus_is_unchanged():
    import src.knowledge_packaging as kp

    builds: list[str] = []
    real_build = kp.build_artifact

    def counting_build(cid, **kwargs):
        builds.append(cid)
        return real_build(cid, **kwargs)

    with (
        patch("src.knowledge_packaging._list_chunk_batch", _list_chunk_batch_fake(CHUNKS)),
        patch("src.knowledge_packaging._list_files", lambda cid: list(FILES)),
        patch("src.knowledge_packaging._list_corpora", lambda: list(CORPORA)),
        patch("src.knowledge_packaging._count_chunks", lambda cid, **_: len(CHUNKS)),
        patch("src.knowledge_packaging._MAX_ARTIFACT_BYTES", 10),
        patch("src.knowledge_packaging.build_artifact", counting_build),
    ):
        first = kp.run_packaging_pass()
        second = kp.run_packaging_pass()

    assert first["skipped_too_large"] == ["col_a"]
    assert second["skipped_too_large"] == ["col_a"]
    assert builds == ["col_a"]
    assert kp.load_state()["col_a"]["fingerprint"]


def test_a_pre_existing_oversized_artifact_is_withdrawn_on_the_next_pass():
    from src.knowledge_packaging import artifacts_dir, load_state, run_packaging_pass

    p1, p2, p3 = _patched()
    with p1, p2, p3, patch("src.knowledge_packaging._count_chunks", lambda cid, **_: len(CHUNKS)):
        assert run_packaging_pass()["built"] == ["col_a"]
        assert (artifacts_dir() / "col_a.duckdb").exists()
        with patch("src.knowledge_packaging._MAX_ARTIFACT_BYTES", 10):
            summary = run_packaging_pass()

    assert summary["skipped_too_large"] == ["col_a"]
    assert summary["built"] == []
    assert not (artifacts_dir() / "col_a.duckdb").exists()
    assert load_state()["col_a"]["skipped_reason"] == "too_large"


def test_max_chunks_reads_the_instance_setting_on_every_call(monkeypatch):
    from src.knowledge_packaging import _DEFAULT_MAX_CHUNKS, max_chunks

    assert max_chunks() == _DEFAULT_MAX_CHUNKS == 300_000

    def fake_get_value(*keys, default=None):
        return 42 if keys == ("knowledge", "packaging", "max_chunks") else default

    monkeypatch.setattr("app.instance_config.get_value", fake_get_value)
    assert max_chunks() == 42


class TestDeadline:
    """The time budget the ``knowledge-packaging`` worker job kind enforces
    (app/worker/kinds.py) — a pass that hits its deadline mid-sweep stops
    starting new collections, records why, and checkpoints what it already
    finished rather than losing it."""

    _TWO_CORPORA = [{"id": "col_a", "name": "A"}, {"id": "col_b", "name": "B"}]
    _CHUNKS_A = [dict(CHUNKS[0], id="a1", corpus_id="col_a")]
    _CHUNKS_B = [dict(CHUNKS[0], id="b1", corpus_id="col_b")]

    def _patched_two_corpora(self):
        all_chunks = self._CHUNKS_A + self._CHUNKS_B
        return (
            patch("src.knowledge_packaging._list_chunk_batch", _list_chunk_batch_fake(all_chunks)),
            patch("src.knowledge_packaging._list_files", lambda cid: []),
            patch("src.knowledge_packaging._list_corpora", lambda: list(self._TWO_CORPORA)),
        )

    def test_deadline_already_passed_interrupts_before_any_collection(self):
        from src.knowledge_packaging import run_packaging_pass

        p1, p2, p3 = self._patched_two_corpora()
        with p1, p2, p3:
            summary = run_packaging_pass(deadline=0.0)  # time.monotonic() is always >= 0.0

        assert summary["interrupted_reason"] == "timeout"
        assert summary["built"] == []
        assert summary["collections_processed"] == 0
        # Pruning is skipped on an interrupted pass — an untouched corpus
        # must never be treated as "gone".
        assert summary["pruned"] == []

    def test_interrupted_pass_checkpoints_already_built_collections(self):
        """A run that times out after the FIRST collection must persist
        that collection's state — the next run should skip it, not rebuild
        it (state.json is the checkpoint). Uses a deterministic fake clock
        (not real wall-clock timing) so the interruption point is exact:
        the deadline (2.0) is still ahead on the pre-col_a check (0.0) but
        has passed by the pre-col_b check (10.0)."""
        from src.knowledge_packaging import artifacts_dir, load_state, run_packaging_pass

        p1, p2, p3 = self._patched_two_corpora()
        with p1, p2, p3, patch("src.knowledge_packaging.time.monotonic", side_effect=[0.0, 0.0, 10.0, 10.0]):
            summary = run_packaging_pass(deadline=2.0)

        assert summary["interrupted_reason"] == "timeout"
        assert summary["built"] == ["col_a"]
        assert "col_b" not in summary["built"]
        state = load_state()
        assert "col_a" in state  # checkpointed despite the interruption
        assert (artifacts_dir() / "col_a.duckdb").exists()


def test_the_fingerprint_flips_when_a_vector_of_another_length_is_replaced(monkeypatch):
    from src.knowledge_packaging import corpus_fingerprint

    monkeypatch.setattr("src.knowledge_packaging.embedding_dimension", lambda: 1024)
    old = [dict(CHUNKS[1], embedding=[0.1] * 384)]
    new = [dict(CHUNKS[1], embedding=[0.1] * 1024)]
    prints = []
    for chunks in (old, new):
        p1, p2, p3 = _patched(chunks)
        with p1, p2, p3:
            prints.append(corpus_fingerprint("col_a"))

    assert prints[0] != prints[1]
