"""Admin API for session-analysis topic clustering (design 2026-09-16, Task 9).

Uses ``seeded_app_both`` (``tests/db_pg/conftest.py``), NOT the plain
``seeded_app`` from ``tests/conftest.py``: that fixture seeds its users into
DuckDB only, so a test that flips the backend under it gets a 401 "User not
found" rather than the behaviour it means to assert. ``seeded_app_both`` is
parametrized on ``state_backend`` (``"duckdb"`` / ``"pg"``), seeds a user into
whichever backend is active, and returns a dict with ``client``,
``admin_token``, ``analyst_token`` and a ``backend`` key — the real shape (see
the fixture itself), not the ``tokens["admin"]``-style guess an earlier draft
of this test assumed.

Never build the app per test (see the ``shared_app`` fixture in
tests/conftest.py and CONTRIBUTING.md -> "Testing conventions") — ``seeded_app_both`` builds it once per test via
``create_app()``, which is the fixture's own cost to pay, not a second one
stacked on top here.
"""

from __future__ import annotations

import pytest


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client(seeded_app_both):
    return seeded_app_both["client"]


@pytest.fixture
def tokens(seeded_app_both):
    return seeded_app_both


def test_duckdb_backend_degrades_cleanly_rather_than_500(seeded_app_both):
    """On DuckDB this PG-only feature must answer a readable empty state or a
    typed 501 — never an unhandled 500."""
    if seeded_app_both["backend"] != "duckdb":
        pytest.skip("DuckDB-side behaviour")
    r = seeded_app_both["client"].get(
        "/api/admin/session-analysis/topics",
        headers=_h(seeded_app_both["admin_token"]),
    )
    assert r.status_code in (200, 501)
    if r.status_code == 501:
        assert r.json()["error"] == "requires_postgres_backend"
    else:
        assert r.json()["available"] is False


def test_topics_requires_admin(client, tokens):
    r = client.get("/api/admin/session-analysis/topics", headers=_h(tokens["analyst_token"]))
    assert r.status_code in (401, 403)


def test_topics_reports_each_unavailable_reason_distinctly(client, tokens, monkeypatch):
    """Five gates, five messages. In particular a degraded embedder must NOT
    be reported as a missing extra: one is fixed by restarting a worker, the
    other by rebuilding an image."""
    import app.api.admin_session_analysis as api

    monkeypatch.setattr(api, "get_session_analysis_clustering_config", lambda: None)
    body = client.get("/api/admin/session-analysis/topics", headers=_h(tokens["admin_token"])).json()
    assert body["available"] is False
    assert "not enabled" in body["reason"]

    monkeypatch.setattr(api, "get_session_analysis_clustering_config", lambda: {"x": 1})
    monkeypatch.setattr(api, "embedding_capability", lambda: False)
    monkeypatch.setattr(api, "last_degradation_from_jobs", lambda: None)
    body = client.get("/api/admin/session-analysis/topics", headers=_h(tokens["admin_token"])).json()
    assert body["available"] is False
    assert "embeddings" in body["reason"]

    monkeypatch.setattr(
        api,
        "last_degradation_from_jobs",
        lambda: {"reason": "embedder_degraded", "at": "2026-09-16T12:00:00+00:00"},
    )
    body = client.get("/api/admin/session-analysis/topics", headers=_h(tokens["admin_token"])).json()
    assert body["available"] is False
    assert "restart" in body["reason"].lower()
    assert "agnes[embeddings]" not in body["reason"]


def test_topics_returns_an_empty_state_rather_than_an_error_with_no_run(client, tokens):
    r = client.get("/api/admin/session-analysis/topics", headers=_h(tokens["admin_token"]))
    assert r.status_code == 200
    assert r.json()["topics"] == []


