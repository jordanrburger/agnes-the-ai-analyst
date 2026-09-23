"""``PublicationsService`` — the transaction discipline, on Postgres.

PG-side by necessity: every ``publications*`` table is Postgres-only (A3
PG-first ratchet), so the service cannot run on anything else. The object
store, by contrast, is a :class:`tests.artifacts.fakes.FakeObjectStore` —
the point of most of these tests is what happens when the UPLOAD fails, and
only a fake can be made to fail on demand.
"""

from __future__ import annotations

import json

import pytest
import sqlalchemy as sa

from src.artifacts.errors import PublicationError
from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_issue_reports_pg import REPO_ROOT  # same alembic bootstrap helper

HOST = "hub.agnes.example.com"


def _upgrade(pg_engine) -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    command.upgrade(cfg, "head")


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
        "invitation_ttl_days": 90,
    }
    cfg.update(over)
    return cfg


def _limits(**over) -> dict:
    from app.instance_config import publications_limits

    limits = publications_limits()
    limits.update(over)
    return limits


@pytest.fixture
def store() -> FakeObjectStore:
    return FakeObjectStore()


@pytest.fixture
def make_svc(pg_engine, store):
    """Factory so a test can build a service with tighter limits or config."""
    _upgrade(pg_engine)
    _seed(pg_engine)

    def _build(*, limits: dict | None = None, config: dict | None = None):
        from src.artifacts.service import PublicationsService
        from src.repositories.design_systems_pg import DesignSystemsPgRepository
        from src.repositories.publication_comments_pg import PublicationCommentsPgRepository
        from src.repositories.publications_pg import PublicationsPgRepository

        return PublicationsService(
            repo=PublicationsPgRepository(pg_engine),
            comments_repo=PublicationCommentsPgRepository(pg_engine),
            store=store,
            limits=limits or _limits(),
            config=config or _config(),
            design_systems_repo=DesignSystemsPgRepository(pg_engine),
        )

    return _build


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
        "accept_versions_mode": "off",
        "comments_mode": "anyone",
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
    with pytest.raises(PublicationError) as exc:
        _create(svc, comments_mode="off", reader_menu=False)
    assert exc.value.code == "storage_failed"
    assert all(
        v["state"] != "live" for p in svc.repo.list_all() for v in svc.repo.list_versions(p["id"], states=("live",))
    )


def test_open_thread_requires_anchor_in_version_text(svc):
    pub = _create(svc, content={"html": "<p>Revenue grew 12%</p>"})
    with pytest.raises(PublicationError) as exc:
        svc.open_thread(
            actor_or_guest={"user_id": "u1"},
            publication_id=pub["id"],
            version_number=1,
            selector={"exact": "fell"},
            body="?",
        )
    assert exc.value.code == "anchor_not_found"
    thread = svc.open_thread(
        actor_or_guest={"user_id": "u1"},
        publication_id=pub["id"],
        version_number=1,
        selector={"exact": "grew 12%"},
        body="source?",
    )
    assert thread["id"].startswith("pct_")


def test_final_freezes_versions_and_comments(svc):
    pub = _create(svc, accept_versions_mode="anyone")
    svc.update_settings(actor=U1, publication_id=pub["id"], status="final")
    with pytest.raises(PublicationError) as exc:
        svc.submit_version(
            actor=U1,
            publication_id=pub["id"],
            content={"html": "<p>b</p>"},
            note=None,
            base_version=1,
            title=None,
            design_system_ref=None,
        )
    assert exc.value.code == "finalized"
    with pytest.raises(PublicationError) as exc:
        svc.open_thread(
            actor_or_guest={"user_id": "u1"},
            publication_id=pub["id"],
            version_number=1,
            selector={"exact": "a"},
            body="hm",
        )
    assert exc.value.code == "finalized"


# -- versions: proposals, promotion, withdrawal --------------------------


def _submit(svc, pub, actor=U1, **over):
    kwargs = {
        "actor": actor,
        "publication_id": pub["id"],
        "content": {"html": "<p>b</p>"},
        "note": None,
        "base_version": 1,
        "title": None,
        "design_system_ref": None,
    }
    kwargs.update(over)
    return svc.submit_version(**kwargs)


def test_owner_submits_live_and_the_head_follows(svc):
    pub = _create(svc)
    version = _submit(svc, pub)
    assert version["state"] == "live" and version["number"] == 2
    assert svc.repo.get(pub["id"])["head_version"] == 2


def test_contributor_submits_a_proposal_that_does_not_move_the_head(svc):
    pub = _create(svc, accept_versions_mode="shared")
    version = _submit(svc, pub, actor={"id": "u2", "level": "contribute"})
    assert version["state"] == "proposed"
    assert svc.repo.get(pub["id"])["head_version"] == 1


def test_a_closed_publication_refuses_a_version_from_a_reader(svc):
    pub = _create(svc, accept_versions_mode="off")
    with pytest.raises(PublicationError) as exc:
        _submit(svc, pub, actor={"id": "u2", "level": "read"})
    assert exc.value.code == "insufficient_level"


def test_submit_requires_a_real_base_version(svc):
    pub = _create(svc)
    with pytest.raises(PublicationError) as exc:
        _submit(svc, pub, base_version=None)
    assert exc.value.code == "invalid_content"
    with pytest.raises(PublicationError) as exc:
        _submit(svc, pub, base_version=99)
    assert exc.value.code == "not_found"


def test_promote_moves_the_head_and_records_provenance(svc):
    pub = _create(svc, accept_versions_mode="shared")
    proposal = _submit(svc, pub, actor={"id": "u2", "level": "contribute"})
    promoted = svc.promote(actor=U1, publication_id=pub["id"], number=proposal["number"])
    assert promoted["state"] == "live" and promoted["head_version"] == proposal["number"]
    assert svc.repo.get(pub["id"])["head_version"] == proposal["number"]


def test_promote_refuses_a_stale_expected_head(svc):
    pub = _create(svc, accept_versions_mode="shared")
    proposal = _submit(svc, pub, actor={"id": "u2", "level": "contribute"})
    with pytest.raises(PublicationError) as exc:
        svc.promote(actor=U1, publication_id=pub["id"], number=proposal["number"], expected_head=99)
    assert exc.value.code == "stale_head"


