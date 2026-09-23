"""Artifact feedback — repository contract and service rules, on Postgres.

PG-side by necessity: ``artifact_feedback`` is Postgres-only (A3 PG-first
ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"). The DuckDB side's
contract is that resolving the repo raises the typed
``RequiresPostgresBackend`` — pinned at the bottom of this file.

The service half runs the real ``PublicationsService`` against real
repositories: who may submit (the comment predicate, guests with an open
invitation), who sees what (owner/managers all, a submitter their own), the
status lifecycle (addressed in a live version, dismissed, withdrawn by the
author), the shared hourly comment counter, and the ``feedback`` webhook kind.
"""

from __future__ import annotations

import json

import pytest
import sqlalchemy as sa

from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_pg import _mk, _upgrade

OWNER = "fb-owner"
READER = "fb-reader"
OTHER = "fb-other"


# ---------------------------------------------------------------------------
# repository
# ---------------------------------------------------------------------------


@pytest.fixture
def repos(pg_engine):
    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO users (id, email, created_at) VALUES ('u1', 'a@example.com', now()) ON CONFLICT DO NOTHING"
            )
        )
    from src.repositories.artifact_feedback_pg import ArtifactFeedbackPgRepository
    from src.repositories.publications_pg import PublicationsPgRepository

    return PublicationsPgRepository(pg_engine), ArtifactFeedbackPgRepository(pg_engine)


def _fb(repo, pub_id, **over):
    kwargs = {
        "publication_id": pub_id,
        "version_number": 1,
        "body_markdown": "# Notes\n\nGood.",
        "author_label": "Petr",
        "author_user_id": "u2",
    }
    kwargs.update(over)
    return repo.create(**kwargs)


def test_create_get_and_defaults(repos):
    pubs, fb = repos
    pub = _mk(pubs)
    row = _fb(fb, pub["id"], title="Positioning")

    assert row["id"].startswith("afb_")
    assert row["status"] == "open" and row["addressed_in_version"] is None
    assert row["title"] == "Positioning" and row["author_label"] == "Petr"
    assert fb.get(pub["id"], row["id"])["body_markdown"] == "# Notes\n\nGood."


def test_get_is_scoped_to_its_artifact(repos):
    pubs, fb = repos
    a, b = _mk(pubs), _mk(pubs, title="B")
    row = _fb(fb, a["id"])

    assert fb.get(b["id"], row["id"]) is None


def test_list_filters_by_status_and_author_newest_first(repos):
    pubs, fb = repos
    pub = _mk(pubs)
    first = _fb(fb, pub["id"], author_user_id="u2")
    second = _fb(fb, pub["id"], author_user_id="u3")
    guest = _fb(fb, pub["id"], author_user_id=None, author_guest_id="pin_1", author_label="Guest")
    fb.set_status(pub["id"], first["id"], status="dismissed")

    assert [r["id"] for r in fb.list(pub["id"])] == [guest["id"], second["id"], first["id"]]
    assert {r["id"] for r in fb.list(pub["id"], status="open")} == {second["id"], guest["id"]}
    assert [r["id"] for r in fb.list(pub["id"], author_user_id="u3")] == [second["id"]]
    assert [r["id"] for r in fb.list(pub["id"], author_guest_id="pin_1")] == [guest["id"]]
    assert fb.counts(pub["id"]) == {"open": 2, "addressed": 0, "dismissed": 1}


def test_set_status_pairs_addressed_with_its_version(repos):
    pubs, fb = repos
    pub = _mk(pubs)
    row = _fb(fb, pub["id"])

    done = fb.set_status(pub["id"], row["id"], status="addressed", addressed_in_version=2, status_note="in v2")
    assert done["status"] == "addressed" and done["addressed_in_version"] == 2
    reopened = fb.set_status(pub["id"], row["id"], status="open", addressed_in_version=9)
    assert reopened["status"] == "open" and reopened["addressed_in_version"] is None


def test_the_table_refuses_addressed_without_a_version(repos, pg_engine):
    pubs, fb = repos
    pub = _mk(pubs)
    row = _fb(fb, pub["id"])

    with pytest.raises(sa.exc.IntegrityError):
        fb.set_status(pub["id"], row["id"], status="addressed", addressed_in_version=None)


def test_expected_status_guards_a_concurrent_decision(repos):
    pubs, fb = repos
    pub = _mk(pubs)
    row = _fb(fb, pub["id"])
    fb.set_status(pub["id"], row["id"], status="addressed", addressed_in_version=1)

    assert fb.set_status(pub["id"], row["id"], status="dismissed", expected_status="open") is None
    assert fb.get(pub["id"], row["id"])["status"] == "addressed"