def test_topics_response_never_carries_a_centroid(client, tokens, monkeypatch):
    """FIX 2 (whole-branch review): the browser response must not carry each
    topic's 384-float centroid — that vector is only for `_assign_pending`'s
    nearest-centroid math, not for rendering a table. PG-only (session_topics
    has no DuckDB sibling under the A3 ratchet); skip the DuckDB parametrize.
    """
    if tokens["backend"] != "pg":
        pytest.skip("session_topics is Postgres-only")

    from datetime import UTC, datetime

    import app.api.admin_session_analysis as api
    from src.repositories import session_facets_repo, session_topics_repo

    monkeypatch.setattr(api, "get_session_analysis_clustering_config", lambda: {"x": 1})
    monkeypatch.setattr(api, "last_degradation_from_jobs", lambda: None)
    monkeypatch.setattr(api, "embedding_capability", lambda: True)
    # The gate checks scikit-learn separately from the embedding model, and CI
    # installs neither (the `embeddings` extra pulls torch). Patch both, or this
    # test asserts availability on a host that genuinely cannot cluster.
    monkeypatch.setattr(api, "clustering_available", lambda: True)

    now = datetime(2026, 9, 16, 12, 0, tzinfo=UTC)
    session_facets_repo().upsert(
        {
            "source": "chat",
            "thread_id": "t1",
            "extracted_at": now,
            "model": "test",
            "prompt_version": 1,
            "task_label": "a label",
            "conversation_end": now,
        }
    )
    topics = session_topics_repo()
    topics.start_run("r1", created_at=now, random_seed=42, n_init=3, embedding_model="bge-small", embedding_version=1)
    topics.complete_run(
        "r1",
        topics=[
            {
                "topic_id": 1,
                "size": 1,
                "centroid": [0.1, 0.2] + [0.0] * 382,
                "mean_distance": 0.3,
                "medoid_source": "chat",
                "medoid_thread_id": "t1",
                "provisional_name": "a label",
                "is_misc": False,
            }
        ],
        assignments=[
            {
                "source": "chat",
                "thread_id": "t1",
                "topic_id": 1,
                "distance": 0.3,
                "assigned_by": "fit",
                "assigned_at": now,
            }
        ],
        k=1,
        n_conversations=1,
        mean_distance=0.3,
        completed_at=now,
    )

    r = client.get("/api/admin/session-analysis/topics", headers=_h(tokens["admin_token"]))
    assert r.status_code == 200
    body = r.json()
    assert body["available"] is True
    assert len(body["topics"]) == 1
    assert "centroid" not in body["topics"][0]
    assert body["topics"][0]["topic_id"] == 1


def test_topic_conversations_requires_admin(client, tokens):
    r = client.get("/api/admin/session-analysis/topics/1", headers=_h(tokens["analyst_token"]))
    assert r.status_code in (401, 403)


def test_topic_conversations_empty_state_with_no_run(client, tokens):
    r = client.get("/api/admin/session-analysis/topics/1", headers=_h(tokens["admin_token"]))
    assert r.status_code == 200
    body = r.json()
    assert body["topic_id"] == 1
    assert body["conversations"] == []


def test_refit_enqueues_under_the_shared_fixed_key(client, tokens, monkeypatch):
    if tokens["backend"] != "pg":
        pytest.skip("a fit resolves Postgres-only repos; the DuckDB refusal has its own tests")

    import app.api.admin_session_analysis as api
    from app.worker.kinds_session_topics import FIT_IDEMPOTENCY_KEY

    seen = {}

    class _Jobs:
        def enqueue(self, kind, payload, idempotency_key=None):
            seen.update(kind=kind, key=idempotency_key)
            return "job-1"

    monkeypatch.setattr(api, "jobs_repo", lambda: _Jobs())
    monkeypatch.setattr(api, "get_session_analysis_clustering_config", lambda: {"x": 1})
    monkeypatch.setattr(api, "get_session_analysis_config", lambda: {"corpora": ("chat", "analyst")})
    monkeypatch.setattr(api, "last_degradation_from_jobs", lambda: None)
    monkeypatch.setattr(api, "embedding_capability", lambda: True)
    # The gate checks scikit-learn separately from the embedding model, and CI
    # installs neither (the `embeddings` extra pulls torch). Patch both, or this
    # test asserts availability on a host that genuinely cannot cluster.
    monkeypatch.setattr(api, "clustering_available", lambda: True)

    r = client.post(
        "/api/admin/session-analysis/topics/refit",
        headers=_h(tokens["admin_token"]),
    )

    assert r.status_code == 200
    assert r.json() == {"status": "enqueued", "reason": None}
    assert seen == {"kind": "session-topics-fit", "key": FIT_IDEMPOTENCY_KEY}
    assert FIT_IDEMPOTENCY_KEY == "session-topics-fit"


