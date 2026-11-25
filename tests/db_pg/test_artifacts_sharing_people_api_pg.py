"""``PUT /api/sharing/artifact/{id}`` with people (spec §1 API).

Direct (per-user) grants ride the same PUT as group sharing: ``users`` is the
desired end state, an omitted ``group_ids`` leaves groups untouched, every
write lands in ONE transaction with the ``share_generation`` bump, and the
ownership transfer serialises with sharing on the artifact's reach lock.
"""

from __future__ import annotations

import json
import threading

import pytest
import sqlalchemy as sa

from tests._page_refusal import refused_with
from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def fake_store(monkeypatch) -> FakeObjectStore:
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    return store


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch, fake_store):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def env(state_backend, seeded_app_both, fake_store):
    if state_backend != "pg":
        pytest.skip("Artifact direct grants are Postgres-only (A3 ratchet)")
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    users_repo().create(id="bob1", email="bob@test.com", name="Bob")
    group = user_groups_repo().create(name="team-a")
    group_b = user_groups_repo().create(name="team-b")
    for g in (group, group_b):
        user_group_members_repo().add_member("analyst1", g["id"], source="test")
    c = seeded_app_both["client"]
    tok = _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# Doc"}, headers=tok).json()
    return {
        "c": c,
        "tok": tok,
        "admin": _auth(seeded_app_both["admin_token"]),
        "pub": pub,
        "group": group["id"],
        "group_b": group_b["id"],
    }


def _url(env) -> str:
    return f"/api/sharing/artifact/{env['pub']['id']}"


def _generation(artifact_id: str) -> int:
    from src.repositories import artifacts_repo

    return int(artifacts_repo().get(artifact_id)["share_generation"])


def _user_levels(artifact_id: str) -> dict[str, str]:
    from src.repositories import artifacts_repo

    return {g["user_id"]: g["level"] for g in artifacts_repo().user_grants_for(artifact_id)}


def test_put_users_end_state(env):
    c, tok = env["c"], env["tok"]
    r = c.put(_url(env), json={"users": [{"email": "BOB@test.com", "level": "Editor"}]}, headers=tok)
    assert r.status_code == 200, r.text
    assert r.json()["users"] == [
        {
            "user_id": "bob1",
            "email": "bob@test.com",
            "name": "Bob",
            "level": "manage",
            "ends_at": None,
            "ended": False,
            "data_approval": None,
        }
    ]
    assert _user_levels(env["pub"]["id"]) == {"bob1": "manage"}

    got = c.get(_url(env), headers=tok).json()
    assert [u["user_id"] for u in got["users"]] == ["bob1"]

    r2 = c.put(_url(env), json={"users": [{"email": "bob@test.com", "level": "read"}]}, headers=tok)
    assert r2.json()["users"][0]["level"] == "read"

    cleared = c.put(_url(env), json={"users": []}, headers=tok)
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["users"] == []
    assert _user_levels(env["pub"]["id"]) == {}


def test_put_with_a_stale_share_generation_writes_nothing(env):
    c, tok = env["c"], env["tok"]
    seen = c.get(_url(env), headers=tok).json()["share_generation"]
    assert (
        c.put(_url(env), json={"users": [{"email": "bob@test.com", "level": "read"}]}, headers=tok).status_code == 200
    )

    stale = c.put(_url(env), json={"users": [], "expected_share_generation": seen}, headers=tok)
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"] == "share_changed_since"
    assert _user_levels(env["pub"]["id"]) == {"bob1": "read"}

    current = c.get(_url(env), headers=tok).json()["share_generation"]
    fresh = c.put(_url(env), json={"users": [], "expected_share_generation": current}, headers=tok)
    assert fresh.status_code == 200, fresh.text
    assert _user_levels(env["pub"]["id"]) == {}


def test_put_without_group_ids_keeps_groups(env):
    c, tok, g = env["c"], env["tok"], env["group"]
    first = c.put(_url(env), json={"group_ids": [g], "levels": {g: "contribute"}}, headers=tok)
    assert first.status_code == 200, first.text

    r = c.put(_url(env), json={"users": [{"email": "bob@test.com", "level": "read"}]}, headers=tok)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["group_ids"] == [g]
    assert body["levels"] == {g: "contribute"}
    assert [u["user_id"] for u in body["users"]] == ["bob1"]