def test_unknown_status_and_missing_author_are_refused(repos):
    pubs, fb = repos
    pub = _mk(pubs)
    with pytest.raises(ValueError):
        fb.list(pub["id"], status="closed")
    with pytest.raises(ValueError):
        _fb(fb, pub["id"], author_user_id=None)


def test_purging_the_artifact_cascades(repos, pg_engine):
    pubs, fb = repos
    pub = _mk(pubs)
    _fb(fb, pub["id"])
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM publications WHERE id = :id"), {"id": pub["id"]})
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM artifact_feedback")).scalar() == 0


# ---------------------------------------------------------------------------
# service
# ---------------------------------------------------------------------------


@pytest.fixture
def service(pg_engine, monkeypatch):
    from app.instance_config import publications_limits
    from src.artifacts.service import PublicationsService
    from src.repositories.artifact_feedback_pg import ArtifactFeedbackPgRepository
    from src.repositories.artifact_webhooks_pg import ArtifactWebhooksPgRepository
    from src.repositories.design_systems_pg import DesignSystemsPgRepository
    from src.repositories.jobs_pg import JobsPgRepository
    from src.repositories.publication_comments_pg import PublicationCommentsPgRepository
    from src.repositories.publications_pg import PublicationsPgRepository

    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        for uid in (OWNER, READER, OTHER):
            conn.execute(
                sa.text("INSERT INTO users (id, email, created_at) VALUES (:id, :e, now()) ON CONFLICT DO NOTHING"),
                {"id": uid, "e": f"{uid}@example.com"},
            )
    monkeypatch.setattr("src.repositories.jobs_repo", lambda: JobsPgRepository(pg_engine))
    limits = dict(publications_limits())
    svc = PublicationsService(
        repo=PublicationsPgRepository(pg_engine),
        comments_repo=PublicationCommentsPgRepository(pg_engine),
        store=FakeObjectStore(),
        limits=limits,
        config={"host": "hub.agnes.example.com", "external_access": "allow"},
        design_systems_repo=DesignSystemsPgRepository(pg_engine),
    )
    svc._feedback = ArtifactFeedbackPgRepository(pg_engine)
    svc._webhooks = ArtifactWebhooksPgRepository(pg_engine)
    monkeypatch.setattr(type(svc), "_display_name", staticmethod(lambda uid: f"Name of {uid}"))
    monkeypatch.setattr(type(svc), "_webhook_url_validator", staticmethod(lambda: lambda url: "203.0.113.1"))
    return svc


def _publication(svc, comments_mode="anyone"):
    return svc.create(
        actor={"id": OWNER},
        title="Positioning",
        content={"markdown": "# Positioning\n\nv1 body.\n"},
        visibility="instance",
        instance_audience="everyone",
        accept_versions_mode="off",
        comments_mode=comments_mode,
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )


def _reader(level="read", uid=READER):
    return {"id": uid, "level": level}


def _owner():
    return {"id": OWNER, "level": "owner"}


def test_a_reader_submits_feedback_on_the_head_by_default(service):
    pub = _publication(service)
    row = service.submit_feedback(
        actor_or_guest=_reader(), publication_id=pub["id"], body="## Notes\n\nTighten the intro.", title="  My   notes "
    )

    assert row["version_number"] == 1 and row["status"] == "open"
    assert row["author_user_id"] == READER and row["author_label"] == f"Name of {READER}"
    assert row["title"] == "My notes"


def test_comments_off_refuses_a_reader_but_not_a_manager(service):
    from src.artifacts.errors import InsufficientLevel

    pub = _publication(service, comments_mode="off")
    with pytest.raises(InsufficientLevel):
        service.submit_feedback(actor_or_guest=_reader(), publication_id=pub["id"], body="x")
    assert service.submit_feedback(actor_or_guest=_owner(), publication_id=pub["id"], body="self note")["id"]


def test_comments_shared_needs_contribute(service):
    from src.artifacts.errors import InsufficientLevel

    pub = _publication(service, comments_mode="shared")
    with pytest.raises(InsufficientLevel):
        service.submit_feedback(actor_or_guest=_reader("read"), publication_id=pub["id"], body="x")
    assert service.submit_feedback(actor_or_guest=_reader("contribute"), publication_id=pub["id"], body="x")["id"]


def test_final_and_trashed_refuse_new_feedback(service):
    from src.artifacts.errors import Finalized, InvalidState

    pub = _publication(service)
    service.update_settings(actor=_owner(), publication_id=pub["id"], status="final")
    with pytest.raises(Finalized):
        service.submit_feedback(actor_or_guest=_reader(), publication_id=pub["id"], body="x")
    service.update_settings(actor=_owner(), publication_id=pub["id"], status="draft")
    service.trash(actor=_owner(), publication_id=pub["id"])
    with pytest.raises(InvalidState):
        service.submit_feedback(actor_or_guest=_reader(), publication_id=pub["id"], body="x")


