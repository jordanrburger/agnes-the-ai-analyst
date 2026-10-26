"""``POST /api/v1/agents/{slug}/runs/{run_id}/outcome`` — reporting what
became of an agent run's work (autonomous-coding-agents design §G).

Postgres-only surface (``agent_runs`` and ``chat_message_feedback`` are both
PG-only under the A3 ratchet), so the DuckDB half asserts the typed ``501``
and everything else runs on Postgres.

RBAC is proven by driving the request AS each other identity — the agent's
own PAT, a PAT of a sibling agent of the same owner, and a stranger — never
merely by asserting the owner succeeds.
"""

from __future__ import annotations

import contextlib
import hashlib
import uuid

import pytest

_SLUG = "coder"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _mint_agent_pat(user_id: str, email: str, agent_id: str) -> str:
    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    jwt_token = create_access_token(
        user_id=user_id,
        email=email,
        token_id=token_id,
        typ="agent_pat",
        extra_claims={"agent_id": agent_id},
    )
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="test-agent-pat",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        agent_id=agent_id,
    )
    return jwt_token


def _ext(run_id: str, kind: str) -> str:
    return f"external:{run_id}:{kind}"


def _seed(env, *, with_session: bool = True, with_turn: bool = True) -> dict:
    """analyst1 owns agent ``coder`` with one closed run.

    Deliberately NOT admin1 as the owner: Admin is a god-mode short-circuit
    on every authorization check, so an assertion made as an admin proves
    only that god-mode works.
    """
    from src.repositories import (
        agent_runs_repo,
        agents_repo,
        chat_message_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
    )

    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    with contextlib.suppress(Exception):
        user_group_members_repo().add_member("analyst1", everyone["id"], source="system_seed")
    with contextlib.suppress(Exception):
        resource_grants_repo().create(everyone["id"], "chat", "chat", assigned_by="test")
    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="analyst1", name="Coder", slug=_SLUG)

    # Opened BEFORE its turns are written, as dispatch does: a run's turns are
    # the ones inside its own [started_at, finished_at] window.
    run_id = f"run_{uuid.uuid4().hex[:8]}"
    agent_runs_repo().open_run(
        id=run_id,
        agent_id=agent_id,
        owner_user_id="analyst1",
        trigger_kind="webhook",
        prompt="Fix ticket 1.",
    )

    session_id = None
    if with_session:
        import sqlalchemy as sa

        from src.db_pg import get_engine

        session_id = f"sess_{uuid.uuid4().hex[:8]}"
        with get_engine().begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO chat_sessions (id, user_email, surface, started_at, message_count, archived) "
                    "VALUES (:id, 'analyst@test.com', 'api', now(), 0, FALSE)"
                ),
                {"id": session_id},
            )
        if with_turn:
            chat_message_repo().append_message(session_id=session_id, role="user", content="fix it", turn_id="t1")
            chat_message_repo().append_message(
                session_id=session_id, role="assistant", content="PR opened", turn_id="t1"
            )
            chat_message_repo().append_message(session_id=session_id, role="user", content="now tests", turn_id="t2")
            chat_message_repo().append_message(session_id=session_id, role="assistant", content="done", turn_id="t2")

    agent_runs_repo().close_run(run_id, "succeeded", session_id=session_id, outcome={"pr": 12})
    return {"agent_id": agent_id, "run_id": run_id, "session_id": session_id}


def _url(run_id: str, slug: str = _SLUG) -> str:
    return f"/api/v1/agents/{slug}/runs/{run_id}/outcome"


_MERGED = {"result": "success", "kind": "pr_merged", "url": "https://example.com/org/repo/pull/12"}


def test_duckdb_answers_the_typed_501(seeded_app_both):
    env = seeded_app_both
    if env["backend"] != "duckdb":
        pytest.skip("the DuckDB half of the contract")
    from src.repositories import agents_repo

    agents_repo().create(id=str(uuid.uuid4()), owner_user_id="analyst1", name="Coder", slug=_SLUG)
    with contextlib.suppress(Exception):
        from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

        everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
        user_group_members_repo().add_member("analyst1", everyone["id"], source="system_seed")
        resource_grants_repo().create(everyone["id"], "chat", "chat", assigned_by="test")
    r = env["client"].post(_url("run_x"), json=_MERGED, headers=_auth(env["analyst_token"]))
    assert r.status_code == 501, r.text
    assert r.json()["error"] == "requires_postgres_backend"


