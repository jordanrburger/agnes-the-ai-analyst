"""``ArtifactsService`` — the transaction discipline, on Postgres.

PG-side by necessity: every ``artifacts*`` table is Postgres-only (A3
PG-first ratchet), so the service cannot run on anything else. The object
store, by contrast, is a :class:`tests.artifacts.fakes.FakeObjectStore` —
the point of most of these tests is what happens when the UPLOAD fails, and
only a fake can be made to fail on demand.
"""

from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from src.artifacts.errors import ArtifactError, DesignSystemInvalid, TooLarge
from src.artifacts.mcp_fetch_admission import admit_all as real_admit_all
from src.artifacts.secrets import hash_secret
from src.artifacts.service import RefChange
from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_issue_reports_pg import REPO_ROOT  # same alembic bootstrap helper

HOST = "hub.agnes.example.com"


def _upgrade(pg_engine) -> None:
    from alembic.config import Config

    from tests.db_pg._schema_replay import migrate_to_head

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)


def _seed(pg_engine) -> None:
    with pg_engine.begin() as conn:
        for uid, email in (("u1", "a@example.com"), ("u2", "b@example.com")):
            conn.execute(
                sa.text("INSERT INTO users (id, email, created_at) VALUES (:id, :email, now()) ON CONFLICT DO NOTHING"),
                {"id": uid, "email": email},
            )


def _config(**over) -> dict:
    cfg = {
        "enabled": True,
        "host": HOST,
        "external_access": "allow",
        "default_visibility": "instance",
        "reader_menu_default": True,
        "upload_grace_seconds": 900,
    }
    cfg.update(over)
    return cfg


def _limits(**over) -> dict:
    from app.instance_config import artifacts_limits

    limits = artifacts_limits()
    limits.update(over)
    return limits


@pytest.fixture
def store() -> FakeObjectStore:
    return FakeObjectStore()


@pytest.fixture
def make_svc(pg_engine, store, monkeypatch):
    """Factory so a test can build a service with tighter limits or config."""
    _upgrade(pg_engine)
    _seed(pg_engine)
    from src.repositories.artifacts_pg import ArtifactsPgRepository
    from src.repositories.resource_grants_pg import ResourceGrantsPgRepository
    from src.repositories.user_group_members_pg import UserGroupMembersPgRepository
    from src.repositories.user_groups_pg import UserGroupsPgRepository

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: ArtifactsPgRepository(pg_engine))
    monkeypatch.setattr("src.repositories.resource_grants_repo", lambda: ResourceGrantsPgRepository(pg_engine))
    monkeypatch.setattr("src.repositories.user_groups_repo", lambda: UserGroupsPgRepository(pg_engine))
    monkeypatch.setattr("src.repositories.user_group_members_repo", lambda: UserGroupMembersPgRepository(pg_engine))

    def _build(*, limits: dict | None = None, config: dict | None = None, unreadable: list[str] | None = None):
        from src.artifacts.service import ArtifactsService
        from src.repositories.artifact_comments_pg import ArtifactCommentsPgRepository
        from src.repositories.artifacts_pg import ArtifactsPgRepository
        from src.repositories.design_systems_pg import DesignSystemsPgRepository

        return ArtifactsService(
            repo=ArtifactsPgRepository(pg_engine),
            comments_repo=ArtifactCommentsPgRepository(pg_engine),
            store=store,
            limits=limits or _limits(),
            config=config or _config(),
            design_systems_repo=DesignSystemsPgRepository(pg_engine),
            live_data=_ReadableTables(unreadable),
        )

    return _build


class _ReadableTables:
    users = SimpleNamespace(get_by_id=lambda user_id: None)

    def __init__(self, unreadable: list[str] | None = None) -> None:
        self.unreadable = unreadable or []

    def tables_unreadable_by(self, identity_user_id, manifest):
        return list(self.unreadable)


@pytest.fixture
def svc(make_svc):
    return make_svc()


U1 = {"id": "u1"}


def _create(svc, **over):
    kwargs = {
        "actor": U1,
        "title": "t",
        "content": {"html": "<p>a</p>"},
        "visibility": "public",
        "instance_audience": "everyone",
        "reader_menu": True,
        "password": None,
        "design_system_ref": None,
    }
    kwargs.update(over)
    return svc.create(**kwargs)


# -- the plan's cases ----------------------------------------------------


def test_create_publishes_v1_two_phase(svc, store):
    pub = _create(
        svc,
        title=None,
        content={"markdown": "# Hello\n\ntext"},
        visibility="instance",
        instance_audience="shared",
    )
    assert pub["head_version"] == 1
    assert pub["title"] == "Hello"
    version = svc.repo.get_version(pub["id"], 1)
    assert version["state"] == "live"
    assert store.objects[version["html_key"]].startswith(b"<!DOCTYPE html>")
    assert store.objects[version["source_key"]] == b"# Hello\n\ntext"
    assert pub["url"].startswith(f"https://{HOST}/p/")


def test_upload_failure_leaves_no_live_version(svc, store):
    store.fail_put = True
    with pytest.raises(ArtifactError) as exc:
        _create(svc, comments_open=False, reader_menu=False)
    assert exc.value.code == "storage_failed"
    assert all(
        v["state"] != "live" for p in svc.repo.list_all() for v in svc.repo.list_versions(p["id"], states=("live",))
    )


def test_a_failed_finalisation_deletes_the_versions_cover_blob(svc, store, monkeypatch):
    import base64
    from io import BytesIO

    from PIL import Image

    from src.artifacts import covers

    buffer = BytesIO()
    Image.new("RGB", (1200, 630), (30, 90, 200)).save(buffer, format="JPEG")
    snapshot = covers.normalize_image("data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode())

    def _boom(*args, **kwargs):
        raise RuntimeError("finalise failed")

    monkeypatch.setattr(svc.repo, "finalize_version", _boom)
    with pytest.raises(RuntimeError):
        _create(svc, snapshot_cover=snapshot)
    assert any(k.endswith("/cover.jpg") for k in store.deleted)
    assert not [k for k in store.objects if k.endswith("/cover.jpg")]


def test_an_upload_outliving_its_reservation_fails_cleanly(svc, store):
    """A slow upload whose reservation the expiry job claimed meanwhile must
    not report success: the row is gone, so the publish is refused (a
    retryable ``storage_failed``) and no live version appears."""
    from src.artifacts.gc import expire_reserved

    pub = _create(svc)
    real_put = store.put_bytes
    claimed: list[int] = []

    def _slow_put(key, data, md5):
        real_put(key, data, md5)
        if not claimed:
            with svc.repo.engine.begin() as conn:
                conn.execute(
                    sa.text(
                        "UPDATE artifact_versions SET reserved_at = now() - interval '1 hour' "
                        "WHERE artifact_id = :pid AND state = 'reserved'"
                    ),
                    {"pid": pub["id"]},
                )
            claimed.append(expire_reserved(repo=svc.repo, store=store, grace_seconds=900)["expired"])

    store.put_bytes = _slow_put
    with pytest.raises(ArtifactError) as exc:
        svc.submit_version(
            actor={"id": "u1", "level": "owner"},
            artifact_id=pub["id"],
            content={"html": "<p>b</p>"},
            base_version=1,
            note=None,
            title=None,
            design_system_ref=None,
        )

    assert claimed == [1]
    assert exc.value.code == "storage_failed"
    assert svc.repo.get_version(pub["id"], 2) is None
    assert svc.repo.get(pub["id"])["head_version"] == 1


@pytest.mark.parametrize(
    "selector",
    [
        # The review's reproduction: a tiny valid quote with ~257 KiB of prefix.
        {"exact": "grew 12%", "prefix": "x" * (257 * 1024)},
        {"exact": "grew 12%", "suffix": "x" * 513},
        {"exact": "grew 12%", "prefix": "x" * 513},
        {"exact": "grew 12% " * 300},
        {"exact": "grew 12%", "prefix": {"nested": "x"}},
        {"exact": "grew 12%", "junk": "x" * (64 * 1024)},
    ],
    ids=["huge-prefix", "long-suffix", "long-prefix", "long-exact", "non-string", "oversized-payload"],
)
def test_a_passage_selector_is_bounded(svc, selector):
    pub = _create(svc, content={"html": "<p>Revenue grew 12% in Q3</p>"})
    with pytest.raises(ArtifactError) as exc:
        svc.create_comment(
            actor={"user_id": "u1"}, artifact_id=pub["id"], version_number=1, selector=selector, body="?"
        )
    assert exc.value.code == "invalid_content"
    assert svc.comments.list_threads(pub["id"]) == []


def test_a_passage_selector_at_its_limits_is_accepted(svc):
    """What the review page sends (32 characters of context) and what an
    assistant may send (a sentence or two) both fit."""
    pub = _create(svc, content={"html": "<p>Revenue grew 12% in Q3</p>"})
    thread = svc.create_comment(
        actor={"user_id": "u1"},
        artifact_id=pub["id"],
        version_number=1,
        selector={"exact": "grew 12%", "prefix": "p" * 512, "suffix": "s" * 512},
        body="source?",
    )
    assert thread["selector"]["prefix"] == "p" * 512


def test_a_passage_comment_requires_its_anchor_in_the_version_text(svc):
    pub = _create(svc, content={"html": "<p>Revenue grew 12%</p>"})
    with pytest.raises(ArtifactError) as exc:
        svc.create_comment(
            actor={"user_id": "u1"}, artifact_id=pub["id"], version_number=1, selector={"exact": "fell"}, body="?"
        )
    assert exc.value.code == "anchor_not_found"
    thread = svc.create_comment(
        actor={"user_id": "u1"},
        artifact_id=pub["id"],
        version_number=1,
        selector={"exact": "grew 12%"},
        body="source?",
    )
    assert thread["id"].startswith("pct_") and thread["kind"] == "passage" and thread["status"] == "open"


def test_a_passage_comment_accepts_text_a_script_renders(svc):
    html = (
        "<table id=t></table><script>"
        'const rows=[{cs:"Spou\\u0161t\\u011bče bez člověka",en:"Non-human triggers"}];'
        "</script>"
    )
    pub = _create(svc, content={"html": html})
    thread = svc.create_comment(
        actor={"user_id": "u1"},
        artifact_id=pub["id"],
        version_number=1,
        selector={"exact": "Spouštěče bez člověka"},
        body="why?",
    )
    assert thread["kind"] == "passage"
    with pytest.raises(ArtifactError) as exc:
        svc.create_comment(
            actor={"user_id": "u1"}, artifact_id=pub["id"], version_number=1, selector={"exact": "absent"}, body="?"
        )
    assert exc.value.code == "anchor_not_found"


@pytest.mark.parametrize("redesign_enabled", [False, True])
def test_final_version_editing_follows_rollout_without_changing_status(svc, monkeypatch, redesign_enabled):
    from app import switches

    original = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name, **kwargs: redesign_enabled if name == "artifact_settings_redesign" else original(name, **kwargs),
    )
    pub = _create(svc)
    svc.update_settings(actor=U1, artifact_id=pub["id"], status="final")
    publish = {
        "actor": U1,
        "artifact_id": pub["id"],
        "content": {"html": "<p>b</p>"},
        "note": None,
        "base_version": 1,
        "title": None,
        "design_system_ref": None,
    }
    if redesign_enabled:
        svc.submit_version(**publish)
        assert svc.repo.get(pub["id"])["head_version"] == 2
        assert svc.set_head(actor=U1, artifact_id=pub["id"], mode="pinned", number=1)["head_version"] == 1
        assert svc.set_head(actor=U1, artifact_id=pub["id"], mode="latest")["head_version"] == 2
        svc.delete_live_version(actor=U1, artifact_id=pub["id"], number=1)
        assert [row["number"] for row in svc.repo.list_versions(pub["id"], states=("live",))] == [2]
    else:
        with pytest.raises(ArtifactError) as exc:
            svc.submit_version(**publish)
        assert exc.value.code == "finalized"
    assert svc.repo.get(pub["id"])["status"] == "final"


def test_a_final_artifact_still_takes_comments_and_replies(svc):
    pub = _create(svc)
    svc.update_settings(actor=U1, artifact_id=pub["id"], status="final")
    passage = svc.create_comment(
        actor=COMMENTER, artifact_id=pub["id"], version_number=1, selector={"exact": "a"}, body="passage"
    )
    assert passage["kind"] == "passage"
    assert _doc(svc, pub, actor=COMMENTER)["kind"] == "document"
    reply = svc.reply(actor=COMMENTER, artifact_id=pub["id"], thread_id=passage["id"], body="more")
    assert reply is not None
    listed = svc.list_comments(actor=COMMENTER, artifact_id=pub["id"])
    assert listed["may_comment"] is True


def test_a_trashed_artifact_takes_no_comments(svc):
    pub = _create(svc)
    svc.trash(actor=U1, artifact_id=pub["id"])
    with pytest.raises(ArtifactError):
        _doc(svc, pub, actor=COMMENTER)


# -- versions: only an Editor publishes -----------------------------------


def _submit(svc, pub, actor=U1, **over):
    kwargs = {
        "actor": actor,
        "artifact_id": pub["id"],
        "content": {"html": "<p>b</p>"},
        "note": None,
        "base_version": 1,
        "title": None,
        "design_system_ref": None,
        "require_head": False,
    }
    kwargs.update(over)
    return svc.submit_version(**kwargs)


def test_owner_submits_live_and_the_head_follows(svc):
    pub = _create(svc)
    version = _submit(svc, pub)
    assert version["state"] == "live" and version["number"] == 2
    assert svc.repo.get(pub["id"])["head_version"] == 2


def test_an_editor_publishes_live(svc):
    pub = _create(svc)
    with svc.repo.engine.begin() as conn:
        svc.repo.replace_user_grants(conn, pub["id"], {"u2": "manage"}, actor_id="u1")
    version = _submit(svc, pub, actor={"id": "u2"})
    assert version["state"] == "live"
    assert svc.repo.get(pub["id"])["head_version"] == version["number"]


@pytest.mark.parametrize("level", ["read", "contribute"])
def test_a_reader_or_commenter_cannot_publish_and_is_pointed_at_a_comment(svc, level):
    pub = _create(svc)
    with svc.repo.engine.begin() as conn:
        svc.repo.replace_user_grants(conn, pub["id"], {"u2": level}, actor_id="u1")
    with pytest.raises(ArtifactError) as exc:
        _submit(svc, pub, actor={"id": "u2"})
    assert exc.value.code == "insufficient_level"
    assert "comment" in (exc.value.hint or "")
    assert svc.repo.get(pub["id"])["head_version"] == 1
    assert [v["number"] for v in svc.repo.list_versions(pub["id"])] == [1]


def test_submit_requires_a_real_base_version(svc):
    pub = _create(svc)
    with pytest.raises(ArtifactError) as exc:
        _submit(svc, pub, base_version=None)
    assert exc.value.code == "invalid_content"
    with pytest.raises(ArtifactError) as exc:
        _submit(svc, pub, base_version=99)
    assert exc.value.code == "not_found"


def test_a_version_number_is_never_reused_after_a_delete(svc):
    pub = _create(svc)
    _submit(svc, pub)
    third = _submit(svc, pub, base_version=2)
    svc.set_head(actor=U1, artifact_id=pub["id"], mode="pinned", number=2)
    svc.delete_live_version(actor=U1, artifact_id=pub["id"], number=third["number"])
    assert _submit(svc, pub, base_version=2)["number"] == third["number"] + 1


# -- head pinning --------------------------------------------------------


def test_pinning_the_head_survives_a_later_live_version(svc):
    pub = _create(svc)
    _submit(svc, pub)
    pinned = svc.set_head(actor=U1, artifact_id=pub["id"], mode="pinned", number=1)
    assert pinned["head_mode"] == "pinned" and pinned["head_version"] == 1
    _submit(svc, pub, base_version=2)
    assert svc.repo.get(pub["id"])["head_version"] == 1
    latest = svc.set_head(actor=U1, artifact_id=pub["id"], mode="latest")
    assert latest["head_mode"] == "latest" and latest["head_version"] == 3


def test_a_pinned_head_needs_an_existing_version(svc):
    pub = _create(svc)
    with pytest.raises(ArtifactError) as exc:
        svc.set_head(actor=U1, artifact_id=pub["id"], mode="pinned", number=99)
    assert exc.value.code == "not_found"
    with pytest.raises(ArtifactError) as exc:
        svc.set_head(actor=U1, artifact_id=pub["id"], mode="pinned")
    assert exc.value.code == "invalid_content"


# -- deleting a live version ---------------------------------------------


def test_deleting_a_live_version_queues_its_blobs_and_keeps_the_head(svc):
    pub = _create(svc, content={"markdown": "# one"})
    _submit(svc, pub)
    first = svc.repo.get_version(pub["id"], 1)
    svc.delete_live_version(actor=U1, artifact_id=pub["id"], number=1)
    assert svc.repo.get_version(pub["id"], 1) is None
    assert svc.repo.get(pub["id"])["head_version"] == 2
    queued = {row["object_key"] for row in svc.repo.pending_blob_deletions()}
    assert {first["html_key"], first["source_key"]} <= queued


def test_retention_never_evicts_the_head_the_last_one_or_a_commented_version(svc):
    pub = _create(svc, content={"html": "<p>Revenue grew 12%</p>"})
    with pytest.raises(ArtifactError) as exc:  # the only live version
        svc.delete_live_version(actor=U1, artifact_id=pub["id"], number=1)
    assert exc.value.code == "invalid_state"
    _submit(svc, pub)
    with pytest.raises(ArtifactError) as exc:  # the head
        svc.delete_live_version(actor=U1, artifact_id=pub["id"], number=2)
    assert exc.value.code == "invalid_state"
    # A document comment quotes nothing, so it never pins a version.
    doc = svc.create_comment(actor=U1, artifact_id=pub["id"], version_number=1, body="overall: fine")
    passage = svc.create_comment(
        actor=U1, artifact_id=pub["id"], version_number=1, selector={"exact": "grew 12%"}, body="?"
    )
    with pytest.raises(ArtifactError) as exc:  # quoted by an open passage comment
        svc.delete_live_version(actor=U1, artifact_id=pub["id"], number=1)
    assert exc.value.code == "invalid_state"
    svc.set_comment_status(actor=U1, artifact_id=pub["id"], thread_id=passage["id"], status="dismissed")
    svc.delete_live_version(actor=U1, artifact_id=pub["id"], number=1)
    assert svc.comments.get_thread(doc["id"]) is not None


# -- retention and quotas ------------------------------------------------


def test_retention_refuses_at_the_cap_rather_than_evicting(make_svc):
    svc = make_svc(limits=_limits(max_live_versions=1))
    pub = _create(svc)
    with pytest.raises(ArtifactError) as exc:
        _submit(svc, pub)
    assert exc.value.code == "retention_full" and exc.value.status == 409
    assert exc.value.hint
    assert svc.repo.get_version(pub["id"], 1)["state"] == "live"  # nothing was evicted


def test_the_daily_version_counter_rejects_and_stays_at_the_cap(make_svc):
    svc = make_svc(limits=_limits(max_versions_per_day=1))
    pub = _create(svc)
    for _ in range(2):
        with pytest.raises(ArtifactError) as exc:
            _submit(svc, pub)
        assert exc.value.code == "quota_exceeded" and exc.value.status == 429


def test_a_cap_lowered_below_the_count_keeps_versions_and_refuses_the_next_publish(make_svc):
    svc = make_svc(limits=_limits(max_live_versions=5))
    pub = _create(svc)
    _submit(svc, pub)
    _submit(svc, pub, base_version=2)
    svc.limits["max_live_versions"] = 1
    for number in (1, 2, 3):
        assert svc.repo.get_version(pub["id"], number)["state"] == "live"
        assert svc.read_html_text(pub["id"], number)
    with pytest.raises(ArtifactError) as exc:
        _submit(svc, pub, base_version=3)
    assert exc.value.code == "retention_full" and exc.value.status == 409


def test_the_version_counter_is_charged_per_actor(make_svc):
    svc = make_svc(limits=_limits(max_versions_per_day=1))
    pub = _create(svc)
    with svc.repo.engine.begin() as conn:
        svc.repo.replace_user_grants(conn, pub["id"], {"u2": "manage"}, actor_id="u1")
    assert _submit(svc, pub, actor={"id": "u2"})["state"] == "live"


def test_oversized_html_is_refused_before_anything_is_stored(make_svc, store):
    svc = make_svc(limits=_limits(max_html_bytes=10))
    with pytest.raises(ArtifactError) as exc:
        _create(svc, content={"html": "<p>" + "x" * 100 + "</p>"})
    assert exc.value.code == "too_large" and exc.value.status == 413
    assert store.objects == {}


def test_oversized_markdown_source_is_refused_before_anything_is_stored(make_svc, store):
    svc = make_svc(limits=_limits(max_html_bytes=200))
    with pytest.raises(ArtifactError) as exc:
        _create(svc, content={"html": "<p>hi</p>", "markdown_source": "x" * 500})
    assert exc.value.code == "too_large" and exc.value.status == 413
    assert store.objects == {}


