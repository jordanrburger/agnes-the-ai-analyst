from __future__ import annotations

import sqlalchemy as sa

from src.repositories.account_merges_pg import AccountMergesPgRepository


def test_insert_get_and_files_round_trip(pg_engine_at_head):
    with pg_engine_at_head.begin() as conn:
        for user_id in ("survivor", "merged"):
            conn.execute(
                sa.text("INSERT INTO users (id, email) VALUES (:u, :e)"),
                {"u": user_id, "e": f"{user_id}@example.com"},
            )
    repo = AccountMergesPgRepository(pg_engine_at_head)
    with pg_engine_at_head.begin() as conn:
        repo.insert(
            conn,
            merged_user_id="merged",
            survivor_user_id="survivor",
            merged_by="admin",
            kept_email="merged",
            report={"moved": {}},
        )
    row = repo.get("merged")
    assert row["kept_email"] == "merged"
    assert row["files_status"] == "pending"
    assert repo.merged_into("merged") == "survivor"
    assert repo.merged_into("survivor") is None
    repo.set_files("merged", "done", {"moved": 2}, duration_ms=5)
    row = repo.get("merged")
    assert (row["files_status"], row["report"]["files_status"]) == ("done", "done")