def test_put_without_users_keeps_people(env):
    c, tok, g = env["c"], env["tok"], env["group"]
    c.put(_url(env), json={"users": [{"email": "bob@test.com", "level": "read"}]}, headers=tok)
    r = c.put(_url(env), json={"group_ids": [g]}, headers=tok)
    assert r.status_code == 200, r.text
    assert [u["user_id"] for u in r.json()["users"]] == ["bob1"]


def test_put_explicit_empty_group_ids_clears_groups(env):
    c, tok, g = env["c"], env["tok"], env["group"]
    c.put(_url(env), json={"group_ids": [g], "levels": {g: "manage"}}, headers=tok)
    r = c.put(
        _url(env),
        json={"group_ids": [], "levels": {}, "users": [{"email": "bob@test.com", "level": "read"}]},
        headers=tok,
    )
    assert r.status_code == 200, r.text
    assert r.json()["group_ids"] == []
    assert r.json()["levels"] == {}
    assert [u["user_id"] for u in r.json()["users"]] == ["bob1"]


def test_unknown_email_422(env):
    from src.repositories import users_repo

    c, tok = env["c"], env["tok"]
    gen = _generation(env["pub"]["id"])
    r = c.put(_url(env), json={"users": [{"email": "nobody@test.com", "level": "read"}]}, headers=tok)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == {"error": "unknown_user", "email": "nobody@test.com"}

    users_repo().create(id="gone1", email="gone@test.com", name="Gone")
    users_repo().update("gone1", active=False)
    r2 = c.put(_url(env), json={"users": [{"email": "gone@test.com", "level": "read"}]}, headers=tok)
    assert r2.status_code == 422, r2.text
    assert r2.json()["detail"]["error"] == "unknown_user"
    assert _user_levels(env["pub"]["id"]) == {}
    assert _generation(env["pub"]["id"]) == gen


def test_unknown_email_is_404_for_a_non_owner(env):
    """Email resolution runs only after ownership: a stranger cannot probe
    which addresses exist through a 422."""
    from app.auth.jwt import create_access_token

    r = env["c"].put(
        _url(env),
        json={"users": [{"email": "nobody@test.com", "level": "read"}]},
        headers=_auth(create_access_token("bob1", "bob@test.com")),
    )
    assert r.status_code == 404, r.text


def test_service_account_422(env):
    from src.repositories import users_repo

    users_repo().create_service_account("svc1", "svc@test.com", "Svc")
    r = env["c"].put(_url(env), json={"users": [{"email": "svc@test.com", "level": "read"}]}, headers=env["tok"])
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == {"error": "unknown_user", "email": "svc@test.com"}


def test_invalid_user_level_422(env):
    r = env["c"].put(_url(env), json={"users": [{"email": "bob@test.com", "level": "owner"}]}, headers=env["tok"])
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["error"] == "invalid_level"


def test_owner_in_users_is_noop(env):
    r = env["c"].put(_url(env), json={"users": [{"email": "analyst@test.com", "level": "manage"}]}, headers=env["tok"])
    assert r.status_code == 200, r.text
    assert r.json()["users"] == []
    assert _user_levels(env["pub"]["id"]) == {}


def _shared_mode(env, audience: list[str]) -> None:
    c, admin, tok = env["c"], env["admin"], env["tok"]
    r = c.post("/api/admin/service-accounts", json={"name": "svc", "slug": "svc-people"}, headers=admin)
    assert r.status_code == 201, r.text
    account_id = r.json()["id"]
    r2 = c.put(
        f"/api/admin/service-accounts/{account_id}/artifact-audience", json={"group_ids": audience}, headers=admin
    )
    assert r2.status_code == 200, r2.text
    r3 = c.put(
        f"/api/artifacts/{env['pub']['id']}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account_id},
        headers=tok,
    )
    assert r3.status_code == 200, r3.text