def test_the_hourly_comment_counter_is_enforced(make_svc):
    svc = make_svc(limits=_limits(max_comments_per_hour=1))
    pub = _create(svc, content={"html": "<p>Revenue grew 12%</p>"})
    args = {
        "actor": U1,
        "artifact_id": pub["id"],
        "version_number": 1,
        "selector": {"exact": "grew 12%"},
    }
    svc.create_comment(body="first", **args)
    with pytest.raises(ArtifactError) as exc:  # a document comment spends the same counter
        svc.create_comment(actor=U1, artifact_id=pub["id"], body="second")
    assert exc.value.code == "quota_exceeded"


# -- content validation --------------------------------------------------


def test_content_must_be_exactly_one_of_html_or_markdown(svc):
    for content in ({}, {"html": "<p>a</p>", "markdown": "# a"}, {"html": "  "}):
        with pytest.raises(ArtifactError) as exc:
            _create(svc, content=content)
        assert exc.value.code == "invalid_content"


def test_html_with_a_markdown_source_keeps_the_markdown_verbatim(svc, store):
    pub = _create(svc, content={"html": "<h1>Report</h1>", "markdown_source": "# Report\n"})
    version = svc.repo.get_version(pub["id"], 1)
    assert store.objects[version["html_key"]] == b"<h1>Report</h1>"
    assert store.objects[version["source_key"]] == b"# Report\n"
    assert version["source_type"] == "html"


def test_html_without_a_markdown_source_stores_no_second_copy(svc, store):
    pub = _create(svc, content={"html": "<h1>Report</h1>"})
    version = svc.repo.get_version(pub["id"], 1)
    assert version["source_key"] is None
    assert list(store.objects) == [version["html_key"]]


# -- settings, visibility, password, rotation ----------------------------


@pytest.mark.parametrize("kind", ["agent", "co-session", "viewer"])
def test_a_restricted_principal_never_chooses_the_reminder_agent_even_as_owner(svc, monkeypatch, kind):
    """review 4113370452: the reminder agent later runs as the HUMAN owner, so
    only that person (or an admin) may set or change it. A restricted
    principal — even one at ``owner`` level on an artifact it published —
    gets ``403 agent_owner_only``; re-sending the stored value stays open."""
    from app.auth.session_principal import AgentPrincipal, DataAppViewerPrincipal, SessionPrincipal
    from src.artifacts.service import ArtifactsService

    monkeypatch.setattr(ArtifactsService, "_resolve_reminder_agent", staticmethod(lambda owner, ref: f"agt-{ref}"))
    pub = _create(svc)
    principal = {
        "agent": lambda: AgentPrincipal(
            session_id="s1",
            agent_id="a1",
            owner_user_id="u1",
            owner_email="u1@example.com",
            intersection={},
            caller_user_id="u1",
            caller_email="u1@example.com",
        ),
        "co-session": lambda: SessionPrincipal(
            session_id="s2", participant_user_ids=["u1"], participant_emails=["u1@example.com"], intersection={}
        ),
        "viewer": lambda: DataAppViewerPrincipal(
            slug="app",
            app_id="app-1",
            owner_user_id="u1",
            owner_email="u1@example.com",
            viewer_user_id="u1",
            viewer_email="u1@example.com",
            intersection={},
        ),
    }[kind]()
    actor = {"id": "u1", "agent_id": "a1", "principal": principal, "level": "owner"}
    with pytest.raises(ArtifactError) as exc:
        svc.update_settings(actor=actor, artifact_id=pub["id"], expiry_reminder_agent_id="bot")
    assert exc.value.code == "agent_owner_only" and exc.value.status == 403
    # The human owner may; afterwards the principal may re-send, not clear.
    assert (
        svc.update_settings(actor=U1, artifact_id=pub["id"], expiry_reminder_agent_id="bot")["expiry_reminder_agent_id"]
        == "agt-bot"
    )
    svc.update_settings(actor=actor, artifact_id=pub["id"], expiry_reminder_agent_id="bot")
    with pytest.raises(ArtifactError) as exc:
        svc.update_settings(actor=actor, artifact_id=pub["id"], expiry_reminder_agent_id=None)
    assert exc.value.code == "agent_owner_only"


def test_update_settings_validates_and_refuses_unknown_fields(svc):
    pub = _create(svc)
    updated = svc.update_settings(
        actor=U1, artifact_id=pub["id"], title="New", reader_menu=False, comments_open=False, comments_visible=False
    )
    assert updated["title"] == "New" and updated["reader_menu"] is False
    assert updated["comments_open"] is False and updated["comments_visible"] is False
    for field in ({"comments_mode": "off"}, {"accept_versions_mode": "anyone"}):
        with pytest.raises(ArtifactError) as exc:
            svc.update_settings(actor=U1, artifact_id=pub["id"], **field)
        assert exc.value.code == "invalid_content"
    for field in ({"password_hash": "x"}, {"share_id": "x"}, {"next_version": 3}):
        with pytest.raises(ArtifactError) as exc:
            svc.update_settings(actor=U1, artifact_id=pub["id"], **field)
        assert exc.value.code == "invalid_content"
    with pytest.raises(ArtifactError) as exc:
        svc.update_settings(actor=U1, artifact_id=pub["id"], status="trashed")
    assert exc.value.code == "invalid_content"


# -- reader-menu per-item deny-list (migration 0173) ----------------------


def test_create_defaults_reader_menu_hidden_to_empty(svc):
    pub = _create(svc)
    assert pub["reader_menu_hidden"] == []


def test_create_accepts_reader_menu_hidden(svc):
    pub = _create(svc, reader_menu_hidden=["markdown", "versions"])
    # Canonical order (``READER_MENU_ITEMS`` order), not input order.
    assert pub["reader_menu_hidden"] == ["versions", "markdown"]


def test_update_settings_round_trips_reader_menu_hidden_in_canonical_order(svc):
    pub = _create(svc)
    updated = svc.update_settings(actor=U1, artifact_id=pub["id"], reader_menu_hidden=["markdown", "versions"])
    assert updated["reader_menu_hidden"] == ["versions", "markdown"]
    fetched = svc.repo.get(pub["id"])
    assert fetched["reader_menu_hidden"] == ["versions", "markdown"]
    # Clearing back to the empty list (show everything) round-trips too.
    cleared = svc.update_settings(actor=U1, artifact_id=pub["id"], reader_menu_hidden=[])
    assert cleared["reader_menu_hidden"] == []


def test_update_settings_refuses_an_unknown_reader_menu_item(svc):
    pub = _create(svc)
    with pytest.raises(ArtifactError) as exc:
        svc.update_settings(actor=U1, artifact_id=pub["id"], reader_menu_hidden=["not_a_real_item"])
    assert exc.value.code == "invalid_reader_menu_item"
    assert exc.value.status == 422


# -- "Ask Agnes" chat settings (migration 0170, spec §5.2) ----------------


@pytest.fixture
def agents(pg_engine, monkeypatch):
    """Real agents on the test Postgres, reachable through the factory the
    service resolves a ``chat_agent_id`` with."""
    from src.repositories.agents_pg import AgentsPgRepository

    repo = AgentsPgRepository(pg_engine)
    monkeypatch.setattr("src.repositories.agents_repo", lambda: repo, raising=False)
    repo.create(id="agt-u1", owner_user_id="u1", name="Mine", slug="mine")
    repo.create(id="agt-u2", owner_user_id="u2", name="Theirs", slug="theirs")
    return repo


@pytest.fixture
def chat_switch_on(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: True)


U2_EDITOR = {"id": "u2", "level": "manage"}


@pytest.mark.parametrize(
    "fields",
    [{"chat_enabled": True}, {"chat_enabled": False}, {"chat_agent_id": "mine"}, {"chat_agent_id": None}],
)
def test_chat_settings_are_refused_while_the_instance_switch_is_off(svc, monkeypatch, fields):
    """``artifacts.chat.enabled`` gates the whole feature, read on every call:
    with it off, neither chat setting can be written — not even "off"/"clear",
    so the stored row never moves while the feature is dark."""
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: False)
    pub = _create(svc)
    with pytest.raises(ArtifactError) as exc:
        svc.update_settings(actor=U1, artifact_id=pub["id"], **fields)
    assert exc.value.code == "artifact_chat_disabled" and exc.value.status == 409
    row = svc.repo.get(pub["id"])
    assert row["chat_enabled"] is False and row["chat_agent_id"] is None


def test_an_editor_may_turn_chat_on_and_off(svc, chat_switch_on):
    pub = _create(svc)
    svc.update_settings(actor=U2_EDITOR, artifact_id=pub["id"], chat_enabled=True)
    assert svc.repo.get(pub["id"])["chat_enabled"] is True
    svc.update_settings(actor=U2_EDITOR, artifact_id=pub["id"], chat_enabled=0)
    assert svc.repo.get(pub["id"])["chat_enabled"] is False


def test_chat_agent_id_pins_an_agent_the_setting_user_owns_by_slug_or_id(svc, chat_switch_on, agents):
    pub = _create(svc)
    svc.update_settings(actor=U2_EDITOR, artifact_id=pub["id"], chat_agent_id="theirs")
    assert svc.repo.get(pub["id"])["chat_agent_id"] == "agt-u2"
    svc.update_settings(actor=U1, artifact_id=pub["id"], chat_agent_id="agt-u1")
    assert svc.repo.get(pub["id"])["chat_agent_id"] == "agt-u1"
    svc.update_settings(actor=U1, artifact_id=pub["id"], chat_agent_id=None)
    assert svc.repo.get(pub["id"])["chat_agent_id"] is None


def test_chat_agent_id_refuses_an_agent_the_setting_user_does_not_own(svc, chat_switch_on, agents):
    """Ownership, not runnability: an agent granted to the setter (or owned
    by the artifact's owner) does not qualify — ``403 chat_agent_not_owned``."""
    pub = _create(svc)
    with pytest.raises(ArtifactError) as exc:
        svc.update_settings(actor=U2_EDITOR, artifact_id=pub["id"], chat_agent_id="agt-u1")
    assert exc.value.code == "chat_agent_not_owned" and exc.value.status == 403
    # The artifact's owner naming the Editor's agent by id is refused the same way.
    with pytest.raises(ArtifactError) as exc:
        svc.update_settings(actor=U1, artifact_id=pub["id"], chat_agent_id="agt-u2")
    assert exc.value.code == "chat_agent_not_owned" and exc.value.status == 403
    assert svc.repo.get(pub["id"])["chat_agent_id"] is None


@pytest.mark.parametrize("ref", ["no-such-agent", "", "   ", 42])
def test_chat_agent_id_refuses_an_agent_that_does_not_resolve(svc, chat_switch_on, agents, ref):
    pub = _create(svc)
    with pytest.raises(ArtifactError) as exc:
        svc.update_settings(actor=U1, artifact_id=pub["id"], chat_agent_id=ref)
    assert exc.value.code == "invalid_chat_agent" and exc.value.status == 422


def test_chat_agent_id_refuses_a_soft_deleted_agent(svc, chat_switch_on, agents):
    agents.soft_delete("agt-u1")
    pub = _create(svc)
    for ref in ("mine", "agt-u1"):
        with pytest.raises(ArtifactError) as exc:
            svc.update_settings(actor=U1, artifact_id=pub["id"], chat_agent_id=ref)
        assert exc.value.code == "invalid_chat_agent" and exc.value.status == 422


def test_chat_agent_id_refuses_the_scratch_preview_agent(svc, chat_switch_on, agents):
    """The template builder's hidden ``status='scratch'`` agent is owned by the
    person, but its instructions are rewritten on every preview — a pin to it
    would silently change meaning, so it is not a pinnable agent."""
    agents.create(id="agt-scratch", owner_user_id="u1", name="Preview", slug="preview", status="scratch")
    pub = _create(svc)
    for ref in ("preview", "agt-scratch"):
        with pytest.raises(ArtifactError) as exc:
            svc.update_settings(actor=U1, artifact_id=pub["id"], chat_agent_id=ref)
        assert exc.value.code == "invalid_chat_agent" and exc.value.status == 422
    assert svc.repo.get(pub["id"])["chat_agent_id"] is None


def test_an_agent_deleted_while_the_pin_is_written_leaves_no_stale_pin(svc, chat_switch_on, agents):
    """The pin is resolved, then written in a separate statement. An agent
    delete (and its cascade unpin) that commits in between must not leave the
    row naming a deleted agent: the service re-checks after its write."""
    pub = _create(svc)
    write = svc._write_settings

    def delete_then_write(*args, **kwargs):
        agents.soft_delete("agt-u1")
        assert svc.repo.clear_chat_agent("agt-u1") == 0  # the cascade ran before our write
        return write(*args, **kwargs)

    svc._write_settings = delete_then_write
    svc.update_settings(actor=U1, artifact_id=pub["id"], chat_agent_id="mine")
    assert svc.repo.get(pub["id"])["chat_agent_id"] is None


@pytest.mark.parametrize("kind", ["agent", "co-session", "viewer"])
def test_a_restricted_principal_never_pins_the_chat_agent(svc, chat_switch_on, agents, kind):
    """Same rule as the reminder agent: an agent / co-session / data-app
    viewer principal is not a person who owns agents, so it may neither set
    nor clear the pin — even at ``owner`` level. ``chat_enabled`` stays open
    to it like every other plain toggle."""
    from app.auth.session_principal import AgentPrincipal, DataAppViewerPrincipal, SessionPrincipal

    pub = _create(svc)
    principal = {
        "agent": lambda: AgentPrincipal(
            session_id="s1",
            agent_id="agt-u1",
            owner_user_id="u1",
            owner_email="u1@example.com",
            intersection={},
            caller_user_id="u1",
            caller_email="u1@example.com",
        ),
        "co-session": lambda: SessionPrincipal(
            session_id="s2", participant_user_ids=["u1"], participant_emails=["u1@example.com"], intersection={}
        ),
        "viewer": lambda: DataAppViewerPrincipal(
            slug="app",
            app_id="app-1",
            owner_user_id="u1",
            owner_email="u1@example.com",
            viewer_user_id="u1",
            viewer_email="u1@example.com",
            intersection={},
        ),
    }[kind]()
    actor = {"id": "u1", "agent_id": "agt-u1", "principal": principal, "level": "owner"}
    for ref in ("mine", None):
        with pytest.raises(ArtifactError) as exc:
            svc.update_settings(actor=actor, artifact_id=pub["id"], chat_agent_id=ref)
        assert exc.value.code == "chat_agent_not_owned" and exc.value.status == 403
    svc.update_settings(actor=actor, artifact_id=pub["id"], chat_enabled=True)
    assert svc.repo.get(pub["id"])["chat_enabled"] is True


def test_chat_settings_are_returned_with_availability_and_the_agent_name(svc, chat_switch_on, agents, monkeypatch):
    """The surfaces release (spec §5.2): every returned artifact carries
    ``chat_enabled`` and ``chat_agent_id`` as stored, ``chat_agent_name``
    resolved server-side (an Editor who does not own the pinned agent
    cannot look it up), and ``chat_available`` — the instance switch AND
    the artifact's opt-in, so a reader-side surface needs one flag."""
    pub = _create(svc)
    fresh = svc._decorated(svc.repo.get(pub["id"]))
    assert fresh["chat_enabled"] is False and fresh["chat_available"] is False
    assert fresh["chat_agent_id"] is None and fresh["chat_agent_name"] is None

    out = svc.update_settings(actor=U1, artifact_id=pub["id"], chat_enabled=True, chat_agent_id="mine")
    assert out["chat_enabled"] is True and out["chat_available"] is True
    assert out["chat_agent_id"] == "agt-u1" and out["chat_agent_name"] == "Mine"

    # The switch is read per call: off, the row is unchanged but nothing is
    # usable right now.
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: False)
    dark = svc._decorated(svc.repo.get(pub["id"]))
    assert dark["chat_enabled"] is True and dark["chat_available"] is False


def test_chat_agent_name_is_null_when_the_pinned_agent_is_gone(svc, chat_switch_on, agents):
    """A stale pin (the agent was deleted and the cascade missed, or the
    agents table is unreadable) shows no name rather than failing the
    artifact read; the id stays so a manager can still clear it."""
    pub = _create(svc)
    svc.update_settings(actor=U1, artifact_id=pub["id"], chat_agent_id="mine")
    agents.soft_delete("agt-u1")
    out = svc._decorated(svc.repo.get(pub["id"]))
    assert out["chat_agent_id"] == "agt-u1" and out["chat_agent_name"] is None


def test_clear_chat_agent_unpins_every_artifact_naming_that_agent(svc, chat_switch_on, agents):
    """The repository half of the agent-delete cascade: the pin is FK-less,
    so this is what clears it — only where it equals the id, and it says how
    many rows moved."""
    a, b, c = _create(svc), _create(svc), _create(svc)
    svc.update_settings(actor=U1, artifact_id=a["id"], chat_agent_id="mine")
    svc.update_settings(actor=U1, artifact_id=b["id"], chat_agent_id="mine")
    svc.update_settings(actor=U2_EDITOR, artifact_id=c["id"], chat_agent_id="theirs")
    assert svc.repo.clear_chat_agent("agt-u1") == 2
    assert svc.repo.get(a["id"])["chat_agent_id"] is None
    assert svc.repo.get(b["id"])["chat_agent_id"] is None
    assert svc.repo.get(c["id"])["chat_agent_id"] == "agt-u2"
    assert svc.repo.clear_chat_agent("agt-u1") == 0


def test_final_can_be_reopened_and_then_accepts_versions_again(svc):
    pub = _create(svc)
    svc.update_settings(actor=U1, artifact_id=pub["id"], status="final")
    svc.update_settings(actor=U1, artifact_id=pub["id"], status="draft")
    assert _submit(svc, pub)["state"] == "live"


def test_final_still_allows_sharing_password_and_rotation(svc):
    pub = _create(svc, visibility="instance", instance_audience="shared")
    svc.update_settings(actor=U1, artifact_id=pub["id"], status="final")
    assert svc.set_visibility(actor=U1, artifact_id=pub["id"], visibility="public")["visibility"] == "public"
    assert svc.set_password(actor=U1, artifact_id=pub["id"], password="hunter22")["has_password"] is True
    assert svc.rotate_link(actor=U1, artifact_id=pub["id"])["share_id"] != pub["share_id"]
    assert svc.trash(actor=U1, artifact_id=pub["id"])["status"] == "trashed"


def test_public_visibility_is_refused_when_external_access_is_denied(make_svc):
    svc = make_svc(config=_config(external_access="deny"))
    with pytest.raises(ArtifactError) as exc:
        _create(svc, visibility="public")
    assert exc.value.code == "external_access_denied" and exc.value.status == 403
    pub = _create(svc, visibility="instance", instance_audience="shared")
    with pytest.raises(ArtifactError) as exc:
        svc.set_visibility(actor=U1, artifact_id=pub["id"], visibility="public")
    assert exc.value.code == "external_access_denied"


def test_setting_and_clearing_a_password_moves_the_epoch(svc):
    pub = _create(svc)
    assert pub["has_password"] is False and "password_hash" not in pub
    locked = svc.set_password(actor=U1, artifact_id=pub["id"], password="hunter22")
    assert locked["has_password"] is True and locked["password_epoch"] == 1
    cleared = svc.set_password(actor=U1, artifact_id=pub["id"], password=None)
    assert cleared["has_password"] is False and cleared["password_epoch"] == 2


def test_an_empty_password_is_refused_rather_than_treated_as_a_clear(svc):
    pub = _create(svc)
    with pytest.raises(ArtifactError) as exc:
        svc.set_password(actor=U1, artifact_id=pub["id"], password="   ")
    assert exc.value.code == "invalid_content"


@pytest.mark.parametrize("too_short", ["x", "seven77", "  seven77  "])
def test_a_short_password_is_refused_on_every_write_and_leaves_nothing_behind(svc, too_short):
    pub = _create(svc)
    with pytest.raises(ArtifactError) as on_password:
        svc.set_password(actor=U1, artifact_id=pub["id"], password=too_short)
    with pytest.raises(ArtifactError) as on_visibility:
        svc.set_visibility(actor=U1, artifact_id=pub["id"], visibility="public", password=too_short)
    assert on_password.value.code == on_visibility.value.code == "invalid_content"
    assert svc.repo.get(pub["id"])["password_hash"] is None

    existing = svc.repo.list_all()
    with pytest.raises(ArtifactError) as on_create:
        _create(svc, password=too_short)
    assert on_create.value.code == "invalid_content"
    assert svc.repo.list_all() == existing


def test_a_short_password_stored_before_the_minimum_survives_a_link_rotation(svc):
    pub = _create(svc)
    stored = hash_secret("x")
    svc.repo.update_settings(pub["id"], password_hash=stored)
    assert svc.rotate_link(actor=U1, artifact_id=pub["id"])["has_password"] is True
    assert svc.repo.get(pub["id"])["password_hash"] == stored


def test_a_password_is_refused_on_a_signed_in_only_artifact(svc):
    """Passwords protect public links only: signed-in access is decided by
    sharing, so a password there would be a lock nobody but the owner sees."""
    pub = _create(svc, visibility="instance", instance_audience="shared")
    with pytest.raises(ArtifactError) as exc:
        svc.set_password(actor=U1, artifact_id=pub["id"], password="hunter22")
    assert exc.value.code == "password_requires_public_link" and exc.value.status == 409
    assert "public link" in exc.value.message


def test_creating_a_signed_in_only_artifact_with_a_password_is_refused(svc):
    with pytest.raises(ArtifactError) as exc:
        _create(svc, visibility="instance", instance_audience="shared", password="hunter22")
    assert exc.value.code == "password_requires_public_link"