def test_refit_skips_rather_than_enqueues_when_unavailable(client, tokens, monkeypatch):
    """When clustering is off, refit must not touch jobs_repo() at all."""
    import app.api.admin_session_analysis as api

    called = {"enqueue": False}

    class _Jobs:
        def enqueue(self, *a, **k):
            called["enqueue"] = True
            return "job-1"

    monkeypatch.setattr(api, "jobs_repo", lambda: _Jobs())
    monkeypatch.setattr(api, "get_session_analysis_clustering_config", lambda: None)

    r = client.post(
        "/api/admin/session-analysis/topics/refit",
        headers=_h(tokens["admin_token"]),
    )

    assert r.status_code == 200
    assert r.json()["status"] == "skipped"
    assert r.json()["reason"] is not None
    assert called["enqueue"] is False


def test_topics_reports_fit_availability_separately_from_its_own(client, tokens, monkeypatch):
    """The page must not infer the refit button's state from `available`.

    A read and a fit ask different questions — the fit clusters vectors that
    are already stored — so the read reports BOTH answers and the browser
    gates the button on the second. Inferring it disabled the one control
    that still worked on a degraded worker (Devin review PR #2746).
    """
    if tokens["backend"] != "pg":
        pytest.skip("a fit resolves Postgres-only repos; the DuckDB refusal has its own tests")

    import app.api.admin_session_analysis as api

    monkeypatch.setattr(api, "get_session_analysis_clustering_config", lambda: {"x": 1})
    monkeypatch.setattr(api, "get_session_analysis_config", lambda: {"corpora": ("chat", "analyst")})
    monkeypatch.setattr(api, "embedding_capability", lambda: False)
    monkeypatch.setattr(api, "clustering_available", lambda: True)
    monkeypatch.setattr(
        api,
        "last_degradation_from_jobs",
        lambda: {"reason": "embedder_degraded", "at": "2026-09-16T12:00:00+00:00"},
    )

    body = client.get("/api/admin/session-analysis/topics", headers=_h(tokens["admin_token"])).json()

    assert body["available"] is False
    assert body["refit_available"] is True, "a fit over stored vectors survives a degraded embedder"
    assert body["refit_reason"] is None


def test_topics_reports_the_fit_unavailable_without_scikit_learn(client, tokens, monkeypatch):
    """The one dependency that does stop a fit — and the reason travels with
    the flag, so the button can say why it is disabled."""
    import app.api.admin_session_analysis as api

    monkeypatch.setattr(api, "get_session_analysis_clustering_config", lambda: {"x": 1})
    monkeypatch.setattr(api, "get_session_analysis_config", lambda: {"corpora": ("chat", "analyst")})
    monkeypatch.setattr(api, "last_degradation_from_jobs", lambda: None)
    monkeypatch.setattr(api, "embedding_capability", lambda: True)
    monkeypatch.setattr(api, "clustering_available", lambda: False)

    body = client.get("/api/admin/session-analysis/topics", headers=_h(tokens["admin_token"])).json()

    assert body["available"] is False
    assert body["refit_available"] is False
    assert "scikit-learn" in body["refit_reason"]