def test_uncovered_person_409_names_them(env):
    _shared_mode(env, [env["group"]])
    gen = _generation(env["pub"]["id"])
    r = env["c"].put(_url(env), json={"users": [{"email": "bob@test.com", "level": "read"}]}, headers=env["tok"])
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "audience_exceeded"
    assert detail["uncovered_people"] == [{"user_id": "bob1", "name": "Bob"}]
    assert _user_levels(env["pub"]["id"]) == {}
    assert _generation(env["pub"]["id"]) == gen


def test_covered_person_allowed(env):
    from src.repositories import user_group_members_repo

    _shared_mode(env, [env["group"]])
    user_group_members_repo().add_member("bob1", env["group"], source="test")
    r = env["c"].put(_url(env), json={"users": [{"email": "bob@test.com", "level": "read"}]}, headers=env["tok"])
    assert r.status_code == 200, r.text


def test_removing_uncovered_person_allowed(env):
    from src.repositories import artifacts_repo

    _shared_mode(env, [env["group"]])
    repo = artifacts_repo()
    with repo.engine.begin() as conn:  # written behind the guard's back
        repo.replace_user_grants(conn, env["pub"]["id"], {"bob1": "read"}, actor_id="analyst1")
    r = env["c"].put(_url(env), json={"users": []}, headers=env["tok"])
    assert r.status_code == 200, r.text
    assert _user_levels(env["pub"]["id"]) == {}


def test_removing_person_allowed_despite_uncovered_stored_group(env):
    """A pure removal (``group_ids``/``levels`` both omitted, the requested
    users a subset of the stored ones) never trips the audience guard — even
    when the artifact is ALREADY shared with a group the backing account's
    audience does not cover, and the person being removed was themselves
    uncovered too. Carry-over from Task 6."""
    from app.services.library_sharing import set_shares
    from src.repositories import artifacts_repo

    _shared_mode(env, [env["group"]])
    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        # Written behind the guard's back — a group outside the account's
        # audience, and a direct grant, both already stored.
        set_shares(
            resource_type="artifact",
            resource_id=env["pub"]["id"],
            group_ids=[env["group_b"]],
            actor_id="analyst1",
            conn=conn,
        )
        repo.replace_user_grants(conn, env["pub"]["id"], {"bob1": "read"}, actor_id="analyst1")

    r = env["c"].put(_url(env), json={"users": []}, headers=env["tok"])
    assert r.status_code == 200, r.text
    assert _user_levels(env["pub"]["id"]) == {}


def test_failure_mid_write_rolls_back_everything(env, monkeypatch):
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    c, tok, g, gb = env["c"], env["tok"], env["group"], env["group_b"]
    pid = env["pub"]["id"]
    c.put(_url(env), json={"group_ids": [g], "levels": {g: "contribute"}}, headers=tok)
    before = c.get(_url(env), headers=tok).json()
    gen = _generation(pid)

    def boom(self, conn, artifact_id, grants, *, actor_id):
        raise RuntimeError("forced mid-write failure")

    # A scoped patch: `monkeypatch.undo()` would also revert the fixtures' env.
    with monkeypatch.context() as m:
        m.setattr(ArtifactsPgRepository, "replace_user_grants", boom)
        try:
            r = c.put(
                _url(env),
                json={
                    "group_ids": [gb],
                    "levels": {gb: "manage"},
                    "users": [{"email": "bob@test.com", "level": "read"}],
                },
                headers=tok,
            )
            assert r.status_code == 500
        except RuntimeError:
            pass

    after = c.get(_url(env), headers=tok).json()
    assert after["group_ids"] == before["group_ids"] == [g]
    assert after["levels"] == before["levels"] == {g: "contribute"}
    assert after["users"] == []
    assert _generation(pid) == gen