def test_clearing_a_password_is_allowed_on_any_visibility(svc):
    pub = _create(svc)
    svc.set_password(actor=U1, artifact_id=pub["id"], password="hunter22")
    svc.set_visibility(actor=U1, artifact_id=pub["id"], visibility="instance")
    cleared = svc.set_password(actor=U1, artifact_id=pub["id"], password=None)
    assert cleared["has_password"] is False


def test_a_stored_password_goes_inert_on_instance_and_returns_on_public(svc):
    pub = _create(svc)
    locked = svc.set_password(actor=U1, artifact_id=pub["id"], password="hunter22")
    assert locked["has_password"] is True and locked["password_active"] is True
    inert = svc.set_visibility(actor=U1, artifact_id=pub["id"], visibility="instance")
    assert inert["has_password"] is True and inert["password_active"] is False
    back = svc.set_visibility(actor=U1, artifact_id=pub["id"], visibility="public")
    assert back["password_active"] is True


def test_rotate_link_burns_the_url_and_the_epoch(svc):
    pub = _create(svc)
    svc.set_password(actor=U1, artifact_id=pub["id"], password="hunter22")
    rotated = svc.rotate_link(actor=U1, artifact_id=pub["id"])
    assert rotated["share_id"] != pub["share_id"]
    assert rotated["password_epoch"] == 2
    assert rotated["url"] == f"https://{HOST}/p/{rotated['share_id']}"


# -- trash, restore, purge -----------------------------------------------


def test_trash_restore_round_trip(svc):
    pub = _create(svc)
    trashed = svc.trash(actor=U1, artifact_id=pub["id"])
    assert trashed["status"] == "trashed" and trashed["trashed_at"] is not None
    with pytest.raises(ArtifactError) as exc:
        _submit(svc, pub)
    assert exc.value.code == "invalid_state"
    restored = svc.restore(actor=U1, artifact_id=pub["id"])
    assert restored["status"] == "draft" and restored["trashed_at"] is None
    with pytest.raises(ArtifactError) as exc:
        svc.restore(actor=U1, artifact_id=pub["id"])
    assert exc.value.code == "invalid_state"


# -- expiry lifecycle (Task 10) ------------------------------------------


def test_expiry_refused_on_draft(svc):
    pub = _create(svc)
    with pytest.raises(ArtifactError) as exc:
        svc.update_settings(actor=U1, artifact_id=pub["id"], expires_at="2026-12-31")
    assert exc.value.code == "expiry_requires_final" and exc.value.status == 422


def test_final_and_expiry_in_one_request(svc):
    from datetime import UTC

    pub = _create(svc)
    updated = svc.update_settings(actor=U1, artifact_id=pub["id"], status="final", expires_at="2026-12-31")
    assert updated["status"] == "final"
    assert updated["expires_at"].astimezone(UTC).isoformat() == "2027-01-01T00:00:00+00:00"


def test_reopen_clears_expiry(svc):
    pub = _create(svc)
    svc.update_settings(actor=U1, artifact_id=pub["id"], status="final", expires_at="2026-12-31")
    reopened = svc.update_settings(actor=U1, artifact_id=pub["id"], status="draft")
    assert reopened["status"] == "draft" and reopened["expires_at"] is None


def test_trash_clears_expiry(svc):
    pub = _create(svc)
    svc.update_settings(actor=U1, artifact_id=pub["id"], status="final", expires_at="2026-12-31")
    trashed = svc.trash(actor=U1, artifact_id=pub["id"])
    assert trashed["status"] == "trashed" and trashed["expires_at"] is None


def test_restore_leaves_no_expiry(svc):
    pub = _create(svc)
    svc.update_settings(actor=U1, artifact_id=pub["id"], status="final", expires_at="2026-12-31")
    svc.trash(actor=U1, artifact_id=pub["id"])
    restored = svc.restore(actor=U1, artifact_id=pub["id"])
    assert restored["status"] == "draft" and restored["expires_at"] is None


def test_parse_expiry_date_only_is_next_day_utc():
    from src.artifacts.service import parse_expiry

    assert parse_expiry("2026-12-31").isoformat() == "2027-01-01T00:00:00+00:00"


def test_explicit_none_clears_omitted_keeps(svc):
    pub = _create(svc)
    svc.update_settings(actor=U1, artifact_id=pub["id"], status="final", expires_at="2026-12-31")
    kept = svc.update_settings(actor=U1, artifact_id=pub["id"], title="Still final")
    assert kept["expires_at"] is not None
    cleared = svc.update_settings(actor=U1, artifact_id=pub["id"], expires_at=None)
    assert cleared["expires_at"] is None
    assert cleared["status"] == "final"


# -- presentation mode (fix round 2) -------------------------------------


def test_presentation_defaults_to_available(svc):
    pub = _create(svc)
    assert pub["presentation"] == "available"


def test_an_author_deck_opens_as_a_presentation_by_default(svc):
    deck = '<section class="slide"><h1>A</h1></section><section class="slide"><h1>B</h1></section>'
    pub = _create(svc, content={"html": deck})
    assert pub["presentation"] == "start"


def test_a_later_version_never_changes_the_presentation_setting(svc):
    pub = _create(svc)
    deck = '<section class="slide">A</section><section class="slide">B</section>'
    svc.submit_version(
        actor=U1,
        artifact_id=pub["id"],
        content={"html": deck},
        note=None,
        base_version=1,
        title=None,
        design_system_ref=None,
    )
    assert svc.repo.get(pub["id"])["presentation"] == "available"


@pytest.mark.parametrize("mode", ["off", "available", "start"])
def test_presentation_set_each_value(svc, mode):
    pub = _create(svc)
    updated = svc.update_settings(actor=U1, artifact_id=pub["id"], presentation=mode)
    assert updated["presentation"] == mode


def test_presentation_invalid_value_is_422(svc):
    pub = _create(svc)
    with pytest.raises(ArtifactError) as exc:
        svc.update_settings(actor=U1, artifact_id=pub["id"], presentation="weird")
    assert exc.value.code == "invalid_presentation" and exc.value.status == 422


def test_purge_deletes_the_rows_and_queues_every_blob_in_one_go(svc, store):
    pub = _create(svc, content={"markdown": "# one"})
    _submit(svc, pub)
    keys = {
        key
        for number in (1, 2)
        for key in (
            svc.repo.get_version(pub["id"], number)["html_key"],
            svc.repo.get_version(pub["id"], number)["source_key"],
        )
        if key
    }
    with pytest.raises(ArtifactError) as exc:
        svc.purge(actor=U1, artifact_id=pub["id"])
    assert exc.value.code == "invalid_state"  # trash it first
    svc.trash(actor=U1, artifact_id=pub["id"])
    svc.purge(actor=U1, artifact_id=pub["id"])
    assert svc.repo.get(pub["id"]) is None
    assert {row["object_key"] for row in svc.repo.pending_blob_deletions()} == keys
    # The blobs themselves are the worker's job, not the purge's.
    assert keys <= set(store.objects)


def test_a_restore_that_lands_before_the_purge_commits_keeps_the_artifact(svc, monkeypatch):
    pub = _create(svc)
    svc.trash(actor=U1, artifact_id=pub["id"])
    listed = svc._derived_cover_keys

    def restore_meanwhile(artifact_id):
        svc.restore(actor=U1, artifact_id=artifact_id)
        return listed(artifact_id)

    monkeypatch.setattr(svc, "_derived_cover_keys", restore_meanwhile)
    with pytest.raises(ArtifactError) as exc:
        svc.purge(actor=U1, artifact_id=pub["id"])
    assert exc.value.code == "invalid_state"
    assert svc.repo.get(pub["id"])["status"] == "draft"
    assert svc.repo.pending_blob_deletions() == []


class _Catalog:
    def list_all(self):
        return [{"id": "orders", "query_mode": "local"}]


_QUERIES = [{"name": "revenue", "sql": "SELECT 1 AS n FROM orders"}]


def test_deleting_a_version_queues_its_queries_json_too(svc, monkeypatch):
    monkeypatch.setattr("src.repositories.table_registry_repo", lambda: _Catalog(), raising=False)
    pub = _create(svc, queries=_QUERIES)
    _submit(svc, pub, queries=_QUERIES)
    first = svc.repo.get_version(pub["id"], 1)
    assert first["queries_key"]
    svc.delete_live_version(actor=U1, artifact_id=pub["id"], number=1)
    queued = {row["object_key"] for row in svc.repo.pending_blob_deletions()}
    assert first["queries_key"] in queued


def test_purge_queues_queries_json_and_live_data_snapshots(svc, monkeypatch):
    monkeypatch.setattr("src.repositories.table_registry_repo", lambda: _Catalog(), raising=False)
    pub = _create(svc, queries=_QUERIES)
    snapshot_key = f"artifacts/{pub['id']}/data/g1.ab/revenue.json"
    with svc.repo.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_data_snapshots (artifact_id, query_name, generation, version_number, "
                "queries_hash, object_key) VALUES (:pid, 'revenue', 1, 1, 'h', :key)"
            ),
            {"pid": pub["id"], "key": snapshot_key},
        )
    queries_key = svc.repo.get_version(pub["id"], 1)["queries_key"]
    svc.trash(actor=U1, artifact_id=pub["id"])
    svc.purge(actor=U1, artifact_id=pub["id"])
    queued = {row["object_key"] for row in svc.repo.pending_blob_deletions()}
    assert {queries_key, snapshot_key} <= queued


def test_every_write_on_a_missing_artifact_is_a_clean_not_found(svc):
    for call in (
        lambda: svc.update_settings(actor=U1, artifact_id="nope", title="x"),
        lambda: svc.trash(actor=U1, artifact_id="nope"),
        lambda: svc.purge(actor=U1, artifact_id="nope"),
        lambda: svc.set_head(actor=U1, artifact_id="nope", mode="latest"),
        lambda: svc.read_html_text("nope"),
    ):
        with pytest.raises(ArtifactError) as exc:
            call()
        assert exc.value.code == "not_found" and exc.value.status == 404


# -- comments: one model, two kinds, a status ----------------------------


def _thread(svc, pub, **over):
    kwargs = {
        "actor": U1,
        "artifact_id": pub["id"],
        "version_number": 1,
        "selector": {"exact": "grew 12%"},
        "body": "why?",
    }
    kwargs.update(over)
    return svc.create_comment(**kwargs)


def _doc(svc, pub, actor=None, **over):
    kwargs = {"actor": actor or U1, "artifact_id": pub["id"], "body": "## Summary\n\nLooks good."}
    kwargs.update(over)
    return svc.create_comment(**kwargs)


READER = {"user_id": "u2", "level": "read"}
COMMENTER = {"user_id": "u3", "level": "contribute"}
EDITOR = {"user_id": "u4", "level": "manage"}


def test_a_document_comment_is_unanchored_markdown_about_the_head(svc):
    pub = _create(svc)
    thread = _doc(svc, pub, actor=READER, title="  Round   one ")
    assert thread["kind"] == "document" and thread["selector"] is None
    assert thread["version_number"] == 1 and thread["title"] == "Round one"
    assert thread["status"] == "open" and thread["author_user_id"] == "u2"


def test_a_document_comment_takes_200_kb_but_not_more(svc):
    pub = _create(svc)
    big = "x" * (200 * 1024)
    assert _doc(svc, pub, body=big)["kind"] == "document"
    with pytest.raises(ArtifactError) as exc:
        _doc(svc, pub, body=big + "y")
    assert exc.value.code == "too_large"
    with pytest.raises(ArtifactError) as exc:
        _doc(svc, pub, body="   ")
    assert exc.value.code == "invalid_content"


def test_a_passage_comment_needs_its_version(svc):
    pub = _create(svc, content={"html": "<p>Revenue grew 12%</p>"})
    with pytest.raises(ArtifactError) as exc:
        _thread(svc, pub, version_number=None)
    assert exc.value.code == "invalid_content"


def test_reply_status_and_delete_a_thread(svc):
    pub = _create(svc, content={"html": "<p>Revenue grew 12%</p>"})
    thread = _thread(svc, pub)
    reply = svc.reply(actor=U1, artifact_id=pub["id"], thread_id=thread["id"], body="because")
    assert reply["id"].startswith("pcr_")
    _submit(svc, pub)
    addressed = svc.set_comment_status(
        actor=U1, artifact_id=pub["id"], thread_id=thread["id"], status="addressed", addressed_in_version=2
    )
    assert addressed["status"] == "addressed" and addressed["addressed_in_version"] == 2
    assert addressed["status_by"] == "u1" and addressed["status_at"] is not None
    reopened = svc.set_comment_status(actor=U1, artifact_id=pub["id"], thread_id=thread["id"], status="open")
    assert reopened["status"] == "open" and reopened["addressed_in_version"] is None and reopened["status_by"] is None
    svc.delete_thread(actor=U1, artifact_id=pub["id"], thread_id=thread["id"])
    assert svc.comments.get_thread(thread["id"]) is None


def test_addressed_needs_a_real_version(svc):
    pub = _create(svc)
    thread = _doc(svc, pub)
    with pytest.raises(ArtifactError) as exc:
        svc.set_comment_status(actor=U1, artifact_id=pub["id"], thread_id=thread["id"], status="addressed")
    assert exc.value.code == "invalid_content"
    with pytest.raises(ArtifactError) as exc:
        svc.set_comment_status(
            actor=U1, artifact_id=pub["id"], thread_id=thread["id"], status="addressed", addressed_in_version=9
        )
    assert exc.value.code == "not_found"


def test_only_an_editor_moves_a_comment_and_the_author_may_withdraw(svc):
    pub = _create(svc)
    thread = _doc(svc, pub, actor=READER)
    for actor in (READER, COMMENTER):
        with pytest.raises(ArtifactError) as exc:
            svc.set_comment_status(
                actor=actor,
                artifact_id=pub["id"],
                thread_id=thread["id"],
                status="addressed",
                addressed_in_version=1,
            )
        assert exc.value.code == "insufficient_level"
    # A Commenter who is not the author may not even dismiss it.
    with pytest.raises(ArtifactError) as exc:
        svc.set_comment_status(actor=COMMENTER, artifact_id=pub["id"], thread_id=thread["id"], status="dismissed")
    assert exc.value.code == "insufficient_level"
    withdrawn = svc.set_comment_status(actor=READER, artifact_id=pub["id"], thread_id=thread["id"], status="dismissed")
    assert withdrawn["status"] == "dismissed" and withdrawn["status_note"] == "withdrawn by the author"
    with pytest.raises(ArtifactError) as exc:  # only an open one can be withdrawn
        svc.set_comment_status(actor=READER, artifact_id=pub["id"], thread_id=thread["id"], status="dismissed")
    assert exc.value.code == "invalid_state"
    back = svc.set_comment_status(actor=EDITOR, artifact_id=pub["id"], thread_id=thread["id"], status="open")
    assert back["status"] == "open"


def test_comments_open_off_limits_commenting_to_commenters_and_editors(svc):
    pub = _create(svc, comments_open=False)
    with pytest.raises(ArtifactError) as exc:
        _doc(svc, pub, actor=READER)
    assert exc.value.code == "insufficient_level"
    assert _doc(svc, pub, actor=COMMENTER)["kind"] == "document"
    assert _doc(svc, pub, actor=EDITOR)["kind"] == "document"
    svc.update_settings(actor=U1, artifact_id=pub["id"], comments_open=True)
    assert _doc(svc, pub, actor=READER)["kind"] == "document"


def test_an_anonymous_caller_never_comments(svc):
    pub = _create(svc)
    with pytest.raises(ArtifactError) as exc:
        svc.create_comment(actor={}, artifact_id=pub["id"], body="hello")
    assert exc.value.code == "insufficient_level"


def test_comments_visible_off_shows_each_reader_only_their_own(svc):
    pub = _create(svc)
    mine = _doc(svc, pub, actor=READER)
    theirs = _doc(svc, pub, actor=COMMENTER)
    everyone = svc.list_comments(actor=READER, artifact_id=pub["id"])
    assert everyone["scope"] == "all" and {t["id"] for t in everyone["data"]} == {mine["id"], theirs["id"]}

    svc.update_settings(actor=U1, artifact_id=pub["id"], comments_visible=False)
    own = svc.list_comments(actor=READER, artifact_id=pub["id"])
    assert own["scope"] == "own" and [t["id"] for t in own["data"]] == [mine["id"]]
    assert own["counts"] == {"open": 1, "addressed": 0, "dismissed": 0}
    editor = svc.list_comments(actor=EDITOR, artifact_id=pub["id"])
    assert editor["scope"] == "all" and len(editor["data"]) == 2 and editor["may_moderate"] is True
    assert svc.list_comments(actor={}, artifact_id=pub["id"])["data"] == []
    # someone else's hidden thread is not confirmed to exist
    for call in (
        lambda: svc.get_comment(actor=READER, artifact_id=pub["id"], thread_id=theirs["id"]),
        lambda: svc.reply(actor=READER, artifact_id=pub["id"], thread_id=theirs["id"], body="hi"),
    ):
        with pytest.raises(ArtifactError) as exc:
            call()
        assert exc.value.code == "not_found"


def test_list_filters_by_status_and_kind_and_names_authors(svc):
    pub = _create(svc, content={"html": "<p>Revenue grew 12%</p>"})
    doc = _doc(svc, pub)
    passage = _thread(svc, pub)
    svc.set_comment_status(actor=U1, artifact_id=pub["id"], thread_id=doc["id"], status="dismissed")
    out = svc.list_comments(actor=U1, artifact_id=pub["id"], status="open")
    assert [t["id"] for t in out["data"]] == [passage["id"]]
    assert out["counts"] == {"open": 1, "addressed": 0, "dismissed": 1}
    docs = svc.list_comments(actor=U1, artifact_id=pub["id"], kind="document")["data"]
    assert [t["id"] for t in docs] == [doc["id"]]
    assert docs[0]["author_name"]
    with pytest.raises(ArtifactError):
        svc.list_comments(actor=U1, artifact_id=pub["id"], status="resolved")


def test_a_thread_from_another_artifact_is_not_found(svc):
    pub = _create(svc, content={"html": "<p>Revenue grew 12%</p>"})
    other = _create(svc, content={"html": "<p>Revenue grew 12%</p>"})
    thread = _thread(svc, pub)
    with pytest.raises(ArtifactError) as exc:
        svc.reply(actor=U1, artifact_id=other["id"], thread_id=thread["id"], body="hi")
    assert exc.value.code == "not_found"


def test_deciding_stays_open_on_a_final_artifact(svc):
    pub = _create(svc, content={"html": "<p>Revenue grew 12%</p>"})
    thread = _thread(svc, pub)
    svc.update_settings(actor=U1, artifact_id=pub["id"], status="final")
    svc.reply(actor=U1, artifact_id=pub["id"], thread_id=thread["id"], body="more")
    assert (
        svc.set_comment_status(actor=U1, artifact_id=pub["id"], thread_id=thread["id"], status="dismissed")["status"]
        == "dismissed"
    )
    svc.delete_thread(actor=U1, artifact_id=pub["id"], thread_id=thread["id"])


def test_only_the_author_or_an_editor_deletes_a_thread(svc):
    pub = _create(svc)
    thread = _doc(svc, pub, actor=READER)
    with pytest.raises(ArtifactError) as exc:
        svc.delete_thread(actor=COMMENTER, artifact_id=pub["id"], thread_id=thread["id"])
    assert exc.value.code == "insufficient_level"
    svc.delete_thread(actor=READER, artifact_id=pub["id"], thread_id=thread["id"])
    assert svc.comments.get_thread(thread["id"]) is None


def test_an_empty_comment_body_is_refused(svc):
    pub = _create(svc, content={"html": "<p>Revenue grew 12%</p>"})
    with pytest.raises(ArtifactError) as exc:
        _thread(svc, pub, body="   ")
    assert exc.value.code == "invalid_content"


# -- reads: stream, source, presign, diff, export ------------------------


def test_read_html_streams_the_stored_bytes_and_defaults_to_the_head(svc):
    pub = _create(svc, content={"html": "<p>one</p>"})
    _submit(svc, pub, content={"html": "<p>two</p>"})
    chunks = list(svc.read_html(pub["id"]))
    assert b"".join(chunks) == b"<p>two</p>"
    assert all(isinstance(chunk, bytes) for chunk in chunks)
    assert svc.read_html_text(pub["id"], 1) == "<p>one</p>"
    with pytest.raises(ArtifactError) as exc:
        svc.read_html(pub["id"], 99)
    assert exc.value.code == "not_found"


def test_read_html_text_reports_a_missing_blob_as_not_found(svc, store):
    pub = _create(svc)
    store.objects.clear()
    with pytest.raises(ArtifactError) as exc:
        svc.read_html_text(pub["id"])
    assert exc.value.code == "not_found"


def test_a_artifact_with_no_live_version_has_no_head_to_read(svc, store):
    store.fail_put = True
    with pytest.raises(ArtifactError):
        _create(svc)
    orphan = svc.repo.list_all()[0]
    with pytest.raises(ArtifactError) as exc:
        svc.read_html(orphan["id"])
    assert exc.value.code == "not_found"