@pytest.fixture
def pg_env(seeded_app_both):
    return seeded_app_both


@pytest.mark.pg_only
def test_owner_records_an_outcome_on_the_runs_last_turn(pg_env):
    env = pg_env
    seeded = _seed(env)
    r = env["client"].post(_url(seeded["run_id"]), json=_MERGED, headers=_auth(env["analyst_token"]))
    assert r.status_code == 200, r.text
    body = r.json()
    ext = body["outcome"]["external_outcome"]
    assert (ext["kind"], ext["result"], ext["url"]) == ("pr_merged", "success", _MERGED["url"])
    assert ext["recorded_at"]
    # The run's own outcome survives the merge.
    assert body["outcome"]["pr"] == 12
    assert body["turn_id"] == "t2"

    from src.repositories import chat_message_feedback_repo

    row = chat_message_feedback_repo().get("t2", _ext(seeded["run_id"], "pr_merged"))
    assert row is not None
    assert row["session_id"] == seeded["session_id"]
    assert row["source"] == "external_outcome"
    assert row["verdict"] == "up"
    assert row["external_ref"] == _MERGED["url"]
    # No note -> the url stands in as the comment.
    assert row["comment"] == _MERGED["url"]


@pytest.mark.pg_only
def test_a_failure_is_a_thumbs_down_and_the_note_is_the_comment(pg_env):
    env = pg_env
    seeded = _seed(env)
    r = env["client"].post(
        _url(seeded["run_id"]),
        json={"result": "failure", "kind": "reverted", "note": "Broke the nightly build."},
        headers=_auth(env["analyst_token"]),
    )
    assert r.status_code == 200, r.text
    from src.repositories import chat_message_feedback_repo

    row = chat_message_feedback_repo().get("t2", _ext(seeded["run_id"], "reverted"))
    assert row["verdict"] == "down"
    assert row["comment"] == "Broke the nightly build."
    assert row["external_ref"] is None


@pytest.mark.pg_only
def test_reporting_the_same_kind_twice_is_one_row(pg_env):
    env = pg_env
    seeded = _seed(env)
    headers = _auth(env["analyst_token"])
    first = env["client"].post(_url(seeded["run_id"]), json=_MERGED, headers=headers)
    second = env["client"].post(
        _url(seeded["run_id"]), json={**_MERGED, "note": "merged after review"}, headers=headers
    )
    assert first.status_code == 200 and second.status_code == 200, second.text

    from src.repositories import chat_message_feedback_repo

    rows = chat_message_feedback_repo().list_for_sessions([seeded["session_id"]])[seeded["session_id"]]
    external = [r for r in rows if r["source"] == "external_outcome"]
    assert len(external) == 1
    assert external[0]["comment"] == "merged after review"
    assert first.json()["feedback_id"] == second.json()["feedback_id"]


@pytest.mark.pg_only
def test_a_later_turn_does_not_split_one_outcome_kind_across_two_rows(pg_env):
    """Idempotency is per (run, kind), not per (turn, kind): a re-report
    after the session grew a turn updates the row it already wrote."""
    env = pg_env
    seeded = _seed(env)
    headers = _auth(env["analyst_token"])
    assert env["client"].post(_url(seeded["run_id"]), json=_MERGED, headers=headers).status_code == 200

    from src.repositories import chat_message_feedback_repo, chat_message_repo

    chat_message_repo().append_message(session_id=seeded["session_id"], role="user", content="more", turn_id="t3")
    again = env["client"].post(_url(seeded["run_id"]), json=_MERGED, headers=headers)
    assert again.status_code == 200, again.text
    assert again.json()["turn_id"] == "t2"
    rows = chat_message_feedback_repo().list_for_sessions([seeded["session_id"]])[seeded["session_id"]]
    assert len([r for r in rows if r["user_id"] == _ext(seeded["run_id"], "pr_merged")]) == 1