def test_data_token_refused_after_user_grant_change(env):
    """A data token carries the ``share_generation`` it was minted under;
    a direct-grant change moves it, so the old token no longer verifies."""
    from app.artifacts.reader_auth import mint_data_token
    from src.repositories import artifacts_repo

    pid = env["pub"]["id"]
    token = mint_data_token(artifacts_repo().get(pid), user_id="analyst1", version_number=None, queries_hash=None)
    gen = _generation(pid)
    r = env["c"].put(_url(env), json={"users": [{"email": "bob@test.com", "level": "read"}]}, headers=env["tok"])
    assert r.status_code == 200, r.text
    assert _generation(pid) > gen
    import jwt as pyjwt

    claims = pyjwt.decode(token, options={"verify_signature": False})
    assert claims["gen"] != _generation(pid)


def _audit_rows(action: str) -> list[dict]:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        rows = conn.execute(
            sa.text("SELECT params FROM audit_log WHERE action = :a ORDER BY timestamp"), {"a": action}
        ).fetchall()
    out = []
    for (params,) in rows:
        out.append(params if isinstance(params, dict) else json.loads(params))
    return out


def test_audit_params_include_user_ids(env):
    c, tok = env["c"], env["tok"]
    c.put(_url(env), json={"users": [{"email": "bob@test.com", "level": "read"}]}, headers=tok)
    c.put(_url(env), json={"users": []}, headers=tok)
    rows = _audit_rows("artifact.share.update")
    assert rows[-2]["user_ids"] == ["bob1"]
    assert rows[-2]["removed_user_ids"] == []
    assert rows[-1]["user_ids"] == []
    assert rows[-1]["removed_user_ids"] == ["bob1"]
    assert "bob@test.com" not in json.dumps(rows)


def test_transfer_ownership_bumps_generation_and_drops_new_owner_grant(env):
    from src.repositories import users_repo

    c, tok = env["c"], env["tok"]
    pid = env["pub"]["id"]
    users_repo().create(id="carol1", email="carol@test.com", name="Carol")
    c.put(
        _url(env),
        json={"users": [{"email": "bob@test.com", "level": "manage"}, {"email": "carol@test.com", "level": "read"}]},
        headers=tok,
    )
    gen = _generation(pid)
    r = c.post(
        f"/api/admin/artifacts/{pid}/transfer-ownership", json={"new_owner_user_id": "bob1"}, headers=env["admin"]
    )
    assert r.status_code == 200, r.text
    assert r.json()["owner_user_id"] == "bob1"
    assert _user_levels(pid) == {"carol1": "read"}  # other grants survive
    assert _generation(pid) > gen


def test_transfer_ownership_clears_the_expiry_reminder_agent(env):
    # The reminder agent runs AS the owner; the old owner's agent must never
    # run for the new owner after a transfer.
    from src.repositories import artifacts_repo

    pid = env["pub"]["id"]
    artifacts_repo().update_settings(pid, expiry_reminder_agent_id="agt_old_owner")
    r = env["c"].post(
        f"/api/admin/artifacts/{pid}/transfer-ownership", json={"new_owner_user_id": "bob1"}, headers=env["admin"]
    )
    assert r.status_code == 200, r.text
    assert artifacts_repo().get(pid)["expiry_reminder_agent_id"] is None