def test_read_source_prefers_the_retained_markdown(svc):
    markdown = _create(svc, content={"markdown": "# Hello\n"})
    assert svc.read_source(markdown["id"]) == ("text/markdown; charset=utf-8", "# Hello\n")
    html = _create(svc, content={"html": "<h1>Hi</h1>"})
    assert svc.read_source(html["id"]) == ("text/html; charset=utf-8", "<h1>Hi</h1>")


def test_presign_download_covers_raw_and_source(svc):
    pub = _create(svc, content={"markdown": "# Hello\n"})
    assert "index.html?ttl=120" in svc.presign_download(pub["id"], 1, kind="raw")
    assert "source.md?ttl=120" in svc.presign_download(pub["id"], 1, kind="source")
    plain = _create(svc, content={"html": "<h1>Hi</h1>"})
    with pytest.raises(ArtifactError) as exc:
        svc.presign_download(plain["id"], 1, kind="source")
    assert exc.value.code == "not_found"
    with pytest.raises(ArtifactError) as exc:
        svc.presign_download(plain["id"], 1, kind="bogus")
    assert exc.value.code == "invalid_content"


def test_diff_compares_markdown_sources_and_honours_the_cap(make_svc):
    svc = make_svc()
    pub = _create(svc, content={"markdown": "# Title\n\nalpha\n"})
    _submit(svc, pub, content={"markdown": "# Title\n\nbeta\n"})
    content_type, body = svc.diff(pub["id"], 1, 2, "unified")
    assert content_type.startswith("text/plain")
    assert "-alpha" in body and "+beta" in body
    content_type, body = svc.diff(pub["id"], 1, 2, "json")
    assert content_type == "application/json" and '"kind": "markdown"' in body
    with pytest.raises(ArtifactError) as exc:
        svc.diff(pub["id"], 1, 2, "bogus")
    assert exc.value.code == "invalid_content"

    tight = make_svc(limits=_limits(diff_max_bytes=1))
    with pytest.raises(ArtifactError) as exc:
        tight.diff(pub["id"], 1, 2, "unified")
    assert exc.value.code == "too_large" and exc.value.status == 413


def test_export_markdown_returns_the_original_when_we_kept_one(svc):
    pub = _create(svc, title=None, content={"markdown": "# Quarterly Report\n\nbody\n"})
    filename, content_type, body, kind = svc.export_markdown(pub["id"])
    assert filename == "quarterly-report.md"
    assert content_type.startswith("text/markdown")
    assert body == "# Quarterly Report\n\nbody\n" and kind == "original"

    paired = _create(svc, content={"html": "<h1>Paired</h1>", "markdown_source": "# Paired\n"})
    assert svc.export_markdown(paired["id"])[3] == "original"


def test_the_export_counter_is_charged_only_for_a_named_client(make_svc):
    svc = make_svc(limits=_limits(max_exports_per_hour=1))
    pub = _create(svc, content={"markdown": "# Hello\n"})
    svc.export_markdown(pub["id"], client_key="1.2.3.4")
    with pytest.raises(ArtifactError) as exc:
        svc.export_markdown(pub["id"], client_key="1.2.3.4")
    assert exc.value.code == "quota_exceeded"
    svc.export_markdown(pub["id"], client_key="5.6.7.8")
    svc.export_markdown(pub["id"])  # unmetered without a client key


def test_charge_export_shares_the_export_counter(make_svc):
    """``charge_export`` is the counter ``export_markdown`` charges — one
    budget per artifact per client, whichever surface spends it."""
    svc = make_svc(limits=_limits(max_exports_per_hour=1))
    pub = _create(svc, content={"markdown": "# Hello\n"})
    svc.charge_export(pub["id"], "u-9")
    with pytest.raises(ArtifactError) as exc:
        svc.export_markdown(pub["id"], client_key="u-9")
    assert exc.value.code == "quota_exceeded"


def test_charge_export_once_per_key_charges_one_unit_per_key_per_hour(make_svc):
    svc = make_svc(limits=_limits(max_exports_per_hour=2))
    pub = _create(svc, content={"markdown": "# Hello\n"})
    svc.charge_export(pub["id"], "u-9", once_per="v1:agent")
    svc.charge_export(pub["id"], "u-9", once_per="v1:agent")  # a second page: free
    svc.charge_export(pub["id"], "u-9", once_per="v2:agent")  # another version: charged
    with pytest.raises(ArtifactError) as exc:
        svc.charge_export(pub["id"], "u-9", once_per="v1:source")
    assert exc.value.code == "quota_exceeded"
    # A refused charge leaves no dedup mark behind: the same read is refused
    # again, never served free on the retry.
    with pytest.raises(ArtifactError):
        svc.charge_export(pub["id"], "u-9", once_per="v1:source")


# -- design-system provenance -------------------------------------------


def _design_system(svc, *, versions: int = 1) -> str:
    repo = svc.design_systems
    design = repo.create(slug="agnes-brand", name="Agnes Brand", description=None, owner_user_id="u1")
    for _ in range(versions):
        with repo.engine.begin() as conn:
            number = repo.allocate_version_number(conn, design["id"])
            repo.add_version(
                conn,
                design["id"],
                number,
                bundle_key=f"design-systems/{design['id']}/v{number}/bundle.json",
                bundle_sha256="0" * 64,
                bundle_bytes=2,
                author_user_id="u1",
            )
    return design["id"]


def test_a_design_system_ref_is_stored_canonical_and_survives_deletion(svc):
    ds_id = _design_system(svc)
    pub = _create(svc, design_system_ref=f"{ds_id}@1")
    assert pub["design_system_ref"] == f"{ds_id}@1"
    assert svc.repo.get_version(pub["id"], 1)["design_system_ref"] == f"{ds_id}@1"
    assert svc.repo.get_version(pub["id"], 1)["design_system_ref_state"] == "resolved"
    assert _create(svc, design_system_ref="agnes-brand@1")["design_system_ref"] == f"{ds_id}@1"
    svc.design_systems.delete(ds_id)
    assert svc.repo.get(pub["id"])["design_system_ref"] == f"{ds_id}@1"


def test_a_bad_design_system_ref_is_refused(svc):
    ds_id = _design_system(svc)
    for ref in ("nope", ds_id, f"{ds_id}@2", "missing@1", f"{ds_id}@x", "a" * 80 + "@1"):
        with pytest.raises(ArtifactError) as exc:
            _create(svc, design_system_ref=ref)
        assert exc.value.code == "design_system_invalid" and exc.value.status == 422


def _named_design_system(svc, slug: str, *, versions: int = 1) -> str:
    repo = svc.design_systems
    design = repo.create(slug=slug, name=slug, description=None, owner_user_id="u1")
    for _ in range(versions):
        with repo.engine.begin() as conn:
            number = repo.allocate_version_number(conn, design["id"])
            repo.add_version(
                conn,
                design["id"],
                number,
                bundle_key=f"design-systems/{design['id']}/v{number}/bundle.json",
                bundle_sha256="0" * 64,
                bundle_bytes=2,
                author_user_id="u1",
            )
    return design["id"]


def test_an_omitted_design_system_is_inherited_from_the_base_version(svc):
    a = _named_design_system(svc, "brand-a")
    b = _named_design_system(svc, "brand-b")
    pub = _create(svc, design_system_ref=f"{a}@1")
    v2 = _submit(svc, pub)
    assert v2["design_system_ref"] == f"{a}@1"
    v3 = _submit(svc, pub, base_version=2, design_system_ref=f"{b}@1")
    assert v3["design_system_ref"] == f"{b}@1"
    v4 = _submit(svc, pub, base_version=1)
    assert v4["design_system_ref"] == f"{a}@1"
    assert svc.repo.get(pub["id"])["design_system_ref"] == f"{a}@1"


def test_an_explicit_clear_removes_the_design_system_and_keeps_the_document(svc, store):
    from src.artifacts.service import RefChange

    a = _named_design_system(svc, "brand-a")
    pub = _create(svc, design_system_ref=f"{a}@1")
    v2 = _submit(svc, pub, content={"html": "<p>kept</p>"}, design_system_ref=RefChange("clear"))
    assert v2["design_system_ref"] is None and v2["design_system_ref_state"] is None
    assert svc.repo.get(pub["id"])["design_system_ref"] is None
    assert b"kept" in store.get_bytes(v2["html_key"])
    assert _submit(svc, pub, base_version=2)["design_system_ref"] is None


def test_an_inherited_design_system_that_is_gone_refuses_the_publish_atomically(svc, store):
    from src.artifacts.service import RefChange

    a = _named_design_system(svc, "brand-a")
    pub = _create(svc, design_system_ref=f"{a}@1")
    svc.design_systems.delete(a)
    blobs = dict(store.objects)
    with pytest.raises(ArtifactError) as exc:
        _submit(svc, pub)
    assert exc.value.code == "design_system_unavailable" and exc.value.status == 409
    assert store.objects == blobs
    assert [v["number"] for v in svc.repo.list_versions(pub["id"], states=("live", "reserved"))] == [1]
    assert _submit(svc, pub, design_system_ref=RefChange("clear"))["design_system_ref"] is None


def test_an_unresolved_inherited_design_system_refuses_the_publish(svc, pg_engine):
    import sqlalchemy as sa

    a = _named_design_system(svc, "brand-a")
    pub = _create(svc, design_system_ref=f"{a}@1")
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_versions SET design_system_ref = 'brand-a@1', design_system_ref_state = 'unresolved' "
                "WHERE artifact_id = :id"
            ),
            {"id": pub["id"]},
        )
    with pytest.raises(ArtifactError) as exc:
        _submit(svc, pub)
    assert exc.value.code == "design_system_unavailable"
    assert _submit(svc, pub, design_system_ref=f"{a}@1")["design_system_ref"] == f"{a}@1"


def test_the_artifacts_design_system_ref_follows_the_served_head(svc):
    a = _named_design_system(svc, "brand-a")
    b = _named_design_system(svc, "brand-b")
    c = _named_design_system(svc, "brand-c")
    pub = _create(svc, design_system_ref=f"{a}@1")
    _submit(svc, pub, design_system_ref=f"{b}@1")
    assert svc.repo.get(pub["id"])["design_system_ref"] == f"{b}@1"
    svc.set_head(actor=U1, artifact_id=pub["id"], mode="pinned", number=1)
    assert svc.repo.get(pub["id"])["design_system_ref"] == f"{a}@1"
    _submit(svc, pub, base_version=2, design_system_ref=f"{c}@1")
    assert svc.repo.get(pub["id"])["head_version"] == 1
    assert svc.repo.get(pub["id"])["design_system_ref"] == f"{a}@1"
    svc.set_head(actor=U1, artifact_id=pub["id"], mode="latest")
    assert svc.repo.get(pub["id"])["design_system_ref"] == f"{c}@1"
    svc.delete_live_version(actor=U1, artifact_id=pub["id"], number=2)
    assert svc.repo.get(pub["id"])["design_system_ref"] == f"{c}@1"


def _during_upload_of(store, monkeypatch, version: int, action):
    original = store.put_bytes
    fired = {"done": False}

    def put_bytes(key, data, md5):
        if not fired["done"] and f"/v{version}/" in key:
            fired["done"] = True
            action()
        return original(key, data, md5)

    monkeypatch.setattr(store, "put_bytes", put_bytes)
    return fired


def test_a_late_finalize_through_the_service_never_relabels_the_head(svc, store, monkeypatch):
    a = _named_design_system(svc, "brand-a")
    b = _named_design_system(svc, "brand-b")
    pub = _create(svc)
    fired = _during_upload_of(
        store, monkeypatch, 2, lambda: _submit(svc, pub, design_system_ref=f"{b}@1", content={"html": "<p>v3</p>"})
    )
    late = _submit(svc, pub, design_system_ref=f"{a}@1")
    assert fired["done"] and late["number"] == 2
    artifact = svc.repo.get(pub["id"])
    assert artifact["head_version"] == 3
    assert artifact["design_system_ref"] == f"{b}@1"


def test_a_design_system_deleted_during_the_upload_refuses_the_publish(svc, store, monkeypatch):
    a = _named_design_system(svc, "brand-a")
    pub = _create(svc, design_system_ref=f"{a}@1")
    _during_upload_of(store, monkeypatch, 2, lambda: svc.design_systems.delete(a))
    with pytest.raises(ArtifactError) as exc:
        _submit(svc, pub)
    assert exc.value.code == "design_system_unavailable"
    assert [v["number"] for v in svc.repo.list_versions(pub["id"], states=("live", "reserved"))] == [1]
    assert not [key for key in store.objects if "/v2/" in key]
    assert svc.repo.get(pub["id"])["head_version"] == 1


def test_overlapping_publishes_each_inherit_their_own_base(svc, store, monkeypatch):
    a = _named_design_system(svc, "brand-a")
    b = _named_design_system(svc, "brand-b")
    pub = _create(svc, design_system_ref=f"{a}@1")
    _submit(svc, pub, design_system_ref=f"{b}@1")
    inner: dict = {}
    _during_upload_of(store, monkeypatch, 3, lambda: inner.update(_submit(svc, pub, base_version=2)))
    outer = _submit(svc, pub, base_version=1)
    assert outer["number"] == 3 and outer["design_system_ref"] == f"{a}@1"
    assert inner["number"] == 4 and inner["design_system_ref"] == f"{b}@1"


def test_reader_urls_cover_the_five_reader_entry_points(svc):
    pub = _create(svc)
    base = f"https://{HOST}/p/{pub['share_id']}"
    from src.artifacts.service import share_url_for

    urls = svc.reader_urls(pub)
    assert urls.pop("share_url") == share_url_for(pub, svc.config)
    assert urls == {
        "url": base,
        "raw_url": f"{base}/raw",
        "meta_url": f"{base}/meta",
        "versions_url": f"{base}/versions",
        "review_url": f"{base}/review",
    }


def test_reader_urls_are_empty_rather_than_broken_without_a_host(make_svc):
    svc = make_svc(config=_config(host=""))
    pub = _create(svc)
    assert svc.reader_urls(pub) == {}
    assert "url" not in pub


def test_usage_reports_owners_the_instance_and_the_bucket(svc):
    pub = _create(svc, content={"markdown": "# Hello\n"})
    _submit(svc, pub)
    report = svc.usage()
    assert report["instance"]["artifacts"] == 1 and report["instance"]["versions"] == 2
    assert report["instance"]["bytes"] > 0
    assert report["owners"][0]["owner_user_id"] == "u1"
    assert "bucket" in report


# -- secrets -------------------------------------------------------------


def test_password_hashes_are_argon2_and_verify_constant_time():
    from src.artifacts.secrets import hash_secret, verify_secret

    hashed = hash_secret("hunter2")
    assert hashed.startswith("$argon2") and hashed != hash_secret("hunter2")
    assert verify_secret(hashed, "hunter2")
    assert not verify_secret(hashed, "hunter3")
    assert not verify_secret("not-a-hash", "hunter2")
    assert not verify_secret("", "hunter2")


def test_the_viewer_cookie_is_bound_to_its_host_and_type():
    from app.auth.jwt import create_access_token
    from src.artifacts.secrets import mint_viewer_cookie, read_viewer_cookie

    token = mint_viewer_cookie("u1", HOST)
    assert read_viewer_cookie(token, HOST) == "u1"
    assert read_viewer_cookie(token, "elsewhere.example.com") is None
    assert read_viewer_cookie("garbage", HOST) is None
    assert read_viewer_cookie("", HOST) is None
    # a main-origin session cookie is not a viewer cookie
    assert read_viewer_cookie(create_access_token("u1", "a@example.com"), HOST) is None


def test_an_expired_viewer_cookie_reads_as_nothing():
    from src.artifacts.secrets import mint_viewer_cookie, read_viewer_cookie

    assert read_viewer_cookie(mint_viewer_cookie("u1", HOST, ttl_s=-10), HOST) is None


def test_the_unlock_cookie_dies_with_its_epoch_and_its_share_id():
    from src.artifacts.secrets import mint_unlock_cookie, read_unlock_cookie

    token = mint_unlock_cookie("share-a", 3)
    assert read_unlock_cookie(token, "share-a", 3)
    assert not read_unlock_cookie(token, "share-a", 4)
    assert not read_unlock_cookie(token, "share-b", 3)
    assert not read_unlock_cookie("garbage", "share-a", 3)


def test_a_handoff_code_is_stored_only_as_a_derived_key():
    from src.artifacts.secrets import handoff_key, new_handoff_code, nonce_hash

    code = new_handoff_code()
    assert len(code) >= 40 and new_handoff_code() != code
    key = handoff_key(code)
    assert code not in key and key.startswith("artifacts:handoff:")
    assert handoff_key(code) == key  # deterministic, so a redemption can find it
    assert nonce_hash("nonce") == nonce_hash("nonce") != nonce_hash("other")


def test_the_factory_fails_typed_on_a_duckdb_instance():
    """A PG-only feature must fail CLEAN on a frozen DuckDB app-state
    instance — the typed ``RequiresPostgresBackend`` the app-wide handler
    turns into a ``501``, never an unhandled 500 (CLAUDE.md, A3 ratchet)."""
    from src.artifacts.service import service
    from src.repository_errors import RequiresPostgresBackend

    with pytest.raises(RequiresPostgresBackend):
        service()


def test_every_documented_error_code_carries_its_status():
    from src.artifacts.errors import CODE_STATUS

    assert CODE_STATUS["not_found"] == 404
    assert CODE_STATUS["finalized"] == CODE_STATUS["retention_full"] == 409
    assert "stale_head" not in CODE_STATUS
    assert CODE_STATUS["quota_exceeded"] == 429
    assert CODE_STATUS["too_large"] == 413
    assert CODE_STATUS["anchor_not_found"] == CODE_STATUS["design_system_invalid"] == 422
    assert CODE_STATUS["invalid_state"] == 409
    assert CODE_STATUS["external_access_denied"] == 403
    assert CODE_STATUS["password_required"] == 401
    assert CODE_STATUS["password_wrong"] == 403
    body = ArtifactError("storage_failed", 503, "nope", hint="retry").as_dict()
    assert body == {"error": "storage_failed", "message": "nope", "hint": "retry"}


# -- review B-2: deleting a live version needs manage --------------------------


def test_delete_live_version_requires_manage(svc):
    pub = _create(svc)
    _submit(svc, pub)  # v2, live, head moves to 2
    with pytest.raises(ArtifactError) as exc:
        svc.delete_live_version(actor={"id": "u2", "level": "contribute"}, artifact_id=pub["id"], number=1)
    assert exc.value.code == "insufficient_level"
    assert svc.repo.get_version(pub["id"], 1)["state"] == "live"
    svc.delete_live_version(actor=U1, artifact_id=pub["id"], number=1)
    assert svc.repo.get_version(pub["id"], 1) is None


# -- wave 2: the queries a version carries, and who may back them --------


_CATALOG = [{"id": "orders", "query_mode": "local"}, {"id": "web_sessions", "query_mode": "remote"}]
_QUERIES = [{"name": "revenue", "sql": "SELECT 1 AS n FROM orders", "description": "money"}]


class _FakeCatalog:
    def list_all(self):
        return _CATALOG


class _FakeUsers:
    """Service accounts and the groups an admin lets each of them serve."""

    def __init__(self, audiences: dict[str, list[str] | None]) -> None:
        self.audiences = audiences

    def artifact_audience(self, user_id: str):
        return self.audiences.get(user_id)


class _FakeGrants:
    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows

    def list_all(self, resource_type=None, group_id=None):
        return [r for r in self.rows if resource_type in (None, r.get("resource_type"))]


@pytest.fixture
def catalog(monkeypatch):
    monkeypatch.setattr("src.repositories.table_registry_repo", lambda: _FakeCatalog(), raising=False)


def test_a_versions_queries_ride_the_same_two_phases_as_its_content(svc, store, catalog):
    pub = _create(svc, queries=_QUERIES)
    version = svc.repo.get_version(pub["id"], 1)
    assert json.loads(store.objects[version["queries_key"]])["queries"][0]["name"] == "revenue"
    assert len(version["queries_hash"]) == 64

    v2 = svc.submit_version(
        actor=U1,
        artifact_id=pub["id"],
        content={"html": "<p>b</p>"},
        note=None,
        base_version=1,
        title=None,
        design_system_ref=None,
        queries=[{"name": "other", "sql": "SELECT 2 AS n FROM orders"}],
    )
    assert json.loads(store.objects[v2["queries_key"]])["queries"][0]["name"] == "other"
    assert v2["queries_hash"] != version["queries_hash"]


def test_a_version_without_queries_carries_no_queries_object(svc, store, catalog):
    pub = _create(svc)
    version = svc.repo.get_version(pub["id"], 1)
    assert version["queries_key"] is None and version["queries_hash"] is None
    assert not [k for k in store.objects if k.endswith("queries.json")]


def _submit(svc, pub, **over):
    kwargs = {
        "actor": U1,
        "artifact_id": pub["id"],
        "content": {"html": "<p>b</p>"},
        "note": None,
        "base_version": 1,
        "title": None,
        "design_system_ref": None,
        "require_head": False,
    }
    kwargs.update(over)
    return svc.submit_version(**kwargs)