@pytest.mark.pg_only
def test_different_kinds_are_different_rows_and_the_latest_is_on_the_run(pg_env):
    env = pg_env
    seeded = _seed(env)
    headers = _auth(env["analyst_token"])
    env["client"].post(_url(seeded["run_id"]), json=_MERGED, headers=headers)
    r = env["client"].post(_url(seeded["run_id"]), json={"result": "failure", "kind": "reverted"}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["outcome"]["external_outcome"]["kind"] == "reverted"

    from src.repositories import chat_message_feedback_repo

    rows = chat_message_feedback_repo().list_for_sessions([seeded["session_id"]])[seeded["session_id"]]
    assert {r["user_id"] for r in rows} == {_ext(seeded["run_id"], "pr_merged"), _ext(seeded["run_id"], "reverted")}


@pytest.mark.pg_only
def test_the_agents_own_pat_may_report(pg_env):
    env = pg_env
    seeded = _seed(env)
    token = _mint_agent_pat("analyst1", "analyst@test.com", seeded["agent_id"])
    r = env["client"].post(_url(seeded["run_id"]), json=_MERGED, headers=_auth(token))
    assert r.status_code == 200, r.text


@pytest.mark.pg_only
def test_a_sibling_agents_pat_is_refused(pg_env):
    env = pg_env
    seeded = _seed(env)
    from src.repositories import agents_repo

    sibling = str(uuid.uuid4())
    agents_repo().create(id=sibling, owner_user_id="analyst1", name="Other", slug="other")
    token = _mint_agent_pat("analyst1", "analyst@test.com", sibling)
    r = env["client"].post(_url(seeded["run_id"]), json=_MERGED, headers=_auth(token))
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["code"] == "agent_pat_wrong_agent"


@pytest.mark.pg_only
def test_a_stranger_gets_the_same_404_as_for_any_foreign_agent(pg_env):
    env = pg_env
    seeded = _seed(env)
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id="stranger1", email="stranger@test.com", name="Stranger")
    token = create_access_token("stranger1", "stranger@test.com")
    r = env["client"].post(_url(seeded["run_id"], slug=seeded["agent_id"]), json=_MERGED, headers=_auth(token))
    assert r.status_code == 404, r.text