def test_concurrent_promotions_reviewed_against_the_same_head_accept_only_one(svc, monkeypatch):
    """Both requests pass the pre-transaction ``expected_head`` check; the
    re-check against the LOCKED row must reject the one that loses the lock,
    or two reviews of v1 both go live and the second silently replaces the
    first's accepted head."""
    import threading

    pub = _create(svc, accept_versions_mode="shared")
    first = _submit(svc, pub, actor={"id": "u2", "level": "contribute"})
    second = _submit(svc, pub, actor={"id": "u2", "level": "contribute"})
    head = svc.repo.get(pub["id"])["head_version"]

    # Hold both requests between the unlocked checks and the transaction,
    # so both have read the same head before either commits.
    barrier = threading.Barrier(2, timeout=10)
    original = svc._stored_queries

    def gated(version):
        barrier.wait()
        return original(version)

    monkeypatch.setattr(svc, "_stored_queries", gated)
    outcomes: dict[int, object] = {}

    def run(number: int) -> None:
        try:
            outcomes[number] = svc.promote(actor=U1, publication_id=pub["id"], number=number, expected_head=head)
        except PublicationError as exc:
            outcomes[number] = exc.code

    threads = [threading.Thread(target=run, args=(v["number"],)) for v in (first, second)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)

    codes = sorted(o if isinstance(o, str) else "ok" for o in outcomes.values())
    assert codes == ["ok", "stale_head"], outcomes
    winner = next(n for n, o in outcomes.items() if not isinstance(o, str))
    loser = next(n for n, o in outcomes.items() if isinstance(o, str))
    assert svc.repo.get(pub["id"])["head_version"] == winner
    assert svc.repo.get_version(pub["id"], loser)["state"] == "proposed"


def test_a_proposal_promoted_meanwhile_is_not_promoted_twice(svc, monkeypatch):
    """The version's state is re-checked inside the locked transaction too."""
    pub = _create(svc, accept_versions_mode="shared")
    proposal = _submit(svc, pub, actor={"id": "u2", "level": "contribute"})
    stale = svc.repo.get_version(pub["id"], proposal["number"])
    svc.promote(actor=U1, publication_id=pub["id"], number=proposal["number"])
    # A request that read the version before the first promotion committed.
    monkeypatch.setattr(svc, "_require_version", lambda _pid, _n: dict(stale))
    with pytest.raises(PublicationError) as exc:
        svc.promote(actor=U1, publication_id=pub["id"], number=proposal["number"])
    assert exc.value.code == "invalid_state"


def test_promote_refuses_anything_but_a_proposal(svc):
    pub = _create(svc)
    with pytest.raises(PublicationError) as exc:
        svc.promote(actor=U1, publication_id=pub["id"], number=1)
    assert exc.value.code == "invalid_state"


def test_withdraw_is_limited_to_the_author_below_manage(svc):
    pub = _create(svc, accept_versions_mode="anyone")
    proposal = _submit(svc, pub, actor={"id": "u2", "level": "read"})
    with pytest.raises(PublicationError) as exc:
        svc.reject_or_withdraw(
            actor={"id": "someone-else", "level": "read"}, publication_id=pub["id"], number=proposal["number"]
        )
    assert exc.value.code == "insufficient_level"
    svc.reject_or_withdraw(actor={"id": "u2", "level": "read"}, publication_id=pub["id"], number=proposal["number"])
    assert svc.repo.get_version(pub["id"], proposal["number"]) is None


def test_rejecting_a_proposal_queues_its_blobs(svc):
    pub = _create(svc, accept_versions_mode="shared")
    proposal = _submit(svc, pub, actor={"id": "u2", "level": "contribute"})
    svc.reject_or_withdraw(actor=U1, publication_id=pub["id"], number=proposal["number"])
    queued = {row["object_key"] for row in svc.repo.pending_blob_deletions()}
    assert proposal["html_key"] in queued


def test_a_version_number_is_never_reused_after_a_withdrawal(svc):
    pub = _create(svc, accept_versions_mode="shared")
    proposal = _submit(svc, pub, actor={"id": "u2", "level": "contribute"})
    svc.reject_or_withdraw(actor=U1, publication_id=pub["id"], number=proposal["number"])
    assert _submit(svc, pub)["number"] == proposal["number"] + 1


# -- head pinning --------------------------------------------------------


def test_pinning_the_head_survives_a_later_live_version(svc):
    pub = _create(svc)
    _submit(svc, pub)
    pinned = svc.set_head(actor=U1, publication_id=pub["id"], mode="pinned", number=1)
    assert pinned["head_mode"] == "pinned" and pinned["head_version"] == 1
    _submit(svc, pub, base_version=2)
    assert svc.repo.get(pub["id"])["head_version"] == 1
    latest = svc.set_head(actor=U1, publication_id=pub["id"], mode="latest")
    assert latest["head_mode"] == "latest" and latest["head_version"] == 3


def test_only_a_live_version_can_be_pinned(svc):
    pub = _create(svc, accept_versions_mode="shared")
    proposal = _submit(svc, pub, actor={"id": "u2", "level": "contribute"})
    with pytest.raises(PublicationError) as exc:
        svc.set_head(actor=U1, publication_id=pub["id"], mode="pinned", number=proposal["number"])
    assert exc.value.code == "invalid_state"
    with pytest.raises(PublicationError) as exc:
        svc.set_head(actor=U1, publication_id=pub["id"], mode="pinned")
    assert exc.value.code == "invalid_content"


# -- deleting a live version ---------------------------------------------


def test_deleting_a_live_version_queues_its_blobs_and_keeps_the_head(svc):
    pub = _create(svc, content={"markdown": "# one"})
    _submit(svc, pub)
    first = svc.repo.get_version(pub["id"], 1)
    svc.delete_live_version(actor=U1, publication_id=pub["id"], number=1)
    assert svc.repo.get_version(pub["id"], 1) is None
    assert svc.repo.get(pub["id"])["head_version"] == 2
    queued = {row["object_key"] for row in svc.repo.pending_blob_deletions()}
    assert {first["html_key"], first["source_key"]} <= queued