def test_a_version_published_without_queries_keeps_the_base_versions_bundle(svc, store, catalog):
    """Omitting ``queries`` means "unchanged", not "none": the base version's
    ``queries.json`` is carried forward unchanged (re-serialized canonically,
    so a canonical original comes out identical). An Editor fixing a
    typo — or an agent folding in a comment, which cannot even see the
    bundle while ``data_mode`` is ``none`` — never erases the live data."""
    pub = _create(svc, queries=_QUERIES)
    v1 = svc.repo.get_version(pub["id"], 1)
    v2 = _submit(svc, pub)
    assert v2["queries_key"] and v2["queries_key"] != v1["queries_key"]
    assert store.objects[v2["queries_key"]] == store.objects[v1["queries_key"]]
    assert v2["queries_hash"] == v1["queries_hash"]
    assert json.loads(store.objects[v2["queries_key"]])["queries"][0]["name"] == "revenue"


def test_the_carry_forward_does_not_depend_on_the_data_mode(svc, store, catalog):
    pub = _create(svc, queries=_QUERIES)
    svc.repo.set_data_settings(pub["id"], data_mode="none")
    v2 = _submit(svc, pub)
    assert json.loads(store.objects[v2["queries_key"]])["queries"][0]["name"] == "revenue"


def test_an_explicit_empty_bundle_still_removes_the_queries(svc, store, catalog):
    """`[]` is the removal: no `queries.json` object for the new version."""
    pub = _create(svc, queries=_QUERIES)
    v2 = _submit(svc, pub, queries=[])
    assert v2["queries_key"] is None
    assert len([k for k in store.objects if k.endswith("queries.json")]) == 1  # v1's only


def test_a_sent_bundle_replaces_the_base_versions(svc, store, catalog):
    pub = _create(svc, queries=_QUERIES)
    v2 = _submit(svc, pub, queries=[{"name": "other", "sql": "SELECT 2 AS n FROM orders"}])
    assert [q["name"] for q in json.loads(store.objects[v2["queries_key"]])["queries"]] == ["other"]


def test_a_base_version_without_queries_carries_none_forward(svc, store, catalog):
    pub = _create(svc)
    v2 = _submit(svc, pub)
    assert v2["queries_key"] is None and v2["queries_hash"] is None
    assert not [k for k in store.objects if k.endswith("queries.json")]


def test_a_base_bundle_the_store_cannot_return_refuses_the_publish(svc, store, catalog):
    """A key with no bytes behind it is a failed read, not "no bundle":
    publishing would erase the queries for good, so the submit is refused
    with a retryable 503 and nothing is written."""
    pub = _create(svc, queries=_QUERIES)
    v1 = svc.repo.get_version(pub["id"], 1)
    del store.objects[v1["queries_key"]]
    with pytest.raises(ArtifactError) as exc:
        _submit(svc, pub)
    assert exc.value.code == "queries_unavailable" and exc.value.status == 503
    assert svc.repo.get_version(pub["id"], 2) is None


def test_a_store_that_raises_on_the_base_bundle_refuses_the_publish(svc, store, catalog, monkeypatch):
    """A store outage is not an absence either: typed 503, nothing written."""
    pub = _create(svc, queries=_QUERIES)

    def _boom(key):
        raise RuntimeError("object store down")

    monkeypatch.setattr(store, "get_bytes", _boom)
    with pytest.raises(ArtifactError) as exc:
        _submit(svc, pub)
    assert exc.value.code == "queries_unavailable" and exc.value.status == 503
    monkeypatch.undo()
    assert svc.repo.get_version(pub["id"], 2) is None


def test_an_unparseable_base_bundle_is_invalid_queries_not_silently_dropped(svc, store, catalog):
    pub = _create(svc, queries=_QUERIES)
    v1 = svc.repo.get_version(pub["id"], 1)
    store.objects[v1["queries_key"]] = b"{not json"
    with pytest.raises(ArtifactError) as exc:
        _submit(svc, pub)
    assert exc.value.code == "invalid_queries" and exc.value.status == 422
    assert svc.repo.get_version(pub["id"], 2) is None
    # A bundle sent with the version replaces the broken one and publishes.
    v2 = _submit(svc, pub, queries=[{"name": "other", "sql": "SELECT 2 AS n FROM orders"}])
    assert v2["number"] == 2


@pytest.mark.parametrize("stored", [b"null", b"[]", b"{}", b'{"schema": 1, "queries": []}'])
def test_a_base_bundle_that_parses_to_nothing_is_invalid_queries_not_no_bundle(svc, store, catalog, stored):
    """A base row WITH a `queries_key` inherits a NON-EMPTY manifest. Bytes
    that decode to `null`, an empty list or an empty document are not "no
    bundle" — a version was recorded as carrying queries — so the publish is
    refused (422) rather than quietly published without them."""
    pub = _create(svc, queries=_QUERIES)
    v1 = svc.repo.get_version(pub["id"], 1)
    store.objects[v1["queries_key"]] = stored
    with pytest.raises(ArtifactError) as exc:
        _submit(svc, pub)
    assert exc.value.code == "invalid_queries" and exc.value.status == 422
    assert svc.repo.get_version(pub["id"], 2) is None


def test_every_coded_error_is_in_the_code_status_catalog():
    """`CODE_STATUS` is what the CLI and MCP map a code back to a status
    with; a `_Coded` subclass missing from it answers with the wrong
    status over those boundaries."""
    from src.artifacts import errors

    def subclasses(cls):
        for sub in cls.__subclasses__():
            yield sub
            yield from subclasses(sub)

    coded = {cls for cls in subclasses(errors._Coded) if cls.__module__ == errors.__name__}
    assert coded, "no _Coded subclasses found"
    for cls in coded:
        assert errors.CODE_STATUS.get(cls.CODE) == cls.STATUS, f"{cls.__name__} ({cls.CODE}) is not in CODE_STATUS"
    assert errors.CODE_STATUS["queries_unavailable"] == 503


def test_the_base_row_is_read_once_so_a_deletion_in_between_cannot_drop_the_bundle(svc, store, catalog, monkeypatch):
    """The row that passed `base_version` validation is the row whose bundle
    is inherited. Read twice, a non-head base deleted between the reads
    came back as "missing" and was taken for "no bundle" — the queries were
    lost. Here v1 is deleted the moment it is first read: the submit still
    carries v1's queries, and never reads the row again."""
    pub = _create(svc, queries=_QUERIES)
    _submit(svc, pub, queries=[{"name": "other", "sql": "SELECT 2 AS n FROM orders"}])  # v2 is the head
    real = svc.repo.get_version
    reads: list[int] = []

    def read_then_delete(artifact_id, number):
        row = real(artifact_id, number)
        if number == 1:
            reads.append(number)
            svc._delete_version_rows(artifact_id, 1, recompute_head=False)
        return row

    monkeypatch.setattr(svc.repo, "get_version", read_then_delete)
    v3 = _submit(svc, pub, base_version=1)
    monkeypatch.undo()
    assert reads == [1]
    assert json.loads(store.objects[v3["queries_key"]])["queries"][0]["name"] == "revenue"


def test_require_head_refuses_a_base_that_is_no_longer_the_latest(svc, store, catalog):
    """Opt-in for a flow that must not publish over someone else's edit (an
    agent folding in a comment while another Editor publishes): with
    `require_head`, a base that is no longer the latest version is a typed
    409 naming the current head, and nothing is written."""
    pub = _create(svc)
    _submit(svc, pub)  # v2 by another Editor, after the agent read v1
    with pytest.raises(ArtifactError) as exc:
        _submit(svc, pub, base_version=1, require_head=True)
    assert exc.value.code == "base_not_head" and exc.value.status == 409
    assert exc.value.as_dict()["head_version"] == 2
    assert svc.repo.get_version(pub["id"], 3) is None


def test_require_head_publishes_when_the_base_is_the_latest(svc, store, catalog):
    pub = _create(svc)
    _submit(svc, pub)
    v3 = _submit(svc, pub, base_version=2, require_head=True)
    assert v3["number"] == 3 and v3["state"] == "live"


def test_require_head_means_the_latest_version_not_the_pinned_one(svc, store, catalog):
    """A pinned head is what the link SHOWS; what an edit must not overwrite
    is the latest published version."""
    pub = _create(svc)
    _submit(svc, pub)
    svc.set_head(actor=U1, artifact_id=pub["id"], mode="pinned", number=1)
    v3 = _submit(svc, pub, base_version=2, require_head=True)
    assert v3["number"] == 3
    with pytest.raises(ArtifactError) as exc:
        _submit(svc, pub, base_version=1, require_head=True)
    assert exc.value.code == "base_not_head" and exc.value.as_dict()["head_version"] == 3


def test_a_stale_base_is_refused_by_default_and_publishes_only_on_an_explicit_override(svc, store, catalog):
    pub = _create(svc)
    _submit(svc, pub)
    with pytest.raises(ArtifactError) as exc:
        svc.submit_version(
            actor=U1,
            artifact_id=pub["id"],
            content={"html": "<p>c</p>"},
            note=None,
            base_version=1,
            title=None,
            design_system_ref=None,
        )
    assert exc.value.code == "base_not_head" and exc.value.as_dict()["head_version"] == 2
    assert _submit(svc, pub, base_version=1, require_head=False)["number"] == 3


def test_the_carry_forward_follows_the_base_version_not_the_latest(svc, store, catalog):
    """``base_version`` is what the edit was built against; its bundle is the
    one that is "unchanged"."""
    pub = _create(svc, queries=_QUERIES)
    _submit(svc, pub, queries=[{"name": "other", "sql": "SELECT 2 AS n FROM orders"}])
    v3 = _submit(svc, pub, base_version=1)
    assert json.loads(store.objects[v3["queries_key"]])["queries"][0]["name"] == "revenue"


def test_invalid_queries_leave_no_artifact_behind(svc, catalog):
    with pytest.raises(ArtifactError) as exc:
        _create(svc, queries=[{"name": "Bad Name", "sql": "SELECT 1"}])
    assert exc.value.code == "invalid_queries"
    assert svc.repo.list_all() == []


def test_a_remote_table_is_refused_until_the_artifact_allows_it(svc, catalog):
    remote = [{"name": "sessions", "sql": "SELECT * FROM web_sessions"}]
    with pytest.raises(ArtifactError) as exc:
        _create(svc, queries=remote)
    assert exc.value.code == "invalid_queries"

    pub = _create(svc)
    svc.repo.set_data_settings(pub["id"], remote_allowed=True)
    version = svc.submit_version(
        actor=U1,
        artifact_id=pub["id"],
        content={"html": "<p>b</p>"},
        note=None,
        base_version=1,
        title=None,
        design_system_ref=None,
        queries=remote,
    )
    assert version["queries_key"]


@pytest.fixture
def owner_in_sales_and_finance(monkeypatch):
    """The owner is audience too (``src.artifacts.audience.owner_covered``):
    put ``u1`` in both groups the accounts below may serve, so these tests
    exercise the SHARING side of the rule."""
    monkeypatch.setattr("src.artifacts.audience._member_group_ids", lambda uid: {"Sales", "Finance"})
    monkeypatch.setattr("src.artifacts.audience._is_admin", lambda groups: False)


def test_shared_data_needs_an_account_whose_audience_covers_the_sharing(
    svc, catalog, monkeypatch, owner_in_sales_and_finance
):
    # Instance-scoped on purpose: a public link reaches Everyone, which no
    # account below may serve (see the next test).
    pub = _create(svc, queries=_QUERIES, visibility="instance", instance_audience="shared")
    monkeypatch.setattr(
        "src.repositories.resource_grants_repo",
        lambda: _FakeGrants([{"resource_type": "artifact", "resource_id": pub["id"], "group_id": "Finance"}]),
        raising=False,
    )
    monkeypatch.setattr(
        "src.repositories.users_repo",
        lambda: _FakeUsers({"svc_sales": ["Sales"], "svc_all": ["Sales", "Finance"], "plain": None}),
        raising=False,
    )

    for identity in ("svc_sales", "plain"):
        with pytest.raises(ArtifactError) as exc:
            svc.set_data_settings(actor=U1, artifact_id=pub["id"], data_mode="shared", data_identity_user_id=identity)
        assert exc.value.code == "audience_exceeded"
        assert exc.value.status == 409
    assert svc.data_settings(pub["id"])["data_mode"] == "none"

    settings = svc.set_data_settings(
        actor=U1, artifact_id=pub["id"], data_mode="shared", data_identity_user_id="svc_all"
    )
    assert settings["data_mode"] == "shared" and settings["data_identity_user_id"] == "svc_all"


def test_shared_data_needs_an_account_that_can_read_the_queried_tables(
    make_svc, catalog, monkeypatch, owner_in_sales_and_finance
):
    svc = make_svc(unreadable=["orders"])
    pub = _create(svc, queries=_QUERIES, visibility="instance", instance_audience="shared")
    monkeypatch.setattr("src.repositories.resource_grants_repo", lambda: _FakeGrants([]), raising=False)
    monkeypatch.setattr("src.repositories.users_repo", lambda: _FakeUsers({"svc_sales": ["Sales"]}), raising=False)
    with pytest.raises(ArtifactError) as exc:
        svc.set_data_settings(actor=U1, artifact_id=pub["id"], data_mode="shared", data_identity_user_id="svc_sales")
    assert exc.value.code == "identity_cannot_read" and exc.value.status == 409
    assert exc.value.extra["tables"] == ["orders"]
    assert svc.data_settings(pub["id"])["data_mode"] == "none"


def test_a_public_or_instance_wide_artifact_counts_as_shared_with_everyone(
    svc, catalog, monkeypatch, owner_in_sales_and_finance
):
    pub = _create(svc, queries=_QUERIES)  # public + everyone
    monkeypatch.setattr("src.repositories.resource_grants_repo", lambda: _FakeGrants([]), raising=False)
    monkeypatch.setattr(
        "src.repositories.users_repo",
        lambda: _FakeUsers({"svc_sales": ["Sales"], "svc_everyone": ["Everyone-id"]}),
        raising=False,
    )
    monkeypatch.setattr("src.artifacts.audience.everyone_group_id", lambda: "Everyone-id")
    with pytest.raises(ArtifactError) as exc:
        svc.set_data_settings(actor=U1, artifact_id=pub["id"], data_mode="shared", data_identity_user_id="svc_sales")
    assert exc.value.code == "audience_exceeded"
    svc.set_data_settings(actor=U1, artifact_id=pub["id"], data_mode="shared", data_identity_user_id="svc_everyone")

    narrow = _create(svc, queries=_QUERIES, visibility="instance", instance_audience="shared")
    svc.set_data_settings(actor=U1, artifact_id=narrow["id"], data_mode="shared", data_identity_user_id="svc_sales")
    generation = svc.data_settings(narrow["id"])["share_generation"]
    for widen in (
        lambda: svc.update_settings(actor=U1, artifact_id=narrow["id"], instance_audience="everyone"),
        lambda: svc.set_visibility(actor=U1, artifact_id=narrow["id"], visibility="public"),
    ):
        with pytest.raises(ArtifactError) as exc:
            widen()
        assert exc.value.code == "audience_exceeded" and exc.value.status == 409
    assert svc.data_settings(narrow["id"])["share_generation"] == generation


def test_a_change_of_reach_bumps_the_share_generation(svc):
    pub = _create(svc, visibility="instance", instance_audience="shared")
    before = svc.data_settings(pub["id"])["share_generation"]
    svc.update_settings(actor=U1, artifact_id=pub["id"], instance_audience="everyone")
    middle = svc.data_settings(pub["id"])["share_generation"]
    assert middle > before
    svc.update_settings(actor=U1, artifact_id=pub["id"], title="Same reach")
    assert svc.data_settings(pub["id"])["share_generation"] == middle
    svc.set_visibility(actor=U1, artifact_id=pub["id"], visibility="public")
    assert svc.data_settings(pub["id"])["share_generation"] > middle


def test_trashing_bumps_the_share_generation_so_a_restore_does_not_revive_tokens(svc):
    pub = _create(svc, visibility="instance", instance_audience="shared")
    before = svc.data_settings(pub["id"])["share_generation"]
    svc.trash(actor=U1, artifact_id=pub["id"])
    svc.restore(actor=U1, artifact_id=pub["id"])
    assert svc.data_settings(pub["id"])["share_generation"] > before


def test_a_partial_data_settings_update_keeps_the_backing_account(
    svc, catalog, monkeypatch, owner_in_sales_and_finance
):
    pub = _create(svc, queries=_QUERIES, visibility="instance", instance_audience="shared")
    monkeypatch.setattr(
        "src.repositories.users_repo", lambda: _FakeUsers({"svc_all": ["Sales", "Finance"]}), raising=False
    )
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: True)
    svc.set_data_settings(actor=U1, artifact_id=pub["id"], data_mode="shared", data_identity_user_id="svc_all")
    settings = svc.set_data_settings(actor=U1, artifact_id=pub["id"], data_mode="shared", remote_allowed=True)
    assert settings["data_identity_user_id"] == "svc_all" and settings["remote_allowed"] is True
    # Switching to a mode without an account clears it.
    settings = svc.set_data_settings(actor=U1, artifact_id=pub["id"], data_mode="viewer")
    assert settings["data_identity_user_id"] is None


def test_shared_data_without_a_backing_account_is_refused(svc, catalog):
    pub = _create(svc, queries=_QUERIES)
    with pytest.raises(ArtifactError) as exc:
        svc.set_data_settings(actor=U1, artifact_id=pub["id"], data_mode="shared")
    assert exc.value.code == "invalid_content"


def test_the_viewer_mode_and_the_cadence_floor(svc, catalog, monkeypatch):
    # u1 is an approved live-data author (the rule itself: test_code_review.py).
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: True)
    pub = _create(svc, queries=_QUERIES)
    settings = svc.set_data_settings(
        actor=U1, artifact_id=pub["id"], data_mode="viewer", refresh_min_interval_s=120, remote_allowed=True
    )
    assert settings["data_mode"] == "viewer"
    assert settings["refresh_min_interval_s"] == 120
    assert settings["remote_allowed"] is True

    with pytest.raises(ArtifactError) as exc:
        svc.set_data_settings(actor=U1, artifact_id=pub["id"], refresh_min_interval_s=5)
    assert exc.value.code == "invalid_content"
    assert svc.data_settings(pub["id"])["refresh_min_interval_s"] == 120


_REMOTE_QUERIES = [{"name": "sessions", "sql": "SELECT * FROM web_sessions"}]
_VIEWER_ON = {"data_mode": "viewer", "remote_allowed": True}


def _agent_actor():
    from app.auth.session_principal import AgentPrincipal

    principal = AgentPrincipal(
        session_id="s1",
        agent_id="a1",
        owner_user_id="u2",
        owner_email="b@example.com",
        intersection={},
        caller_user_id="u1",
        caller_email="a@example.com",
    )
    return {"id": "u1", "agent_id": "a1", "principal": principal}


def test_create_allows_remote_tables_and_live_data_in_one_call(svc, store, catalog, monkeypatch):
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: True)
    reviews = []
    monkeypatch.setattr(svc, "_request_code_review", lambda artifact_id, **kw: reviews.append(artifact_id))
    pub = _create(svc, queries=_REMOTE_QUERIES, data_settings=_VIEWER_ON)
    assert pub["head_version"] == 1
    settings = svc.data_settings(pub["id"])
    assert settings["data_mode"] == "viewer" and settings["remote_allowed"] is True
    assert svc.repo.get_version(pub["id"], 1)["queries_key"] in store.objects
    assert reviews == [pub["id"]]


@pytest.mark.parametrize("data_settings", [None, {}, {"data_mode": None, "remote_allowed": None}])
def test_create_without_effective_data_settings_still_refuses_a_remote_table(svc, catalog, data_settings):
    with pytest.raises(ArtifactError) as exc:
        _create(svc, queries=_REMOTE_QUERIES, data_settings=data_settings)
    assert exc.value.code == "invalid_queries"
    assert svc.repo.list_all() == []


def test_create_with_viewer_data_by_an_unapproved_author_leaves_nothing_behind(svc, store, catalog, monkeypatch):
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: False)
    with pytest.raises(ArtifactError) as exc:
        _create(svc, queries=_REMOTE_QUERIES, data_settings=_VIEWER_ON)
    assert exc.value.code == "viewer_data_author_not_approved"
    assert svc.repo.list_all() == []
    assert store.objects == {}


def test_create_shared_data_whose_audience_does_not_cover_a_public_artifact_is_refused(
    svc, store, catalog, monkeypatch, owner_in_sales_and_finance
):
    monkeypatch.setattr("src.repositories.users_repo", lambda: _FakeUsers({"svc_sales": ["Sales"]}), raising=False)
    with pytest.raises(ArtifactError) as exc:
        _create(
            svc,
            queries=_QUERIES,
            visibility="public",
            data_settings={"data_mode": "shared", "data_identity_user_id": "svc_sales"},
        )
    assert exc.value.code == "audience_exceeded"
    assert svc.repo.list_all() == []
    assert store.objects == {}


def test_create_shared_data_whose_account_cannot_read_the_tables_is_refused(
    make_svc, store, catalog, monkeypatch, owner_in_sales_and_finance
):
    svc = make_svc(unreadable=["orders"])
    monkeypatch.setattr("src.repositories.users_repo", lambda: _FakeUsers({"svc_sales": ["Sales"]}), raising=False)
    with pytest.raises(ArtifactError) as exc:
        _create(
            svc,
            queries=_QUERIES,
            visibility="instance",
            instance_audience="shared",
            data_settings={"data_mode": "shared", "data_identity_user_id": "svc_sales"},
        )
    assert exc.value.code == "identity_cannot_read"
    assert svc.repo.list_all() == []
    assert store.objects == {}