@pytest.mark.parametrize(
    ("body", "title", "code"),
    [
        ("   ", None, "invalid_content"),
        ("x" * (200 * 1024 + 1), None, "too_large"),
        ("ok", "t" * 201, "invalid_content"),
    ],
)
def test_body_and_title_bounds(service, body, title, code):
    from src.artifacts.errors import PublicationError

    pub = _publication(service)
    with pytest.raises(PublicationError) as info:
        service.submit_feedback(actor_or_guest=_reader(), publication_id=pub["id"], body=body, title=title)
    assert info.value.code == code


def test_two_hundred_kb_exactly_is_accepted(service):
    pub = _publication(service)
    assert service.submit_feedback(actor_or_guest=_reader(), publication_id=pub["id"], body="y" * (200 * 1024))["id"]


def test_unknown_version_is_not_found(service):
    from src.artifacts.errors import NotFound

    pub = _publication(service)
    with pytest.raises(NotFound):
        service.submit_feedback(actor_or_guest=_reader(), publication_id=pub["id"], body="x", version_number=7)


def test_feedback_spends_the_hourly_comment_counter(service):
    from src.artifacts.errors import QuotaExceeded

    service.limits["max_comments_per_hour"] = 2
    pub = _publication(service)
    for _ in range(2):
        service.submit_feedback(actor_or_guest=_reader(), publication_id=pub["id"], body="x")
    with pytest.raises(QuotaExceeded):
        service.submit_feedback(actor_or_guest=_reader(), publication_id=pub["id"], body="x")


def test_a_guest_with_an_open_invitation_may_submit_and_sees_only_their_own(service):
    pub = _publication(service, comments_mode="off")  # a guest's invitation is its own grant
    invitation = service.create_invitation(actor=_owner(), publication_id=pub["id"], name="Acme reviewer")
    guest = {"guest_id": invitation["id"]}

    mine = service.submit_feedback(actor_or_guest=guest, publication_id=pub["id"], body="guest notes")
    service.submit_feedback(actor_or_guest=_owner(), publication_id=pub["id"], body="owner notes")

    assert mine["author_guest_id"] == invitation["id"] and mine["author_label"] == "Acme reviewer"
    listed = service.list_feedback(actor_or_guest=guest, publication_id=pub["id"])
    assert listed["scope"] == "own" and [r["id"] for r in listed["data"]] == [mine["id"]]


def test_a_revoked_invitation_may_not_submit(service):
    from src.artifacts.errors import InsufficientLevel

    pub = _publication(service)
    invitation = service.create_invitation(actor=_owner(), publication_id=pub["id"], name="Gone")
    service.revoke_invitation(actor=_owner(), publication_id=pub["id"], invitation_id=invitation["id"])
    with pytest.raises(InsufficientLevel):
        service.submit_feedback(actor_or_guest={"guest_id": invitation["id"]}, publication_id=pub["id"], body="x")


def test_owner_sees_all_with_counts_a_reader_only_their_own(service):
    from src.artifacts.errors import NotFound

    pub = _publication(service)
    a = service.submit_feedback(actor_or_guest=_reader(), publication_id=pub["id"], body="a")
    b = service.submit_feedback(actor_or_guest=_reader(uid=OTHER), publication_id=pub["id"], body="b")

    everything = service.list_feedback(actor_or_guest=_owner(), publication_id=pub["id"])
    assert everything["scope"] == "all" and {r["id"] for r in everything["data"]} == {a["id"], b["id"]}
    assert everything["counts"]["open"] == 2
    own = service.list_feedback(actor_or_guest=_reader(), publication_id=pub["id"])
    assert [r["id"] for r in own["data"]] == [a["id"]] and "counts" not in own
    assert (
        service.get_feedback(actor_or_guest=_reader(), publication_id=pub["id"], feedback_id=a["id"])["id"] == a["id"]
    )
    with pytest.raises(NotFound):
        service.get_feedback(actor_or_guest=_reader(), publication_id=pub["id"], feedback_id=b["id"])


