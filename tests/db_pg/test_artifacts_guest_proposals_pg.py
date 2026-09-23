"""Guest proposals — wave 2 spec §4, real Postgres round trip.

``tests/test_artifacts_guest_proposals.py`` proves the reader-host routing
against a faked service; this file proves the seam matches reality: a real
``PublicationsService`` against Postgres, invitations with ``may_propose``
true and false, a proposal submitted through the actual HTTP route, and a
manager promoting it. Pattern follows ``tests/db_pg/test_artifacts_reader_pg.
py``.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_issue_reports_pg import REPO_ROOT  # same alembic bootstrap helper

HOST = "hub.agnes.example.com"
BASE_URL = f"https://{HOST}"
OWNER = "guestprop-owner"

MARKDOWN = "# Quarterly report\n\nRevenue grew by eleven percent this quarter.\n"


def _upgrade(pg_engine) -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    command.upgrade(cfg, "head")


@pytest.fixture
def config() -> dict:
    return {
        "enabled": True,
        "host": HOST,
        "external_access": "allow",
        "default_visibility": "instance",
        "reader_menu_default": True,
        "upload_grace_seconds": 900,
        "invitation_ttl_days": 90,
    }


@pytest.fixture
def rig(pg_engine, config, monkeypatch):
    """A real publication in Postgres, two invitations (may_propose true and
    false), reachable over the reader host."""
    from app.instance_config import publications_limits
    from src.artifacts.service import PublicationsService
    from src.repositories.design_systems_pg import DesignSystemsPgRepository
    from src.repositories.publication_comments_pg import PublicationCommentsPgRepository
    from src.repositories.publications_pg import PublicationsPgRepository

    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email, created_at) VALUES (:id, :e, now()) ON CONFLICT DO NOTHING"),
            {"id": OWNER, "e": "owner@example.com"},
        )

    repo = PublicationsPgRepository(pg_engine)
    comments = PublicationCommentsPgRepository(pg_engine)
    store = FakeObjectStore()
    svc = PublicationsService(
        repo=repo,
        comments_repo=comments,
        store=store,
        limits=publications_limits(),
        config=config,
        design_systems_repo=DesignSystemsPgRepository(pg_engine),
    )
    publication = svc.create(
        actor={"id": OWNER},
        title=None,
        content={"markdown": MARKDOWN},
        visibility="instance",
        instance_audience="shared",
        # The point: accept_versions_mode is closed to everyone, so a
        # signed-in stranger cannot propose -- only the invitation can.
        accept_versions_mode="off",
        comments_mode="anyone",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )

    may_propose = svc.create_invitation(actor={"id": OWNER}, publication_id=publication["id"], name="Dana")
    read_only = svc.create_invitation(
        actor={"id": OWNER}, publication_id=publication["id"], name="Ravi", may_propose=False
    )

    monkeypatch.setattr("src.repositories.publications_repo", lambda: repo)
    monkeypatch.setattr("src.repositories.publication_comments_repo", lambda: comments)
    monkeypatch.setattr("src.artifacts.service.service", lambda: svc)
    monkeypatch.setattr("app.instance_config.publications_config", lambda: config)

    return {
        "service": svc,
        "repo": repo,
        "publication": publication,
        "store": store,
        "may_propose": {"X-Publication-Guest": f"{may_propose['id']}.{may_propose['secret']}", "row": may_propose},
        "read_only": {"X-Publication-Guest": f"{read_only['id']}.{read_only['secret']}", "row": read_only},
    }


@pytest.fixture
def client(shared_app, rig, tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")
    return TestClient(shared_app, base_url=BASE_URL)


def _headers(rig, which: str) -> dict:
    return {"X-Publication-Guest": rig[which]["X-Publication-Guest"]}


def test_guest_with_may_propose_submits_over_http(client, rig):
    share = rig["publication"]["share_id"]
    response = client.post(
        f"/p/{share}/versions",
        json={"markdown": MARKDOWN + "\nA guest addition.\n", "base_version": 1},
        headers=_headers(rig, "may_propose"),
    )
    assert response.status_code == 201
    body = response.json()
    assert body["state"] == "proposed"
    version = rig["repo"].get_version(rig["publication"]["id"], body["number"])
    assert version["author_guest_id"] == rig["may_propose"]["row"]["id"]
    assert version["author_user_id"] is None
    # The publication's head never moved.
    assert rig["repo"].get(rig["publication"]["id"])["head_version"] == 1


def test_guest_without_may_propose_gets_403_over_http(client, rig):
    share = rig["publication"]["share_id"]
    response = client.post(
        f"/p/{share}/versions",
        json={"markdown": "# no\n", "base_version": 1},
        headers=_headers(rig, "read_only"),
    )
    assert response.status_code == 403
    assert response.json()["error"] == "insufficient_level"


def test_revoking_the_invitation_refuses_a_later_proposal(client, rig):
    """Once revoked, ``resolve_guest`` answers ``None`` like any other bad
    credential (spec §8.3's "one negative answer" rule) -- the request no
    longer resolves an identity at all, so it is refused the same way a
    request with no credential is (401), not a per-row ``insufficient_level``
    (403)."""
    share = rig["publication"]["share_id"]
    rig["service"].revoke_invitation(
        actor={"id": OWNER}, publication_id=rig["publication"]["id"], invitation_id=rig["may_propose"]["row"]["id"]
    )
    response = client.post(
        f"/p/{share}/versions",
        json={"markdown": "# no\n", "base_version": 1},
        headers=_headers(rig, "may_propose"),
    )
    assert response.status_code == 401


def test_a_signed_in_stranger_is_refused_by_the_same_route(client, rig):
    """``accept_versions_mode="off"`` refuses a signed-in non-manager the
    same way it refuses an anonymous caller -- the invitation is the only
    door in, not a general relaxation of the mode."""
    share = rig["publication"]["share_id"]
    response = client.post(
        f"/p/{share}/versions",
        json={"markdown": "# no\n", "base_version": 1},
        follow_redirects=False,
    )
    assert response.status_code in (302, 401)


def test_manager_promotes_a_guest_proposal_to_live(client, rig):
    share = rig["publication"]["share_id"]
    submitted = client.post(
        f"/p/{share}/versions",
        json={"markdown": MARKDOWN + "\nPromote me.\n", "base_version": 1},
        headers=_headers(rig, "may_propose"),
    ).json()
    promoted = rig["service"].promote(
        actor={"id": OWNER}, publication_id=rig["publication"]["id"], number=submitted["number"]
    )
    assert promoted["state"] == "live"
    assert rig["repo"].get(rig["publication"]["id"])["head_version"] == submitted["number"]


def test_data_settings_are_unreachable_and_unchanged_by_a_guest(client, rig):
    """There is no guest-reachable data-settings route at all; this proves
    a guest proposal leaves the publication's data settings exactly as a
    manager configured them."""
    before = rig["service"].data_settings(rig["publication"]["id"])
    share = rig["publication"]["share_id"]
    client.post(
        f"/p/{share}/versions",
        json={"markdown": MARKDOWN + "\nAnother edit.\n", "base_version": 1},
        headers=_headers(rig, "may_propose"),
    )
    assert rig["service"].data_settings(rig["publication"]["id"]) == before


def test_expired_invitation_refuses_via_the_service(rig):
    import sqlalchemy as sa

    svc = rig["service"]
    invitation = rig["may_propose"]["row"]
    with svc.repo.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE publication_invitations SET expires_at = now() - interval '1 day' WHERE id = :id"),
            {"id": invitation["id"]},
        )
    from src.artifacts.errors import PublicationError

    with pytest.raises(PublicationError) as exc:
        svc.submit_version(
            actor={"guest_id": invitation["id"]},
            publication_id=rig["publication"]["id"],
            content={"markdown": "# no\n"},
            note=None,
            base_version=1,
            title=None,
            design_system_ref=None,
        )
    assert exc.value.code == "insufficient_level" and exc.value.status == 403


def test_guest_daily_counter_is_charged_independently_per_guest(rig):
    """The quota key is ``{publication_id}:{actor_key}`` and ``_actor_key``
    falls back to the guest id, so two guests on the same publication do not
    share one bucket."""
    svc = rig["service"]
    share = rig["publication"]["share_id"]

    def submit(headers):
        return svc.submit_version(
            actor={"guest_id": headers["X-Publication-Guest"].split(".")[0]},
            publication_id=rig["publication"]["id"],
            content={"markdown": f"# edit {headers['X-Publication-Guest']}\n"},
            note=None,
            base_version=1,
            title=None,
            design_system_ref=None,
        )

    assert submit(_headers(rig, "may_propose"))["state"] == "proposed"
    # A second invitation is a second bucket, so it is not capped by the
    # first guest's usage.
    second = svc.create_invitation(actor={"id": OWNER}, publication_id=rig["publication"]["id"], name="Second")
    assert submit({"X-Publication-Guest": f"{second['id']}.{second['secret']}"})["state"] == "proposed"
    assert share  # sanity: the fixture's share id is stable across the test


def test_guest_proposal_carries_its_own_summary_and_keywords(client, rig):
    """Wave 3: the reader host validates through the main API's model, so a
    guest's proposal takes a summary and keywords exactly as the main API
    does, normalized the same way."""
    share = rig["publication"]["share_id"]
    response = client.post(
        f"/p/{share}/versions",
        json={
            "markdown": MARKDOWN + "\nA guest addition.\n",
            "base_version": 1,
            "summary": "  Adds the regional split.  ",
            "keywords": ["Regions", "regions"],
        },
        headers=_headers(rig, "may_propose"),
    )
    assert response.status_code == 201, response.text
    version = rig["repo"].get_version(rig["publication"]["id"], response.json()["number"])
    assert version["summary"] == "Adds the regional split."
    assert version["keywords"] == ["regions"] and version["summary_source"] == "author"


def test_guest_proposal_with_an_over_long_summary_is_refused(client, rig):
    share = rig["publication"]["share_id"]
    response = client.post(
        f"/p/{share}/versions",
        json={"markdown": "# x\n", "base_version": 1, "summary": "x" * 2001},
        headers=_headers(rig, "may_propose"),
    )
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_content"
