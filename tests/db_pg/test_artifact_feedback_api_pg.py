"""Artifact feedback over HTTP — main-origin REST and the reader host.

Real Postgres, real repositories, real gating. The main-origin half follows
``tests/db_pg/test_artifacts_api_pg.py`` (``seeded_app_both``, skipped on
DuckDB, whose typed 501 is pinned at the bottom); the reader-host half
follows ``tests/db_pg/test_artifacts_reader_pg.py`` (a real publication and
guest invitation behind the reader host). The rules themselves are pinned at
the service level in ``tests/db_pg/test_artifact_feedback_pg.py``; this file
is about what the routes add: the read gate, ``mine``/``may_submit``, the
by-share lookup, the reader-host payload (display names, never raw ids) and
the audit rows.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_api_pg import _auth, _other_user, _skip_unless_pg


@pytest.fixture(autouse=True)
def _publications_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.publications_object_store", lambda: store)
    monkeypatch.setenv("AGNES_PUBLICATIONS_ENABLED", "1")
    monkeypatch.setenv("AGNES_PUBLICATIONS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_PUBLICATIONS_EXTERNAL_ACCESS", "allow")


def _create(c, tok, **extra) -> dict:
    body = {"markdown": "# Positioning\n\nv1", "instance_audience": "everyone", "comments_mode": "anyone", **extra}
    r = c.post("/api/artifacts", json=body, headers=tok)
    assert r.status_code == 201, r.text
    return r.json()


def test_reader_sends_owner_lists_and_marks_addressed(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    reader = _auth(_other_user(state_backend))
    pub = _create(c, owner)

    sent = c.post(
        f"/api/artifacts/{pub['id']}/feedback",
        json={"body": "## Notes\n\nSharper headline.", "title": "Round 1"},
        headers=reader,
    )
    assert sent.status_code == 201, sent.text
    fb = sent.json()
    assert fb["status"] == "open" and fb["version_number"] == 1 and fb["mine"] is True
    assert fb["author_label"] == "Other"

    theirs = c.get(f"/api/artifacts/{pub['id']}/feedback", headers=reader).json()
    assert theirs["scope"] == "own" and theirs["may_submit"] is True and [r["id"] for r in theirs["data"]] == [fb["id"]]

    listed = c.get(f"/api/artifacts/{pub['id']}/feedback", params={"status": "open"}, headers=owner).json()
    assert listed["scope"] == "all" and listed["counts"]["open"] == 1 and listed["data"][0]["mine"] is False

    v2 = c.post(
        f"/api/artifacts/{pub['id']}/versions",
        json={"markdown": "# Positioning\n\nv2", "base_version": 1},
        headers=owner,
    )
    assert v2.status_code == 201, v2.text
    done = c.patch(
        f"/api/artifacts/{pub['id']}/feedback/{fb['id']}",
        json={"status": "addressed", "addressed_in_version": 2},
        headers=owner,
    )
    assert done.status_code == 200, done.text
    assert done.json()["addressed_in_version"] == 2

    shown = c.get(f"/api/artifacts/{pub['id']}/feedback/{fb['id']}", headers=reader).json()
    assert shown["status"] == "addressed" and shown["addressed_in_version"] == 2


def test_the_reader_cannot_mark_addressed_but_can_withdraw(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    reader = _auth(_other_user(state_backend))
    pub = _create(c, owner)
    fb = c.post(f"/api/artifacts/{pub['id']}/feedback", json={"body": "x"}, headers=reader).json()

    refused = c.patch(
        f"/api/artifacts/{pub['id']}/feedback/{fb['id']}",
        json={"status": "addressed", "addressed_in_version": 1},
        headers=reader,
    )
    assert refused.status_code == 403 and refused.json()["detail"]["error"] == "insufficient_level"
    withdrawn = c.patch(f"/api/artifacts/{pub['id']}/feedback/{fb['id']}", json={"status": "dismissed"}, headers=reader)
    assert withdrawn.status_code == 200 and withdrawn.json()["status_note"] == "withdrawn by the author"


def test_comments_off_refuses_a_reader_and_says_so(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    reader = _auth(_other_user(state_backend))
    pub = _create(c, owner, comments_mode="off")

    assert c.get(f"/api/artifacts/{pub['id']}/feedback", headers=reader).json()["may_submit"] is False
    refused = c.post(f"/api/artifacts/{pub['id']}/feedback", json={"body": "x"}, headers=reader)
    assert refused.status_code == 403


def test_an_artifact_the_caller_cannot_read_is_404(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    stranger = _auth(_other_user(state_backend))
    pub = _create(c, owner, instance_audience="shared")

    assert c.post(f"/api/artifacts/{pub['id']}/feedback", json={"body": "x"}, headers=stranger).status_code == 404
    assert c.get(f"/api/artifacts/by-share/{pub['share_id']}", headers=stranger).status_code == 404


def test_by_share_resolves_a_reader_link_to_the_id(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    reader = _auth(_other_user(state_backend))
    pub = _create(c, owner)

    r = c.get(f"/api/artifacts/by-share/{pub['share_id']}", headers=reader)
    assert r.status_code == 200, r.text
    assert r.json()["id"] == pub["id"] and r.json()["url"] == pub["url"]
    assert c.get("/api/artifacts/by-share/no-such-share", headers=reader).status_code == 404


def test_submit_and_status_are_audited_without_content(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    from src.repositories import audit_repo

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _create(c, owner)
    fb = c.post(
        f"/api/artifacts/{pub['id']}/feedback", json={"body": "SECRET-BODY", "title": "T"}, headers=owner
    ).json()
    c.patch(f"/api/artifacts/{pub['id']}/feedback/{fb['id']}", json={"status": "dismissed", "note": "n"}, headers=owner)

    rows, _cursor = audit_repo().query(action_prefix="artifact.feedback.", limit=200)
    actions = {r["action"] for r in rows}
    assert {"artifact.feedback.submit", "artifact.feedback.status"} <= actions
    assert all("SECRET-BODY" not in str(r.get("params")) for r in rows)


def test_duckdb_answers_the_typed_501(state_backend, seeded_app_both):
    if state_backend != "duckdb":
        pytest.skip("the DuckDB fail-clean contract")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    r = c.get("/api/artifacts/by-share/anything", headers=tok)
    assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend"
    r = c.post("/api/artifacts/whatever/feedback", json={"body": "x"}, headers=tok)
    assert r.status_code == 501


# ---------------------------------------------------------------------------
# reader host
# ---------------------------------------------------------------------------

HOST = "hub.agnes.example.com"
OWNER = "fbreader-owner"


@pytest.fixture
def reader_rig(pg_engine, monkeypatch):
    from app.instance_config import publications_limits
    from src.artifacts.service import PublicationsService
    from src.repositories.artifact_feedback_pg import ArtifactFeedbackPgRepository
    from src.repositories.artifact_webhooks_pg import ArtifactWebhooksPgRepository
    from src.repositories.design_systems_pg import DesignSystemsPgRepository
    from src.repositories.publication_comments_pg import PublicationCommentsPgRepository
    from src.repositories.publications_pg import PublicationsPgRepository
    from tests.db_pg.test_artifacts_reader_pg import _upgrade

    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email, created_at) VALUES (:id, :e, now()) ON CONFLICT DO NOTHING"),
            {"id": OWNER, "e": "owner@example.com"},
        )
    config = {
        "enabled": True,
        "host": HOST,
        "external_access": "allow",
        "default_visibility": "instance",
        "reader_menu_default": True,
        "upload_grace_seconds": 900,
        "invitation_ttl_days": 90,
    }
    repo = PublicationsPgRepository(pg_engine)
    comments = PublicationCommentsPgRepository(pg_engine)
    svc = PublicationsService(
        repo=repo,
        comments_repo=comments,
        store=FakeObjectStore(),
        limits=publications_limits(),
        config=config,
        design_systems_repo=DesignSystemsPgRepository(pg_engine),
    )
    svc._feedback = ArtifactFeedbackPgRepository(pg_engine)
    svc._webhooks = ArtifactWebhooksPgRepository(pg_engine)
    publication = svc.create(
        actor={"id": OWNER},
        title=None,
        content={"markdown": "# Positioning\n\nOur product is for analysts.\n"},
        visibility="public",
        instance_audience="shared",
        accept_versions_mode="off",
        comments_mode="off",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )
    monkeypatch.setattr("src.repositories.publications_repo", lambda: repo)
    monkeypatch.setattr("src.repositories.publication_comments_repo", lambda: comments)
    monkeypatch.setattr("src.artifacts.service.service", lambda: svc)
    monkeypatch.setattr("app.instance_config.publications_config", lambda: config)
    invitation = svc.create_invitation(actor={"id": OWNER}, publication_id=publication["id"], name="Dana")
    other = svc.create_invitation(actor={"id": OWNER}, publication_id=publication["id"], name="Eve")
    return {
        "service": svc,
        "publication": publication,
        "guest": {"X-Publication-Guest": f"{invitation['id']}.{invitation['secret']}"},
        "other_guest": {"X-Publication-Guest": f"{other['id']}.{other['secret']}"},
    }


@pytest.fixture
def host_client(shared_app, reader_rig, tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(shared_app, base_url=f"https://{HOST}")


def test_a_guest_sends_feedback_through_the_link(host_client, reader_rig):
    share = reader_rig["publication"]["share_id"]
    anonymous = host_client.get(f"/p/{share}/feedback").json()
    assert anonymous["may_submit"] is False and anonymous["feedback"] == []
    assert host_client.post(f"/p/{share}/feedback", json={"body": "x"}).status_code == 403

    sent = host_client.post(
        f"/p/{share}/feedback",
        headers=reader_rig["guest"],
        json={"body": "## Review\n\nThe audience section is thin.", "title": "Dana's notes"},
    )
    assert sent.status_code == 201, sent.text
    row = sent.json()
    assert row["author_name"] == "Dana" and row["mine"] is True and row["version_number"] == 1
    assert "author_user_id" not in row and "author_guest_id" not in row

    mine = host_client.get(f"/p/{share}/feedback", headers=reader_rig["guest"]).json()
    assert mine["may_submit"] is True and mine["scope"] == "own" and [r["id"] for r in mine["feedback"]] == [row["id"]]
    # Another guest sees none of it: feedback goes to the owner, not to other readers.
    assert host_client.get(f"/p/{share}/feedback", headers=reader_rig["other_guest"]).json()["feedback"] == []

    owner_view = reader_rig["service"].list_feedback(
        actor_or_guest={"id": OWNER, "level": "owner"}, publication_id=reader_rig["publication"]["id"]
    )
    assert [r["id"] for r in owner_view["data"]] == [row["id"]]


def test_the_reader_host_refuses_bad_bodies(host_client, reader_rig):
    share = reader_rig["publication"]["share_id"]
    empty = host_client.post(f"/p/{share}/feedback", headers=reader_rig["guest"], json={"body": ""})
    assert empty.status_code == 400
    huge = host_client.post(f"/p/{share}/feedback", headers=reader_rig["guest"], json={"body": "x" * (200 * 1024 + 1)})
    assert huge.status_code == 413


def test_context_and_llms_txt_describe_the_feedback_loop(host_client):
    context = host_client.get("/context").json()
    assert context["feedback"]["skill"] == "artifact-collaboration"
    assert "POST /p/{share_id}/feedback" in context["feedback"]["endpoints"]
    assert "artifact_feedback_send" in context["contribute"]["mcp_tools"]
    assert any(r["path"] == "/p/{share_id}/feedback" for r in context["routes"])
    llms = host_client.get("/llms.txt").text
    assert "POST /feedback" in llms and "Only the owner (or a manager) publishes versions" in llms