def test_owner_marks_addressed_in_a_live_version(service):
    from src.artifacts.errors import InvalidContent, NotFound

    pub = _publication(service)
    fb = service.submit_feedback(actor_or_guest=_reader(), publication_id=pub["id"], body="a")
    service.submit_version(
        actor=_owner(), publication_id=pub["id"], content={"markdown": "# Positioning\n\nv2.\n"}, base_version=1,
        note=None, title=None, design_system_ref=None
    )
    with pytest.raises(InvalidContent):
        service.set_feedback_status(
            actor_or_guest=_owner(), publication_id=pub["id"], feedback_id=fb["id"], status="addressed"
        )
    with pytest.raises(NotFound):
        service.set_feedback_status(
            actor_or_guest=_owner(),
            publication_id=pub["id"],
            feedback_id=fb["id"],
            status="addressed",
            addressed_in_version=9,
        )
    done = service.set_feedback_status(
        actor_or_guest=_owner(),
        publication_id=pub["id"],
        feedback_id=fb["id"],
        status="addressed",
        addressed_in_version=2,
    )
    assert done["status"] == "addressed" and done["addressed_in_version"] == 2
    assert service.list_feedback(actor_or_guest=_owner(), publication_id=pub["id"], status="open")["data"] == []


def test_a_reader_may_only_withdraw_their_own_open_feedback(service):
    from src.artifacts.errors import InsufficientLevel, InvalidState, NotFound

    pub = _publication(service)
    mine = service.submit_feedback(actor_or_guest=_reader(), publication_id=pub["id"], body="a")
    theirs = service.submit_feedback(actor_or_guest=_reader(uid=OTHER), publication_id=pub["id"], body="b")

    with pytest.raises(InsufficientLevel):
        service.set_feedback_status(
            actor_or_guest=_reader(),
            publication_id=pub["id"],
            feedback_id=mine["id"],
            status="addressed",
            addressed_in_version=1,
        )
    with pytest.raises(NotFound):
        service.set_feedback_status(
            actor_or_guest=_reader(), publication_id=pub["id"], feedback_id=theirs["id"], status="dismissed"
        )
    withdrawn = service.set_feedback_status(
        actor_or_guest=_reader(), publication_id=pub["id"], feedback_id=mine["id"], status="dismissed"
    )
    assert withdrawn["status"] == "dismissed" and withdrawn["status_note"] == "withdrawn by the author"
    with pytest.raises(InvalidState):
        service.set_feedback_status(
            actor_or_guest=_reader(), publication_id=pub["id"], feedback_id=mine["id"], status="dismissed"
        )


def test_dismiss_with_note_and_reopen(service):
    pub = _publication(service)
    fb = service.submit_feedback(actor_or_guest=_reader(), publication_id=pub["id"], body="a")
    dismissed = service.set_feedback_status(
        actor_or_guest=_owner(), publication_id=pub["id"], feedback_id=fb["id"], status="dismissed", note="out of scope"
    )
    assert dismissed["status_note"] == "out of scope"
    reopened = service.set_feedback_status(
        actor_or_guest=_owner(), publication_id=pub["id"], feedback_id=fb["id"], status="open"
    )
    assert reopened["status"] == "open" and reopened["status_note"] is None


def test_submit_and_status_change_notify_a_feedback_webhook(service, pg_engine):
    pub = _publication(service)
    hook = service.create_webhook(
        actor=_owner(), publication_id=pub["id"], url="https://example.com/hook", events=["feedback"]
    )
    fb = service.submit_feedback(actor_or_guest=_reader(), publication_id=pub["id"], body="a")
    service.set_feedback_status(
        actor_or_guest=_owner(), publication_id=pub["id"], feedback_id=fb["id"], status="dismissed"
    )

    with pg_engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT payload_json FROM jobs WHERE kind = 'artifact-webhook-deliver' ORDER BY created_at")
        ).all()
    payloads = [r[0] if isinstance(r[0], dict) else json.loads(r[0]) for r in rows]
    assert len(payloads) == 2
    assert all(p["webhook_id"] == hook["id"] and p["body"]["kinds"] == ["feedback"] for p in payloads)
    # The body says what happened, never the feedback itself.
    assert all("body_markdown" not in p["body"] for p in payloads)


def test_a_webhook_not_subscribed_to_feedback_is_not_notified(service, pg_engine):
    pub = _publication(service)
    service.create_webhook(actor=_owner(), publication_id=pub["id"], url="https://example.com/hook", events=["comment"])
    service.submit_feedback(actor_or_guest=_reader(), publication_id=pub["id"], body="a")
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM jobs WHERE kind = 'artifact-webhook-deliver'")).scalar() == 0


def test_webhook_vocabulary_accepts_feedback(service):
    pub = _publication(service)
    hook = service.create_webhook(
        actor=_owner(), publication_id=pub["id"], url="https://example.com/hook", events=["feedback", "version"]
    )
    assert hook["events"] == ["feedback", "version"]


# ---------------------------------------------------------------------------
# DuckDB fail-clean
# ---------------------------------------------------------------------------


def test_duckdb_backend_raises_requires_postgres(duckdb_backend_pinned):
    from src.repositories import RequiresPostgresBackend, artifact_feedback_repo

    with pytest.raises(RequiresPostgresBackend):
        artifact_feedback_repo()