def test_retention_never_evicts_the_head_the_last_one_or_a_commented_version(svc):
    pub = _create(svc, content={"html": "<p>Revenue grew 12%</p>"})
    with pytest.raises(PublicationError) as exc:  # the only live version
        svc.delete_live_version(actor=U1, publication_id=pub["id"], number=1)
    assert exc.value.code == "invalid_state"
    _submit(svc, pub)
    with pytest.raises(PublicationError) as exc:  # the head
        svc.delete_live_version(actor=U1, publication_id=pub["id"], number=2)
    assert exc.value.code == "invalid_state"
    svc.open_thread(
        actor_or_guest=U1,
        publication_id=pub["id"],
        version_number=1,
        selector={"exact": "grew 12%"},
        body="?",
    )
    with pytest.raises(PublicationError) as exc:  # anchored by an open thread
        svc.delete_live_version(actor=U1, publication_id=pub["id"], number=1)
    assert exc.value.code == "invalid_state"


# -- retention and quotas ------------------------------------------------


def test_retention_refuses_at_the_cap_rather_than_evicting(make_svc):
    svc = make_svc(limits=_limits(max_live_versions=1))
    pub = _create(svc)
    with pytest.raises(PublicationError) as exc:
        _submit(svc, pub)
    assert exc.value.code == "retention_full" and exc.value.status == 409
    assert exc.value.hint
    assert svc.repo.get_version(pub["id"], 1)["state"] == "live"  # nothing was evicted


def test_the_proposal_cap_is_separate_from_the_live_one(make_svc):
    svc = make_svc(limits=_limits(max_proposed_versions=1))
    pub = _create(svc, accept_versions_mode="shared")
    contributor = {"id": "u2", "level": "contribute"}
    _submit(svc, pub, actor=contributor)
    with pytest.raises(PublicationError) as exc:
        _submit(svc, pub, actor=contributor)
    assert exc.value.code == "retention_full"
    assert _submit(svc, pub)["state"] == "live"  # the live lane is untouched


def test_the_daily_version_counter_rejects_and_stays_at_the_cap(make_svc):
    svc = make_svc(limits=_limits(max_versions_per_day=1))
    pub = _create(svc)
    for _ in range(2):
        with pytest.raises(PublicationError) as exc:
            _submit(svc, pub)
        assert exc.value.code == "quota_exceeded" and exc.value.status == 429


def test_the_version_counter_is_charged_per_actor(make_svc):
    svc = make_svc(limits=_limits(max_versions_per_day=1))
    pub = _create(svc, accept_versions_mode="shared")
    assert _submit(svc, pub, actor={"id": "u2", "level": "contribute"})["state"] == "proposed"


def test_oversized_html_is_refused_before_anything_is_stored(make_svc, store):
    svc = make_svc(limits=_limits(max_html_bytes=10))
    with pytest.raises(PublicationError) as exc:
        _create(svc, content={"html": "<p>" + "x" * 100 + "</p>"})
    assert exc.value.code == "too_large" and exc.value.status == 413
    assert store.objects == {}


def test_the_hourly_comment_counter_is_enforced(make_svc):
    svc = make_svc(limits=_limits(max_comments_per_hour=1))
    pub = _create(svc, content={"html": "<p>Revenue grew 12%</p>"})
    args = {
        "actor_or_guest": U1,
        "publication_id": pub["id"],
        "version_number": 1,
        "selector": {"exact": "grew 12%"},
    }
    svc.open_thread(body="first", **args)
    with pytest.raises(PublicationError) as exc:
        svc.open_thread(body="second", **args)
    assert exc.value.code == "quota_exceeded"


# -- content validation --------------------------------------------------


def test_content_must_be_exactly_one_of_html_or_markdown(svc):
    for content in ({}, {"html": "<p>a</p>", "markdown": "# a"}, {"html": "  "}):
        with pytest.raises(PublicationError) as exc:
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


def test_update_settings_validates_and_refuses_unknown_fields(svc):
    pub = _create(svc)
    updated = svc.update_settings(
        actor=U1, publication_id=pub["id"], title="New", reader_menu=False, comments_mode="off"
    )
    assert updated["title"] == "New" and updated["reader_menu"] is False and updated["comments_mode"] == "off"
    for field in ({"password_hash": "x"}, {"share_id": "x"}, {"next_version": 3}):
        with pytest.raises(PublicationError) as exc:
            svc.update_settings(actor=U1, publication_id=pub["id"], **field)
        assert exc.value.code == "invalid_content"
    with pytest.raises(PublicationError) as exc:
        svc.update_settings(actor=U1, publication_id=pub["id"], status="trashed")
    assert exc.value.code == "invalid_content"


def test_final_can_be_reopened_and_then_accepts_versions_again(svc):
    pub = _create(svc)
    svc.update_settings(actor=U1, publication_id=pub["id"], status="final")
    svc.update_settings(actor=U1, publication_id=pub["id"], status="draft")
    assert _submit(svc, pub)["state"] == "live"


def test_final_still_allows_sharing_password_and_rotation(svc):
    pub = _create(svc, visibility="instance", instance_audience="shared")
    svc.update_settings(actor=U1, publication_id=pub["id"], status="final")
    assert svc.set_visibility(actor=U1, publication_id=pub["id"], visibility="public")["visibility"] == "public"
    assert svc.set_password(actor=U1, publication_id=pub["id"], password="hunter2")["has_password"] is True
    assert svc.rotate_link(actor=U1, publication_id=pub["id"])["share_id"] != pub["share_id"]
    assert svc.trash(actor=U1, publication_id=pub["id"])["status"] == "trashed"


def test_public_visibility_is_refused_when_external_access_is_denied(make_svc):
    svc = make_svc(config=_config(external_access="deny"))
    with pytest.raises(PublicationError) as exc:
        _create(svc, visibility="public")
    assert exc.value.code == "external_access_denied" and exc.value.status == 403
    pub = _create(svc, visibility="instance", instance_audience="shared")
    with pytest.raises(PublicationError) as exc:
        svc.set_visibility(actor=U1, publication_id=pub["id"], visibility="public")
    assert exc.value.code == "external_access_denied"


