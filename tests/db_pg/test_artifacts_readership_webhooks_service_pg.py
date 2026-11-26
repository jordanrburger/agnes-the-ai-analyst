"""Readership + change webhooks through the real ``ArtifactsService``
against Postgres (wave 2 Task 5, spec §3).

Complements the pure-repository contract tests (``test_artifact_reads_pg.py``,
``test_artifact_webhooks_pg.py``) and the pure-service unit tests
(``tests/test_artifacts_readership.py``, ``tests/test_artifacts_webhooks.py``)
by proving the seam between the two: a real artifact, a real
``artifact_reads``/``artifact_webhooks`` row, and a real ``jobs`` enqueue,
all through Postgres.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_pg import _upgrade

OWNER = "artreader-owner"


@pytest.fixture
def service(pg_engine):
    from app.instance_config import artifacts_limits
    from src.artifacts.service import ArtifactsService
    from src.repositories.artifact_comments_pg import ArtifactCommentsPgRepository
    from src.repositories.artifact_reads_pg import ArtifactReadsPgRepository
    from src.repositories.artifact_webhooks_pg import ArtifactWebhooksPgRepository
    from src.repositories.artifacts_pg import ArtifactsPgRepository
    from src.repositories.design_systems_pg import DesignSystemsPgRepository

    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email, created_at) VALUES (:id, :e, now()) ON CONFLICT DO NOTHING"),
            {"id": OWNER, "e": "owner@example.com"},
        )

    svc = ArtifactsService(
        repo=ArtifactsPgRepository(pg_engine),
        comments_repo=ArtifactCommentsPgRepository(pg_engine),
        store=FakeObjectStore(),
        limits=artifacts_limits(),
        config={"host": "hub.agnes.example.com", "external_access": "allow"},
        design_systems_repo=DesignSystemsPgRepository(pg_engine),
    )
    svc._reads = ArtifactReadsPgRepository(pg_engine)
    svc._webhooks = ArtifactWebhooksPgRepository(pg_engine)
    return svc


@pytest.fixture
def artifact(service):
    return service.create(
        actor={"id": OWNER},
        title="Report",
        content={"markdown": "# Report\n\nBody text.\n"},
        visibility="instance",
        instance_audience="everyone",
        comments_open=False,
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )


def test_record_read_off_by_default_writes_nothing(service, artifact, pg_engine, monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: False if name == "open_counts" else real(name))

    recorded = service.record_read(artifact_id=artifact["id"], version_number=1, user_id="u1")

    assert recorded is False
    with pg_engine.connect() as conn:
        count = conn.execute(sa.text("SELECT count(*) FROM artifact_reads")).scalar()
    assert count == 0


def test_record_read_when_enabled_writes_a_row_and_enqueues_a_webhook_job(service, artifact, pg_engine, monkeypatch):
    from src.repositories.jobs_pg import JobsPgRepository
    from src.repositories.users_pg import UsersPgRepository

    monkeypatch.setattr("src.repositories.jobs_repo", lambda: JobsPgRepository(pg_engine))
    monkeypatch.setattr("src.repositories.users_repo", lambda: UsersPgRepository(pg_engine))
    service.update_settings(actor={"id": OWNER}, artifact_id=artifact["id"], readership_enabled=True)
    webhook = service.create_webhook(
        actor={"id": OWNER}, artifact_id=artifact["id"], url="https://example.com/hook", events=["read"]
    )

    def _validate(url: str) -> str:
        return "203.0.113.1"

    monkeypatch.setattr(type(service), "_webhook_url_validator", staticmethod(lambda: _validate))

    recorded = service.record_read(artifact_id=artifact["id"], version_number=1, user_id="u1")

    assert recorded is True
    with pg_engine.connect() as conn:
        reads = conn.execute(sa.text("SELECT count(*) FROM artifact_reads")).scalar()
        job = (
            conn.execute(sa.text("SELECT kind, payload_json FROM jobs WHERE kind = 'artifact-webhook-deliver'"))
            .mappings()
            .first()
        )
    assert reads == 1
    assert job is not None
    import json

    payload = job["payload_json"] if isinstance(job["payload_json"], dict) else json.loads(job["payload_json"])
    assert payload["webhook_id"] == webhook["id"]
    assert payload["body"]["kinds"] == ["read"]

    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE users SET active = false WHERE id = :id"), {"id": OWNER})
    assert service.record_read(artifact_id=artifact["id"], version_number=1, user_id="u2") is True
    with pg_engine.connect() as conn:
        queued = conn.execute(sa.text("SELECT count(*) FROM jobs WHERE kind = 'artifact-webhook-deliver'")).scalar()
    assert queued == 1


def test_with_open_counts_on_a_read_without_readership_is_counted_but_never_named(
    service, artifact, pg_engine, monkeypatch
):
    from app import switches
    from src.repositories.jobs_pg import JobsPgRepository

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "open_counts" else real(name))
    monkeypatch.setattr("src.repositories.jobs_repo", lambda: JobsPgRepository(pg_engine))
    monkeypatch.setattr(type(service), "_webhook_url_validator", staticmethod(lambda: lambda u: "203.0.113.1"))
    service.create_webhook(
        actor={"id": OWNER}, artifact_id=artifact["id"], url="https://example.com/hook", events=["read"]
    )

    assert service.record_read(artifact_id=artifact["id"], version_number=1, user_id="u1") is True
    assert service.record_read(artifact_id=artifact["id"], version_number=1, anonymous=True) is True

    summary = service.reads.summary(artifact["id"])
    assert (summary["total"], summary["readers"], summary["anonymous"]) == (2, 1, 1)
    assert service.reads.readers(artifact["id"]) == []
    assert service.reads.list(artifact["id"]) == []
    with pg_engine.connect() as conn:
        jobs = conn.execute(sa.text("SELECT count(*) FROM jobs WHERE kind = 'artifact-webhook-deliver'")).scalar()
    assert jobs == 0


def test_with_open_counts_off_again_the_counts_leave_out_unnamed_reads(service, artifact, monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "open_counts" else real(name))
    assert service.record_read(artifact_id=artifact["id"], version_number=1, user_id="u1") is True
    assert service.reads_summary(artifact["id"])["summary"]["total"] == 1

    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: False if name == "open_counts" else real(name),
    )
    assert service.reads_summary(artifact["id"])["summary"]["total"] == 0


def test_a_second_read_in_the_window_does_not_enqueue_again(service, artifact, pg_engine):
    service.update_settings(actor={"id": OWNER}, artifact_id=artifact["id"], readership_enabled=True)

    service.record_read(artifact_id=artifact["id"], version_number=1, user_id="u1")
    service.record_read(artifact_id=artifact["id"], version_number=1, user_id="u1")

    with pg_engine.connect() as conn:
        reads = conn.execute(sa.text("SELECT count(*) FROM artifact_reads")).scalar()
    assert reads == 1


def test_submitting_a_version_notifies_a_subscribed_webhook(service, artifact, monkeypatch, pg_engine):
    from src.repositories.jobs_pg import JobsPgRepository

    monkeypatch.setattr("src.repositories.jobs_repo", lambda: JobsPgRepository(pg_engine))

    def _validate(url: str) -> str:
        return "203.0.113.1"

    monkeypatch.setattr(type(service), "_webhook_url_validator", staticmethod(lambda: _validate))
    service.create_webhook(
        actor={"id": OWNER}, artifact_id=artifact["id"], url="https://example.com/hook", events=["version"]
    )

    service.submit_version(
        actor={"id": OWNER, "level": "owner"},
        artifact_id=artifact["id"],
        content={"markdown": "# Report\n\nUpdated body.\n"},
        note=None,
        base_version=1,
        title=None,
        design_system_ref=None,
    )

    with pg_engine.connect() as conn:
        count = conn.execute(sa.text("SELECT count(*) FROM jobs WHERE kind = 'artifact-webhook-deliver'")).scalar()
    assert count == 1


@pytest.mark.parametrize("redesign_enabled", [False, True])
def test_final_webhook_requires_committed_transition_and_explicit_subscription(
    service, artifact, monkeypatch, pg_engine, redesign_enabled
):
    from app import switches
    from src.artifacts.errors import InvalidContent, InvalidState, StorageFailed
    from src.repositories.jobs_pg import JobsPgRepository

    original = switches.switch_value
    state = {"enabled": True}
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name, **kwargs: state["enabled"] if name == "artifact_settings_redesign" else original(name, **kwargs),
    )
    monkeypatch.setattr("src.repositories.jobs_repo", lambda: JobsPgRepository(pg_engine))
    monkeypatch.setattr(type(service), "_webhook_url_validator", staticmethod(lambda: lambda url: "203.0.113.1"))
    webhook = service.create_webhook(
        actor={"id": OWNER}, artifact_id=artifact["id"], url="https://example.com/final", events=["final"]
    )
    service.create_webhook(actor={"id": OWNER}, artifact_id=artifact["id"], url="https://example.com/default")
    service.store.fail_put = True
    with pytest.raises(StorageFailed):
        service.create(
            actor={"id": OWNER},
            title="Unfinished upload",
            content={"markdown": "# Unfinished upload"},
            visibility="instance",
            instance_audience="everyone",
            reader_menu=True,
            password=None,
            design_system_ref=None,
        )
    service.store.fail_put = False
    shell = next(row for row in service.repo.list_all() if row["id"] != artifact["id"])
    assert shell["head_version"] is None
    service.create_webhook(
        actor={"id": OWNER}, artifact_id=shell["id"], url="https://example.com/unfinished", events=["final"]
    )
    state["enabled"] = redesign_enabled
    if redesign_enabled:
        with pytest.raises(InvalidState) as refusal:
            service.update_settings(actor={"id": OWNER}, artifact_id=shell["id"], status="final")
        assert (refusal.value.status, refusal.value.code) == (409, "invalid_state")
        assert service.repo.get(shell["id"])["status"] == "draft"
    else:
        assert (
            service.update_settings(actor={"id": OWNER}, artifact_id=shell["id"], status="final")["status"] == "final"
        )
        service.update_settings(actor={"id": OWNER}, artifact_id=shell["id"], status="draft")
    if not redesign_enabled:
        with pytest.raises(InvalidContent):
            service.create_webhook(
                actor={"id": OWNER}, artifact_id=artifact["id"], url="https://example.com/disabled", events=["final"]
            )
    with pg_engine.begin() as conn:
        conn.execute(sa.text("ALTER TABLE artifacts ADD CONSTRAINT test_refuse_final CHECK (status <> 'final')"))
    with pytest.raises(sa.exc.IntegrityError):
        service.update_settings(actor={"id": OWNER}, artifact_id=artifact["id"], status="final")
    with pg_engine.begin() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM jobs WHERE kind = 'artifact-webhook-deliver'")).scalar() == 0
        conn.execute(sa.text("ALTER TABLE artifacts DROP CONSTRAINT test_refuse_final"))
    assert service.repo.get(artifact["id"])["status"] == "draft"
    service.update_settings(actor={"id": OWNER}, artifact_id=artifact["id"], status="final")
    service.update_settings(actor={"id": OWNER}, artifact_id=artifact["id"], status="final")
    if redesign_enabled:
        service.submit_version(
            actor={"id": OWNER},
            artifact_id=artifact["id"],
            content={"markdown": "# Report\n\nUpdated final content."},
            note=None,
            base_version=1,
            title=None,
            design_system_ref=None,
        )
        assert service.repo.get(artifact["id"])["status"] == "final"
    with pg_engine.connect() as conn:
        payloads = (
            conn.execute(
                sa.text("SELECT CAST(payload_json AS jsonb) FROM jobs WHERE kind = 'artifact-webhook-deliver'"),
            )
            .scalars()
            .all()
        )
    final_payloads = [payload for payload in payloads if payload["body"]["kinds"] == ["final"]]
    assert len(final_payloads) == int(redesign_enabled)
    if redesign_enabled:
        assert final_payloads[0]["webhook_id"] == webhook["id"]
        body = final_payloads[0]["body"]
        assert (body["event"], body["kinds"], body["status"], body["version_number"]) == (
            "artifact.changed",
            ["final"],
            "final",
            1,
        )


def test_create_webhook_caps_at_five(service, artifact, monkeypatch):
    monkeypatch.setattr(type(service), "_webhook_url_validator", staticmethod(lambda: lambda u: "203.0.113.1"))
    for _ in range(5):
        service.create_webhook(
            actor={"id": OWNER}, artifact_id=artifact["id"], url="https://example.com/hook", events=["read"]
        )

    from src.artifacts.errors import QuotaExceeded

    with pytest.raises(QuotaExceeded):
        service.create_webhook(
            actor={"id": OWNER}, artifact_id=artifact["id"], url="https://example.com/hook", events=["read"]
        )