def test_transfer_refused_when_new_owner_outside_audience(env):
    pid = env["pub"]["id"]
    _shared_mode(env, [env["group"]])
    r = env["c"].post(
        f"/api/admin/artifacts/{pid}/transfer-ownership", json={"new_owner_user_id": "bob1"}, headers=env["admin"]
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["error"] == "audience_exceeded"
    from src.repositories import artifacts_repo

    assert artifacts_repo().get(pid)["owner_user_id"] == "analyst1"


def test_transfer_and_share_serialise(env):
    from app.api.sharing import _artifact_reach_lock

    pid = env["pub"]["id"]
    holding = threading.Event()
    release = threading.Event()

    def hold():
        with _artifact_reach_lock("artifact", pid):
            holding.set()
            release.wait(10)

    holder = threading.Thread(target=hold)
    holder.start()
    assert holding.wait(10)

    result: dict = {}

    def transfer():
        result["r"] = env["c"].post(
            f"/api/admin/artifacts/{pid}/transfer-ownership", json={"new_owner_user_id": "bob1"}, headers=env["admin"]
        )

    from src.repositories import artifacts_repo
    from tests._wait import wait_until

    def queued() -> int:
        with artifacts_repo()._engine.connect() as probe:
            return probe.execute(
                sa.text(
                    "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted "
                    "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
                )
            ).scalar()

    t = threading.Thread(target=transfer)
    t.start()
    wait_until(lambda: queued() == 1, timeout=10)
    assert t.is_alive(), "transfer did not wait for the reach lock"

    assert artifacts_repo().get(pid)["owner_user_id"] == "analyst1"
    release.set()
    holder.join(10)
    t.join(10)
    assert result["r"].status_code == 200, result["r"].text
    assert artifacts_repo().get(pid)["owner_user_id"] == "bob1"


def test_put_succeeds_when_notify_raises(env, monkeypatch):
    """A new-grantee notification that fails (SMTP down, a bug in the
    sender, anything) never fails the share itself (spec §1 "Telling the
    person")."""

    def boom(*_args, **_kwargs):
        raise RuntimeError("forced notify failure")

    monkeypatch.setattr("app.api.sharing.notify_new_grantees", boom)
    r = env["c"].put(_url(env), json={"users": [{"email": "bob@test.com", "level": "read"}]}, headers=env["tok"])
    assert r.status_code == 200, r.text
    assert _user_levels(env["pub"]["id"]) == {"bob1": "read"}


# ---------------------------------------------------------------------------
# Sharing-state projections (spec §1 Access, Task 7)
# ---------------------------------------------------------------------------


def test_direct_only_visibility_is_shared(env):
    """A direct grant, with no group grant at all, still makes the artifact
    ``shared`` — never ``private`` — on both the PUT and the GET response."""
    c, tok = env["c"], env["tok"]
    put = c.put(_url(env), json={"users": [{"email": "bob@test.com", "level": "read"}]}, headers=tok)
    assert put.status_code == 200, put.text
    assert put.json()["visibility"] == "shared"

    got = c.get(_url(env), headers=tok)
    assert got.status_code == 200, got.text
    assert got.json()["visibility"] == "shared"
    assert got.json()["group_ids"] == []


def test_detail_shared_with_lists_people(env):
    c, tok = env["c"], env["tok"]
    pid = env["pub"]["id"]
    r = c.put(_url(env), json={"users": [{"email": "bob@test.com", "level": "read"}]}, headers=tok)
    assert r.status_code == 200, r.text

    detail = c.get(f"/api/artifacts/{pid}/page-context", headers=tok)
    assert detail.status_code == 200, detail.text
    assert "Only Bob" in detail.text


def test_a_reader_is_told_how_many_people_not_who(env):
    """Naming individual grantees is for the owner/admin (the People list
    is); a Reader opening the page learns only a count — never another
    grantee's name or email (PR #2961 review, security)."""
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id="cara1", email="cara@test.com", name="Cara Secret")
    c, tok = env["c"], env["tok"]
    pid = env["pub"]["id"]
    people = [{"email": "bob@test.com", "level": "read"}, {"email": "cara@test.com", "level": "manage"}]
    r = c.put(_url(env), json={"users": people}, headers=tok)
    assert r.status_code == 200, r.text

    bob = _auth(create_access_token("bob1", "bob@test.com"))
    reader = c.get(f"/api/artifacts/{pid}/page-context", headers=bob)
    assert reader.status_code == 200, reader.text
    assert "Only 2 people shared directly" in reader.text
    assert "Cara Secret" not in reader.text and "cara@test.com" not in reader.text
    # The API the page's dialog reads is owner/admin-only as well.
    assert c.get(_url(env), headers=bob).status_code in (403, 404)

    for manager in (tok, env["admin"]):
        page = c.get(f"/api/artifacts/{pid}/page-context", headers=manager).text
        assert "Only Bob and Cara Secret" in page