def test_setting_and_clearing_a_password_moves_the_epoch(svc):
    pub = _create(svc)
    assert pub["has_password"] is False and "password_hash" not in pub
    locked = svc.set_password(actor=U1, publication_id=pub["id"], password="hunter2")
    assert locked["has_password"] is True and locked["password_epoch"] == 1
    cleared = svc.set_password(actor=U1, publication_id=pub["id"], password=None)
    assert cleared["has_password"] is False and cleared["password_epoch"] == 2


def test_an_empty_password_is_refused_rather_than_treated_as_a_clear(svc):
    pub = _create(svc)
    with pytest.raises(PublicationError) as exc:
        svc.set_password(actor=U1, publication_id=pub["id"], password="   ")
    assert exc.value.code == "invalid_content"


def test_a_password_is_refused_on_a_signed_in_only_artifact(svc):
    """Passwords protect public links only: signed-in access is decided by
    sharing, so a password there would be a lock nobody but the owner sees."""
    pub = _create(svc, visibility="instance", instance_audience="shared")
    with pytest.raises(PublicationError) as exc:
        svc.set_password(actor=U1, publication_id=pub["id"], password="hunter2")
    assert exc.value.code == "password_requires_public_link" and exc.value.status == 409
    assert "public link" in exc.value.message


def test_creating_a_signed_in_only_artifact_with_a_password_is_refused(svc):
    with pytest.raises(PublicationError) as exc:
        _create(svc, visibility="instance", instance_audience="shared", password="hunter2")
    assert exc.value.code == "password_requires_public_link"


def test_clearing_a_password_is_allowed_on_any_visibility(svc):
    pub = _create(svc)
    svc.set_password(actor=U1, publication_id=pub["id"], password="hunter2")
    svc.set_visibility(actor=U1, publication_id=pub["id"], visibility="instance")
    cleared = svc.set_password(actor=U1, publication_id=pub["id"], password=None)
    assert cleared["has_password"] is False


def test_a_stored_password_goes_inert_on_instance_and_returns_on_public(svc):
    pub = _create(svc)
    locked = svc.set_password(actor=U1, publication_id=pub["id"], password="hunter2")
    assert locked["has_password"] is True and locked["password_active"] is True
    inert = svc.set_visibility(actor=U1, publication_id=pub["id"], visibility="instance")
    assert inert["has_password"] is True and inert["password_active"] is False
    back = svc.set_visibility(actor=U1, publication_id=pub["id"], visibility="public")
    assert back["password_active"] is True


def test_rotate_link_burns_the_url_the_epoch_and_the_invitations(svc):
    pub = _create(svc)
    svc.set_password(actor=U1, publication_id=pub["id"], password="hunter2")
    invitation = svc.create_invitation(actor=U1, publication_id=pub["id"], name="Auditor")
    rotated = svc.rotate_link(actor=U1, publication_id=pub["id"])
    assert rotated["share_id"] != pub["share_id"]
    assert rotated["password_epoch"] == 2
    assert rotated["url"] == f"https://{HOST}/p/{rotated['share_id']}"
    assert svc.resolve_guest(pub["id"], invitation["id"], invitation["secret"]) is None


# -- trash, restore, purge -----------------------------------------------


def test_trash_restore_round_trip(svc):
    pub = _create(svc)
    trashed = svc.trash(actor=U1, publication_id=pub["id"])
    assert trashed["status"] == "trashed" and trashed["trashed_at"] is not None
    with pytest.raises(PublicationError) as exc:
        _submit(svc, pub)
    assert exc.value.code == "invalid_state"
    restored = svc.restore(actor=U1, publication_id=pub["id"])
    assert restored["status"] == "draft" and restored["trashed_at"] is None
    with pytest.raises(PublicationError) as exc:
        svc.restore(actor=U1, publication_id=pub["id"])
    assert exc.value.code == "invalid_state"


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
    with pytest.raises(PublicationError) as exc:
        svc.purge(actor=U1, publication_id=pub["id"])
    assert exc.value.code == "invalid_state"  # trash it first
    svc.trash(actor=U1, publication_id=pub["id"])
    svc.purge(actor=U1, publication_id=pub["id"])
    assert svc.repo.get(pub["id"]) is None
    assert {row["object_key"] for row in svc.repo.pending_blob_deletions()} == keys
    # The blobs themselves are the worker's job, not the purge's.
    assert keys <= set(store.objects)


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
    svc.delete_live_version(actor=U1, publication_id=pub["id"], number=1)
    queued = {row["object_key"] for row in svc.repo.pending_blob_deletions()}
    assert first["queries_key"] in queued


def test_purge_queues_queries_json_and_live_data_snapshots(svc, monkeypatch):
    monkeypatch.setattr("src.repositories.table_registry_repo", lambda: _Catalog(), raising=False)
    pub = _create(svc, queries=_QUERIES)
    snapshot_key = f"artifacts/{pub['id']}/data/g1.ab/revenue.json"
    with svc.repo.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_data_snapshots (publication_id, query_name, generation, version_number, "
                "queries_hash, object_key) VALUES (:pid, 'revenue', 1, 1, 'h', :key)"
            ),
            {"pid": pub["id"], "key": snapshot_key},
        )
    queries_key = svc.repo.get_version(pub["id"], 1)["queries_key"]
    svc.trash(actor=U1, publication_id=pub["id"])
    svc.purge(actor=U1, publication_id=pub["id"])
    queued = {row["object_key"] for row in svc.repo.pending_blob_deletions()}
    assert {queries_key, snapshot_key} <= queued


def test_every_write_on_a_missing_publication_is_a_clean_not_found(svc):
    for call in (
        lambda: svc.update_settings(actor=U1, publication_id="nope", title="x"),
        lambda: svc.trash(actor=U1, publication_id="nope"),
        lambda: svc.purge(actor=U1, publication_id="nope"),
        lambda: svc.set_head(actor=U1, publication_id="nope", mode="latest"),
        lambda: svc.read_html_text("nope"),
    ):
        with pytest.raises(PublicationError) as exc:
            call()
        assert exc.value.code == "not_found" and exc.value.status == 404


# -- comments ------------------------------------------------------------


def _thread(svc, pub, **over):
    kwargs = {
        "actor_or_guest": U1,
        "publication_id": pub["id"],
        "version_number": 1,
        "selector": {"exact": "grew 12%"},
        "body": "why?",
    }
    kwargs.update(over)
    return svc.open_thread(**kwargs)


