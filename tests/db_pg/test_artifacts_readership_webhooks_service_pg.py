"""Readership + change webhooks through the real ``PublicationsService``
against Postgres (wave 2 Task 5, spec §3).

Complements the pure-repository contract tests (``test_artifact_reads_pg.py``,
``test_artifact_webhooks_pg.py``) and the pure-service unit tests
(``tests/test_artifacts_readership.py``, ``tests/test_artifacts_webhooks.py``)
by proving the seam between the two: a real publication, a real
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
    from app.instance_config import publications_limits
    from src.artifacts.service import PublicationsService
    from src.repositories.artifact_reads_pg import ArtifactReadsPgRepository
    from src.repositories.artifact_webhooks_pg import ArtifactWebhooksPgRepository
    from src.repositories.design_systems_pg import DesignSystemsPgRepository
    from src.repositories.publication_comments_pg import PublicationCommentsPgRepository
    from src.repositories.publications_pg import PublicationsPgRepository

    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email, created_at) VALUES (:id, :e, now()) ON CONFLICT DO NOTHING"),
            {"id": OWNER, "e": "owner@example.com"},
        )

    svc = PublicationsService(
        repo=PublicationsPgRepository(pg_engine),
        comments_repo=PublicationCommentsPgRepository(pg_engine),
        store=FakeObjectStore(),
        limits=publications_limits(),
        config={"host": "hub.agnes.example.com", "external_access": "allow"},
        design_systems_repo=DesignSystemsPgRepository(pg_engine),
    )
    svc._reads = ArtifactReadsPgRepository(pg_engine)
    svc._webhooks = ArtifactWebhooksPgRepository(pg_engine)
    return svc


@pytest.fixture
def publication(service):
    return service.create(
        actor={"id": OWNER},
        title="Report",
        content={"markdown": "# Report\n\nBody text.\n"},
        visibility="instance",
        instance_audience="everyone",
        accept_versions_mode="off",
        comments_mode="off",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )


def test_record_read_off_by_default_writes_nothing(service, publication, pg_engine):
    recorded = service.record_read(publication_id=publication["id"], version_number=1, user_id="u1")

    assert recorded is False
    with pg_engine.connect() as conn:
        count = conn.execute(sa.text("SELECT count(*) FROM artifact_reads")).scalar()
    assert count == 0


def test_record_read_when_enabled_writes_a_row_and_enqueues_a_webhook_job(service, publication, pg_engine, monkeypatch):
    from src.repositories.jobs_pg import JobsPgRepository

    monkeypatch.setattr("src.repositories.jobs_repo", lambda: JobsPgRepository(pg_engine))
    service.update_settings(actor={"id": OWNER}, publication_id=publication["id"], readership_enabled=True)
    webhook = service.create_webhook(
        actor={"id": OWNER}, publication_id=publication["id"], url="https://example.com/hook", events=["read"]
    )

    def _validate(url: str) -> str:
        return "203.0.113.1"

    monkeypatch.setattr(type(service), "_webhook_url_validator", staticmethod(lambda: _validate))

    recorded = service.record_read(publication_id=publication["id"], version_number=1, user_id="u1")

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


def test_a_second_read_in_the_window_does_not_enqueue_again(service, publication, pg_engine):
    service.update_settings(actor={"id": OWNER}, publication_id=publication["id"], readership_enabled=True)

    service.record_read(publication_id=publication["id"], version_number=1, user_id="u1")
    service.record_read(publication_id=publication["id"], version_number=1, user_id="u1")

    with pg_engine.connect() as conn:
        reads = conn.execute(sa.text("SELECT count(*) FROM artifact_reads")).scalar()
    assert reads == 1


def test_submitting_a_version_notifies_a_subscribed_webhook(service, publication, monkeypatch, pg_engine):
    from src.repositories.jobs_pg import JobsPgRepository

    monkeypatch.setattr("src.repositories.jobs_repo", lambda: JobsPgRepository(pg_engine))

    def _validate(url: str) -> str:
        return "203.0.113.1"

    monkeypatch.setattr(type(service), "_webhook_url_validator", staticmethod(lambda: _validate))
    service.update_settings(actor={"id": OWNER}, publication_id=publication["id"], accept_versions_mode="anyone")
    service.create_webhook(
        actor={"id": OWNER}, publication_id=publication["id"], url="https://example.com/hook", events=["version"]
    )

    service.submit_version(
        actor={"id": OWNER, "level": "owner"},
        publication_id=publication["id"],
        content={"markdown": "# Report\n\nUpdated body.\n"},
        note=None,
        base_version=1,
        title=None,
        design_system_ref=None,
    )

    with pg_engine.connect() as conn:
        count = conn.execute(sa.text("SELECT count(*) FROM jobs WHERE kind = 'artifact-webhook-deliver'")).scalar()
    assert count == 1


def test_create_webhook_caps_at_five(service, publication, monkeypatch):
    monkeypatch.setattr(type(service), "_webhook_url_validator", staticmethod(lambda: lambda u: "203.0.113.1"))
    for _ in range(5):
        service.create_webhook(
            actor={"id": OWNER}, publication_id=publication["id"], url="https://example.com/hook", events=["read"]
        )

    from src.artifacts.errors import QuotaExceeded

    with pytest.raises(QuotaExceeded):
        service.create_webhook(
            actor={"id": OWNER}, publication_id=publication["id"], url="https://example.com/hook", events=["read"]
        )
