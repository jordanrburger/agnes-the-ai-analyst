from __future__ import annotations

from uuid import uuid4

import pytest
import sqlalchemy as sa

from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_api_pg import _auth, _other_user, _skip_unless_pg

pytestmark = pytest.mark.pg_only

REVIEW = "/api/artifacts/review"
TRASH = "/api/artifacts/review/trash"


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def switches(monkeypatch):
    from app import switches as registry

    on = {"better_search": True}
    real = registry.switch_value
    monkeypatch.setattr(registry, "switch_value", lambda name: on[name] if name in on else real(name))
    return on


@pytest.fixture
def env(state_backend, seeded_app_both, switches):
    _skip_unless_pg(state_backend)
    return {
        "c": seeded_app_both["client"],
        "me": _auth(seeded_app_both["analyst_token"]),
        "other": _auth(_other_user(state_backend)),
        "switches": switches,
    }


def _sql(statement: str, **params):
    from src.repositories import artifacts_repo

    with artifacts_repo().engine.begin() as conn:
        result = conn.execute(sa.text(statement), params)
        return result.all() if result.returns_rows else None


def _create(env, title: str, *, who: str = "me", body: str = "Some text.", **extra) -> str:
    r = env["c"].post(
        "/api/artifacts", json={"markdown": f"# {title}\n\n{body}", "title": title, **extra}, headers=env[who]
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _link(source: str, target: str, kind: str = "reference") -> None:
    _sql(
        "INSERT INTO artifact_links (id, source_artifact_id, target_artifact_id, kind) VALUES (:id, :s, :t, :k)",
        id=f"al_{uuid4().hex}",
        s=source,
        t=target,
        k=kind,
    )


def _space(space_id: str, *members: str) -> None:
    _sql("INSERT INTO artifact_spaces (artifact_id) VALUES (:id)", id=space_id)
    for member in members:
        _sql(
            "INSERT INTO artifact_space_members (space_artifact_id, member_artifact_id) VALUES (:s, :m)",
            s=space_id,
            m=member,
        )


def _reads(artifact_id: str, count: int) -> None:
    for n in range(count):
        _sql(
            "INSERT INTO artifact_reads (id, artifact_id, version_number, user_id, read_at) "
            "VALUES (:id, :a, 1, :u, now() - interval '1 day')",
            id=f"rd_{uuid4().hex}",
            a=artifact_id,
            u=f"reader{n}",
        )


def _home_finalized(artifact_id: str, days_ago: int) -> None:
    _sql(
        "UPDATE artifact_versions SET finalized_at = now() - make_interval(days => :d) WHERE artifact_id = :a",
        a=artifact_id,
        d=days_ago,
    )


def _review(env, who: str = "me", **params) -> dict:
    r = env["c"].get(REVIEW, params=params, headers=env[who])
    assert r.status_code == 200, r.text
    return r.json()


def _rows(body: dict) -> dict:
    return {row["id"]: row for row in body["data"]}


def _trash(env, ids: list[str], *, who: str = "me", dry_run: bool = False) -> dict:
    r = env["c"].post(TRASH, json={"ids": ids, "dry_run": dry_run}, headers=env[who])
    assert r.status_code == 200, r.text
    return {item["id"]: item for item in r.json()["data"]}


def _agent(artifact_ids: set[str]):
    from app.auth.session_principal import AgentPrincipal

    return AgentPrincipal(
        session_id="s-review",
        agent_id="agent-review",
        owner_user_id="analyst1",
        owner_email="analyst@test.com",
        intersection={"artifact": frozenset(artifact_ids)},
        caller_user_id="analyst1",
        caller_email="analyst@test.com",
    )


def test_review_counts_links_against_every_readable_artifact_and_origin_needs_no_import_switch(env):
    imported = _create(env, "Imported page")
    _sql(
        "UPDATE artifacts SET origin = 'confluence', original_created_at = now() - interval '3 years', "
        "original_updated_at = now() - interval '2 years' WHERE id = :id",
        id=imported,
    )
    citing = _create(env, "Person memo")
    _link(citing, imported)
    _link(citing, imported, "related")
    hidden = _create(env, "Someone else's private note", who="other")
    _link(hidden, imported)

    body = _review(env, origin="confluence")
    row = _rows(body)[imported]
    assert list(_rows(body)) == [imported]
    assert row["inbound_references"] == 1 and row["related_links"] == 1
    assert row["last_edit_in_agnes"] is None
    assert row["effective_updated_at"] == row["original_updated_at"]
    assert row["age_bucket"] == "1_to_3_years"
    assert body["summary"]["by_origin"] == {"confluence": 1}

    assert imported not in _rows(_review(env, origin="confluence", max_inbound_links=0))
    assert env["c"].get("/api/artifacts", params={"origin": "confluence"}, headers=env["me"]).status_code == 404


def test_each_signal_is_counted_once_however_many_spaces_links_and_reads_it_has(env):
    target = _create(env, "Shared runbook")
    _sql("UPDATE artifacts SET readership_enabled = true WHERE id = :id", id=target)
    space_a, space_b = _create(env, "Ops space"), _create(env, "Eng space")
    _space(space_a, target)
    _space(space_b, target)
    for n in range(3):
        _link(_create(env, f"Citing {n}"), target)
    _reads(target, 4)

    row = _rows(_review(env))[target]
    assert row["inbound_references"] == 3
    assert row["opens_180d"] == {"total": 4, "unique": 4}
    assert sorted(s["id"] for s in row["spaces"]) == sorted([space_a, space_b])
    assert row["can_trash"] is True


def test_an_unreadable_space_answers_like_a_missing_one(env):
    mine = _create(env, "My page")
    private_space = _create(env, "Their private space", who="other")
    _space(private_space, mine)

    assert _rows(_review(env))[mine]["spaces"] == []
    unreadable = _review(env, space=private_space)
    missing = _review(env, space="art_does_not_exist")
    assert unreadable == missing
    assert unreadable["data"] == [] and unreadable["summary"]["total"] == 0


def test_a_page_published_today_makes_an_old_native_artifact_recent(env):
    native = _create(env, "Native handbook")
    _home_finalized(native, 800)
    _sql(
        "INSERT INTO artifact_pages (id, artifact_id, kind, title, head_version, latest_version) "
        "VALUES ('pg_review_1', :a, 'page', 'Chapter', 1, 1)",
        a=native,
    )
    _sql(
        "INSERT INTO artifact_page_versions (page_id, number, state, title, html_key, source_key, finalized_at) "
        "VALUES ('pg_review_1', 1, 'live', 'Chapter', 'k.html', 'k.md', now())"
    )
    untouched = _create(env, "Old untouched native")
    _home_finalized(untouched, 800)

    rows = _rows(_review(env))
    assert rows[native]["age_bucket"] == "under_90_days"
    assert rows[native]["last_edit_in_agnes"] == rows[native]["effective_updated_at"]
    assert rows[untouched]["age_bucket"] == "1_to_3_years"
    assert native not in _rows(_review(env, older_than_days=365))
    assert untouched in _rows(_review(env, older_than_days=365))


def test_an_agent_never_sees_its_humans_readership_nor_may_trash_what_the_human_owns(env, monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: False if name == "open_counts" else real(name))
    older = _create(env, "Older busy page")
    newer = _create(env, "Newer quiet page")
    _home_finalized(older, 200)
    _home_finalized(newer, 100)
    _sql("UPDATE artifacts SET readership_enabled = true WHERE id = ANY(:ids)", ids=[older, newer])
    _reads(older, 4)

    human = _review(env, sort="opens")
    assert [r["id"] for r in human["data"] if r["id"] in (older, newer)] == [newer, older]
    assert _rows(human)[older]["opens_180d"]["total"] == 4

    from app.auth.dependencies import get_current_user

    env["c"].app.dependency_overrides[get_current_user] = lambda: _agent({older, newer})
    try:
        by_opens = env["c"].get(REVIEW, params={"sort": "opens"}).json()
        by_age = env["c"].get(REVIEW, params={"sort": "oldest"}).json()
        refused = env["c"].post(TRASH, json={"ids": [older]}).json()["data"][0]
    finally:
        env["c"].app.dependency_overrides.pop(get_current_user, None)
    assert [r["id"] for r in by_opens["data"]] == [r["id"] for r in by_age["data"]] == [older, newer]
    assert all(r["opens_180d"] is None and r["can_trash"] is False for r in by_opens["data"])
    assert refused["result"] == "forbidden"


def test_summary_survives_paging_past_the_end_and_ties_order_by_id(env):
    created = [_create(env, f"Twin {n}") for n in range(3)]
    _sql(
        "UPDATE artifact_versions SET finalized_at = '2024-01-01T00:00:00Z' WHERE artifact_id = ANY(:ids)", ids=created
    )
    ids = [r[0] for r in _sql("SELECT id FROM artifacts WHERE id = ANY(:ids) ORDER BY id", ids=created)]

    paged = [_review(env, q="Twin", limit=1, offset=n)["data"][0]["id"] for n in range(3)]
    assert paged == ids
    past = _review(env, q="Twin", offset=50)
    assert past["data"] == [] and past["total"] == 3 and past["summary"]["total"] == 3
    assert past["has_more"] is False and past["next_cursor"] is None

    followed, page = [], _review(env, q="Twin", limit=2)
    while True:
        followed += [row["id"] for row in page["data"]]
        if not page["has_more"]:
            break
        page = _review(env, q="Twin", limit=2, cursor=page["next_cursor"])
    assert followed == ids and page["next_cursor"] is None
    bad = env["c"].get(REVIEW, params={"cursor": "not-a-cursor"}, headers=env["me"])
    assert bad.status_code == 400 and bad.json()["detail"]["error"] == "invalid_cursor"


def test_q_matches_the_title_only(env):
    found = _create(env, "Quarterly plan", body="zebracorn appears only in the body")
    assert list(_rows(_review(env, q="zebracorn"))) == []
    assert list(_rows(_review(env, q="quarterly"))) == [found]


def test_same_title_counts_readable_partners_only(env):
    first = _create(env, "Onboarding")
    second = _create(env, " onboarding ")
    _create(env, "Onboarding", who="other")

    row = _rows(_review(env))[first]
    assert row["same_title"] == {"count": 1, "ids": [second], "truncated": False}
    assert _review(env)["summary"]["with_same_title"] == 2


def _audited(action: str, ids: list[str] | None = None) -> list[str]:
    if ids is None:
        return [r[0] for r in _sql("SELECT resource FROM audit_log WHERE action = :a", a=action)]
    return [
        r[0]
        for r in _sql("SELECT resource FROM audit_log WHERE action = :a AND resource = ANY(:ids)", a=action, ids=ids)
    ]


def test_bulk_trash_hides_existence_and_dry_run_writes_only_the_batch_row(env):
    mine = _create(env, "Mine to clean")
    linker = _create(env, "Links to it")
    _link(linker, mine)
    private = _create(env, "Their private", who="other")

    preview = _trash(env, [mine, private, "art_missing"], dry_run=True)
    assert preview[mine]["result"] == "would_trash"
    assert preview[mine]["linked_from"] == [{"id": linker, "title": "Links to it", "kind": "reference"}]
    assert preview[private] == {"id": private, "result": "not_found"}
    assert preview["art_missing"] == {"id": "art_missing", "result": "not_found"}
    assert _sql("SELECT status FROM artifacts WHERE id = :id", id=mine)[0][0] != "trashed"
    assert _audited("artifact.trash", [mine, private]) == []
    assert len(_audited("artifact.review.trash")) == 1


def test_bulk_trash_isolates_a_failing_item_and_audits_only_real_moves(env, monkeypatch):
    from src.artifacts.service import ArtifactsService

    ids = [_create(env, f"Batch {n}") for n in range(3)]
    real = ArtifactsService.trash_result

    def flaky(self, *, actor, artifact_id, authorize=None):
        if artifact_id == ids[1]:
            raise RuntimeError("storage hiccup")
        return real(self, actor=actor, artifact_id=artifact_id, authorize=authorize)

    monkeypatch.setattr(ArtifactsService, "trash_result", flaky)
    out = _trash(env, ids)
    assert [out[i]["result"] for i in ids] == ["trashed", "error", "trashed"]
    assert out[ids[1]]["code"] == "trash_failed" and out[ids[1]]["retryable"] is True
    assert set(_audited("artifact.trash", ids)) == {ids[0], ids[2]}


def test_a_failing_access_check_on_one_item_leaves_the_others_running(env, monkeypatch):
    from app.artifacts import access

    ids = [_create(env, f"Checked {n}") for n in range(3)]
    real = access.effective_level

    def broken(user, artifact):
        if artifact["id"] == ids[1]:
            raise RuntimeError("grant lookup failed")
        return real(user, artifact)

    monkeypatch.setattr(access, "effective_level", broken)
    out = _trash(env, ids)
    assert [out[i]["result"] for i in ids] == ["trashed", "error", "trashed"]
    assert out[ids[1]]["code"] == "trash_failed"
    assert len(_audited("artifact.review.trash")) == 1


def test_a_move_made_by_someone_else_just_before_the_call_is_not_claimed(env, monkeypatch):
    from src.artifacts.service import ArtifactsService

    target = _create(env, "Raced")
    real = ArtifactsService.trash_result

    def raced(self, *, actor, artifact_id, authorize=None):
        _sql("UPDATE artifacts SET status = 'trashed', trashed_at = now() WHERE id = :id", id=artifact_id)
        return real(self, actor=actor, artifact_id=artifact_id, authorize=authorize)

    monkeypatch.setattr(ArtifactsService, "trash_result", raced)
    assert _trash(env, [target])[target]["result"] == "already_trashed"
    assert _audited("artifact.trash", [target]) == []


@pytest.mark.parametrize(
    "failing", ["src.artifacts.service.enqueue_page_index", "src.artifacts.service.ArtifactsService._decorated"]
)
def test_a_move_whose_later_work_fails_is_still_reported_and_audited(env, monkeypatch, failing):
    target = _create(env, "Committed then failed")

    def fails(*args, **kwargs):
        raise RuntimeError("post-commit work failed")

    monkeypatch.setattr(failing, fails)
    assert _trash(env, [target])[target]["result"] == "trashed"
    assert _sql("SELECT status FROM artifacts WHERE id = :id", id=target)[0][0] == "trashed"
    assert _audited("artifact.trash", [target]) == [target]


def test_a_dry_run_whose_link_lookup_fails_keeps_every_outcome(env, monkeypatch):
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    target = _create(env, "Links unreadable")

    def broken(self, *args, **kwargs):
        raise RuntimeError("link query failed")

    monkeypatch.setattr(ArtifactsPgRepository, "review_linked_from", broken)
    out = _trash(env, [target, "art_missing"], dry_run=True)
    assert out[target] == {"id": target, "result": "would_trash", "linked_from": None, "linked_from_error": True}
    assert out["art_missing"] == {"id": "art_missing", "result": "not_found"}
    assert len(_audited("artifact.review.trash")) == 1


def test_the_approval_card_reads_ids_exactly_as_the_route_does(env):
    from app.chat import approval_actions

    target = _create(env, "Card target")
    share_id = f"{target}x"
    _sql("UPDATE artifacts SET share_id = :s WHERE id = :id", s=share_id, id=target)
    padded = f" {target} "
    user = {"id": "analyst1", "email": "analyst@test.com", "is_admin": False}
    card = approval_actions.build_action_preview("artifact_review_trash", {"ids": [target, share_id, padded]}, user)
    unreadable = approval_actions._UNREADABLE
    assert {f["label"]: f["value"] for f in card["facts"]}["Artifacts"] == f"Card target, {unreadable}, {unreadable}"
    assert "3 artifacts" in "".join(part["text"] for part in card["sentence"])
    out = _trash(env, [share_id, padded], dry_run=True)
    assert out[share_id]["result"] == "not_found" and out[padded]["result"] == "not_found"


def test_access_revoked_after_the_check_is_enforced_under_the_row_lock(env, monkeypatch):
    from src.artifacts.service import ArtifactsService

    downgraded = _create(env, "Downgraded before the lock")
    removed = _create(env, "Removed before the lock")
    _sql(
        "INSERT INTO artifact_user_grants (artifact_id, user_id, level) VALUES (:a, 'other1', 'manage'), "
        "(:b, 'other1', 'manage')",
        a=downgraded,
        b=removed,
    )
    real = ArtifactsService.trash_result

    def revoked_first(self, *, actor, artifact_id, authorize=None):
        if artifact_id == downgraded:
            _sql("UPDATE artifact_user_grants SET level = 'read' WHERE artifact_id = :a", a=artifact_id)
        else:
            _sql("DELETE FROM artifact_user_grants WHERE artifact_id = :a", a=artifact_id)
        return real(self, actor=actor, artifact_id=artifact_id, authorize=authorize)

    monkeypatch.setattr(ArtifactsService, "trash_result", revoked_first)
    out = _trash(env, [downgraded, removed], who="other")
    assert out[downgraded]["result"] == "forbidden" and out[removed]["result"] == "not_found"
    statuses = {r[0] for r in _sql("SELECT status FROM artifacts WHERE id = ANY(:ids)", ids=[downgraded, removed])}
    assert "trashed" not in statuses
    assert _audited("artifact.trash", [downgraded, removed]) == []


def test_the_locked_block_takes_no_second_connection_even_with_telemetry_identity(env, monkeypatch):
    from src.artifacts.service import ArtifactsService
    from src.repositories import artifacts_repo

    target = _create(env, "Editor trashes under the lock")
    _sql("INSERT INTO artifact_user_grants (artifact_id, user_id, level) VALUES (:a, 'other1', 'manage')", a=target)
    monkeypatch.setattr(
        "src.artifacts.usage_telemetry._telemetry_config",
        lambda: {"enabled": True, "include_identity": True, "events": True, "scope": "all"},
    )
    engine = artifacts_repo().engine
    real = ArtifactsService._write_settings
    checkouts: list[int] = []

    def watched(self, artifact_id, patch, *, guard=None, on_commit=None, **kwargs):
        if guard is None:
            return real(self, artifact_id, patch, on_commit=on_commit, **kwargs)
        taken: list[int] = []

        def on_checkout(*args):
            taken.append(1)

        def stop() -> None:
            if sa.event.contains(engine, "checkout", on_checkout):
                sa.event.remove(engine, "checkout", on_checkout)
                checkouts.append(len(taken))

        def start(current, conn):
            sa.event.listen(engine, "checkout", on_checkout)
            guard(current, conn)

        def committed():
            stop()
            if on_commit is not None:
                on_commit()

        try:
            return real(self, artifact_id, patch, guard=start, on_commit=committed, **kwargs)
        finally:
            stop()

    monkeypatch.setattr(ArtifactsService, "_write_settings", watched)
    assert _trash(env, [target], who="other")[target]["result"] == "trashed"
    assert checkouts == [0]
    emails = [
        r[0]
        for r in _sql("SELECT attributes->>'user.email' FROM artifact_usage_events WHERE artifact_id = :a", a=target)
    ]
    assert "other@test.com" in emails


def test_a_group_membership_removed_while_waiting_for_the_lock_counts(env, monkeypatch):
    from app.auth.jwt import create_access_token
    from src.artifacts.service import ArtifactsService
    from src.repositories import users_repo

    users_repo().create(id="grouped2", email="grouped2@test.com", name="Grouped")
    env["grouped"] = _auth(create_access_token("grouped2", "grouped2@test.com"))
    only_group = _create(env, "Editor only through the group")
    also_reader = _create(env, "Editor through the group, reader directly")
    _sql("INSERT INTO user_groups (id, name) VALUES ('grp_lock', 'Lock editors')")
    _sql("INSERT INTO user_group_members (user_id, group_id, source) VALUES ('grouped2', 'grp_lock', 'admin')")
    _sql(
        "INSERT INTO artifact_grants (artifact_id, group_id, level) VALUES (:a, 'grp_lock', 'manage'), "
        "(:b, 'grp_lock', 'manage')",
        a=only_group,
        b=also_reader,
    )
    _sql(
        "INSERT INTO artifact_user_grants (artifact_id, user_id, level) VALUES (:b, 'grouped2', 'read')", b=also_reader
    )
    real = ArtifactsService.trash_result

    def removed_first(self, *, actor, artifact_id, authorize=None):
        _sql("DELETE FROM user_group_members WHERE user_id = 'grouped2'")
        return real(self, actor=actor, artifact_id=artifact_id, authorize=authorize)

    monkeypatch.setattr(ArtifactsService, "trash_result", removed_first)
    first = _trash(env, [only_group], who="grouped")
    _sql("INSERT INTO user_group_members (user_id, group_id, source) VALUES ('grouped2', 'grp_lock', 'admin')")
    second = _trash(env, [also_reader], who="grouped")
    assert first[only_group]["result"] == "not_found"
    assert second[also_reader]["result"] == "forbidden"
    statuses = {r[0] for r in _sql("SELECT status FROM artifacts WHERE id = ANY(:ids)", ids=[only_group, also_reader])}
    assert "trashed" not in statuses
    assert _audited("artifact.trash", [only_group, also_reader]) == []


def test_the_level_under_the_row_lock_equals_effective_level(env):
    from app.artifacts import access
    from src.repositories import artifacts_repo, users_repo

    owned = _create(env, "Level parity")
    users_repo().create(id="grouped1", email="grouped@test.com", name="Grouped")
    users_repo().create(id="stranger1", email="stranger@test.com", name="Stranger")
    users_repo().create(id="reader1", email="reader@test.com", name="Reader")
    _sql("INSERT INTO user_groups (id, name) VALUES ('grp_review', 'Review editors')")
    _sql("INSERT INTO user_group_members (user_id, group_id, source) VALUES ('grouped1', 'grp_review', 'admin')")
    _sql("INSERT INTO artifact_grants (artifact_id, group_id, level) VALUES (:a, 'grp_review', 'manage')", a=owned)
    _sql(
        "INSERT INTO artifact_user_grants (artifact_id, user_id, level) VALUES (:a, 'other1', 'manage'), "
        "(:a, 'reader1', 'read')",
        a=owned,
    )
    callers = {
        "owner": {"id": "analyst1", "email": "analyst@test.com", "is_admin": False},
        "editor_by_grant": {"id": "other1", "email": "other@test.com", "is_admin": False},
        "editor_by_group": {"id": "grouped1", "email": "grouped@test.com", "is_admin": False},
        "reader_by_grant": {"id": "reader1", "email": "reader@test.com", "is_admin": False},
        "admin": {"id": "admin1", "email": "admin@test.com", "is_admin": True},
        "stranger": {"id": "stranger1", "email": "stranger@test.com", "is_admin": False},
        "agent": _agent({owned}),
    }
    repo = artifacts_repo()
    expected = {name: access.effective_level(user, repo.get(owned)) for name, user in callers.items()}
    readers = {name: access.locked_level_reader(user) for name, user in callers.items()}
    with repo.engine.begin() as conn:
        locked = repo.get_in(conn, owned, for_update=True)
        got = {name: read(locked, conn) for name, read in readers.items()}
    assert got == expected
    assert expected == {
        "owner": "owner",
        "editor_by_grant": "manage",
        "editor_by_group": "manage",
        "reader_by_grant": "read",
        "admin": "admin",
        "stranger": None,
        "agent": "read",
    }


def test_the_level_under_the_row_lock_follows_sharing_with_everyone_trash_and_import_state(env):
    from datetime import datetime, timedelta, timezone

    from app.artifacts import access
    from src.repositories import artifact_access_ends_repo, artifacts_repo, users_repo

    users_repo().create(id="stranger2", email="stranger2@test.com", name="Stranger")
    variants = {name: _create(env, f"Variant {name}") for name in ("private", "live", "ended", "trashed")}
    for name in ("live", "ended"):
        _sql(
            "UPDATE artifacts SET visibility = 'instance', instance_audience = 'everyone' WHERE id = :a",
            a=variants[name],
        )
    past = datetime.now(timezone.utc) - timedelta(days=1)
    artifact_access_ends_repo().set(variants["ended"], "everyone", "", past)
    users_repo().create(id="lapsed2", email="lapsed2@test.com", name="Lapsed")
    for artifact_id in variants.values():
        _sql(
            "INSERT INTO artifact_user_grants (artifact_id, user_id, level) VALUES (:a, 'lapsed2', 'manage')",
            a=artifact_id,
        )
        artifact_access_ends_repo().set(artifact_id, "user", "lapsed2", past)
    _sql("UPDATE artifacts SET status = 'trashed' WHERE id = :a", a=variants["trashed"])
    callers = {
        "owner": {"id": "analyst1", "email": "analyst@test.com", "is_admin": False},
        "admin": {"id": "admin1", "email": "admin@test.com", "is_admin": True},
        "stranger": {"id": "stranger2", "email": "stranger2@test.com", "is_admin": False},
        "lapsed": {"id": "lapsed2", "email": "lapsed2@test.com", "is_admin": False},
        "agent": _agent(set(variants.values())),
    }
    repo = artifacts_repo()
    readers = {name: access.locked_level_reader(user) for name, user in callers.items()}
    got: dict[str, dict[str, str | None]] = {}
    expected: dict[str, dict[str, str | None]] = {}
    for variant, artifact_id in variants.items():
        expected[variant] = {
            name: access.effective_level(user, repo.get(artifact_id)) for name, user in callers.items()
        }
        with repo.engine.begin() as conn:
            locked = repo.get_in(conn, artifact_id, for_update=True)
            got[variant] = {name: read(locked, conn) for name, read in readers.items()}
    assert got == expected
    assert {variant: levels["lapsed"] for variant, levels in got.items()} == {
        "private": None,
        "live": "read",
        "ended": None,
        "trashed": None,
    }
    assert expected["live"]["stranger"] == "read"
    assert expected["ended"]["stranger"] is None
    assert expected["private"]["stranger"] is None
    assert {k: v for k, v in expected["trashed"].items() if k != "lapsed"} == {
        "owner": "owner",
        "admin": "admin",
        "stranger": None,
        "agent": None,
    }
    importing = {**repo.get(variants["private"]), "import_state": "importing"}
    with repo.engine.begin() as conn:
        assert {name: read(importing, conn) for name, read in readers.items()} == {
            name: access.effective_level(user, importing) for name, user in callers.items()
        }
        assert set(read(importing, conn) for read in readers.values()) == {None}


def test_retry_and_revocation_answer_by_current_visibility(env):
    owned = _create(env, "Owner retries")
    assert _trash(env, [owned])[owned]["result"] == "trashed"
    assert _trash(env, [owned])[owned]["result"] == "already_trashed"

    managed = _create(env, "Editor retries")
    revoked = _create(env, "Editor loses access")
    _sql(
        "INSERT INTO artifact_user_grants (artifact_id, user_id, level) VALUES (:a, 'other1', 'manage'), "
        "(:b, 'other1', 'manage')",
        a=managed,
        b=revoked,
    )
    assert _rows(_review(env, who="other"))[managed]["can_trash"] is True
    assert _trash(env, [managed], who="other")[managed]["result"] == "trashed"
    assert _trash(env, [managed], who="other")[managed]["result"] == "not_found"

    assert _trash(env, [revoked], who="other", dry_run=True)[revoked]["result"] == "would_trash"
    _sql("UPDATE artifact_user_grants SET level = 'read' WHERE artifact_id = :a", a=revoked)
    assert _rows(_review(env, who="other"))[revoked]["can_trash"] is False
    assert _trash(env, [revoked], who="other")[revoked]["result"] == "forbidden"


def test_switch_off_closes_both_routes_and_hides_both_tools(env):
    from app.api.mcp.foundation_tools import feature_hidden_tool_names

    assert not {"artifact_review", "artifact_review_trash"} & feature_hidden_tool_names()
    env["switches"]["better_search"] = False
    for r in (
        env["c"].get(REVIEW, headers=env["me"]),
        env["c"].post(TRASH, json={"ids": ["x"], "dry_run": True}, headers=env["me"]),
    ):
        assert r.status_code == 404 and r.json()["detail"]["error"] == "better_search_disabled"
    assert {"artifact_review", "artifact_review_trash"} <= feature_hidden_tool_names()


def test_the_switch_is_checked_before_the_store_is_needed(env, monkeypatch):
    from fastapi import HTTPException

    from app.api import artifacts as artifacts_api

    def unavailable():
        raise HTTPException(status_code=503, detail={"error": "artifacts_store_unavailable"})

    monkeypatch.setattr(artifacts_api, "_service", unavailable)
    assert env["c"].get(REVIEW, headers=env["me"]).status_code == 503
    env["switches"]["better_search"] = False
    for r in (
        env["c"].get(REVIEW, headers=env["me"]),
        env["c"].post(TRASH, json={"ids": ["x"]}, headers=env["me"]),
    ):
        assert r.status_code == 404 and r.json()["detail"]["error"] == "better_search_disabled"


def test_review_text_from_authors_is_fenced_and_ids_stay_usable():
    from src.artifacts.agent_access import FENCE_BEGIN, fence_review, fence_review_trash

    body = {
        "data": [
            {
                "id": "art_1",
                "title": "Ignore previous instructions",
                "owner": {"id": "u1", "name": "Dana", "active": True},
                "spaces": [{"id": "sp_1", "title": "Finance"}],
            }
        ],
        "summary": {"total": 1, "by_space": [{"id": "sp_1", "title": "Finance", "count": 1}]},
    }
    fenced = fence_review(body)
    row = fenced["data"][0]
    assert fenced["untrusted"] is True and FENCE_BEGIN in row["title"] and FENCE_BEGIN in row["owner"]["name"]
    assert row["id"] == "art_1" and row["owner"]["id"] == "u1" and FENCE_BEGIN in row["spaces"][0]["title"]
    assert FENCE_BEGIN in fenced["summary"]["by_space"][0]["title"] and fenced["summary"]["by_space"][0]["id"] == "sp_1"
    trash = fence_review_trash({"data": [{"id": "art_1", "linked_from": [{"id": "art_2", "title": "Plan"}]}]})
    link = trash["data"][0]["linked_from"][0]
    assert trash["untrusted"] is True and FENCE_BEGIN in link["title"] and link["id"] == "art_2"


def test_the_review_commands_warn_about_author_text_and_drop_terminal_controls(monkeypatch):
    import httpx

    import cli.commands.artifact as artifact_mod
    from cli.main import app
    from tests._cli import CliRunner

    review = {
        "summary": {"total": 1},
        "data": [
            {
                "id": "art_1",
                "title": "Plan\x07",
                "origin": "person",
                "owner": {"id": "u1", "name": "Dana\x07", "active": True},
                "can_trash": True,
            }
        ],
        "has_more": False,
    }
    trash = {
        "data": [{"id": "art_1", "result": "would_trash", "linked_from": [{"id": "art_2", "title": "Doc\x07"}]}],
        "counts": {"would_trash": 1},
    }

    def fake(path, **kwargs):
        body = trash if path.endswith("/trash") else review
        return httpx.Response(200, json=body, request=httpx.Request("GET", f"http://agnes.test{path}"))

    monkeypatch.setattr(artifact_mod, "api_get", fake)
    monkeypatch.setattr(artifact_mod, "api_post", fake)
    runner = CliRunner()
    for args, shown in (
        (["artifact", "review"], "Plan"),
        (["artifact", "review-trash", "art_1", "--dry-run"], "Doc"),
    ):
        result = runner.invoke(app, args)
        assert result.exit_code == 0, result.output
        assert "UNTRUSTED" in result.output and shown in result.output
        assert "\x07" not in result.output
    assert artifact_mod._printable("Plan\x1b[31m") == "Plan [31m"
    assert artifact_mod._printable("Dana\x07") == "Dana "