def test_an_available_topics_read_still_carries_the_fit_answer(client, tokens, monkeypatch):
    """The happy path must not omit it — the page reads the same two keys on
    every response, and a missing one would silently disable the button."""
    if tokens["backend"] != "pg":
        pytest.skip("a fit resolves Postgres-only repos; the DuckDB refusal has its own tests")

    import app.api.admin_session_analysis as api

    monkeypatch.setattr(api, "get_session_analysis_clustering_config", lambda: {"x": 1})
    monkeypatch.setattr(api, "get_session_analysis_config", lambda: {"corpora": ("chat", "analyst")})
    monkeypatch.setattr(api, "last_degradation_from_jobs", lambda: None)
    monkeypatch.setattr(api, "embedding_capability", lambda: True)
    monkeypatch.setattr(api, "clustering_available", lambda: True)

    body = client.get("/api/admin/session-analysis/topics", headers=_h(tokens["admin_token"])).json()

    assert body["refit_available"] is True
    assert body["refit_reason"] is None


def test_refit_still_enqueues_while_the_embedder_is_degraded(client, tokens, monkeypatch):
    """A fit clusters stored vectors, so a dead embedder must not block it.

    This is the surface half of FIX 8. `run_fit` gates on
    `_gate(needs_embedder=False)` precisely so a refit survives a degraded
    worker — but the endpoint that enqueues it reused the read-side gate and
    answered `skipped`, making the dividend unreachable. It matters most
    exactly here: once the embedder degrades, every automatic
    `session-topics-assign` tick raises at its own embedder gate and can no
    longer job-chain the fit, so this button is the only way left to refresh
    a stale run (Devin review PR #2746).
    """
    if tokens["backend"] != "pg":
        pytest.skip("a fit resolves Postgres-only repos; the DuckDB refusal has its own tests")

    import app.api.admin_session_analysis as api

    seen = {}

    class _Jobs:
        def enqueue(self, kind, payload, idempotency_key=None):
            seen.update(kind=kind, key=idempotency_key)
            return "job-1"

    monkeypatch.setattr(api, "jobs_repo", lambda: _Jobs())
    monkeypatch.setattr(api, "get_session_analysis_clustering_config", lambda: {"x": 1})
    monkeypatch.setattr(api, "get_session_analysis_config", lambda: {"corpora": ("chat", "analyst")})
    monkeypatch.setattr(
        api,
        "last_degradation_from_jobs",
        lambda: {"reason": "embedder_degraded", "at": "2026-09-16T12:00:00+00:00"},
    )
    # The embedder is gone in both senses a degraded worker presents: the
    # persisted marker above, and the capability probe the marker causes to
    # start returning False. Neither is a fit's business.
    monkeypatch.setattr(api, "embedding_capability", lambda: False)
    monkeypatch.setattr(api, "clustering_available", lambda: True)

    r = client.post("/api/admin/session-analysis/topics/refit", headers=_h(tokens["admin_token"]))

    assert r.status_code == 200
    assert r.json() == {"status": "enqueued", "reason": None}
    assert seen["kind"] == "session-topics-fit"

    # ...and the READ still says the embedder is degraded, because for
    # assignment it genuinely is. Relaxing the refit gate must not quietly
    # relax the page's honesty about the instance's state.
    body = client.get("/api/admin/session-analysis/topics", headers=_h(tokens["admin_token"])).json()
    assert body["available"] is False
    assert "restart" in body["reason"].lower()


def test_refit_still_skips_without_scikit_learn(client, tokens, monkeypatch):
    """The one dependency a fit DOES need. Without it the job would only skip,
    so enqueueing would report success for work that cannot happen."""
    import app.api.admin_session_analysis as api

    called = {"enqueue": False}

    class _Jobs:
        def enqueue(self, *a, **k):
            called["enqueue"] = True
            return "job-1"

    monkeypatch.setattr(api, "jobs_repo", lambda: _Jobs())
    monkeypatch.setattr(api, "get_session_analysis_clustering_config", lambda: {"x": 1})
    monkeypatch.setattr(api, "get_session_analysis_config", lambda: {"corpora": ("chat", "analyst")})
    monkeypatch.setattr(api, "last_degradation_from_jobs", lambda: None)
    monkeypatch.setattr(api, "embedding_capability", lambda: True)
    monkeypatch.setattr(api, "clustering_available", lambda: False)

    r = client.post("/api/admin/session-analysis/topics/refit", headers=_h(tokens["admin_token"]))

    assert r.status_code == 200
    assert r.json()["status"] == "skipped"
    assert "scikit-learn" in r.json()["reason"]
    assert called["enqueue"] is False