def test_removing_a_person_keeps_a_deactivated_grantee(env):
    """Removing one person resends the remaining list; a stored grantee who
    was deactivated since must not make that PUT fail — they are retained,
    not granted. Adding or raising a deactivated account still refuses."""
    from src.repositories import users_repo

    users_repo().create(id="cara1", email="cara@test.com", name="Cara")
    users_repo().create(id="dan1", email="dan@test.com", name="Dan")
    c, tok = env["c"], env["tok"]
    people = [
        {"email": "bob@test.com", "level": "contribute"},
        {"email": "cara@test.com", "level": "read"},
        {"email": "dan@test.com", "level": "read"},
    ]
    assert c.put(_url(env), json={"users": people}, headers=tok).status_code == 200
    users_repo().update("bob1", active=False)
    users_repo().update("dan1", active=False)

    # Drop Cara; Bob is retained at a lower level, Dan as he was.
    kept = [{"email": "bob@test.com", "level": "read"}, {"email": "dan@test.com", "level": "read"}]
    r = c.put(_url(env), json={"users": kept}, headers=tok)
    assert r.status_code == 200, r.text
    assert _user_levels(env["pub"]["id"]) == {"bob1": "read", "dan1": "read"}

    raised = c.put(_url(env), json={"users": [{"email": "bob@test.com", "level": "manage"}]}, headers=tok)
    assert raised.status_code == 422, raised.text
    assert raised.json()["detail"]["error"] == "unknown_user"

    # Once removed, re-adding the deactivated account is a new grant: refused.
    assert c.put(_url(env), json={"users": []}, headers=tok).status_code == 200
    readd = c.put(_url(env), json={"users": [{"email": "dan@test.com", "level": "read"}]}, headers=tok)
    assert readd.status_code == 422, readd.text
    assert readd.json()["detail"]["error"] == "unknown_user"


def _store_uncovered_group(env) -> None:
    """Share the artifact with ``team-b`` — outside the account's audience —
    behind the guard's back (the audience narrowed after the group share)."""
    from app.services.library_sharing import set_shares
    from src.repositories import artifacts_repo

    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        set_shares(
            resource_type="artifact",
            resource_id=env["pub"]["id"],
            group_ids=[env["group_b"]],
            actor_id="analyst1",
            conn=conn,
        )


def test_adding_covered_person_allowed_despite_uncovered_stored_group(env):
    """A people-only request (``group_ids``/``levels`` omitted) validates only
    the people it adds or raises; an untouched, already-uncovered stored
    group is not widened by it and must not block it (PR #2961 review)."""
    from src.repositories import user_group_members_repo

    _shared_mode(env, [env["group"]])
    _store_uncovered_group(env)
    user_group_members_repo().add_member("bob1", env["group"], source="test")
    r = env["c"].put(_url(env), json={"users": [{"email": "bob@test.com", "level": "read"}]}, headers=env["tok"])
    assert r.status_code == 200, r.text
    assert _user_levels(env["pub"]["id"]) == {"bob1": "read"}


def test_adding_uncovered_person_refused_despite_untouched_groups(env):
    _shared_mode(env, [env["group"]])
    _store_uncovered_group(env)
    r = env["c"].put(_url(env), json={"users": [{"email": "bob@test.com", "level": "read"}]}, headers=env["tok"])
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "audience_exceeded"
    assert detail["uncovered_people"] == [{"user_id": "bob1", "name": "Bob"}]
    assert _user_levels(env["pub"]["id"]) == {}


def test_keeping_uncovered_stored_person_while_adding_covered_one(env):
    """A stored, already-uncovered direct grantee the request keeps at the
    same level is pre-existing state, not a widening; raising that person's
    level is validated."""
    from src.repositories import artifacts_repo, user_group_members_repo, users_repo

    _shared_mode(env, [env["group"]])
    users_repo().create(id="cara1", email="cara@test.com", name="Cara")
    user_group_members_repo().add_member("cara1", env["group"], source="test")
    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, env["pub"]["id"], {"bob1": "read"}, actor_id="analyst1")
    people = [{"email": "bob@test.com", "level": "read"}, {"email": "cara@test.com", "level": "read"}]
    r = env["c"].put(_url(env), json={"users": people}, headers=env["tok"])
    assert r.status_code == 200, r.text

    people[0]["level"] = "contribute"
    r2 = env["c"].put(_url(env), json={"users": people}, headers=env["tok"])
    assert r2.status_code == 409, r2.text
    assert r2.json()["detail"]["uncovered_people"] == [{"user_id": "bob1", "name": "Bob"}]


