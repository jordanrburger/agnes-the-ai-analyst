from __future__ import annotations


def test_a_postgres_only_source_is_unsupported_on_duckdb(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("AGNES_DB_URL", raising=False)

    from app.auth import group_resync
    from app.auth.group_resync import SourceSpec
    from src.repositories import group_sync_state_repo

    group_resync._reset_for_tests()
    group_resync.register_source(
        SourceSpec(
            name="fake_sync",
            label="fake-group",
            configured=lambda: True,
            state=lambda: group_sync_state_repo(),
            eligible=lambda user_id, state: True,
            ineligible_outcome="not_eligible",
            apply=lambda user_id, email: "applied",
            synced_names=lambda user_id: set(),
            audited_outcomes=frozenset({"applied"}),
            audit_params=lambda trigger, added, removed, outcome: {},
        )
    )
    try:
        outcome = group_resync.resync_user(
            "u1", "u1@example.com", min_age_seconds=0, trigger="freshness", source="fake_sync"
        )
    finally:
        group_resync._reset_for_tests()
    assert outcome == "unsupported"