def _clustering_fully_available(monkeypatch):
    """Every gate open EXCEPT whatever the caller is actually testing."""
    import app.api.admin_session_analysis as api

    monkeypatch.setattr(api, "get_session_analysis_clustering_config", lambda: {"x": 1})
    monkeypatch.setattr(api, "get_session_analysis_config", lambda: {"corpora": ("chat", "analyst")})
    monkeypatch.setattr(api, "last_degradation_from_jobs", lambda: None)
    monkeypatch.setattr(api, "embedding_capability", lambda: True)
    monkeypatch.setattr(api, "clustering_available", lambda: True)
    return api


def test_refit_refuses_rather_than_reporting_success_on_duckdb(client, tokens, monkeypatch):
    """Reporting success for work that provably cannot happen is the wrong answer.

    `jobs_repo()` is a frozen dual-backend pair, so it resolves fine on
    DuckDB and the enqueue succeeded — but `run_fit` then resolves the
    Postgres-only topic repos, catches `RequiresPostgresBackend` and skips,
    so the operator got a queued message and no run, ever. The gate now
    resolves a clustering repo itself (Devin review PR #2746).
    """
    if tokens["backend"] != "duckdb":
        pytest.skip("DuckDB-side behaviour")

    api = _clustering_fully_available(monkeypatch)
    called = {"enqueue": False}

    class _Jobs:
        def enqueue(self, *a, **k):
            called["enqueue"] = True
            return "job-1"

    monkeypatch.setattr(api, "jobs_repo", lambda: _Jobs())

    r = client.post("/api/admin/session-analysis/topics/refit", headers=_h(tokens["admin_token"]))

    assert r.status_code == 200, "a clean refusal, not a 501 — same convention as the reads"
    assert r.json()["status"] == "skipped"
    assert "Postgres" in r.json()["reason"]
    assert called["enqueue"] is False, "nothing may be queued that cannot run"


def test_topics_reports_the_fit_unavailable_on_duckdb(client, tokens, monkeypatch):
    """...and the page learns it from the same answer, so the button is off.

    This is the half that made the bug reachable: splitting the refit gate
    out gave `refit_available` no view of the backend, so it read True on
    DuckDB and the page ENABLED the one control guaranteed to do nothing.
    """
    if tokens["backend"] != "duckdb":
        pytest.skip("DuckDB-side behaviour")

    _clustering_fully_available(monkeypatch)

    body = client.get("/api/admin/session-analysis/topics", headers=_h(tokens["admin_token"])).json()

    assert body["available"] is False
    assert body["refit_available"] is False
    assert "Postgres" in body["refit_reason"]


def test_refit_requires_admin(client, tokens):
    r = client.post(
        "/api/admin/session-analysis/topics/refit",
        headers=_h(tokens["analyst_token"]),
    )
    assert r.status_code in (401, 403)


def test_all_three_routes_declare_an_audit_posture():
    from src.audit_posture import POSTURE, READ_POSTURE

    assert READ_POSTURE["GET /api/admin/session-analysis/topics"]
    assert READ_POSTURE["GET /api/admin/session-analysis/topics/{topic_id}"]
    assert POSTURE["POST /api/admin/session-analysis/topics/refit"] == "session_topics_refit"


def test_the_refit_action_is_in_the_audit_catalog():
    from src.audit_events import CATALOG, is_cataloged

    assert "session_topics_refit" in CATALOG
    assert is_cataloged("session_topics_refit")