def test_removing_group_without_levels_drops_its_level(env):
    """``group_ids`` without ``levels`` is the desired end state for groups:
    a group left out loses its Commenter/Editor level too, not just its read
    grant — otherwise it kept Editor access (PR #2961 review)."""
    from src.artifacts.service import service

    c, tok, g = env["c"], env["tok"], env["group"]
    first = c.put(_url(env), json={"group_ids": [g], "levels": {g: "manage"}}, headers=tok)
    assert first.status_code == 200, first.text

    r = c.put(_url(env), json={"group_ids": []}, headers=tok)
    assert r.status_code == 200, r.text
    assert r.json()["group_ids"] == []
    assert r.json()["levels"] == {}
    assert list(service().share_group_ids(env["pub"]["id"])) == []


def test_group_ids_without_levels_keeps_level_of_kept_group(env):
    c, tok, g, gb = env["c"], env["tok"], env["group"], env["group_b"]
    c.put(_url(env), json={"group_ids": [g, gb], "levels": {g: "manage", gb: "contribute"}}, headers=tok)
    r = c.put(_url(env), json={"group_ids": [g]}, headers=tok)
    assert r.status_code == 200, r.text
    assert r.json()["levels"] == {g: "manage"}


def test_removing_group_allowed_despite_uncovered_stored_person(env):
    """A request that only narrows is never refused by the audience guard,
    even when an untouched stored direct grantee is uncovered."""
    from app.services.library_sharing import set_shares
    from src.repositories import artifacts_repo

    _shared_mode(env, [env["group"]])
    repo = artifacts_repo()
    with repo.engine.begin() as conn:  # written behind the guard's back
        set_shares(
            resource_type="artifact",
            resource_id=env["pub"]["id"],
            group_ids=[env["group"]],
            actor_id="analyst1",
            conn=conn,
        )
        repo.replace_user_grants(conn, env["pub"]["id"], {"bob1": "read"}, actor_id="analyst1")

    r = env["c"].put(_url(env), json={"group_ids": []}, headers=env["tok"])
    assert r.status_code == 200, r.text
    assert r.json()["group_ids"] == []
    assert _user_levels(env["pub"]["id"]) == {"bob1": "read"}


def test_adding_uncovered_group_refused(env):
    _shared_mode(env, [env["group"]])
    gen = _generation(env["pub"]["id"])
    r = env["c"].put(_url(env), json={"group_ids": [env["group_b"]]}, headers=env["tok"])
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["error"] == "audience_exceeded"
    assert _generation(env["pub"]["id"]) == gen


def test_adding_a_group_counts_a_preserved_admin_group_in_the_audience(env):
    """A request that adds a group is checked against the FULL resulting
    audience — which includes a group an Admin shared that the owner cannot
    share into, since the PUT preserves it. It used to be left out of the
    check, so the owner could widen an artifact whose stored sharing the
    backing account already did not cover. Found by the access model walk
    (``tests/db_pg/test_artifacts_access_model.py``)."""
    from app.services.library_sharing import set_shares
    from src.repositories import artifacts_repo, user_groups_repo

    group_c = user_groups_repo().create(name="team-c")["id"]  # the owner is not a member
    _shared_mode(env, [env["group"]])
    repo = artifacts_repo()
    with repo.engine.begin() as conn:  # an Admin's share, outside the (since narrowed) audience
        set_shares(
            resource_type="artifact",
            resource_id=env["pub"]["id"],
            group_ids=[group_c],
            actor_id="admin1",
            is_admin=True,
            conn=conn,
        )
    gen = _generation(env["pub"]["id"])
    r = env["c"].put(_url(env), json={"group_ids": [env["group"]]}, headers=env["tok"])
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["error"] == "audience_exceeded"
    assert _generation(env["pub"]["id"]) == gen

    # Narrowing stays allowed: the owner's own, covered share goes away fine.
    assert env["c"].put(_url(env), json={"group_ids": []}, headers=env["tok"]).status_code == 200