def test_reply_resolve_and_delete_a_thread(svc):
    pub = _create(svc, content={"html": "<p>Revenue grew 12%</p>"})
    thread = _thread(svc, pub)
    reply = svc.reply(actor_or_guest=U1, publication_id=pub["id"], thread_id=thread["id"], body="because")
    assert reply["id"].startswith("pcr_")
    resolved = svc.resolve(actor_or_guest=U1, publication_id=pub["id"], thread_id=thread["id"])
    assert resolved["resolved"] is True and resolved["resolved_by"] == "u1"
    svc.delete_thread(actor_or_guest=U1, publication_id=pub["id"], thread_id=thread["id"])
    assert svc.comments.get_thread(thread["id"]) is None


def test_comments_off_refuses_a_reader(svc):
    pub = _create(svc, comments_mode="off")
    with pytest.raises(PublicationError) as exc:
        _thread(svc, pub, actor_or_guest={"user_id": "u2", "level": "read"}, selector={"exact": "a"})
    assert exc.value.code == "insufficient_level"


def test_only_the_author_or_a_manager_resolves_a_thread(svc):
    pub = _create(svc, content={"html": "<p>Revenue grew 12%</p>"})
    thread = _thread(svc, pub, actor_or_guest={"user_id": "u2", "level": "read"})
    with pytest.raises(PublicationError) as exc:
        svc.resolve(
            actor_or_guest={"user_id": "someone", "level": "read"},
            publication_id=pub["id"],
            thread_id=thread["id"],
        )
    assert exc.value.code == "insufficient_level"
    # the author may, and so may the owner
    assert svc.resolve(
        actor_or_guest={"user_id": "u2", "level": "read"}, publication_id=pub["id"], thread_id=thread["id"]
    )["resolved"]
    assert not svc.resolve(actor_or_guest=U1, publication_id=pub["id"], thread_id=thread["id"], resolved=False)[
        "resolved"
    ]


def test_a_thread_from_another_publication_is_not_found(svc):
    pub = _create(svc, content={"html": "<p>Revenue grew 12%</p>"})
    other = _create(svc, content={"html": "<p>Revenue grew 12%</p>"})
    thread = _thread(svc, pub)
    with pytest.raises(PublicationError) as exc:
        svc.reply(actor_or_guest=U1, publication_id=other["id"], thread_id=thread["id"], body="hi")
    assert exc.value.code == "not_found"


def test_resolving_stays_open_on_a_final_publication(svc):
    pub = _create(svc, content={"html": "<p>Revenue grew 12%</p>"})
    thread = _thread(svc, pub)
    svc.update_settings(actor=U1, publication_id=pub["id"], status="final")
    with pytest.raises(PublicationError) as exc:
        svc.reply(actor_or_guest=U1, publication_id=pub["id"], thread_id=thread["id"], body="more")
    assert exc.value.code == "finalized"
    assert svc.resolve(actor_or_guest=U1, publication_id=pub["id"], thread_id=thread["id"])["resolved"]
    svc.delete_thread(actor_or_guest=U1, publication_id=pub["id"], thread_id=thread["id"])


def test_an_empty_comment_body_is_refused(svc):
    pub = _create(svc, content={"html": "<p>Revenue grew 12%</p>"})
    with pytest.raises(PublicationError) as exc:
        _thread(svc, pub, body="   ")
    assert exc.value.code == "invalid_content"


# -- guests --------------------------------------------------------------


def test_an_invitation_secret_is_returned_once_and_stored_hashed(svc):
    pub = _create(svc)
    invitation = svc.create_invitation(actor=U1, publication_id=pub["id"], name="Auditor")
    assert invitation["secret"] and "secret_hash" not in invitation
    assert invitation["guest_url"].endswith(f"#invite={invitation['id']}.{invitation['secret']}")
    stored = svc.repo.get_invitation(pub["id"], invitation["id"])
    assert stored["secret_hash"] != invitation["secret"] and stored["secret_hash"].startswith("$argon2")
    assert [row["id"] for row in svc.repo.invitations_for(pub["id"])] == [invitation["id"]]


def test_resolve_guest_checks_the_hash_revocation_and_expiry(svc):
    pub = _create(svc)
    invitation = svc.create_invitation(actor=U1, publication_id=pub["id"], name="Auditor")
    assert svc.resolve_guest(pub["id"], invitation["id"], invitation["secret"])["name"] == "Auditor"
    assert svc.resolve_guest(pub["id"], invitation["id"], "wrong") is None
    assert svc.resolve_guest(pub["id"], "pin_nope", invitation["secret"]) is None
    svc.revoke_invitation(actor=U1, publication_id=pub["id"], invitation_id=invitation["id"])
    assert svc.resolve_guest(pub["id"], invitation["id"], invitation["secret"]) is None
    with pytest.raises(PublicationError) as exc:
        svc.revoke_invitation(actor=U1, publication_id=pub["id"], invitation_id=invitation["id"])
    assert exc.value.code == "not_found"


def test_an_expired_invitation_resolves_to_nothing(make_svc):
    svc = make_svc(config=_config(invitation_ttl_days=0))
    pub = _create(svc)
    invitation = svc.create_invitation(actor=U1, publication_id=pub["id"], name="Auditor")
    assert svc.resolve_guest(pub["id"], invitation["id"], invitation["secret"]) is None


def test_invitations_are_capped_and_denied_with_external_access_off(make_svc):
    svc = make_svc(limits=_limits(max_invitations_per_publication=1))
    pub = _create(svc)
    svc.create_invitation(actor=U1, publication_id=pub["id"], name="One")
    with pytest.raises(PublicationError) as exc:
        svc.create_invitation(actor=U1, publication_id=pub["id"], name="Two")
    assert exc.value.code == "quota_exceeded"

    closed = make_svc(config=_config(external_access="deny"))
    other = _create(closed, visibility="instance", instance_audience="shared")
    with pytest.raises(PublicationError) as exc:
        closed.create_invitation(actor=U1, publication_id=other["id"], name="Auditor")
    assert exc.value.code == "external_access_denied"