@pytest.mark.pg_only
def test_a_grantee_who_may_run_the_agent_may_not_report_its_outcomes(pg_env):
    """Reporting an outcome rewrites how the OWNER's agent is scored; being
    allowed to run a shared agent is not that."""
    env = pg_env
    seeded = _seed(env)
    from app.auth.jwt import create_access_token
    from src.repositories import (
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    users_repo().create(id="grantee1", email="grantee@test.com", name="Grantee")
    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    user_group_members_repo().add_member("grantee1", everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "agent", seeded["agent_id"], assigned_by="test")
    token = create_access_token("grantee1", "grantee@test.com")
    r = env["client"].post(_url(seeded["run_id"], slug=seeded["agent_id"]), json=_MERGED, headers=_auth(token))
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["code"] == "agent_outcome_owner_only"


@pytest.mark.pg_only
def test_a_run_of_another_agent_is_a_404(pg_env):
    env = pg_env
    _seed(env)
    from src.repositories import agent_runs_repo, agents_repo

    other = str(uuid.uuid4())
    agents_repo().create(id=other, owner_user_id="analyst1", name="Other", slug="other")
    agent_runs_repo().open_run(id="run_other", agent_id=other, owner_user_id="analyst1", trigger_kind="api", prompt="x")
    r = env["client"].post(_url("run_other"), json=_MERGED, headers=_auth(env["analyst_token"]))
    assert r.status_code == 404, r.text
    assert r.json()["detail"]["code"] == "run_not_found"


@pytest.mark.pg_only
@pytest.mark.parametrize("with_turn", [False, True])
def test_a_run_with_no_session_or_no_turn_is_a_409(pg_env, with_turn):
    env = pg_env
    # with_turn=True here means "a session exists but has no turn" — the
    # session is seeded, its messages are not.
    seeded = _seed(env, with_session=with_turn, with_turn=False)
    r = env["client"].post(_url(seeded["run_id"]), json=_MERGED, headers=_auth(env["analyst_token"]))
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "run_has_no_session"


@pytest.mark.pg_only
@pytest.mark.parametrize(
    "body",
    [
        {"result": "maybe", "kind": "pr_merged"},
        {"result": "success", "kind": "deployed"},
        {"result": "success", "kind": "custom", "note": "x" * 2001},
        {"result": "success", "kind": "custom", "url": "javascript:alert(1)"},
    ],
)
def test_an_invalid_body_is_a_422(pg_env, body):
    env = pg_env
    seeded = _seed(env)
    r = env["client"].post(_url(seeded["run_id"]), json=body, headers=_auth(env["analyst_token"]))
    assert r.status_code == 422, r.text


@pytest.mark.pg_only
def test_the_outcome_is_audited_without_the_note(pg_env):
    env = pg_env
    seeded = _seed(env)
    r = env["client"].post(
        _url(seeded["run_id"]),
        json={"result": "failure", "kind": "pr_closed", "note": "SECRET-NOTE-TEXT"},
        headers=_auth(env["analyst_token"]),
    )
    assert r.status_code == 200, r.text
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        rows = (
            conn.execute(
                sa.text("SELECT action, resource, params FROM audit_log WHERE action = 'agent.run_outcome.record'")
            )
            .mappings()
            .all()
        )
    assert len(rows) == 1
    assert seeded["run_id"] in (rows[0]["resource"] or "")
    assert "SECRET-NOTE-TEXT" not in str(rows[0]["params"])


@pytest.mark.pg_only
def test_a_chat_run_is_scored_on_its_own_turn_not_the_sessions_newest(pg_env):
    """A chat-triggered run is ONE turn of a long-lived session; a later turn
    (a later run) must not receive this run's outcome."""
    env = pg_env
    seeded = _seed(env)
    from src.repositories import agent_runs_repo, chat_message_feedback_repo, chat_message_repo

    later = "run_later_turn"
    agent_runs_repo().open_run(
        id=later,
        agent_id=seeded["agent_id"],
        owner_user_id="analyst1",
        trigger_kind="chat",
        prompt="next",
        session_id=seeded["session_id"],
    )
    chat_message_repo().append_message(session_id=seeded["session_id"], role="user", content="next", turn_id="t3")
    chat_message_repo().append_message(session_id=seeded["session_id"], role="assistant", content="ok", turn_id="t3")
    agent_runs_repo().close_run(later, "succeeded")

    first = env["client"].post(_url(seeded["run_id"]), json=_MERGED, headers=_auth(env["analyst_token"]))
    assert first.status_code == 200, first.text
    assert first.json()["turn_id"] == "t2"
    second = env["client"].post(
        _url(later), json={"result": "failure", "kind": "pr_merged"}, headers=_auth(env["analyst_token"])
    )
    assert second.status_code == 200, second.text
    assert second.json()["turn_id"] == "t3"
    # Two runs, same kind, same session — two rows, neither overwrote the other.
    assert chat_message_feedback_repo().get("t2", _ext(seeded["run_id"], "pr_merged"))["verdict"] == "up"
    assert chat_message_feedback_repo().get("t3", _ext(later, "pr_merged"))["verdict"] == "down"


@pytest.mark.pg_only
def test_two_runs_sharing_a_turn_keep_one_outcome_row_each(pg_env):
    """Two runs whose windows cover the same turn report the same kind for
    different pull requests: each keeps its own row, neither overwrites."""
    env = pg_env
    seeded = _seed(env)
    from datetime import UTC, datetime, timedelta

    from src.repositories import agent_runs_repo, chat_message_feedback_repo

    other = "run_same_turn"
    agent_runs_repo().open_run(
        id=other,
        agent_id=seeded["agent_id"],
        owner_user_id="analyst1",
        trigger_kind="webhook",
        prompt="Fix ticket 2.",
        session_id=seeded["session_id"],
        started_at=datetime.now(UTC) - timedelta(days=1),
    )
    headers = _auth(env["analyst_token"])
    first_pr = {"result": "failure", "kind": "pr_closed", "url": "https://github.com/acme/api/pull/1"}
    second_pr = {"result": "failure", "kind": "pr_closed", "url": "https://github.com/acme/api/pull/2"}
    a = env["client"].post(_url(seeded["run_id"]), json=first_pr, headers=headers)
    b = env["client"].post(_url(other), json=second_pr, headers=headers)
    assert a.status_code == 200 and b.status_code == 200, b.text
    assert a.json()["turn_id"] == b.json()["turn_id"] == "t2"
    assert a.json()["feedback_id"] != b.json()["feedback_id"]
    first = chat_message_feedback_repo().get("t2", _ext(seeded["run_id"], "pr_closed"))
    second = chat_message_feedback_repo().get("t2", _ext(other, "pr_closed"))
    assert first["external_ref"] == first_pr["url"]
    assert second["external_ref"] == second_pr["url"]