def test_a_role_above_reader_on_everyone_is_refused_cleanly(env):
    """``everyone`` is a sharing scope, not a group: ``artifact_grants`` holds
    a Commenter/Editor role for a real group only. A role above Reader on it
    used to reach the grant table and fail its foreign key (a 500); it is a
    malformed request instead, and nothing is written. Found by the access
    model walk (``tests/db_pg/test_artifacts_access_model.py``)."""
    c, tok = env["c"], env["tok"]
    gen = _generation(env["pub"]["id"])
    r = c.put(_url(env), json={"group_ids": ["everyone"], "levels": {"everyone": "manage"}}, headers=tok)
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["error"] == "invalid_level"
    assert c.get(_url(env), headers=tok).json()["group_ids"] == []
    assert _generation(env["pub"]["id"]) == gen

    ok = c.put(_url(env), json={"levels": {"everyone": "Reader"}}, headers=tok)
    assert ok.status_code == 200, ok.text
    assert ok.json()["group_ids"] == ["everyone"]
    assert ok.json()["levels"] == {}


def test_role_only_group_visibility_is_shared(env):
    """A group whose ONLY access is a Commenter/Editor role in
    ``artifact_grants`` (no plain read row in ``resource_grants``) can open
    the artifact, so the sharing API and the owner's list badge both say
    ``shared`` — never ``private`` (PR #2969 review, round 3)."""
    from src.repositories import artifacts_repo, resource_grants_repo

    c, tok, g = env["c"], env["tok"], env["group"]
    pid = env["pub"]["id"]
    artifacts_repo().set_grant(pid, g, "manage", assigned_by="analyst1")
    assert not [r for r in resource_grants_repo().list_all(resource_type="artifact") if r["resource_id"] == pid]

    got = c.get(_url(env), headers=tok)
    assert got.status_code == 200, got.text
    assert got.json()["visibility"] == "shared"

    listed = c.get("/api/artifacts", params={"view": "mine"}, headers=tok).json()["data"]
    (row,) = [r for r in listed if r["id"] == pid]
    assert row["access_label"] != "only_owner"


def test_a_regrant_after_revoke_on_the_same_day_is_a_new_unread_inbox_item(env):
    from src.repositories import notifications_inbox_repo

    c, tok = env["c"], env["tok"]

    def shares():
        return [i for i in notifications_inbox_repo().list_for_user("bob1") if i["kind"] == "artifact_share"]

    assert (
        c.put(_url(env), json={"users": [{"email": "bob@test.com", "level": "read"}]}, headers=tok).status_code == 200
    )
    [first] = shares()
    assert notifications_inbox_repo().mark_read("bob1", first["id"]) is True
    assert c.put(_url(env), json={"users": []}, headers=tok).status_code == 200
    assert (
        c.put(_url(env), json={"users": [{"email": "bob@test.com", "level": "read"}]}, headers=tok).status_code == 200
    )
    items = shares()
    assert len(items) == 2
    assert [i["read_at"] is None for i in items] == [True, False]


def test_the_spa_shell_hides_an_artifact_the_caller_cannot_read(env):
    from app.auth.jwt import create_access_token

    c, tok = env["c"], env["tok"]
    pid = env["pub"]["id"]
    bob = {**_auth(create_access_token("bob1", "bob@test.com")), "Accept": "text/html"}
    assert refused_with(c, f"/artifacts/{pid}", headers=bob) == 404
    owner = c.get(f"/artifacts/{pid}", headers=tok)
    assert owner.status_code == 200 and 'id="agnes-spa"' in owner.text
    r = c.put(_url(env), json={"users": [{"email": "bob@test.com", "level": "read"}]}, headers=tok)
    assert r.status_code == 200, r.text
    assert refused_with(c, f"/artifacts/{pid}", headers=bob) is None