def test_a_guest_comments_and_only_touches_their_own_thread(svc):
    pub = _create(svc, content={"html": "<p>Revenue grew 12%</p>"}, comments_mode="shared")
    invitation = svc.create_invitation(actor=U1, publication_id=pub["id"], name="Auditor")
    guest = {"guest_id": invitation["id"]}
    thread = _thread(svc, pub, actor_or_guest=guest)
    assert thread["author_guest_id"] == invitation["id"] and thread["author_user_id"] is None
    assert svc.resolve(actor_or_guest=guest, publication_id=pub["id"], thread_id=thread["id"])["resolved"]
    mine = _thread(svc, pub, actor_or_guest=U1, body="owner thread")
    with pytest.raises(PublicationError) as exc:
        svc.delete_thread(actor_or_guest=guest, publication_id=pub["id"], thread_id=mine["id"])
    assert exc.value.code == "insufficient_level"


# -- reads: stream, source, presign, diff, export ------------------------


def test_read_html_streams_the_stored_bytes_and_defaults_to_the_head(svc):
    pub = _create(svc, content={"html": "<p>one</p>"})
    _submit(svc, pub, content={"html": "<p>two</p>"})
    chunks = list(svc.read_html(pub["id"]))
    assert b"".join(chunks) == b"<p>two</p>"
    assert all(isinstance(chunk, bytes) for chunk in chunks)
    assert svc.read_html_text(pub["id"], 1) == "<p>one</p>"
    with pytest.raises(PublicationError) as exc:
        svc.read_html(pub["id"], 99)
    assert exc.value.code == "not_found"


def test_read_html_text_reports_a_missing_blob_as_not_found(svc, store):
    pub = _create(svc)
    store.objects.clear()
    with pytest.raises(PublicationError) as exc:
        svc.read_html_text(pub["id"])
    assert exc.value.code == "not_found"


def test_a_publication_with_no_live_version_has_no_head_to_read(svc, store):
    store.fail_put = True
    with pytest.raises(PublicationError):
        _create(svc)
    orphan = svc.repo.list_all()[0]
    with pytest.raises(PublicationError) as exc:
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
    with pytest.raises(PublicationError) as exc:
        svc.presign_download(plain["id"], 1, kind="source")
    assert exc.value.code == "not_found"
    with pytest.raises(PublicationError) as exc:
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
    with pytest.raises(PublicationError) as exc:
        svc.diff(pub["id"], 1, 2, "bogus")
    assert exc.value.code == "invalid_content"

    tight = make_svc(limits=_limits(diff_max_bytes=1))
    with pytest.raises(PublicationError) as exc:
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


def test_export_markdown_converts_html_that_kept_no_source(svc):
    pub = _create(svc, content={"html": "<h1>Converted</h1><p>body</p>"})
    filename, content_type, body, kind = svc.export_markdown(pub["id"])
    assert kind in ("converted", "none")
    if kind == "converted":
        assert filename.endswith(".md") and "Converted" in body
    else:
        assert filename.endswith(".html")
    assert content_type


def test_the_export_counter_is_charged_only_for_a_named_client(make_svc):
    svc = make_svc(limits=_limits(max_exports_per_hour=1))
    pub = _create(svc, content={"markdown": "# Hello\n"})
    svc.export_markdown(pub["id"], client_key="1.2.3.4")
    with pytest.raises(PublicationError) as exc:
        svc.export_markdown(pub["id"], client_key="1.2.3.4")
    assert exc.value.code == "quota_exceeded"
    svc.export_markdown(pub["id"], client_key="5.6.7.8")
    svc.export_markdown(pub["id"])  # unmetered without a client key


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


def test_a_design_system_ref_is_validated_once_at_submit_time(svc):
    ds_id = _design_system(svc)
    pub = _create(svc, design_system_ref=f"{ds_id}@1")
    assert pub["design_system_ref"] == f"{ds_id}@1"
    assert svc.repo.get_version(pub["id"], 1)["design_system_ref"] == f"{ds_id}@1"
    # a slug resolves too, and provenance survives the design system's deletion
    assert _create(svc, design_system_ref="agnes-brand@1")["design_system_ref"] == "agnes-brand@1"
    svc.design_systems.delete(ds_id)
    assert svc.repo.get(pub["id"])["design_system_ref"] == f"{ds_id}@1"


def test_a_bad_design_system_ref_is_refused(svc):
    ds_id = _design_system(svc)
    for ref in ("nope", ds_id, f"{ds_id}@2", "missing@1", f"{ds_id}@x", "a" * 80 + "@1"):
        with pytest.raises(PublicationError) as exc:
            _create(svc, design_system_ref=ref)
        assert exc.value.code == "design_system_invalid" and exc.value.status == 422


def test_a_live_version_without_a_design_system_clears_the_publications_ref(svc):
    ds_id = _design_system(svc)
    pub = _create(svc, design_system_ref=f"{ds_id}@1")
    _submit(svc, pub)
    assert svc.repo.get(pub["id"])["design_system_ref"] is None


# -- reader urls and usage ----------------------------------------------