def test_create_shared_data_with_a_covering_account_stores_the_backing_account(
    svc, catalog, monkeypatch, owner_in_sales_and_finance
):
    monkeypatch.setattr("src.repositories.users_repo", lambda: _FakeUsers({"svc_sales": ["Sales"]}), raising=False)
    pub = _create(
        svc,
        queries=_QUERIES,
        visibility="instance",
        instance_audience="shared",
        data_settings={"data_mode": "shared", "data_identity_user_id": "svc_sales", "refresh_min_interval_s": 600},
    )
    settings = svc.data_settings(pub["id"])
    assert settings["data_mode"] == "shared" and settings["data_identity_user_id"] == "svc_sales"
    assert settings["refresh_min_interval_s"] == 600


def test_an_agent_creating_viewer_data_is_judged_as_the_human_the_version_is_authored_by(svc, catalog, monkeypatch):
    asked: list[str | None] = []

    def approved(uid):
        asked.append(uid)
        return uid == "u1"

    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", approved)
    monkeypatch.setattr(svc, "_request_code_review", lambda artifact_id, **kw: None)
    pub = _create(svc, actor=_agent_actor(), queries=_REMOTE_QUERIES, data_settings=_VIEWER_ON)
    assert svc.data_settings(pub["id"])["data_mode"] == "viewer"
    assert set(asked) == {"u1"}

    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: False)
    with pytest.raises(ArtifactError) as exc:
        _create(svc, actor=_agent_actor(), queries=_REMOTE_QUERIES, data_settings=_VIEWER_ON)
    assert exc.value.code == "viewer_data_author_not_approved"
    assert len(svc.repo.list_all()) == 1


def test_data_settings_changes_do_not_need_the_head_queries_when_no_identity_check_runs(svc, store, catalog, monkeypatch):
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: True)
    monkeypatch.setattr(svc, "_request_code_review", lambda artifact_id, **kw: None)
    pub = _create(svc, queries=_REMOTE_QUERIES, data_settings=_VIEWER_ON)
    del store.objects[svc.repo.get_version(pub["id"], 1)["queries_key"]]
    svc.set_data_settings(actor=U1, artifact_id=pub["id"], refresh_min_interval_s=600)
    svc.set_data_settings(actor=U1, artifact_id=pub["id"], data_mode="none", remote_allowed=False)
    settings = svc.data_settings(pub["id"])
    assert settings["refresh_min_interval_s"] == 600
    assert settings["data_mode"] == "none" and settings["remote_allowed"] is False


def test_data_settings_default_to_off(svc):
    pub = _create(svc)
    assert svc.data_settings(pub["id"]) == {
        "data_mode": "none",
        "data_identity_user_id": None,
        "refresh_min_interval_s": 3600,
        "remote_allowed": False,
        "public_snapshot_allowed": False,
        "share_generation": 0,
    }


_FETCH_BUNDLE = {
    "schema": 1,
    "fetches": [
        {
            "name": "issues",
            "source": "github",
            "tool": "search_issues",
            "arguments": {"q": "is:open"},
            "rows_path": "items",
            "columns": [{"name": "id", "path": "id", "type": "BIGINT"}],
        }
    ],
    "queries": [{"name": "open_issues", "sql": "SELECT count(*) AS n FROM issues", "over": "fetches"}],
}


@pytest.fixture
def fetches_admitted(monkeypatch):
    from src.artifacts import mcp_fetch_admission

    monkeypatch.setattr(mcp_fetch_admission, "enabled", lambda: True)
    monkeypatch.setattr(
        mcp_fetch_admission,
        "admit_all",
        lambda fetches, **_kw: [mcp_fetch_admission.Admission(fetch.name) for fetch in fetches],
    )


def _a_backend_waits_on_a_lock(engine, deadline_s: float = 10.0) -> bool:
    import time

    waiting = sa.text(
        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
        "AND pid <> pg_backend_pid() AND wait_event_type = 'Lock'"
    )
    deadline = time.monotonic() + deadline_s
    while time.monotonic() < deadline:
        with engine.connect() as conn:
            if conn.execute(waiting).scalar():
                return True
    return False


def _shared_backing(monkeypatch) -> None:
    monkeypatch.setattr(
        "src.repositories.users_repo", lambda: _FakeUsers({"svc_all": ["Sales", "Finance"]}), raising=False
    )


def test_a_bundle_with_fetches_is_refused_while_the_switch_is_off(svc, catalog, monkeypatch):
    monkeypatch.setattr("src.artifacts.mcp_fetch_admission.enabled", lambda: False)
    with pytest.raises(ArtifactError) as exc:
        _create(svc, queries=_FETCH_BUNDLE)
    assert exc.value.code == "fetches_disabled"


def test_fetches_cannot_be_published_while_the_data_mode_is_shared(
    svc, catalog, monkeypatch, owner_in_sales_and_finance, fetches_admitted
):
    pub = _create(svc, queries=_QUERIES, visibility="instance", instance_audience="shared")
    _shared_backing(monkeypatch)
    svc.set_data_settings(actor=U1, artifact_id=pub["id"], data_mode="shared", data_identity_user_id="svc_all")
    with pytest.raises(ArtifactError) as exc:
        _submit(svc, pub, queries=_FETCH_BUNDLE)
    assert (exc.value.code, exc.value.status) == ("fetch_needs_viewer_mode", 409)
    assert [v["number"] for v in svc.repo.list_versions(pub["id"], states=("live",))] == [1]


def test_switching_to_shared_is_refused_while_the_head_declares_fetches(
    svc, catalog, monkeypatch, owner_in_sales_and_finance, fetches_admitted
):
    pub = _create(svc, queries=_FETCH_BUNDLE, visibility="instance", instance_audience="shared")
    _shared_backing(monkeypatch)
    with pytest.raises(ArtifactError) as exc:
        svc.set_data_settings(actor=U1, artifact_id=pub["id"], data_mode="shared", data_identity_user_id="svc_all")
    assert (exc.value.code, exc.value.status) == ("fetch_needs_viewer_mode", 409)
    assert svc.data_settings(pub["id"])["data_mode"] == "none"


def test_a_fetch_argument_change_moves_the_code_review_binding(svc, catalog, fetches_admitted):
    import copy

    from src.artifacts.code_review import binding_for

    pub = _create(svc, queries=_FETCH_BUNDLE)
    changed = copy.deepcopy(_FETCH_BUNDLE)
    changed["fetches"][0]["arguments"]["q"] = "is:closed"
    second = _submit(svc, pub, queries=changed)
    first = svc.repo.get_version(pub["id"], 1)
    assert first["queries_hash"] != second["queries_hash"]
    assert binding_for({**first, "html_sha256": "same"}) != binding_for({**second, "html_sha256": "same"})


def test_an_html_only_update_reruns_the_publish_rules_on_inherited_fetches(svc, catalog, monkeypatch, fetches_admitted):
    from src.artifacts import mcp_fetch_admission

    pub = _create(svc, queries=_FETCH_BUNDLE)
    monkeypatch.setattr(mcp_fetch_admission, "enabled", lambda: False)
    with pytest.raises(ArtifactError) as off:
        _submit(svc, pub)
    assert off.value.code == "fetches_disabled"

    monkeypatch.setattr(mcp_fetch_admission, "enabled", lambda: True)
    monkeypatch.setattr(mcp_fetch_admission, "admit_all", real_admit_all)
    monkeypatch.setattr(mcp_fetch_admission, "allowed_tools", lambda: frozenset())
    monkeypatch.setattr("src.repositories.mcp_sources_repo", lambda: None, raising=False)
    monkeypatch.setattr("src.repositories.tool_registry_repo", lambda: None, raising=False)
    with pytest.raises(ArtifactError) as unlisted:
        _submit(svc, pub)
    assert unlisted.value.code == "fetch_tool_not_allowed"
    assert [v["number"] for v in svc.repo.list_versions(pub["id"])] == [1]


def test_an_html_only_update_rechecks_inherited_fetches_against_the_current_limits(
    svc, catalog, monkeypatch, fetches_admitted
):
    import copy

    from app import instance_config

    paged = copy.deepcopy(_FETCH_BUNDLE)
    paged["fetches"][0]["arguments"]["perPage"] = 50
    paged["fetches"][0]["paging"] = {"page_arg": "page", "per_page_arg": "perPage"}
    paged["fetches"][0]["max_pages"] = 5
    pub = _create(svc, queries=paged)
    real_limits = instance_config.artifacts_limits
    monkeypatch.setattr(instance_config, "artifacts_limits", lambda: {**real_limits(), "max_fetch_pages": 2})
    with pytest.raises(ArtifactError) as exc:
        _submit(svc, pub)
    assert exc.value.code == "invalid_queries" and "at most 2" in exc.value.message


def test_a_publish_racing_a_switch_to_shared_is_refused_and_leaves_nothing_behind(
    svc, store, catalog, monkeypatch, owner_in_sales_and_finance, fetches_admitted
):
    import threading

    pub = _create(svc, queries=_QUERIES, visibility="instance", instance_audience="shared")
    _shared_backing(monkeypatch)
    inside, release = threading.Event(), threading.Event()
    outcomes: dict[str, str] = {}
    real_set = svc.repo.set_data_settings

    def held_set(artifact_id, *, guard=None, **fields):
        def held(conn):
            guard(conn)
            inside.set()
            release.wait(10)

        return real_set(artifact_id, guard=held, **fields)

    monkeypatch.setattr(svc.repo, "set_data_settings", held_set)

    def to_shared() -> None:
        svc.set_data_settings(actor=U1, artifact_id=pub["id"], data_mode="shared", data_identity_user_id="svc_all")
        outcomes["data_settings"] = "ok"

    def publish() -> None:
        try:
            _submit(svc, pub, queries=_FETCH_BUNDLE)
            outcomes["publish"] = "ok"
        except ArtifactError as exc:
            outcomes["publish"] = exc.code

    settings = threading.Thread(target=to_shared)
    settings.start()
    assert inside.wait(10)
    publisher = threading.Thread(target=publish)
    publisher.start()
    assert _a_backend_waits_on_a_lock(svc.repo.engine)
    assert publisher.is_alive()
    release.set()
    settings.join(10)
    publisher.join(10)
    assert outcomes == {"data_settings": "ok", "publish": "fetch_needs_viewer_mode"}
    assert [v["number"] for v in svc.repo.list_versions(pub["id"], states=("live", "reserved"))] == [1]
    assert not [key for key in store.objects if f"/{pub['id']}/v2/" in key]


def test_the_shared_switch_reads_the_head_on_its_own_write_connection(
    svc, catalog, monkeypatch, owner_in_sales_and_finance, fetches_admitted
):
    pub = _create(svc, queries=_QUERIES, visibility="instance", instance_audience="shared")
    _shared_backing(monkeypatch)
    state: dict[str, object] = {"guard_conn": None, "head_reads": []}
    real_set, real_get_version, real_get_version_in = (
        svc.repo.set_data_settings,
        svc.repo.get_version,
        svc.repo.get_version_in,
    )

    def watched_set(artifact_id, *, guard=None, **fields):
        def watched(conn):
            state["guard_conn"] = conn
            try:
                guard(conn)
            finally:
                state["guard_conn"] = None

        return real_set(artifact_id, guard=watched, **fields)

    def no_new_connection(*args, **kwargs):
        assert state["guard_conn"] is None, "the guard opened a new connection for the head"
        return real_get_version(*args, **kwargs)

    def on_conn(conn, *args, **kwargs):
        if state["guard_conn"] is not None:
            state["head_reads"].append(conn is state["guard_conn"])
        return real_get_version_in(conn, *args, **kwargs)

    monkeypatch.setattr(svc.repo, "set_data_settings", watched_set)
    monkeypatch.setattr(svc.repo, "get_version", no_new_connection)
    monkeypatch.setattr(svc.repo, "get_version_in", on_conn)
    svc.set_data_settings(actor=U1, artifact_id=pub["id"], data_mode="shared", data_identity_user_id="svc_all")
    assert state["head_reads"] == [True]
    assert svc.data_settings(pub["id"])["data_mode"] == "shared"


def test_creating_an_artifact_with_fetches_in_shared_mode_is_refused(svc, catalog, fetches_admitted):
    before = {row["id"] for row in svc.repo.list_all()}
    with pytest.raises(ArtifactError) as exc:
        _create(
            svc,
            queries=_FETCH_BUNDLE,
            visibility="instance",
            instance_audience="shared",
            data_settings={"data_mode": "shared", "data_identity_user_id": "svc_all"},
        )
    assert (exc.value.code, exc.value.status) == ("fetch_needs_viewer_mode", 409)
    assert {row["id"] for row in svc.repo.list_all()} == before


def test_a_switch_to_shared_racing_a_publish_with_fetches_sees_the_new_head(
    svc, catalog, monkeypatch, owner_in_sales_and_finance, fetches_admitted
):
    import threading

    pub = _create(svc, queries=_QUERIES, visibility="instance", instance_audience="shared")
    _shared_backing(monkeypatch)
    outcomes: dict[str, str] = {}

    def to_shared() -> None:
        try:
            svc.set_data_settings(
                actor=U1, artifact_id=pub["id"], data_mode="shared", data_identity_user_id="svc_all"
            )
            outcomes["data_settings"] = "ok"
        except ArtifactError as exc:
            outcomes["data_settings"] = exc.code

    settings = threading.Thread(target=to_shared)

    def during_commit(conn, artifact_id, number) -> None:
        settings.start()
        assert _a_backend_waits_on_a_lock(svc.repo.engine)
        assert settings.is_alive()

    _submit(svc, pub, queries=_FETCH_BUNDLE, in_version_txn=during_commit)
    settings.join(10)
    assert outcomes == {"data_settings": "fetch_needs_viewer_mode"}
    assert svc.data_settings(pub["id"])["data_mode"] == "none"


# -- ninth review: every change in a subscribed domain notifies ----------------


@pytest.fixture
def notified(svc, monkeypatch):
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(svc, "notify_changed", lambda pub_id, kind, **_kw: calls.append((pub_id, kind)))
    return calls


def test_set_head_notifies_version(svc, notified):
    pub = _create(svc)
    _submit(svc, pub)
    notified.clear()
    svc.set_head(actor=U1, artifact_id=pub["id"], mode="pinned", number=1)
    assert notified == [(pub["id"], "version")]


def test_delete_live_version_notifies_version(svc, notified):
    pub = _create(svc)
    _submit(svc, pub)
    notified.clear()
    svc.delete_live_version(actor=U1, artifact_id=pub["id"], number=1)
    assert notified == [(pub["id"], "version")]


def test_every_comment_change_notifies_comment(svc, notified):
    pub = _create(svc, content={"html": "<p>Revenue grew 12%</p>"})
    thread = _thread(svc, pub)
    svc.reply(actor=U1, artifact_id=pub["id"], thread_id=thread["id"], body="more")
    svc.set_comment_status(actor=U1, artifact_id=pub["id"], thread_id=thread["id"], status="dismissed")
    svc.delete_thread(actor=U1, artifact_id=pub["id"], thread_id=thread["id"])
    assert notified == [(pub["id"], "comment")] * 4


def test_a_refused_change_does_not_notify(svc, notified):
    pub = _create(svc)
    notified.clear()
    with pytest.raises(ArtifactError):
        svc.delete_live_version(actor=U1, artifact_id=pub["id"], number=1)  # the head
    assert notified == []


@pytest.mark.parametrize("first", ["data_settings", "sharing"])
def test_a_share_and_a_data_settings_change_cannot_both_pass_against_the_old_state(
    svc, catalog, monkeypatch, first, owner_in_sales_and_finance
):
    """Tenth review: enabling ``shared`` data and widening the sharing each
    validate the audience rule against the other's stored state. Racing,
    both used to pass and commit a combination neither accepts -- the account
    covers only Finance, yet the shared artifact would reach Sales. Under the
    per-artifact reach lock the second always sees the first: exactly one
    succeeds, and the stored state stays inside the account's audience."""
    import threading

    from app.api import sharing
    from src.artifacts.audience import audience_covers

    pub = _create(svc, queries=_QUERIES, visibility="instance", instance_audience="shared")
    grants = _FakeGrants([{"resource_type": "artifact", "resource_id": pub["id"], "group_id": "Finance"}])
    monkeypatch.setattr("src.repositories.resource_grants_repo", lambda: grants, raising=False)
    monkeypatch.setattr("src.repositories.users_repo", lambda: _FakeUsers({"svc_fin": ["Finance"]}), raising=False)
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: svc.repo, raising=False)

    inside = threading.Event()  # the first writer is past its check, before its write
    release = threading.Event()
    outcomes: dict[str, str] = {}

    real_set_data_settings = svc.repo.set_data_settings

    def paused_set_data_settings(*args, **kwargs):
        if first == "data_settings":
            inside.set()
            release.wait(5)
        return real_set_data_settings(*args, **kwargs)

    monkeypatch.setattr(svc.repo, "set_data_settings", paused_set_data_settings)

    def enable_shared() -> None:
        try:
            svc.set_data_settings(actor=U1, artifact_id=pub["id"], data_mode="shared", data_identity_user_id="svc_fin")
            outcomes["data_settings"] = "ok"
        except ArtifactError as exc:
            outcomes["data_settings"] = exc.code

    def add_sales() -> None:
        # The artifact branch of PUT /api/sharing, minus auth: the lock,
        # the audience guard against the re-read row, then the grant write.
        try:
            with sharing._artifact_reach_lock("artifact", pub["id"]):
                sharing._guard_artifact_audience(pub["id"], ["Finance", "Sales"])
                if first == "sharing":
                    inside.set()
                    release.wait(5)
                grants.rows.append({"resource_type": "artifact", "resource_id": pub["id"], "group_id": "Sales"})
            outcomes["sharing"] = "ok"
        except sharing.HTTPException as exc:
            outcomes["sharing"] = exc.detail["error"]

    runners = {"data_settings": enable_shared, "sharing": add_sales}
    second = "sharing" if first == "data_settings" else "data_settings"
    t1 = threading.Thread(target=runners[first])
    t1.start()
    assert inside.wait(5)
    t2 = threading.Thread(target=runners[second])
    t2.start()
    t2.join(0.5)  # without the lock the second finishes here, against the old state
    release.set()
    t1.join(5)
    t2.join(5)

    assert outcomes == {first: "ok", second: "audience_exceeded"}
    stored = svc.repo.get(pub["id"])
    assert audience_covers(stored, [r["group_id"] for r in grants.rows])


# -- card ⟺ write parity (#3018, review rounds 5–8) --------------------------
#
# The approval card in chat previews an artifact write from the same dry run
# the write itself runs first. This table pins the two together on the REAL
# write path: for each payload, (a) the card lists refusals exactly when the
# write raises, and (b) every value the card shows is the value the write
# stored. Input-level cases only: what needs the artifact's own state (the
# anchor's presence in the version text, quotas, authority) is the write's
# alone, and the card cannot — and does not claim to — know it.

_EMOJI = "\U0001f600"

_COMMENT_CASES = {
    "document-messy-title": ({"body": "Looks right.", "title": "  Round   1 "}, True),
    "passage-with-context": (
        {"body": "?", "quote": "Revenue grew", "version": 1, "prefix": "", "suffix": " 12%"},
        True,
    ),
    "passage-context-too-long": ({"body": "?", "quote": "Revenue grew", "version": 1, "prefix": "p" * 513}, False),
    "passage-without-version": ({"body": "?", "quote": "Revenue grew"}, False),
    "passage-body-too-long": ({"body": "b" * 10_001, "quote": "Revenue grew", "version": 1}, False),
    "document-over-byte-cap": ({"body": _EMOJI * 70_000}, False),
    "document-nul": ({"body": "a\x00b"}, False),
    "document-blank": ({"body": "   "}, False),
    "document-title-too-long": ({"body": "b", "title": "t" * 201}, False),
}

_VERSION_CASES = {
    "case-variant-keywords-whitespace-summary": (
        {"markdown": "# v2", "summary": "  S  ", "keywords": ["Budget", "budget", " Q3 "]},
        True,
    ),
    "valid-queries": ({"markdown": "# v2", "queries": [{"name": "a", "sql": " SELECT 1 ", "max_rows": 7}]}, True),
    "too-many-queries": (
        {"markdown": "# v2", "queries": [{"name": f"q{i}", "sql": "SELECT 1"} for i in range(51)]},
        False,
    ),
    "disallowed-sql": ({"markdown": "# v2", "queries": [{"name": "f", "sql": "SELECT * FROM read_csv('x')"}]}, False),
    "bad-query-name": ({"markdown": "# v2", "queries": [{"name": "Bad-Name", "sql": "SELECT 1"}]}, False),
    "note-too-long": ({"markdown": "# v2", "note": "n" * 501}, False),
    "summary-too-long": ({"markdown": "# v2", "summary": "s" * 2001}, False),
    "too-many-keywords": ({"markdown": "# v2", "keywords": [f"k{i}" for i in range(21)]}, False),
    "both-bodies": ({"markdown": "# v2", "html": "<p>x</p>"}, False),
    "html-with-source": ({"html": "<p>x</p>", "markdown_source": "# src"}, True),
}


