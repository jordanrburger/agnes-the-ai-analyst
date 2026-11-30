"""Contract tests for the two clustering repos.

Fixture style follows ``tests/db_pg/test_agent_artifacts_contract.py``: a
per-test Postgres engine (``pg_engine``) with Alembic upgraded to head, then
the PG-only repos constructed directly against it. No ``duckdb`` param here
— unlike a frozen DuckDB<->PG pair, these repositories are Postgres-ONLY by
design (A3 ratchet), so there is no DuckDB sibling to contrast against.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from src.repositories import session_facet_embeddings_repo, session_topics_repo

REPO_ROOT = Path(__file__).resolve().parents[2]

NOW = datetime(2026, 9, 16, 12, 0, tzinfo=UTC)


def _make_pg_repos(pg_engine_at_head, monkeypatch):
    """Upgrade a fresh PG schema to head and point the factory at it.

    Returns nothing — callers go through ``session_facet_embeddings_repo()``
    / ``session_topics_repo()`` / ``session_facets_repo()`` exactly as
    production code does, so the factory's PG-only registration is exercised
    too, not just the repo classes in isolation.
    """

    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()


@pytest.fixture
def pg_app(pg_engine_at_head, monkeypatch):
    """Schema-ready Postgres engine wired into the repository factory.

    Named ``pg_app`` for parity with the fixture the brief's tests are
    written against; there is no such fixture in ``tests/db_pg/conftest.py``
    (only ``pg_engine`` / ``pg_session`` / ``state_backend`` /
    ``seeded_app_both`` exist there), so this local fixture builds the same
    thing the sibling contract test (``test_agent_artifacts_contract.py``)
    builds inline, and returns the underlying engine.
    """
    _make_pg_repos(pg_engine_at_head, monkeypatch)
    return pg_engine_at_head


def _facet(pg_app, source, thread_id, label="a label"):
    """Insert the parent session_facets row an embedding cascades from."""
    from src.repositories import session_facets_repo

    session_facets_repo().upsert(
        {
            "source": source,
            "thread_id": thread_id,
            "extracted_at": NOW,
            "model": "test",
            "prompt_version": 1,
            "task_label": label,
            "conversation_end": NOW,
        }
    )


#: Real writes now validate vector length against the live 384-dim bge-small
#: space (FIX 3, whole-branch review — session_facet_embeddings_pg.py's
#: ``_EMBED_DIM``), so every fixture vector below must actually be 384-dim;
#: only the first two "head" values differ between fixtures, and the rest is
#: zero-padding that leaves every distance/round-trip assertion unaffected.
def _vec(*head: float) -> list[float]:
    return [*head, *([0.0] * (384 - len(head)))]


#: Real writes now validate `embedding_model` as part of the cache identity
#: (FIX 1, Devin review PR #2746 — `src/models/session_topics.py::
#: SessionFacetEmbedding.embedding_model`), so every fixture embedding needs
#: an explicit model unless a test is specifically exercising the "no model
#: recorded" (pre-migration) case.
_MODEL = "bge-small-test"


def _embedding(source, thread_id, *, sha="s1", version=1, model=_MODEL, vector=None, at=NOW):
    return {
        "source": source,
        "thread_id": thread_id,
        "text_sha256": sha,
        "embedding_version": version,
        "embedding_model": model,
        "embedding": vector or _vec(0.1, 0.2),
        "embedded_at": at,
    }


def test_get_states_returns_sha_version_and_model_per_key(pg_app):
    _facet(pg_app, "chat", "t1")
    session_facet_embeddings_repo().upsert_many([_embedding("chat", "t1", sha="abc", version=2)])

    assert session_facet_embeddings_repo().get_states() == {("chat", "t1"): ("abc", 2, _MODEL)}


def test_upsert_many_replaces_rather_than_appends(pg_app):
    _facet(pg_app, "chat", "t1")
    repo = session_facet_embeddings_repo()
    repo.upsert_many([_embedding("chat", "t1", sha="old")])
    repo.upsert_many([_embedding("chat", "t1", sha="new")])

    assert repo.get_states() == {("chat", "t1"): ("new", 1, _MODEL)}


def test_load_for_version_excludes_other_versions(pg_app):
    _facet(pg_app, "chat", "t1")
    _facet(pg_app, "chat", "t2")
    session_facet_embeddings_repo().upsert_many(
        [_embedding("chat", "t1", version=1), _embedding("chat", "t2", version=2)]
    )

    loaded = session_facet_embeddings_repo().load_for_version(1, _MODEL)
    assert [(r["source"], r["thread_id"]) for r in loaded] == [("chat", "t1")]


def test_load_for_version_excludes_a_different_model_at_the_same_version(pg_app):
    """FIX 1 (Devin review, PR #2746): `AGNES_EMBED_MODEL` lets an operator
    switch models WITHOUT bumping `EMBEDDING_VERSION`. `load_for_version` is
    `run_fit`'s own belt-and-braces guard against blending vector spaces, so
    it must filter on model too, not trust the assign job's cache identity
    alone to have kept the corpus single-model.
    """
    _facet(pg_app, "chat", "t1")
    _facet(pg_app, "chat", "t2")
    session_facet_embeddings_repo().upsert_many(
        [_embedding("chat", "t1", model="old-model"), _embedding("chat", "t2", model="new-model")]
    )

    loaded = session_facet_embeddings_repo().load_for_version(1, "new-model")
    assert [(r["source"], r["thread_id"]) for r in loaded] == [("chat", "t2")]


def test_delete_many_removes_only_the_given_keys(pg_app):
    """FIX 6 (Devin review, PR #2746): the repo primitive `_embed_pending`
    uses to retract an embedding for a facet row that no longer composes to
    any text."""
    _facet(pg_app, "chat", "t1")
    _facet(pg_app, "chat", "t2")
    repo = session_facet_embeddings_repo()
    repo.upsert_many([_embedding("chat", "t1"), _embedding("chat", "t2")])

    deleted = repo.delete_many([("chat", "t1")])

    assert deleted == 1
    assert repo.get_states() == {("chat", "t2"): ("s1", 1, _MODEL)}


def test_delete_many_is_a_no_op_on_an_empty_list(pg_app):
    _facet(pg_app, "chat", "t1")
    repo = session_facet_embeddings_repo()
    repo.upsert_many([_embedding("chat", "t1")])

    assert repo.delete_many([]) == 0
    assert repo.get_states() != {}


def test_pending_count_sees_missing_stale_versions_and_a_different_model(pg_app):
    _facet(pg_app, "chat", "t1")
    _facet(pg_app, "chat", "t2")
    _facet(pg_app, "chat", "t3")
    _facet(pg_app, "chat", "t4")
    session_facet_embeddings_repo().upsert_many(
        [
            _embedding("chat", "t1", version=1),
            _embedding("chat", "t2", version=99),
            _embedding("chat", "t4", model="a-different-model"),
        ]
    )

    # t2 is stale (wrong version), t3 has no embedding at all, t4 was
    # embedded under a different model at the SAME version (FIX 1).
    assert session_facet_embeddings_repo().pending_count(1, _MODEL) == 3


def test_pending_count_excludes_rows_with_no_composable_text(pg_app):
    """FIX 5 (whole-branch review): a row ``_embed_pending`` will never embed
    — ``compose_facet_text`` returns ``None`` because both ``task_label`` and
    ``task_summary`` are NULL/blank — must not count toward the backlog the
    page labels "conversations analysed but not yet embedded". Counting it
    made a handful of extraction failures look like a backlog that never
    drains to zero.
    """
    from src.repositories import session_facets_repo

    session_facets_repo().upsert(
        {
            "source": "chat",
            "thread_id": "t1",
            "extracted_at": NOW,
            "model": "test",
            "prompt_version": 1,
            "task_label": None,
            "task_summary": None,
            "conversation_end": NOW,
        }
    )
    # Whitespace-only is the same case as NULL — compose_facet_text strips
    # before checking for content.
    session_facets_repo().upsert(
        {
            "source": "chat",
            "thread_id": "t2",
            "extracted_at": NOW,
            "model": "test",
            "prompt_version": 1,
            "task_label": "   ",
            "task_summary": None,
            "conversation_end": NOW,
        }
    )
    _facet(pg_app, "chat", "t3", label="a real label")

    # Only t3 has composable text, and it has no embedding yet.
    assert session_facet_embeddings_repo().pending_count(1, _MODEL) == 1


def test_wrong_dim_embedding_is_rejected(pg_app):
    """FIX 3 (whole-branch review): the design and ``src/models/session_topics.py``
    both claim embedding length is validated "matching the live check in
    ``corpus_chunks_pg.py``" — this proves that claim is now true rather than
    a comment nobody backed with code.
    """
    _facet(pg_app, "chat", "t1")

    with pytest.raises(ValueError, match="384"):
        session_facet_embeddings_repo().upsert_many([_embedding("chat", "t1", vector=[0.1, 0.2])])


def test_deleting_a_facet_cascades_to_its_embedding(pg_app):
    _facet(pg_app, "chat", "t1")
    session_facet_embeddings_repo().upsert_many([_embedding("chat", "t1")])

    from sqlalchemy import text as sql_text

    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(sql_text("DELETE FROM session_facets WHERE thread_id = 't1'"))

    assert session_facet_embeddings_repo().get_states() == {}


def _complete_a_run(run_id="r1", *, topic_id=1, keys=(("chat", "t1"),)):
    repo = session_topics_repo()
    repo.start_run(
        run_id,
        created_at=NOW,
        random_seed=42,
        n_init=3,
        embedding_model="bge-small",
        embedding_version=1,
    )
    repo.complete_run(
        run_id,
        topics=[
            {
                "topic_id": topic_id,
                "size": len(keys),
                "centroid": _vec(0.1, 0.2),
                "mean_distance": 0.3,
                "medoid_source": keys[0][0],
                "medoid_thread_id": keys[0][1],
                "provisional_name": "a label",
                "is_misc": False,
            }
        ],
        assignments=[
            {
                "source": s,
                "thread_id": t,
                "topic_id": topic_id,
                "distance": 0.3,
                "assigned_by": "fit",
                "assigned_at": NOW,
            }
            for s, t in keys
        ],
        k=1,
        n_conversations=len(keys),
        mean_distance=0.3,
        completed_at=NOW,
    )
    return repo


def test_complete_run_makes_it_active(pg_app):
    _facet(pg_app, "chat", "t1")
    repo = _complete_a_run()

    run = repo.active_run()
    assert run is not None
    assert run["id"] == "r1"
    assert run["status"] == "active"
    assert run["k"] == 1


def test_wrong_dim_centroid_is_rejected_before_any_write(pg_app):
    """FIX 3 (whole-branch review): ``SessionTopic.centroid``'s own docstring
    claims it is "length-validated on the same rule" as the embedding column
    — this proves it, and that the rejection happens BEFORE the transaction
    opens (see ``complete_run``), so a bad fit cannot land a half-written
    run beside — or worse, in place of — the previous active one.
    """
    _facet(pg_app, "chat", "t1")
    repo = session_topics_repo()
    repo.start_run("r1", created_at=NOW, random_seed=42, n_init=3, embedding_model="bge-small", embedding_version=1)

    with pytest.raises(ValueError, match="384"):
        repo.complete_run(
            "r1",
            topics=[
                {
                    "topic_id": 1,
                    "size": 1,
                    "centroid": [0.1, 0.2],
                    "mean_distance": 0.3,
                    "medoid_source": "chat",
                    "medoid_thread_id": "t1",
                    "provisional_name": "a label",
                    "is_misc": False,
                }
            ],
            assignments=[],
            k=1,
            n_conversations=1,
            mean_distance=0.3,
            completed_at=NOW,
        )

    # No active run resulted from the rejected write.
    assert repo.active_run() is None


def test_topics_for_includes_centroid_but_display_excludes_it(pg_app):
    """FIX 2 (whole-branch review): the API-facing projection must never ship
    a topic's 384-float centroid to the browser — only ``topics_for``
    (the fit-consuming shape ``_assign_pending`` needs for nearest-centroid
    assignment) should carry it.
    """
    _facet(pg_app, "chat", "t1")
    repo = _complete_a_run()

    full = repo.topics_for("r1")
    assert full and "centroid" in full[0]
    assert full[0]["centroid"] == _vec(0.1, 0.2)

    display = repo.topics_for_display("r1")
    assert display and "centroid" not in display[0]
    # Every other field a caller might want to render is still present.
    assert display[0]["topic_id"] == 1
    assert display[0]["size"] == 1
    assert display[0]["provisional_name"] == "a label"


def test_a_second_completed_run_supersedes_the_first(pg_app):
    _facet(pg_app, "chat", "t1")
    _complete_a_run("r1")
    repo = _complete_a_run("r2")

    assert repo.active_run()["id"] == "r2"


def test_stale_fit_does_not_clobber_the_newest_of_several_active_runs(pg_app):
    """Devin review, PR #2945: ``complete_run``'s stale-fit guard used to read
    ONE unordered active row (``.first()``); with more than one active run
    (an invariant violation this test deliberately forces, e.g. a leftover
    from before this fix shipped), a plan that returns the OLDER active row
    first would wrongly conclude an in-between fit is not stale, and its
    unconditional supersede would then clobber a genuinely NEWER active run.
    The guard now compares against ``MAX(created_at)`` across every active
    row, so a fit older than the newest active run is always recognized as
    stale, regardless of row order. Both active rows are inserted directly
    (rather than produced by two ordinary ``complete_run`` calls) so their
    physical insertion order — "older" before "newer" — is exactly what a
    plain, unordered scan would hand back first, reproducing the row order
    the finding was about rather than depending on it by luck.
    """
    _facet(pg_app, "chat", "t1")
    repo = session_topics_repo()

    older_active_at = NOW
    newer_active_at = NOW + timedelta(minutes=10)
    stale_fit_at = NOW + timedelta(minutes=5)

    from sqlalchemy import text as sql_text

    from src.db_pg import get_engine

    # Force the invariant-violating state this guard must survive: two runs
    # active at once (normally impossible once this fix is live, but a
    # pre-fix leftover or an out-of-band write could do it), inserted in
    # "older" then "newer" physical order.
    with get_engine().begin() as conn:
        for run_id, created_at in (("older", older_active_at), ("newer", newer_active_at)):
            conn.execute(
                sql_text(
                    "INSERT INTO session_topic_runs "
                    "(id, created_at, completed_at, status, algorithm, random_seed, n_init, "
                    " embedding_model, embedding_version) "
                    "VALUES (:id, :created_at, :created_at, 'active', 'minibatch-kmeans', 1, 3, 'bge-small', 1)"
                ),
                {"id": run_id, "created_at": created_at},
            )

    repo.start_run(
        "stale", created_at=stale_fit_at, random_seed=1, n_init=3, embedding_model="bge-small", embedding_version=1
    )
    repo.complete_run(
        "stale", topics=[], assignments=[], k=1, n_conversations=1, mean_distance=0.3, completed_at=stale_fit_at
    )

    with get_engine().connect() as conn:
        statuses = dict(
            conn.execute(
                sql_text("SELECT id, status FROM session_topic_runs WHERE id IN ('older', 'newer', 'stale')")
            ).all()
        )
    assert statuses["stale"] == "superseded"
    assert statuses["newer"] == "active"


def test_delete_orphaned_assignments_drops_only_rows_whose_embedding_is_gone(pg_app):
    """The retraction sweep, discovered from the assignment side.

    ``_embed_pending`` deletes the embedding of a conversation whose facet
    text composed to nothing; this finds the membership that outlived it.
    Deriving the victims by anti-join rather than from the caller's key list
    is what makes the sweep idempotent — asserted here by running it twice
    (Devin review PR #2746).
    """
    _facet(pg_app, "chat", "t1")
    _facet(pg_app, "chat", "t2")
    session_facet_embeddings_repo().upsert_many([_embedding("chat", "t1"), _embedding("chat", "t2")])
    repo = _complete_a_run("r1", keys=(("chat", "t1"), ("chat", "t2")))
    assert repo.drift_for("r1")["total"] == 2

    # t2 is re-extracted with no clusterable text: the embedding goes first,
    # in its own transaction, exactly as the worker does it.
    session_facet_embeddings_repo().delete_many([("chat", "t2")])

    assert repo.delete_orphaned_assignments("r1") == 1
    assert repo.drift_for("r1")["total"] == 1
    assert repo.delete_orphaned_assignments("r1") == 0, "the sweep must converge, not re-delete"


def test_delete_orphaned_assignments_leaves_a_superseded_runs_history_alone(pg_app):
    """A completed run is a snapshot of the corpus AT FIT TIME.

    Its topics, counts and medoids are only reproducible while its
    assignment rows survive, and they cannot be rebuilt from current facets.
    Retracting today's membership must not rewrite yesterday's answer
    (Devin review PR #2746).
    """
    _facet(pg_app, "chat", "t1")
    _facet(pg_app, "chat", "t2")
    session_facet_embeddings_repo().upsert_many([_embedding("chat", "t1"), _embedding("chat", "t2")])
    _complete_a_run("r1", keys=(("chat", "t1"), ("chat", "t2")))
    repo = _complete_a_run("r2", keys=(("chat", "t1"), ("chat", "t2")))
    assert repo.active_run()["id"] == "r2"

    session_facet_embeddings_repo().delete_many([("chat", "t2")])
    repo.delete_orphaned_assignments("r2")

    assert repo.drift_for("r2")["total"] == 1
    assert repo.drift_for("r1")["total"] == 2, (
        "a superseded run's membership is a historical record, not a view of today's corpus"
    )


def test_delete_orphaned_assignments_keeps_a_merely_stale_embedding(pg_app):
    """Stale is not absent, and the difference is the whole active run.

    An ``EMBEDDING_VERSION`` bump (or a model switch) leaves every embedding
    row present and every vector obsolete. Scoping the orphan predicate to
    the current version would therefore read the entire corpus as retracted
    and blank the active run's membership on the tick the version changed —
    so the predicate is "no embedding row AT ALL".
    """
    _facet(pg_app, "chat", "t1")
    session_facet_embeddings_repo().upsert_many([_embedding("chat", "t1", version=1)])
    repo = _complete_a_run("r1", keys=(("chat", "t1"),))

    session_facet_embeddings_repo().upsert_many([_embedding("chat", "t1", version=2, model="other")])

    assert repo.delete_orphaned_assignments("r1") == 0
    assert repo.drift_for("r1")["total"] == 1


def test_fail_run_leaves_the_previous_active_run_intact(pg_app):
    """The invariant that makes run-scoped assignments worth their key."""
    _facet(pg_app, "chat", "t1")
    repo = _complete_a_run("r1")

    repo.start_run(
        "r2",
        created_at=NOW,
        random_seed=42,
        n_init=3,
        embedding_model="bge-small",
        embedding_version=1,
    )
    repo.fail_run("r2", error="boom", completed_at=NOW)

    assert repo.active_run()["id"] == "r1"


def test_rows_needing_assignment_covers_restaled(pg_app):
    _facet(pg_app, "chat", "t1")
    _facet(pg_app, "chat", "t2")
    embeddings = session_facet_embeddings_repo()
    embeddings.upsert_many([_embedding("chat", "t1"), _embedding("chat", "t2")])

    repo = _complete_a_run("r1", keys=(("chat", "t1"), ("chat", "t2")))
    assert repo.rows_needing_assignment("r1", 1, _MODEL) == []

    # t1's facet text changed: re-embedded AFTER it was assigned.
    embeddings.upsert_many([_embedding("chat", "t1", sha="changed", at=NOW + timedelta(minutes=5))])

    pending = repo.rows_needing_assignment("r1", 1, _MODEL)
    assert [(r["source"], r["thread_id"]) for r in pending] == [("chat", "t1")]


def test_rows_needing_assignment_returns_rows_with_no_assignment_at_all(pg_app):
    """The 'never assigned' half — the case an INNER JOIN regression would break.

    Deliberately does NOT call assign_many or complete_run for this key, so the
    LEFT JOIN's unmatched side is what has to produce the row. A test where every
    row already has an assignment cannot distinguish LEFT from INNER.
    """
    _facet(pg_app, "chat", "t1")
    session_facet_embeddings_repo().upsert_many([_embedding("chat", "t1")])

    repo = session_topics_repo()
    repo.start_run(
        "r1",
        created_at=NOW,
        random_seed=42,
        n_init=3,
        embedding_model="bge-small",
        embedding_version=1,
    )

    pending = repo.rows_needing_assignment("r1", 1, _MODEL)

    assert [(r["source"], r["thread_id"]) for r in pending] == [("chat", "t1")]
    assert repo.rows_needing_assignment("r1", 1, "another-model") == []


def test_drift_counts_incremental_assignments(pg_app):
    _facet(pg_app, "chat", "t1")
    _facet(pg_app, "chat", "t2")
    session_facet_embeddings_repo().upsert_many([_embedding("chat", "t1"), _embedding("chat", "t2")])
    repo = _complete_a_run("r1", keys=(("chat", "t1"),))

    repo.assign_many(
        "r1",
        [
            {
                "source": "chat",
                "thread_id": "t2",
                "topic_id": 1,
                "distance": 0.9,
                "assigned_by": "nearest_centroid",
                "assigned_at": NOW,
            }
        ],
    )

    assert repo.drift_for("r1") == {"total": 2, "incremental": 1}


def test_sample_conversations_returns_nearest_first(pg_app):
    _facet(pg_app, "chat", "t1", label="closest")
    _facet(pg_app, "chat", "t2", label="furthest")
    session_facet_embeddings_repo().upsert_many([_embedding("chat", "t1"), _embedding("chat", "t2")])
    repo = _complete_a_run("r1", keys=(("chat", "t1"),))
    repo.assign_many(
        "r1",
        [
            {
                "source": "chat",
                "thread_id": "t2",
                "topic_id": 1,
                "distance": 9.0,
                "assigned_by": "nearest_centroid",
                "assigned_at": NOW,
            }
        ],
    )

    rows = repo.sample_conversations("r1", 1, limit=10)
    assert [r["thread_id"] for r in rows] == ["t1", "t2"]
    assert rows[0]["task_label"] == "closest"


def test_topic_source_breakdown_counts_live_assignments_per_source(pg_app):
    """FIX 9 (Devin review, PR #2746): the design's joint single-fit decision
    (both corpora compete for the same centroids) rests on being able to see
    corpus dominance per topic. Neither the repository nor the page provided
    this before.
    """
    _facet(pg_app, "chat", "t1")
    _facet(pg_app, "chat", "t2")
    _facet(pg_app, "analyst", "a1")
    repo = _complete_a_run("r1", keys=(("chat", "t1"), ("chat", "t2"), ("analyst", "a1")))

    assert repo.topic_source_breakdown("r1") == {1: {"chat": 2, "analyst": 1}}


def test_topic_source_breakdown_reflects_incremental_reassignment_not_stored_size(pg_app):
    """FIX 5 (Devin review, PR #2746): `assign_many` moves a conversation to
    a different topic without ever touching `session_topics.size` — that
    stored column freezes at fit time. Summing `topic_source_breakdown`'s
    counts is how the page computes each topic's LIVE size instead.
    """
    _facet(pg_app, "chat", "t1")
    _facet(pg_app, "chat", "t2")
    repo = session_topics_repo()
    repo.start_run("r1", created_at=NOW, random_seed=42, n_init=3, embedding_model="bge-small", embedding_version=1)
    repo.complete_run(
        "r1",
        topics=[
            {
                "topic_id": 1,
                "size": 2,
                "centroid": _vec(0.1, 0.2),
                "mean_distance": 0.3,
                "medoid_source": "chat",
                "medoid_thread_id": "t1",
                "provisional_name": "a",
                "is_misc": False,
            },
            {
                "topic_id": 2,
                "size": 0,
                "centroid": _vec(0.9, 0.9),
                "mean_distance": 0.3,
                "medoid_source": None,
                "medoid_thread_id": None,
                "provisional_name": "b",
                "is_misc": False,
            },
        ],
        assignments=[
            {
                "source": "chat",
                "thread_id": "t1",
                "topic_id": 1,
                "distance": 0.1,
                "assigned_by": "fit",
                "assigned_at": NOW,
            },
            {
                "source": "chat",
                "thread_id": "t2",
                "topic_id": 1,
                "distance": 0.1,
                "assigned_by": "fit",
                "assigned_at": NOW,
            },
        ],
        k=2,
        n_conversations=2,
        mean_distance=0.3,
        completed_at=NOW,
    )

    # Incremental assignment moves t2 into topic 2 — the stored `size`
    # column is never touched by this call, by design.
    repo.assign_many(
        "r1",
        [
            {
                "source": "chat",
                "thread_id": "t2",
                "topic_id": 2,
                "distance": 0.05,
                "assigned_by": "nearest_centroid",
                "assigned_at": NOW,
            }
        ],
    )

    stored_sizes = {t["topic_id"]: t["size"] for t in repo.topics_for_display("r1")}
    assert stored_sizes == {1: 2, 2: 0}, "the fit-time column is untouched by assign_many, by design"

    breakdown = repo.topic_source_breakdown("r1")
    live_sizes = {topic_id: sum(counts.values()) for topic_id, counts in breakdown.items()}
    assert live_sizes == {1: 1, 2: 1}


def test_repos_are_registered_pg_only():
    from src.repositories import _REGISTRY

    for key in ("session_facet_embeddings", "session_topics", "session_taxonomy"):
        assert set(_REGISTRY[key]) == {"pg"}, f"{key} must be Postgres-only under A3"


def _fit_run(repo, run_id, *, at, fit_mode, topics):
    repo.start_run(
        run_id,
        created_at=at,
        random_seed=42,
        n_init=1,
        embedding_model="bge-small",
        embedding_version=1,
        fit_mode=fit_mode,
    )
    repo.complete_run(
        run_id,
        topics=[
            {
                "topic_id": topic_id,
                "size": len(keys),
                "centroid": centroid,
                "mean_distance": 0.1,
                "medoid_source": keys[0][0],
                "medoid_thread_id": keys[0][1],
                "provisional_name": f"label {topic_id}",
                "is_misc": topic_id == 0,
            }
            for topic_id, centroid, keys in topics
        ],
        assignments=[
            {
                "source": s,
                "thread_id": t,
                "topic_id": topic_id,
                "distance": 0.1,
                "assigned_by": "fit",
                "assigned_at": at,
            }
            for topic_id, _centroid, keys in topics
            for s, t in keys
        ],
        k=len(topics),
        n_conversations=sum(len(keys) for _, _, keys in topics),
        mean_distance=0.1,
        completed_at=at,
    )


def test_a_cold_refit_matches_durable_topics_and_the_path_view_places_conversations(pg_app):
    import sqlalchemy as sa

    from src.repositories import session_taxonomy_repo

    for thread in ("t1", "t2", "t3", "t4"):
        _facet(pg_app, "chat", thread)
    with pg_app.begin() as conn:
        conn.execute(sa.text("UPDATE session_facets SET is_probe = TRUE WHERE thread_id = 't4'"))
    repo = session_topics_repo()
    taxonomy = session_taxonomy_repo()

    _fit_run(
        repo,
        "r1",
        at=NOW,
        fit_mode="cold",
        topics=[(1, _vec(1.0, 0.0), [("chat", "t1")]), (2, _vec(0.0, 1.0), [("chat", "t2")])],
    )
    first = {t["topic_id"]: t for t in repo.topics_for("r1")}
    assert {t["match_kind"] for t in first.values()} == {"new"}
    assert {n["name"] for n in taxonomy.nodes(level="topic")} == {"label 1", "label 2"}

    _fit_run(
        repo,
        "r2",
        at=NOW + timedelta(hours=1),
        fit_mode="cold",
        topics=[(5, _vec(1.0, 0.05), [("chat", "t1"), ("chat", "t2")]), (0, _vec(0.0, 1.0), [("chat", "t3")])],
    )
    second = {t["topic_id"]: t for t in repo.topics_for("r2")}
    assert second[5]["node_id"] == first[1]["node_id"]
    assert second[5]["match_kind"] == "matched"
    assert second[0]["node_id"] is None
    statuses = {n["id"]: n["status"] for n in taxonomy.nodes(level="topic")}
    assert statuses[first[2]["node_id"]] == "dormant"
    assert [e["kind"] for e in taxonomy.events() if e["run_id"] == "r2"] == ["dormant"]

    paths = {p["thread_id"]: p for p in taxonomy.conversation_paths()}
    assert paths["t1"]["placement"] == "placed"
    assert paths["t1"]["topic_id"] == first[1]["node_id"]
    assert paths["t1"]["category_id"] is None
    assert paths["t3"]["placement"] == "unplaced"
    assert paths["t4"]["placement"] == "probe"
    assert taxonomy.placement_counts() == {"placed": 2, "unplaced": 1, "probe": 1}


def _model_vector(model_key: str) -> list[float]:
    from src.ingest.builtin_models import BUILTIN_MODELS

    return _vec(0.1, 0.2)[:2] + [0.0] * (BUILTIN_MODELS[model_key][1] - 2)


def _per_model_embedding(model_key: str, thread_id: str = "t1", *, version: int = 1, sha: str | None = None) -> dict:
    from src.ingest.builtin_models import BUILTIN_MODELS

    row = _embedding(
        "chat", thread_id, version=version, model=BUILTIN_MODELS[model_key][0], vector=_model_vector(model_key)
    )
    return row if sha is None else {**row, "text_sha256": sha}


def test_a_write_under_another_model_replaces_the_old_row_unless_told_to_keep_it(pg_app):
    _facet(pg_app, "chat", "t1")
    repo = session_facet_embeddings_repo()
    repo.upsert_many([_per_model_embedding("bge-small")])

    repo.upsert_many([_per_model_embedding("bge-m3")], keep_other_models=True)
    assert repo.stored_models() == {"bge-small", "bge-m3"}

    repo.upsert_many([_per_model_embedding("bge-small")])
    assert repo.stored_models() == {"bge-small"}


def test_pending_count_counts_a_key_once_when_it_holds_two_models(pg_app):
    from src.ingest.builtin_models import BUILTIN_MODELS

    small, large = BUILTIN_MODELS["bge-small"][0], BUILTIN_MODELS["bge-m3"][0]
    _facet(pg_app, "chat", "t1")
    _facet(pg_app, "chat", "t2")
    repo = session_facet_embeddings_repo()
    repo.upsert_many([_per_model_embedding("bge-small", "t1"), _per_model_embedding("bge-small", "t2")])
    repo.upsert_many([_per_model_embedding("bge-m3", "t1")], keep_other_models=True)

    assert repo.pending_count(1, small) == 0
    assert repo.pending_count(1, large) == 1


def test_a_vector_of_the_wrong_length_for_its_model_is_rejected(pg_app):
    from src.ingest.builtin_models import BUILTIN_MODELS

    _facet(pg_app, "chat", "t1")
    row = _embedding("chat", "t1", model=BUILTIN_MODELS["bge-m3"][0], vector=_vec(0.1, 0.2))

    with pytest.raises(ValueError, match="1024"):
        session_facet_embeddings_repo().upsert_many([row])


@pytest.mark.parametrize(
    ("case", "missing"),
    [
        ("current", False),
        ("not embedded", True),
        ("stale version", True),
        ("other model only", True),
        ("probe", False),
        ("blank text", False),
        ("tab and newline only", False),
        ("text changed since it was embedded", True),
    ],
)
def test_has_missing_embeddings_by_facet_state(pg_app, case, missing):
    from sqlalchemy import text as sql_text

    from src.db_pg import get_engine
    from src.session_analysis.facet_text import compose_facet_text, text_sha256

    blank = {"blank text": "  ", "tab and newline only": "\t\n"}
    _facet(pg_app, "chat", "t1", label=blank.get(case, "a label"))
    repo = session_facet_embeddings_repo()
    if case == "current":
        repo.upsert_many([_per_model_embedding("bge-m3", sha=text_sha256(compose_facet_text("a label", None) or ""))])
    elif case == "text changed since it was embedded":
        repo.upsert_many([_per_model_embedding("bge-m3", sha="the-earlier-summary")])
    elif case == "stale version":
        repo.upsert_many(
            [_per_model_embedding("bge-m3", version=99, sha=text_sha256(compose_facet_text("a label", None) or ""))]
        )
    elif case == "other model only":
        repo.upsert_many([_per_model_embedding("bge-small")])
    if case == "probe":
        with get_engine().begin() as conn:
            conn.execute(sql_text("UPDATE session_facets SET is_probe = TRUE WHERE thread_id = 't1'"))

    assert repo.has_missing_embeddings("bge-m3") is missing