def test_reader_urls_cover_the_five_reader_entry_points(svc):
    pub = _create(svc)
    base = f"https://{HOST}/p/{pub['share_id']}"
    assert svc.reader_urls(pub) == {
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
    assert report["instance"]["publications"] == 1 and report["instance"]["versions"] == 2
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
    assert code not in key and key.startswith("publications:handoff:")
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
    assert CODE_STATUS["finalized"] == CODE_STATUS["retention_full"] == CODE_STATUS["stale_head"] == 409
    assert CODE_STATUS["quota_exceeded"] == 429
    assert CODE_STATUS["too_large"] == 413
    assert CODE_STATUS["anchor_not_found"] == CODE_STATUS["design_system_invalid"] == 422
    assert CODE_STATUS["invalid_state"] == 409
    assert CODE_STATUS["external_access_denied"] == 403
    assert CODE_STATUS["password_required"] == 401
    assert CODE_STATUS["password_wrong"] == 403
    body = PublicationError("storage_failed", 503, "nope", hint="retry").as_dict()
    assert body == {"error": "storage_failed", "message": "nope", "hint": "retry"}


# -- review B-2: deleting a live version needs manage --------------------------


def test_delete_live_version_requires_manage(svc):
    pub = _create(svc)
    _submit(svc, pub)  # v2, live, head moves to 2
    with pytest.raises(PublicationError) as exc:
        svc.delete_live_version(actor={"id": "u2", "level": "contribute"}, publication_id=pub["id"], number=1)
    assert exc.value.code == "insufficient_level"
    assert svc.repo.get_version(pub["id"], 1)["state"] == "live"
    svc.delete_live_version(actor=U1, publication_id=pub["id"], number=1)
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

    svc.update_settings(actor=U1, publication_id=pub["id"], accept_versions_mode="anyone")
    v2 = svc.submit_version(
        actor=U1,
        publication_id=pub["id"],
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


def test_invalid_queries_leave_no_artifact_behind(svc, catalog):
    with pytest.raises(PublicationError) as exc:
        _create(svc, queries=[{"name": "Bad Name", "sql": "SELECT 1"}])
    assert exc.value.code == "invalid_queries"
    assert svc.repo.list_all() == []


def test_a_remote_table_is_refused_until_the_artifact_allows_it(svc, catalog):
    remote = [{"name": "sessions", "sql": "SELECT * FROM web_sessions"}]
    with pytest.raises(PublicationError) as exc:
        _create(svc, queries=remote)
    assert exc.value.code == "invalid_queries"

    pub = _create(svc)
    svc.repo.set_data_settings(pub["id"], remote_allowed=True)
    svc.update_settings(actor=U1, publication_id=pub["id"], accept_versions_mode="anyone")
    version = svc.submit_version(
        actor=U1,
        publication_id=pub["id"],
        content={"html": "<p>b</p>"},
        note=None,
        base_version=1,
        title=None,
        design_system_ref=None,
        queries=remote,
    )
    assert version["queries_key"]


def test_promote_revalidates_a_proposals_queries_against_current_settings(svc, catalog):
    """A proposal validated while remote tables were allowed must not become
    the head after they were switched off — every data request would fail."""
    remote = [{"name": "sessions", "sql": "SELECT * FROM web_sessions"}]
    pub = _create(svc, accept_versions_mode="shared")
    svc.repo.set_data_settings(pub["id"], remote_allowed=True)
    proposal = _submit(svc, pub, actor={"id": "u2", "level": "contribute"}, queries=remote)
    assert proposal["state"] == "proposed"
    svc.repo.set_data_settings(pub["id"], remote_allowed=False)

    with pytest.raises(PublicationError) as exc:
        svc.promote(actor=U1, publication_id=pub["id"], number=proposal["number"])
    assert exc.value.code == "invalid_queries" and exc.value.status == 422
    assert svc.repo.get(pub["id"])["head_version"] == 1
    assert svc.repo.get_version(pub["id"], proposal["number"])["state"] == "proposed"

    svc.repo.set_data_settings(pub["id"], remote_allowed=True)
    promoted = svc.promote(actor=U1, publication_id=pub["id"], number=proposal["number"])
    assert promoted["head_version"] == proposal["number"]


def test_shared_data_needs_an_account_whose_audience_covers_the_sharing(svc, catalog, monkeypatch):
    # Instance-scoped on purpose: a public link reaches Everyone, which no
    # account below may serve (see the next test).
    pub = _create(svc, queries=_QUERIES, visibility="instance", instance_audience="shared")
    monkeypatch.setattr(
        "src.repositories.resource_grants_repo",
        lambda: _FakeGrants([{"resource_type": "publication", "resource_id": pub["id"], "group_id": "Finance"}]),
        raising=False,
    )
    monkeypatch.setattr(
        "src.repositories.users_repo",
        lambda: _FakeUsers({"svc_sales": ["Sales"], "svc_all": ["Sales", "Finance"], "plain": None}),
        raising=False,
    )

    for identity in ("svc_sales", "plain"):
        with pytest.raises(PublicationError) as exc:
            svc.set_data_settings(
                actor=U1, publication_id=pub["id"], data_mode="shared", data_identity_user_id=identity
            )
        assert exc.value.code == "audience_exceeded"
        assert exc.value.status == 409
    assert svc.data_settings(pub["id"])["data_mode"] == "none"

    settings = svc.set_data_settings(
        actor=U1, publication_id=pub["id"], data_mode="shared", data_identity_user_id="svc_all"
    )
    assert settings["data_mode"] == "shared" and settings["data_identity_user_id"] == "svc_all"


def test_a_public_or_instance_wide_artifact_counts_as_shared_with_everyone(svc, catalog, monkeypatch):
    pub = _create(svc, queries=_QUERIES)  # public + everyone
    monkeypatch.setattr("src.repositories.resource_grants_repo", lambda: _FakeGrants([]), raising=False)
    monkeypatch.setattr(
        "src.repositories.users_repo",
        lambda: _FakeUsers({"svc_sales": ["Sales"], "svc_everyone": ["Everyone-id"]}),
        raising=False,
    )
    monkeypatch.setattr("src.artifacts.audience.everyone_group_id", lambda: "Everyone-id")
    with pytest.raises(PublicationError) as exc:
        svc.set_data_settings(actor=U1, publication_id=pub["id"], data_mode="shared", data_identity_user_id="svc_sales")
    assert exc.value.code == "audience_exceeded"
    svc.set_data_settings(actor=U1, publication_id=pub["id"], data_mode="shared", data_identity_user_id="svc_everyone")

    narrow = _create(svc, queries=_QUERIES, visibility="instance", instance_audience="shared")
    svc.set_data_settings(actor=U1, publication_id=narrow["id"], data_mode="shared", data_identity_user_id="svc_sales")
    generation = svc.data_settings(narrow["id"])["share_generation"]
    for widen in (
        lambda: svc.update_settings(actor=U1, publication_id=narrow["id"], instance_audience="everyone"),
        lambda: svc.set_visibility(actor=U1, publication_id=narrow["id"], visibility="public"),
    ):
        with pytest.raises(PublicationError) as exc:
            widen()
        assert exc.value.code == "audience_exceeded" and exc.value.status == 409
    assert svc.data_settings(narrow["id"])["share_generation"] == generation


def test_a_change_of_reach_bumps_the_share_generation(svc):
    pub = _create(svc, visibility="instance", instance_audience="shared")
    before = svc.data_settings(pub["id"])["share_generation"]
    svc.update_settings(actor=U1, publication_id=pub["id"], instance_audience="everyone")
    middle = svc.data_settings(pub["id"])["share_generation"]
    assert middle > before
    svc.update_settings(actor=U1, publication_id=pub["id"], title="Same reach")
    assert svc.data_settings(pub["id"])["share_generation"] == middle
    svc.set_visibility(actor=U1, publication_id=pub["id"], visibility="public")
    assert svc.data_settings(pub["id"])["share_generation"] > middle


def test_trashing_bumps_the_share_generation_so_a_restore_does_not_revive_tokens(svc):
    pub = _create(svc, visibility="instance", instance_audience="shared")
    before = svc.data_settings(pub["id"])["share_generation"]
    svc.trash(actor=U1, publication_id=pub["id"])
    svc.restore(actor=U1, publication_id=pub["id"])
    assert svc.data_settings(pub["id"])["share_generation"] > before


def test_a_partial_data_settings_update_keeps_the_backing_account(svc, catalog, monkeypatch):
    pub = _create(svc, queries=_QUERIES, visibility="instance", instance_audience="shared")
    monkeypatch.setattr(
        "src.repositories.users_repo", lambda: _FakeUsers({"svc_all": ["Sales", "Finance"]}), raising=False
    )
    svc.set_data_settings(actor=U1, publication_id=pub["id"], data_mode="shared", data_identity_user_id="svc_all")
    settings = svc.set_data_settings(actor=U1, publication_id=pub["id"], data_mode="shared", remote_allowed=True)
    assert settings["data_identity_user_id"] == "svc_all" and settings["remote_allowed"] is True
    # Switching to a mode without an account clears it.
    settings = svc.set_data_settings(actor=U1, publication_id=pub["id"], data_mode="viewer")
    assert settings["data_identity_user_id"] is None


def test_shared_data_without_a_backing_account_is_refused(svc, catalog):
    pub = _create(svc, queries=_QUERIES)
    with pytest.raises(PublicationError) as exc:
        svc.set_data_settings(actor=U1, publication_id=pub["id"], data_mode="shared")
    assert exc.value.code == "invalid_content"


def test_the_viewer_mode_and_the_cadence_floor(svc, catalog):
    pub = _create(svc, queries=_QUERIES)
    settings = svc.set_data_settings(
        actor=U1, publication_id=pub["id"], data_mode="viewer", refresh_min_interval_s=120, remote_allowed=True
    )
    assert settings["data_mode"] == "viewer"
    assert settings["refresh_min_interval_s"] == 120
    assert settings["remote_allowed"] is True

    with pytest.raises(PublicationError) as exc:
        svc.set_data_settings(actor=U1, publication_id=pub["id"], refresh_min_interval_s=5)
    assert exc.value.code == "invalid_content"
    assert svc.data_settings(pub["id"])["refresh_min_interval_s"] == 120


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


# -- ninth review: every change in a subscribed domain notifies ----------------


@pytest.fixture
def notified(svc, monkeypatch):
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(svc, "notify_changed", lambda pub_id, kind: calls.append((pub_id, kind)))
    return calls


def test_set_head_notifies_version(svc, notified):
    pub = _create(svc)
    _submit(svc, pub)
    notified.clear()
    svc.set_head(actor=U1, publication_id=pub["id"], mode="pinned", number=1)
    assert notified == [(pub["id"], "version")]


def test_delete_live_version_notifies_version(svc, notified):
    pub = _create(svc)
    _submit(svc, pub)
    notified.clear()
    svc.delete_live_version(actor=U1, publication_id=pub["id"], number=1)
    assert notified == [(pub["id"], "version")]


def test_reject_or_withdraw_notifies_proposal(svc, notified):
    pub = _create(svc, accept_versions_mode="shared")
    proposal = _submit(svc, pub, actor={"id": "u2", "level": "contribute"})
    notified.clear()
    svc.reject_or_withdraw(actor=U1, publication_id=pub["id"], number=proposal["number"])
    assert notified == [(pub["id"], "proposal")]


def test_resolve_and_delete_thread_notify_comment(svc, notified):
    pub = _create(svc, content={"html": "<p>Revenue grew 12%</p>"})
    thread = _thread(svc, pub)
    notified.clear()
    svc.resolve(actor_or_guest=U1, publication_id=pub["id"], thread_id=thread["id"])
    assert notified == [(pub["id"], "comment")]
    svc.delete_thread(actor_or_guest=U1, publication_id=pub["id"], thread_id=thread["id"])
    assert notified == [(pub["id"], "comment"), (pub["id"], "comment")]


def test_a_refused_change_does_not_notify(svc, notified):
    pub = _create(svc)
    notified.clear()
    with pytest.raises(PublicationError):
        svc.delete_live_version(actor=U1, publication_id=pub["id"], number=1)  # the head
    assert notified == []


@pytest.mark.parametrize("first", ["data_settings", "sharing"])
def test_a_share_and_a_data_settings_change_cannot_both_pass_against_the_old_state(svc, catalog, monkeypatch, first):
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
    grants = _FakeGrants([{"resource_type": "publication", "resource_id": pub["id"], "group_id": "Finance"}])
    monkeypatch.setattr("src.repositories.resource_grants_repo", lambda: grants, raising=False)
    monkeypatch.setattr("src.repositories.users_repo", lambda: _FakeUsers({"svc_fin": ["Finance"]}), raising=False)
    monkeypatch.setattr("src.repositories.publications_repo", lambda: svc.repo, raising=False)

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
            svc.set_data_settings(
                actor=U1, publication_id=pub["id"], data_mode="shared", data_identity_user_id="svc_fin"
            )
            outcomes["data_settings"] = "ok"
        except PublicationError as exc:
            outcomes["data_settings"] = exc.code

    def add_sales() -> None:
        # The publication branch of PUT /api/sharing, minus auth: the lock,
        # the audience guard against the re-read row, then the grant write.
        try:
            with sharing._publication_reach_lock("publication", pub["id"]):
                sharing._guard_publication_audience(pub["id"], ["Finance", "Sales"])
                if first == "sharing":
                    inside.set()
                    release.wait(5)
                grants.rows.append({"resource_type": "publication", "resource_id": pub["id"], "group_id": "Sales"})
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
