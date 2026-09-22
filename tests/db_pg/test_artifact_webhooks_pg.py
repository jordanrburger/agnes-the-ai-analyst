"""Artifact change webhooks — repository contract, on Postgres.

PG-side by necessity, not by preference: ``artifact_webhooks`` is
Postgres-only (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend
discipline"). Bootstrap follows ``tests/db_pg/test_artifacts_pg.py``.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.db_pg.test_artifacts_pg import _mk, _upgrade


@pytest.fixture
def repos(pg_engine):
    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO users (id, email, created_at) VALUES ('u1', 'a@example.com', now()) ON CONFLICT DO NOTHING"
            )
        )

    from src.repositories.artifact_webhooks_pg import ArtifactWebhooksPgRepository
    from src.repositories.publications_pg import PublicationsPgRepository

    return PublicationsPgRepository(pg_engine), ArtifactWebhooksPgRepository(pg_engine)


def _add(hooks, pub_id, **over):
    kwargs = {
        "url": "https://example.com/hook",
        "secret_hash": "sha256:deadbeef",
        "events": ["artifact.changed"],
        "created_by": "u1",
    }
    kwargs.update(over)
    return hooks.create(pub_id, **kwargs)


def test_create_returns_the_row_with_a_prefixed_id(repos):
    pubs, hooks = repos
    pub = _mk(pubs)

    row = _add(hooks, pub["id"])
    assert row["id"].startswith("awh_")
    assert row["url"] == "https://example.com/hook"
    assert row["events"] == ["artifact.changed"]
    assert row["active"] is True
    assert row["failures"] == 0
    assert row["created_by"] == "u1"
    assert row["created_at"] is not None


def test_list_is_scoped_to_one_artifact_and_stably_ordered(repos):
    pubs, hooks = repos
    a, b = _mk(pubs), _mk(pubs, title="Other")
    first = _add(hooks, a["id"], url="https://example.com/one")
    second = _add(hooks, a["id"], url="https://example.com/two")
    _add(hooks, b["id"], url="https://example.com/elsewhere")

    assert [h["id"] for h in hooks.list(a["id"])] == [first["id"], second["id"]]
    assert [h["url"] for h in hooks.list(b["id"])] == ["https://example.com/elsewhere"]


def test_list_of_an_artifact_with_no_webhooks_is_empty(repos):
    pubs, hooks = repos
    assert hooks.list(_mk(pubs)["id"]) == []


def test_only_the_secret_hash_is_ever_stored(repos, pg_engine):
    """The signing secret is shown once at creation and never again — no
    column here can reconstruct it."""
    pubs, hooks = repos
    pub = _mk(pubs)
    row = _add(hooks, pub["id"], secret_hash="sha256:abc123")

    assert row["secret_hash"] == "sha256:abc123"
    assert "secret" not in {k for k in row if k != "secret_hash"}
    with pg_engine.connect() as conn:
        columns = {c[0] for c in conn.execute(sa.text("SELECT * FROM artifact_webhooks LIMIT 0")).cursor.description}
    assert "secret" not in columns


def test_delete_is_scoped_to_its_artifact(repos):
    """A manager of one artifact must not be able to delete another's hook
    by guessing its id."""
    pubs, hooks = repos
    a, b = _mk(pubs), _mk(pubs, title="Other")
    hook = _add(hooks, a["id"])

    assert hooks.delete(b["id"], hook["id"]) is False
    assert len(hooks.list(a["id"])) == 1

    assert hooks.delete(a["id"], hook["id"]) is True
    assert hooks.list(a["id"]) == []


def test_delete_of_an_unknown_id_is_false_not_an_error(repos):
    pubs, hooks = repos
    assert hooks.delete(_mk(pubs)["id"], "awh_missing") is False


def test_record_failure_bumps_the_counter_and_leaves_active_alone(repos):
    """Nothing here disables a subscriber: a temporary outage and a dead URL
    look identical from the repository, so deactivation stays the owner's
    call."""
    pubs, hooks = repos
    pub = _mk(pubs)
    hook = _add(hooks, pub["id"])

    assert hooks.record_failure(hook["id"]) == 1
    assert hooks.record_failure(hook["id"]) == 2

    current = hooks.list(pub["id"])[0]
    assert current["failures"] == 2
    assert current["active"] is True


def test_record_failure_on_a_deleted_webhook_is_zero_not_an_error(repos):
    """The delivery worker races with a manager removing the row; a
    bookkeeping write losing that race must not raise."""
    pubs, hooks = repos
    pub = _mk(pubs)
    hook = _add(hooks, pub["id"])
    hooks.delete(pub["id"], hook["id"])

    assert hooks.record_failure(hook["id"]) == 0


def test_deleting_the_artifact_cascades_its_webhooks(repos):
    pubs, hooks = repos
    pub = _mk(pubs)
    _add(hooks, pub["id"])

    pubs.delete(pub["id"])
    assert hooks.list(pub["id"]) == []


def test_create_with_a_cap_refuses_once_the_cap_is_reached(repos):
    pubs, hooks = repos
    pub = _mk(pubs)
    assert _add(hooks, pub["id"], cap=2) is not None
    assert _add(hooks, pub["id"], cap=2) is not None
    assert _add(hooks, pub["id"], cap=2) is None
    assert len(hooks.list(pub["id"])) == 2


def test_concurrent_creates_never_exceed_the_cap(repos):
    """Count and insert run under one per-artifact lock in one transaction,
    so racing creates cannot both take the last slot."""
    import threading

    pubs, hooks = repos
    pub = _mk(pubs)
    _add(hooks, pub["id"])
    barrier = threading.Barrier(8)
    results: list = []

    def one() -> None:
        barrier.wait()
        results.append(_add(hooks, pub["id"], cap=3))

    threads = [threading.Thread(target=one) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(r is not None for r in results) == 2
    assert len(hooks.list(pub["id"])) == 3
