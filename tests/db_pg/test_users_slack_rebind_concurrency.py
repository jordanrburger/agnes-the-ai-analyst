from __future__ import annotations

import threading

import sqlalchemy as sa

from src.repositories.users import SlackIdentityConflictError
from src.repositories.users_pg import UsersPgRepository

ROUNDS = 60


def _reset(engine) -> None:
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM users"))
        for user_id, slack_user_id in (("user-a", "U_A"), ("user-b", "U_B")):
            conn.execute(
                sa.text("INSERT INTO users (id, email, slack_user_id) VALUES (:id, :email, :sid)"),
                {"id": user_id, "email": f"{user_id}@example.com", "sid": slack_user_id},
            )


def _swap(repo, barrier, errors, user_id, slack_user_id) -> None:
    barrier.wait()
    try:
        repo.rebind_slack_user_id(user_id, slack_user_id)
    except (sa.exc.DBAPIError, SlackIdentityConflictError) as exc:
        errors.append(exc)


def test_concurrent_slack_identity_swaps_never_deadlock(pg_engine_at_head):
    repo = UsersPgRepository(pg_engine_at_head)
    for _ in range(ROUNDS):
        _reset(pg_engine_at_head)
        barrier = threading.Barrier(2)
        errors: list[Exception] = []
        threads = [
            threading.Thread(target=_swap, args=(repo, barrier, errors, "user-a", "U_B")),
            threading.Thread(target=_swap, args=(repo, barrier, errors, "user-b", "U_A")),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert errors == []
        with pg_engine_at_head.connect() as conn:
            holders = dict(conn.execute(sa.text("SELECT id, slack_user_id FROM users")).all())
        assert holders == {"user-a": "U_B", "user-b": "U_A"}