def _card(monkeypatch, svc, pub, tool, args):
    from app.artifacts import access
    from app.chat import approval_preview as ap

    monkeypatch.setattr(access, "resolve_agent_artifact", lambda ref: svc.repo.get(pub["id"]))
    monkeypatch.setattr(access, "effective_level", lambda user, artifact: "manage")
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: _config())
    monkeypatch.setattr("src.artifacts.service.service", lambda: svc)
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: svc.repo)
    monkeypatch.setattr("src.repositories.table_registry_repo", list)
    return ap.build_artifact_preview(f"mcp__agnes__{tool}", {"artifact_id": pub["id"], **args}, {"id": "u1"})


@pytest.mark.parametrize("case", sorted(_COMMENT_CASES), ids=sorted(_COMMENT_CASES))
def test_the_approval_card_agrees_with_the_real_comment_write(svc, monkeypatch, case):
    args, accepted = _COMMENT_CASES[case]
    pub = _create(svc, content={"html": "<p>Revenue grew 12% in Q3</p>"})
    card = _card(monkeypatch, svc, pub, "artifact_comment", args)

    selector = (
        {"exact": args["quote"], "prefix": args.get("prefix", ""), "suffix": args.get("suffix", "")}
        if "quote" in args
        else None
    )
    write = {
        "actor": U1,
        "artifact_id": pub["id"],
        "body": args["body"],
        "selector": selector,
        "version_number": args.get("version"),
        "title": args.get("title"),
    }
    if not accepted:
        assert card["refusals"], f"{case}: the write refuses but the card shows nothing"
        with pytest.raises(ArtifactError):
            svc.create_comment(**write)
        return
    assert card["refusals"] == [], f"{case}: the card refuses what the write accepts"
    thread = svc.create_comment(**write)
    stored = svc.get_comment(actor=U1, artifact_id=pub["id"], thread_id=thread["id"])
    assert card["body"] == stored["body"]
    assert card["title"] == stored.get("title")
    stored_selector = stored.get("selector") or {}
    assert card["quote"] == (stored_selector.get("exact") or None)
    assert card["quote_prefix"] == (stored_selector.get("prefix") or None)
    assert card["quote_suffix"] == (stored_selector.get("suffix") or None)


@pytest.mark.parametrize("case", sorted(_VERSION_CASES), ids=sorted(_VERSION_CASES))
def test_the_approval_card_agrees_with_the_real_version_write(svc, monkeypatch, case):
    args, accepted = _VERSION_CASES[case]
    pub = _create(svc)
    card = _card(monkeypatch, svc, pub, "artifact_update", {"base_version": 1, **args})

    content = {k: args[k] for k in ("html", "markdown", "markdown_source") if k in args}
    write = {
        "actor": U1,
        "artifact_id": pub["id"],
        "content": content,
        "note": args.get("note"),
        "base_version": 1,
        "title": None,
        "design_system_ref": None,
        "queries": args.get("queries"),
        "summary": args.get("summary"),
        "keywords": args.get("keywords"),
    }
    if not accepted:
        assert card["refusals"], f"{case}: the write refuses but the card shows nothing"
        with pytest.raises(ArtifactError):
            svc.submit_version(**write)
        return
    assert card["refusals"] == [], f"{case}: the card refuses what the write accepts"
    version = svc.submit_version(**write)
    stored = svc.repo.get_version(pub["id"], version["number"])
    assert card["summary"] == stored.get("summary")
    assert card["keywords"] == (stored.get("keywords") or [])
    stored_queries = (svc._stored_queries(stored) or {}).get("queries") if stored.get("queries_key") else None
    shown = [
        {"name": q["name"], "sql": q["sql"], "description": q["description"], "max_rows": q["max_rows"]}
        for q in (card["live_data"] or {}).get("queries", [])
    ]
    assert shown == (stored_queries or [])
    if "markdown_source" in args:
        assert card["markdown_source"] == svc._source_markdown(stored)


def test_the_approval_card_agrees_with_the_real_write_on_require_head_and_the_inherited_bundle(svc, monkeypatch):
    """#3020 folded into the parity rule: a stale base under `require_head`
    is refused on the card exactly as by the write, and a version submitted
    without `queries` shows — and stores — the base version's bundle."""
    pub = _create(svc, content={"html": "<p>a</p>"}, queries=[{"name": "a", "sql": "SELECT 1", "max_rows": 7}])
    _submit(svc, pub, content={"html": "<p>b</p>"})  # v2: the head moves past v1
    stale = _card(
        monkeypatch, svc, pub, "artifact_update", {"base_version": 1, "markdown": "# x", "require_head": True}
    )
    assert stale["refusals"] == ["base_version v1 is no longer the latest: v2 was published meanwhile"]
    with pytest.raises(ArtifactError) as exc:
        _submit(svc, pub, content={"markdown": "# x"}, base_version=1, require_head=True)
    assert exc.value.code == "base_not_head"

    carried = _card(
        monkeypatch, svc, pub, "artifact_update", {"base_version": 2, "markdown": "# y", "require_head": True}
    )
    assert carried["refusals"] == []
    assert carried["live_data"]["inherited_from"] == 2
    assert [q["name"] for q in carried["live_data"]["queries"]] == ["a"]
    version = _submit(svc, pub, content={"markdown": "# y"}, base_version=2, require_head=True)
    stored = svc.repo.get_version(pub["id"], version["number"])
    stored_queries = (svc._stored_queries(stored) or {}).get("queries")
    shown = [
        {"name": q["name"], "sql": q["sql"], "description": q["description"], "max_rows": q["max_rows"]}
        for q in carried["live_data"]["queries"]
    ]
    assert shown == stored_queries == [{"name": "a", "sql": "SELECT 1", "description": None, "max_rows": 7}]


def test_the_approval_card_derives_nothing_the_write_does_not(svc, monkeypatch):
    """Every DERIVED statement on the card comes from the function the write
    uses (review round 9): the rename verdict from the write's `title.strip()`
    rule and the builder's `_clean`, the sizes from the builder's output as
    `_write_version` stores them, `require_head` from the service's own
    newest-live-or-reserved number (a deleted newest version does not
    count), and a carried-forward bundle's diff by name."""
    pub = _create(
        svc, title="Report", content={"markdown": "# one"}, queries=[{"name": "revenue", "sql": "SELECT 2024"}]
    )

    # A title that only has surrounding whitespace renames nothing; the
    # version stores the builder's cleaned title.
    card = _card(
        monkeypatch, svc, pub, "artifact_update", {"base_version": 1, "markdown": "# two", "title": "  Report  "}
    )
    assert card["title"] == "Report" and card["title_changed"] is False
    v2 = _submit(svc, pub, content={"markdown": "# two"}, title="  Report  ")
    assert svc.repo.get(pub["id"])["title"] == "Report"
    stored = svc.repo.get_version(pub["id"], v2["number"])
    assert stored["title"] == "Report"
    # Sizes: exactly the bytes the write recorded.
    assert card["change"]["new_html_bytes"] == stored["html_bytes"]
    assert card["change"]["new_source_bytes"] == stored["source_bytes"]
    first = svc.repo.get_version(pub["id"], 1)
    assert card["change"]["base_html_bytes"] == first["html_bytes"]
    assert card["change"]["base_source_bytes"] == first["source_bytes"]

    # A collapsed-whitespace title IS a rename (strip keeps inner spaces).
    card = _card(
        monkeypatch, svc, pub, "artifact_update", {"base_version": 2, "markdown": "# three", "title": "Report   Q3"}
    )
    assert card["title"] == "Report Q3" and card["title_changed"] is True
    v3 = _submit(svc, pub, content={"markdown": "# three"}, base_version=2, title="Report   Q3")
    assert svc.repo.get(pub["id"])["title"] == "Report   Q3"
    assert svc.repo.get_version(pub["id"], v3["number"])["title"] == "Report Q3"

    # A carried-forward bundle from an OLDER base that differs from the
    # head's: v4 from base 1 with new SQL, then v5 from base 3 (queries
    # omitted) carries v3's — which the card compares with the head by name.
    _submit(
        svc,
        pub,
        content={"markdown": "# four"},
        base_version=3,
        queries=[{"name": "revenue", "sql": "SELECT 2026"}, {"name": "new_q", "sql": "SELECT 1"}],
    )
    card = _card(
        monkeypatch, svc, pub, "artifact_update", {"base_version": 3, "markdown": "# five", "require_head": False}
    )
    assert card["live_data"]["inherited_from"] == 3
    assert card["live_data"]["removed"] == ["new_q"]
    assert card["live_data"]["changed"] == [{"name": "revenue", "sql": True, "description": False, "max_rows": None}]
    v5 = _submit(svc, pub, content={"markdown": "# five"}, base_version=3)
    stored_queries = (svc._stored_queries(svc.repo.get_version(pub["id"], v5["number"])) or {}).get("queries")
    assert [q["sql"] for q in stored_queries] == ["SELECT 2024"] == [q["sql"] for q in card["live_data"]["queries"]]

    # The newest version deleted: v5 gone, v4 the newest live row while
    # next_version stays 6 — `require_head` from base 4 is accepted by
    # both, and refused by both from base 3.
    svc.set_head(actor=U1, artifact_id=pub["id"], mode="pinned", number=4)
    svc.delete_live_version(actor=U1, artifact_id=pub["id"], number=5)
    assert svc.repo.get(pub["id"])["next_version"] == 6
    ok = _card(monkeypatch, svc, pub, "artifact_update", {"base_version": 4, "markdown": "# six", "require_head": True})
    assert ok["refusals"] == []
    stale = _card(
        monkeypatch, svc, pub, "artifact_update", {"base_version": 3, "markdown": "# six", "require_head": True}
    )
    assert stale["refusals"] == ["base_version v3 is no longer the latest: v4 was published meanwhile"]
    with pytest.raises(ArtifactError) as exc:
        _submit(svc, pub, content={"markdown": "# six"}, base_version=3, require_head=True)
    assert exc.value.code == "base_not_head"
    _submit(svc, pub, content={"markdown": "# six"}, base_version=4, require_head=True)


@pytest.mark.parametrize(
    ("ref", "accepted"),
    [("", False), ("  ", False), ("nope@1", False), ("valid-ds@7", False), (None, True)],
    ids=["blank", "whitespace", "unknown", "unknown-version", "none"],
)
def test_the_approval_card_agrees_with_the_real_write_on_the_design_system(svc, monkeypatch, ref, accepted):
    """The design-system reference is checked by the write's own rule against
    the same repository, in the shared dry run — refused on the card exactly
    when the write refuses it."""
    pub = _create(svc)
    args = {"base_version": 1, "markdown": "# x"}
    if ref is not None:
        args["design_system"] = ref
    card = _card(monkeypatch, svc, pub, "artifact_update", args)
    if not accepted:
        assert card["refusals"], f"{ref!r}: the write refuses but the card shows nothing"
        with pytest.raises(ArtifactError) as exc:
            _submit(svc, pub, content={"markdown": "# x"}, design_system_ref=ref)
        assert exc.value.code == "design_system_invalid"
        return
    assert card["refusals"] == []
    _submit(svc, pub, content={"markdown": "# x"}, design_system_ref=ref)


def test_the_approval_card_agrees_with_the_real_write_on_a_valid_design_system(svc, monkeypatch):
    ds_repo = svc.design_systems
    ds = ds_repo.create(slug="parity-ds", name="Parity", description=None, owner_user_id="u1")
    with ds_repo._engine.begin() as conn:
        ds_repo.add_version(
            conn,
            ds["id"],
            1,
            bundle_key="ds/parity/v1.zip",
            bundle_sha256="0" * 64,
            bundle_bytes=1,
            author_user_id="u1",
        )
    ref = f"{ds['id']}@1"
    pub = _create(svc)
    card = _card(monkeypatch, svc, pub, "artifact_update", {"base_version": 1, "markdown": "# x", "design_system": ref})
    assert card["refusals"] == [] and card["design_system"] == {
        "change": "replaced",
        "new": ref,
        "base": None,
        "current": None,
        "changed": True,
        "verified": True,
    }
    version = _submit(svc, pub, content={"markdown": "# x"}, design_system_ref=ref)
    assert svc.repo.get_version(pub["id"], version["number"])["design_system_ref"] == ref


# -- Suggested questions (migration 0176, issue #2983) ---------------------


def test_chat_questions_normalise_trim_blank_and_duplicates():
    """Trimmed, blank items dropped (a textarea produces them), duplicates
    dropped case-insensitively with the first spelling kept, order kept."""
    from src.artifacts.service import normalize_chat_questions

    out = normalize_chat_questions(["  What changed? ", "", "   ", "what changed?", "Why?", "Why?"])
    assert out == ["What changed?", "Why?"]


@pytest.mark.parametrize(
    "value",
    [
        "not a list",
        {"q": "x"},
        ["ok", 3],
        ["ok", None],
        ["one\ntwo"],
        ["one\rtwo"],
        ["x" * 201],
        ["q1", "q2", "q3", "q4", "q5", "q6"],
    ],
)
def test_chat_questions_refuse_bad_input(value):
    from src.artifacts.service import normalize_chat_questions

    with pytest.raises(ArtifactError) as exc:
        normalize_chat_questions(value)
    assert exc.value.code == "invalid_chat_questions" and exc.value.status == 422


@pytest.mark.parametrize("sep", ["\n", "\r", "\r\n", "\x0b", "\x0c", "\x85", "\u2028", "\u2029"])
def test_chat_questions_refuse_every_line_separator(sep):
    """Review round: a chip is ONE line — not only \\n and \\r, but every
    separator `str.splitlines` knows (U+2028/2029, NEL, VT, FF)."""
    from src.artifacts.service import normalize_chat_questions

    with pytest.raises(ArtifactError) as exc:
        normalize_chat_questions([f"one{sep}two"])
    assert exc.value.code == "invalid_chat_questions"


@pytest.mark.parametrize("sep", ["\n", "\r", "\r\n", "\x0b", "\x0c", "\x85", "\u2028", "\u2029"])
@pytest.mark.parametrize("shape", ["{sep}Why?", "Why?{sep}", "{sep}Why?{sep}"])
def test_chat_questions_refuse_a_leading_or_trailing_line_separator(sep, shape):
    """Review round: the check ran on the TRIMMED item, so ``"Why?\\n"`` was
    accepted (``str.strip`` eats the separator). The original string is what
    must be one line."""
    from src.artifacts.service import normalize_chat_questions

    with pytest.raises(ArtifactError) as exc:
        normalize_chat_questions([shape.format(sep=sep)])
    assert exc.value.code == "invalid_chat_questions"


@pytest.mark.parametrize("sep", ["\n", "\r\n", "\u2028"])
def test_chat_questions_blank_only_items_are_still_dropped_whatever_the_separator(sep):
    from src.artifacts.service import normalize_chat_questions

    assert normalize_chat_questions([sep, f" {sep} ", "Why?"]) == ["Why?"]


def test_chat_questions_are_refused_while_the_instance_switch_is_off(svc, monkeypatch):
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: False)
    pub = _create(svc)
    with pytest.raises(ArtifactError) as exc:
        svc.update_settings(actor=U1, artifact_id=pub["id"], chat_suggested_questions=["Why?"])
    assert exc.value.code == "artifact_chat_disabled" and exc.value.status == 409
    assert svc.repo.get(pub["id"])["chat_suggested_questions"] is None


def test_chat_questions_can_be_cleared_while_the_instance_switch_is_off(svc, monkeypatch):
    """Review round: with the switch off an Editor could neither see nor
    clear a list written earlier. Clearing (``[]`` / ``None``) is allowed
    while off; setting a non-empty list still is not."""
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: True)
    pub = _create(svc)
    svc.update_settings(actor=U2_EDITOR, artifact_id=pub["id"], chat_suggested_questions=["Why?"])
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: False)
    with pytest.raises(ArtifactError) as exc:
        svc.update_settings(actor=U2_EDITOR, artifact_id=pub["id"], chat_suggested_questions=["Again?"])
    assert exc.value.code == "artifact_chat_disabled"
    out = svc.update_settings(actor=U2_EDITOR, artifact_id=pub["id"], chat_suggested_questions=[])
    assert out["chat_suggested_questions"] == [] and svc.repo.get(pub["id"])["chat_suggested_questions"] is None
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: True)
    svc.update_settings(actor=U2_EDITOR, artifact_id=pub["id"], chat_suggested_questions=["Why?"])
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: False)
    out = svc.update_settings(actor=U2_EDITOR, artifact_id=pub["id"], chat_suggested_questions=None)
    assert out["chat_suggested_questions"] == [] and svc.repo.get(pub["id"])["chat_suggested_questions"] is None


def test_chat_questions_are_not_offered_while_the_instance_switch_is_off(svc, monkeypatch):
    """Review round: the decorated row (every read, every reader) carries no
    questions while the switch is off — nothing renders chat then — and the
    stored list is untouched, back the moment the switch is on again."""
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: True)
    pub = _create(svc)
    svc.update_settings(actor=U2_EDITOR, artifact_id=pub["id"], chat_suggested_questions=["Why?"])
    assert svc._decorated(svc.repo.get(pub["id"]))["chat_suggested_questions"] == ["Why?"]
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: False)
    assert svc._decorated(svc.repo.get(pub["id"]))["chat_suggested_questions"] == []
    assert svc.repo.get(pub["id"])["chat_suggested_questions"] == ["Why?"]
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: True)
    assert svc._decorated(svc.repo.get(pub["id"]))["chat_suggested_questions"] == ["Why?"]


def test_chat_questions_round_trip_on_postgres(svc, chat_switch_on):
    """An Editor writes the list; it comes back as a list from the repo and as
    a (possibly empty) list on every decorated row; `[]` and `null` clear."""
    pub = _create(svc)
    assert svc._decorated(svc.repo.get(pub["id"]))["chat_suggested_questions"] == []

    out = svc.update_settings(
        actor=U2_EDITOR,
        artifact_id=pub["id"],
        chat_suggested_questions=[" Which region drove the drop? ", "How is churn defined?", ""],
    )
    assert out["chat_suggested_questions"] == ["Which region drove the drop?", "How is churn defined?"]
    stored = svc.repo.get(pub["id"])["chat_suggested_questions"]
    assert stored == ["Which region drove the drop?", "How is churn defined?"]
    assert isinstance(stored, list)

    # Unicode and quotes survive the jsonb round trip untouched.
    svc.update_settings(actor=U1, artifact_id=pub["id"], chat_suggested_questions=['Proč "to" kleslo? <b>'])
    assert svc.repo.get(pub["id"])["chat_suggested_questions"] == ['Proč "to" kleslo? <b>']

    out = svc.update_settings(actor=U1, artifact_id=pub["id"], chat_suggested_questions=[])
    assert out["chat_suggested_questions"] == [] and svc.repo.get(pub["id"])["chat_suggested_questions"] is None
    svc.update_settings(actor=U1, artifact_id=pub["id"], chat_suggested_questions=["Again?"])
    out = svc.update_settings(actor=U1, artifact_id=pub["id"], chat_suggested_questions=None)
    assert out["chat_suggested_questions"] == [] and svc.repo.get(pub["id"])["chat_suggested_questions"] is None


def test_chat_questions_invalid_write_leaves_the_row_alone(svc, chat_switch_on):
    pub = _create(svc)
    svc.update_settings(actor=U1, artifact_id=pub["id"], chat_suggested_questions=["Kept?"])
    with pytest.raises(ArtifactError) as exc:
        svc.update_settings(actor=U1, artifact_id=pub["id"], chat_suggested_questions=["a\nb"])
    assert exc.value.code == "invalid_chat_questions"
    assert svc.repo.get(pub["id"])["chat_suggested_questions"] == ["Kept?"]


def _starter_refs():
    from src.content_systems import starters
    from src.content_systems.schema import content_kind

    latest = [s for s in starters.latest_versions() if content_kind(s.payload) == "structure"]
    return latest[0], latest[1]


def test_a_content_system_is_pinned_by_ref_and_digest(svc):
    first, _ = _starter_refs()
    pub = _create(svc, content_system_ref=first.ref)
    version = svc.repo.get_version(pub["id"], 1)
    assert version["content_system_ref"] == first.ref
    assert version["content_system_digest"] == first.digest
    assert svc.repo.get(pub["id"])["content_system_ref"] == first.ref


def test_an_unknown_content_system_is_refused(svc):
    for bad in ("agnes/no-such-thing@1", "agnes/data-report", "ds_x@1"):
        with pytest.raises(ArtifactError) as exc:
            _create(svc, content_system_ref=bad)
        assert exc.value.code == "content_system_invalid" and exc.value.status == 422


def test_an_omitted_content_system_is_inherited_and_a_clear_removes_it(svc):
    from src.artifacts.service import RefChange

    first, second = _starter_refs()
    pub = _create(svc, content_system_ref=first.ref)
    assert _submit(svc, pub)["content_system_ref"] == first.ref
    replaced = _submit(svc, pub, base_version=2, content_system_ref=second.ref)
    assert replaced["content_system_ref"] == second.ref
    assert replaced["content_system_digest"] == second.digest
    cleared = _submit(svc, pub, base_version=3, content_system_ref=RefChange("clear"))
    assert cleared["content_system_ref"] is None and cleared["content_system_digest"] is None
    assert svc.repo.get(pub["id"])["content_system_ref"] is None
    assert _submit(svc, pub, base_version=1)["content_system_ref"] == first.ref


def test_an_inherited_content_system_whose_digest_changed_refuses_the_publish(svc, store, pg_engine):
    import sqlalchemy as sa

    from src.artifacts.service import RefChange

    first, _ = _starter_refs()
    pub = _create(svc, content_system_ref=first.ref)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_versions SET content_system_digest = :d WHERE artifact_id = :id"),
            {"d": "0" * 64, "id": pub["id"]},
        )
    blobs = dict(store.objects)
    with pytest.raises(ArtifactError) as exc:
        _submit(svc, pub)
    assert exc.value.code == "content_system_unavailable" and exc.value.status == 409
    assert store.objects == blobs
    assert [v["number"] for v in svc.repo.list_versions(pub["id"], states=("live", "reserved"))] == [1]
    assert _submit(svc, pub, content_system_ref=RefChange("clear"))["content_system_ref"] is None


def test_the_artifacts_content_system_ref_follows_the_served_head(svc):
    first, second = _starter_refs()
    pub = _create(svc, content_system_ref=first.ref)
    _submit(svc, pub, content_system_ref=second.ref)
    assert svc.repo.get(pub["id"])["content_system_ref"] == second.ref
    svc.set_head(actor=U1, artifact_id=pub["id"], mode="pinned", number=1)
    assert svc.repo.get(pub["id"])["content_system_ref"] == first.ref


def test_a_restricted_agent_resolves_content_systems_as_its_owner():
    from app.auth.session_principal import AgentPrincipal
    from src.artifacts.service import ArtifactsService

    principal = AgentPrincipal(
        session_id="s",
        agent_id="a",
        owner_user_id="owner",
        owner_email="o@example.com",
        intersection={},
        caller_user_id="caller",
    )
    assert ArtifactsService.content_system_viewer({"id": "caller", "principal": principal}) == "owner"
    assert ArtifactsService.content_system_viewer({"id": "person"}) == "person"


@pytest.fixture
def style_ref(monkeypatch):
    from tests.content_systems.style_fixtures import install_fake_styles

    return install_fake_styles(monkeypatch)


def test_a_writing_style_is_pinned_by_ref_and_digest(svc, style_ref):
    pub = _create(svc, writing_style_ref=style_ref[0])
    version = svc.repo.get_version(pub["id"], 1)
    assert version["writing_style_ref"] == style_ref[0]
    assert version["writing_style_digest"]
    assert svc.repo.get(pub["id"])["writing_style_ref"] == style_ref[0]
    assert version["content_system_ref"] is None


def test_a_style_sent_as_content_system_is_refused_naming_writing_style(svc, style_ref):
    with pytest.raises(ArtifactError) as exc:
        _create(svc, content_system_ref=style_ref[0])
    assert exc.value.code == "content_system_invalid" and exc.value.status == 422
    assert "writing_style" in (exc.value.hint or "")


def test_a_document_type_sent_as_writing_style_is_refused_naming_content_system(svc):
    first, _ = _starter_refs()
    with pytest.raises(ArtifactError) as exc:
        _create(svc, writing_style_ref=first.ref)
    assert exc.value.code == "writing_style_invalid" and exc.value.status == 422
    assert "content_system" in (exc.value.hint or "")


def test_an_unknown_writing_style_is_refused(svc, style_ref):
    with pytest.raises(ArtifactError) as exc:
        _create(svc, writing_style_ref="agnes/no-such-style@1")
    assert exc.value.code == "writing_style_invalid"


def test_an_omitted_writing_style_is_inherited_replaced_and_cleared(svc, style_ref):
    from src.artifacts.service import RefChange

    pub = _create(svc, writing_style_ref=style_ref[0])
    assert _submit(svc, pub)["writing_style_ref"] == style_ref[0]
    replaced = _submit(svc, pub, base_version=2, writing_style_ref=style_ref[1])
    assert replaced["writing_style_ref"] == style_ref[1]
    cleared = _submit(svc, pub, base_version=3, writing_style_ref=RefChange("clear"))
    assert cleared["writing_style_ref"] is None and cleared["writing_style_digest"] is None
    assert svc.repo.get(pub["id"])["writing_style_ref"] is None


def test_a_style_and_a_type_are_independent_slots(svc, style_ref):
    from src.artifacts.service import RefChange

    first, _ = _starter_refs()
    pub = _create(svc, content_system_ref=first.ref, writing_style_ref=style_ref[0])
    version = _submit(svc, pub, writing_style_ref=RefChange("clear"))
    assert version["content_system_ref"] == first.ref
    assert version["writing_style_ref"] is None


def test_an_inherited_writing_style_whose_digest_changed_refuses_the_publish(svc, store, pg_engine, style_ref):
    import sqlalchemy as sa

    from src.artifacts.service import RefChange

    pub = _create(svc, writing_style_ref=style_ref[0])
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_versions SET writing_style_digest = :d WHERE artifact_id = :id"),
            {"d": "0" * 64, "id": pub["id"]},
        )
    with pytest.raises(ArtifactError) as exc:
        _submit(svc, pub)
    assert exc.value.code == "writing_style_unavailable" and exc.value.status == 409
    assert _submit(svc, pub, writing_style_ref=RefChange("clear"))["writing_style_ref"] is None


def test_the_artifacts_refs_follow_the_served_head(svc, style_ref):
    first, _ = _starter_refs()
    pub = _create(svc, content_system_ref=first.ref, writing_style_ref=style_ref[0])
    _submit(svc, pub, writing_style_ref=style_ref[1])
    assert svc.repo.get(pub["id"])["writing_style_ref"] == style_ref[1]
    svc.set_head(actor=U1, artifact_id=pub["id"], mode="pinned", number=1)
    row = svc.repo.get(pub["id"])
    assert row["writing_style_ref"] == style_ref[0] and row["content_system_ref"] == first.ref


BUNDLE = json.loads((REPO_ROOT / "docs" / "examples" / "design-systems" / "exec-report.json").read_text())["bundle"]


def _page_doc(agnes: str = "", body: str = "# Report\n\nText.\n") -> str:
    return f"---\nagnes:\n{agnes}---\n\n{body}" if agnes else body


def _bundled_design_system(svc, store, slug: str, bundle: dict | None = None) -> str:
    repo = svc.design_systems
    design = repo.create(slug=slug, name=slug.title(), description=None, owner_user_id="u1")
    raw = json.dumps(bundle or BUNDLE).encode()
    key = f"design-systems/{design['id']}/v1/bundle.json"
    store.put_bytes(key, raw, hashlib.md5(raw).hexdigest())
    with repo.engine.begin() as conn:
        number = repo.allocate_version_number(conn, design["id"])
        repo.add_version(
            conn,
            design["id"],
            number,
            bundle_key=key,
            bundle_sha256=hashlib.sha256(raw).hexdigest(),
            bundle_bytes=len(raw),
            author_user_id="u1",
        )
    return design["id"]


@pytest.fixture
def editor_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "artifact_web_editor" else real(name))


def test_the_header_and_the_request_may_not_name_different_design_systems(svc, store, editor_on):
    a = _bundled_design_system(svc, store, "brand-a")
    b = _bundled_design_system(svc, store, "brand-b")
    header_a = _page_doc(f"  design_system: {a}@1\n")

    page = _create(svc, content={"markdown": header_a}, design_system_ref=None)
    assert page["design_system_ref"] == f"{a}@1"
    version = svc.repo.get_version(page["id"], 1)
    assert b"agnes-design" in store.get_bytes(version["html_key"])
    assert _create(svc, content={"markdown": header_a}, design_system_ref="brand-a@1")["design_system_ref"] == f"{a}@1"

    for request in (f"{b}@1", RefChange("clear")):
        with pytest.raises(ArtifactError) as exc:
            _create(svc, content={"markdown": header_a}, design_system_ref=request)
        assert exc.value.code == "design_system_conflict" and exc.value.status == 409

    with pytest.raises(ArtifactError) as exc:
        _create(svc, content={"markdown": _page_doc("  design_system: null\n")}, design_system_ref=f"{a}@1")
    assert exc.value.code == "design_system_conflict"

    with pytest.raises(ArtifactError) as exc:
        svc.submit_version(
            actor=U1,
            artifact_id=page["id"],
            content={"markdown": header_a},
            note=None,
            base_version=1,
            title=None,
            design_system_ref=f"{b}@1",
        )
    assert exc.value.code == "design_system_conflict"


def test_an_explicit_null_in_the_header_clears_the_inherited_design_system(svc, store, editor_on):
    a = _bundled_design_system(svc, store, "brand-a")
    page = _create(svc, content={"markdown": _page_doc(f"  design_system: {a}@1\n")})
    version = svc.submit_version(
        actor=U1,
        artifact_id=page["id"],
        content={"markdown": _page_doc("  design_system: null\n")},
        note=None,
        base_version=1,
        title=None,
        design_system_ref=None,
    )
    assert version["design_system_ref"] is None
    assert b"agnes-design" not in store.get_bytes(version["html_key"])


def test_a_dead_inherited_design_system_still_blocks_until_the_page_names_none(svc, store, editor_on):
    a = _bundled_design_system(svc, store, "brand-a")
    page = _create(svc, content={"markdown": _page_doc(f"  design_system: {a}@1\n")})
    svc.design_systems.delete(a)

    def publish(markdown: str, base: int):
        return svc.submit_version(
            actor=U1,
            artifact_id=page["id"],
            content={"markdown": markdown},
            note=None,
            base_version=base,
            title=None,
            design_system_ref=None,
        )

    with pytest.raises(ArtifactError) as exc:
        publish("# Plain\n", 1)
    assert exc.value.code == "design_system_unavailable" and exc.value.status == 409
    with pytest.raises(DesignSystemInvalid):
        publish(_page_doc(f"  design_system: {a}@1\n"), 1)
    version = publish(_page_doc("  design_system: null\n"), 1)
    assert version["design_system_ref"] is None


def test_the_approval_dry_run_sees_the_header_and_an_explicit_clear(svc, store, editor_on, monkeypatch):
    from app.chat import approval_preview

    a = _bundled_design_system(svc, store, "brand-a")
    monkeypatch.setattr(approval_preview, "_design_systems", lambda: svc.design_systems)
    monkeypatch.setattr(approval_preview, "_design_store", lambda: store)
    markdown = _page_doc(f"  design_system: {a}@1\n")

    checked, refusals = approval_preview._version_dry_run(
        {"markdown": markdown, "base_version": 1}, remote_allowed=False, latest_version=None
    )
    assert refusals == [] and checked["design_change"] == RefChange("replace", f"{a}@1")

    _checked, refusals = approval_preview._version_dry_run(
        {"markdown": markdown, "base_version": 1, "design_system": None}, remote_allowed=False, latest_version=None
    )
    assert any("different design systems" in line for line in refusals)


def _preview_page(svc, monkeypatch, page: dict, markdown: str):
    from starlette.requests import Request

    from app.api import artifacts_reader as reader

    row = {"id": "wc_1", "title": page["title"], "markdown": markdown, "artifact_id": page["id"]}
    monkeypatch.setattr(reader, "_preview_ticket", lambda code, working_copy_id: ({}, {}))
    monkeypatch.setattr(reader, "_preview_code_row", lambda redeemed, working_copy_id: row)
    monkeypatch.setattr(reader, "_service", lambda: svc)
    monkeypatch.setattr(reader, "main_origin", lambda: "https://agnes.example.com")
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: svc.repo)
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "scheme": "https",
            "path": "/w/wc_1/preview",
            "query_string": b"",
            "headers": [(b"host", b"hub.agnes.example.com")],
        }
    )
    return reader.working_copy_preview(request, "wc_1", "code").body.decode()


def test_the_preview_is_the_page_that_publishing_writes(svc, store, editor_on, monkeypatch):
    a = _bundled_design_system(svc, store, "brand-a")
    page = _create(svc, content={"markdown": "# Report\n"})
    markdown = _page_doc(f"  design_system: {a}@1\n  font:\n    body: serif\n  width: wide\n", "# Report\n\nBody.\n")
    previewed = _preview_page(svc, monkeypatch, page, markdown)
    version = svc.submit_version(
        actor=U1,
        artifact_id=page["id"],
        content={"markdown": markdown},
        note=None,
        base_version=1,
        title=None,
        design_system_ref=None,
    )
    published = store.get_bytes(version["html_key"]).decode()
    assert "agnes-design" in published and "/ds/" not in published
    assert previewed.startswith(published)
    assert previewed[len(published) :].strip().startswith("<script")


def test_a_page_over_the_html_limit_is_refused_by_preview_and_by_publish(make_svc, store, editor_on, monkeypatch):
    big = make_svc(limits=_limits(max_html_bytes=300_000))
    a = _bundled_design_system(big, store, "brand-a")
    page = _create(big, content={"markdown": "# Report\n"})
    markdown = _page_doc(f"  design_system: {a}@1\n")
    with pytest.raises(TooLarge):
        _preview_page(big, monkeypatch, page, markdown)
    with pytest.raises(TooLarge):
        big.submit_version(
            actor=U1,
            artifact_id=page["id"],
            content={"markdown": markdown},
            note=None,
            base_version=1,
            title=None,
            design_system_ref=None,
        )


_WORKBOOK = b"PK\x03\x04 not a real workbook, the engine is not involved here"
_SHEET_HTML = "<!DOCTYPE html><html><head><title>Budget</title></head><body><table><tr><td>Revenue 42</td></tr></table></body></html>"


def _sheet_content(workbook: bytes = _WORKBOOK, html: str = _SHEET_HTML) -> dict:
    return {"sheet": {"workbook": workbook, "html": html}}


def _create_sheet(svc, **over):
    return _create(svc, title="Budget", content=_sheet_content(), content_kind="sheet", **over)


def test_a_sheet_is_created_with_its_workbook_next_to_its_page(svc, store):
    from src.artifacts.agent_access import agent_text

    before = svc.repo.usage()["instance"]["bytes"]
    calls: list[int] = []
    pub = _create_sheet(svc, in_version_txn=lambda conn, artifact_id, number: calls.append(number))
    assert pub["content_kind"] == "sheet" and calls == [1]
    version = svc.repo.get_version(pub["id"], 1)
    assert version["source_type"] == "sheet" and version["source_key"] is None
    assert version["workbook_key"] == f"artifacts/{pub['id']}/v1/workbook.xlsx"
    assert version["workbook_bytes"] == len(_WORKBOOK)
    assert store.objects[version["workbook_key"]] == _WORKBOOK
    assert store.objects[version["html_key"]] == _SHEET_HTML.encode()
    assert svc.read_workbook(pub["id"]) == _WORKBOOK
    assert svc.latest_live_version_number(pub["id"]) == 1
    assert svc.repo.usage()["instance"]["bytes"] - before == len(_SHEET_HTML.encode()) + len(_WORKBOOK)
    assert "Revenue 42" in agent_text(svc, pub["id"], 1)[0]
    with pytest.raises(ArtifactError) as exc:
        svc.read_source(pub["id"], 1)
    assert (exc.value.code, exc.value.status) == ("no_source", 404)
    document = _create(svc)
    with pytest.raises(ArtifactError) as exc:
        svc.read_workbook(document["id"])
    assert exc.value.code == "no_workbook"


def test_no_writer_can_change_the_kind_of_an_artifact(svc, store, monkeypatch):
    from src.artifacts.builder import BuiltDocument
    from src.artifacts.pages import ArtifactPagesService

    sheet = _create_sheet(svc)
    document = _create(svc)
    keys = set(store.objects)
    for target, content in ((sheet, {"html": "<p>b</p>"}), (sheet, {"markdown": "# b"}), (document, _sheet_content())):
        with pytest.raises(ArtifactError) as exc:
            _submit(svc, target, content=content)
        assert (exc.value.code, exc.value.status) == ("kind_mismatch", 409)
        assert svc.repo.get_version(target["id"], 2) is None
    built = (BuiltDocument(html="<p>x</p>", title="x", source_type="markdown"), b"# x", "source.md")
    with pytest.raises(ArtifactError) as exc:
        svc._write_version(
            artifact_id=sheet["id"],
            actor=U1,
            built=built,
            note=None,
            base_version=0,
            design_system_ref=None,
            state="live",
            page_id="ap_" + "0" * 32,
            create_page=True,
        )
    assert exc.value.code == "kind_mismatch"
    sheet_built = (BuiltDocument(html=_SHEET_HTML, title="x", source_type="sheet", workbook=_WORKBOOK), None, None)
    with pytest.raises(ArtifactError) as exc:
        svc._write_version(
            artifact_id=document["id"],
            actor=U1,
            built=sheet_built,
            note=None,
            base_version=None,
            design_system_ref=None,
            state="live",
            import_ctx=object(),
            imported=object(),
        )
    assert exc.value.code == "kind_mismatch"
    monkeypatch.setattr("app.artifacts.knowledge.enabled", lambda: True)
    with pytest.raises(ArtifactError) as exc:
        ArtifactPagesService(svc, repo=SimpleNamespace()).create(
            actor=U1, artifact_id=sheet["id"], title="Child", markdown="# Child"
        )
    assert exc.value.code == "kind_mismatch"
    count = len(svc.repo.list_all())
    with pytest.raises(ArtifactError) as exc:
        _create(svc, content=_sheet_content())
    assert exc.value.code == "kind_mismatch"
    assert len(svc.repo.list_all()) == count
    with pytest.raises(ArtifactError) as exc:
        svc.export_archive(sheet["id"], client_key="k", base_url="https://x", agnes_version="0", readable=None)
    assert (exc.value.code, exc.value.status) == ("unsupported_kind", 409)
    assert set(store.objects) == keys


def test_a_sheet_versions_workbook_is_queued_on_version_delete_and_on_purge_and_kept_by_reconcile(
    svc, store, monkeypatch
):
    from src.artifacts.gc import reconcile
    from src.repositories.design_systems_pg import DesignSystemsPgRepository

    pub = _create_sheet(svc)
    second = _submit(svc, pub, content=_sheet_content(b"PK second workbook"))
    first_key = svc.repo.get_version(pub["id"], 1)["workbook_key"]
    second_key = second["workbook_key"]
    assert svc.read_workbook(pub["id"]) == b"PK second workbook"
    assert svc.read_workbook(pub["id"], 1) == _WORKBOOK
    assert {first_key, second_key} <= svc.repo.all_referenced_keys()

    monkeypatch.setattr("src.artifacts.gc._object_age_seconds", lambda store, key: 10_000)
    orphan = f"artifacts/{pub['id']}/v99/workbook.xlsx"
    store.objects[orphan] = b"orphan"
    out = reconcile(
        repo=svc.repo, store=store, grace_seconds=900, design_systems_repo=DesignSystemsPgRepository(svc.repo.engine)
    )
    assert first_key in store.objects and second_key in store.objects and orphan not in store.objects
    assert out["missing"] == []
    del store.objects[first_key]
    out = reconcile(
        repo=svc.repo, store=store, grace_seconds=900, design_systems_repo=DesignSystemsPgRepository(svc.repo.engine)
    )
    assert first_key in out["missing"]

    svc.delete_live_version(actor=U1, artifact_id=pub["id"], number=1)
    assert first_key in {row["object_key"] for row in svc.repo.pending_blob_deletions()}
    svc.trash(actor=U1, artifact_id=pub["id"])
    svc.purge(actor=U1, artifact_id=pub["id"])
    assert second_key in {row["object_key"] for row in svc.repo.pending_blob_deletions()}


def test_a_failed_workbook_upload_removes_every_object_of_the_version(svc, store, monkeypatch):
    real_put = store.put_bytes

    def put(key, data, md5):
        if key.endswith("/workbook.xlsx"):
            raise RuntimeError("boom")
        real_put(key, data, md5)

    monkeypatch.setattr(store, "put_bytes", put)
    with pytest.raises(ArtifactError) as exc:
        _create_sheet(svc)
    assert exc.value.code == "storage_failed"
    [created] = [a for a in svc.repo.list_all() if a["content_kind"] == "sheet"]
    prefix = f"artifacts/{created['id']}/v1/"
    assert {prefix + "index.html", prefix + "workbook.xlsx"} <= set(store.deleted)
    assert not [k for k in store.objects if k.startswith(prefix)]
    assert svc.repo.get_version(created["id"], 1) is None


def test_an_abandoned_sheet_reservation_expires_with_its_workbook(svc, store, monkeypatch):
    from src.artifacts.gc import expire_reserved

    def _boom(*args, **kwargs):
        raise RuntimeError("finalise failed")

    real_finalize = svc.repo.finalize_version
    monkeypatch.setattr(svc.repo, "finalize_version", _boom)
    with pytest.raises(RuntimeError):
        _create_sheet(svc)
    monkeypatch.setattr(svc.repo, "finalize_version", real_finalize)
    [created] = [a for a in svc.repo.list_all() if a["content_kind"] == "sheet"]
    workbook_key = f"artifacts/{created['id']}/v1/workbook.xlsx"
    assert store.objects[workbook_key] == _WORKBOOK
    assert expire_reserved(repo=svc.repo, store=store, grace_seconds=0) == {"expired": 1}
    assert workbook_key not in store.objects
    assert workbook_key in {row["object_key"] for row in svc.repo.pending_blob_deletions()}
