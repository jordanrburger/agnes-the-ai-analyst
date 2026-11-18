from datetime import UTC, datetime

import sqlalchemy as sa

from src.repositories import session_taxonomy_pg
from src.repositories.session_classification_pg import SessionClassificationPgRepository


def _rate(
    repo,
    thread_id,
    decision,
    user_id="owner",
    categories=None,
    chunks=(),
    provider="builtin",
    versions=None,
    last_event_at=None,
    content_seen_at=None,
):
    repo.save_rating(
        "analyst",
        thread_id,
        user_id=user_id,
        provider=provider,
        status="ok",
        error=None,
        categories=categories or {},
        extras={},
        versions=versions or {},
        checked=[],
        checked_chars=0,
        decision=decision,
        last_event_at=last_event_at,
        chunks=chunks,
        content_seen_at=content_seen_at,
    )


def _classify(repo, thread_id, decision, user_id="owner"):
    _rate(repo, thread_id, decision, user_id=user_id, content_seen_at=datetime.now(UTC))


def _facet(engine, thread_id, user_id="owner"):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "insert into session_facets (source, thread_id, user_id, prompt_version, extracted_at, model) "
                "values ('analyst', :t, :u, 1, now(), 'm')"
            ),
            {"t": thread_id, "u": user_id},
        )


def _visible(engine, monkeypatch, gate):
    monkeypatch.setattr(session_taxonomy_pg, "_sensitivity_gate_active", lambda: gate)
    with engine.connect() as conn:
        rows = conn.execute(
            sa.text(f"select thread_id from session_facets f where {session_taxonomy_pg.not_held_sql('f')}")
        )
        return {row.thread_id for row in rows}


def test_session_without_a_decision_is_held_back_only_when_scoring_is_on(pg_engine_at_head):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _facet(pg_engine_at_head, "unclassified")
    _facet(pg_engine_at_head, "clean")
    _classify(repo, "clean", "normal")
    assert repo.held_back("analyst", ["unclassified", "clean"]) == {}
    assert repo.held_back("analyst", ["unclassified", "clean"], fail_safe=True) == {"unclassified": "owner"}


def test_held_sessions_leave_the_shared_aggregates(pg_engine_at_head, monkeypatch):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    for thread, decision in (("clean", "normal"), ("secret", "restrict"), ("junk", "erase")):
        _facet(pg_engine_at_head, thread)
        _classify(repo, thread, decision)
    _facet(pg_engine_at_head, "pending")
    assert _visible(pg_engine_at_head, monkeypatch, gate=True) == {"clean"}
    assert _visible(pg_engine_at_head, monkeypatch, gate=False) == {"clean", "pending"}


def test_owner_hold_only_adds_to_the_decision(pg_engine_at_head, monkeypatch):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _facet(pg_engine_at_head, "mine")
    _classify(repo, "mine", "normal")
    assert repo.set_owner_restricted("analyst", "mine", "owner", True)
    assert repo.held_back("analyst", ["mine"]) == {"mine": "owner"}
    assert _visible(pg_engine_at_head, monkeypatch, gate=True) == set()
    repo.set_override("analyst", "mine", "normal", "admin")
    assert repo.held_back("analyst", ["mine"]) == {"mine": "owner"}
    _classify(repo, "mine", "normal")
    assert repo.held_back("analyst", ["mine"]) == {"mine": "owner"}
    assert repo.set_owner_restricted("analyst", "mine", "owner", False)
    assert repo.held_back("analyst", ["mine"]) == {}


def test_owner_hold_is_refused_for_someone_elses_session(pg_engine_at_head):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _classify(repo, "theirs", "normal", user_id="someone")
    assert not repo.set_owner_restricted("analyst", "theirs", "intruder", True)
    assert not repo.set_owner_restricted("analyst", "unknown", "intruder", True)


def test_owner_hold_on_a_session_without_a_decision_can_be_released(pg_engine_at_head):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _facet(pg_engine_at_head, "new")
    assert repo.set_owner_restricted("analyst", "new", "owner", True)
    assert repo.held_back("analyst", ["new"]) == {"new": "owner"}
    assert repo.set_owner_restricted("analyst", "new", "owner", False)
    assert repo.held_back("analyst", ["new"]) == {}
    assert repo.held_back("analyst", ["new"], fail_safe=True) == {"new": "owner"}


def test_effective_decisions_follow_override_and_owner_restriction(pg_engine_at_head):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _classify(repo, "model", "restrict")
    _classify(repo, "released", "restrict")
    repo.set_override("analyst", "released", "normal", "admin")
    _classify(repo, "mine", "normal")
    repo.set_owner_restricted("analyst", "mine", "owner", True)
    assert repo.effective_decisions("analyst", ["model", "released", "mine", "absent"]) == {
        "model": "restrict",
        "released": "normal",
        "mine": "restrict",
    }


def test_analysed_by_owner_lists_only_the_callers_analysed_sessions(pg_engine_at_head):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _facet(pg_engine_at_head, "mine", user_id="owner")
    _facet(pg_engine_at_head, "theirs", user_id="someone")
    assert repo.analysed_by_owner("analyst", ["mine", "theirs", "never"], "owner") == {"mine"}


def _age_all(engine, days=30):
    with engine.begin() as conn:
        conn.execute(sa.text(f"update session_classification set classified_at = now() - interval '{days} days'"))


def _due_all(repo, threads, days=1):
    from datetime import UTC, datetime, timedelta

    for thread in threads:
        repo.set_erase_due("analyst", thread, datetime.now(UTC) - timedelta(days=days))


def _insert_store_session(engine, thread_id, received_at):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "insert into client_sessions (id, client, client_session_id, owner_user_id, first_received_at, part, "
                "last_received_at) values (:t, 'claude_code', :t, 'owner', :at, current_date, :at)"
            ),
            {"t": thread_id, "at": received_at},
        )


def test_purge_skips_unowned_rows_and_reaches_rows_behind_failing_ones(pg_engine_at_head, monkeypatch):
    from datetime import UTC, datetime

    from src import session_sensitivity_purge as purge

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _classify(repo, "unowned", "erase", user_id=None)
    for thread in ("a-fails", "b-fails", "c-erasable", "d-erasable"):
        _classify(repo, thread, "erase", user_id="owner")
    _due_all(repo, ("unowned", "a-fails", "b-fails", "c-erasable", "d-erasable"))
    attempted = []

    def fake_purge_one(thread_id, user_id, failed):
        attempted.append(thread_id)
        if thread_id.endswith("fails"):
            failed.append(thread_id)
            return False
        return True

    monkeypatch.setattr(purge, "PURGE_PAGE", 2)
    monkeypatch.setattr(purge, "_purge_one", fake_purge_one)
    monkeypatch.setattr("src.repositories.session_classification_repo", lambda: repo)
    result = purge.purge_not_saved(7, now=datetime.now(UTC))
    assert attempted == ["a-fails", "b-fails", "c-erasable", "d-erasable"]
    assert result["purged"] == 2
    assert result["failed"] == ["a-fails", "b-fails"]
    assert repo.get("analyst", "unowned")["purged_at"] is None
    assert repo.get("analyst", "a-fails")["purged_at"] is None
    assert repo.get("analyst", "c-erasable")["purged_at"] is not None


def test_an_erase_override_starts_its_own_hold_period(pg_engine_at_head):
    from datetime import UTC, datetime, timedelta

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _classify(repo, "old", "normal")
    repo.set_override("analyst", "old", "erase", "admin", erase_after=timedelta(days=7))
    assert repo.due_for_purge(datetime.now(UTC) + timedelta(days=6), 10) == []
    assert repo.due_for_purge(datetime.now(UTC) + timedelta(days=8), 10) != []


def test_uploaded_files_are_found_for_the_owner_only(pg_engine_at_head):
    from src.repositories.usage_pg import UsagePgRepository

    with pg_engine_at_head.begin() as conn:
        for session_file, user_id in (("owner/s1.jsonl", "owner"), ("other/s1.jsonl", "other")):
            conn.execute(
                sa.text(
                    "insert into usage_session_summary (session_file, session_id, user_id, processor_version) "
                    "values (:f, 's1', :u, 1)"
                ),
                {"f": session_file, "u": user_id},
            )
    repo = UsagePgRepository(pg_engine_at_head)
    assert repo.session_files_for_owner("s1", "owner") == ["owner/s1.jsonl"]
    assert repo.session_files_for_owner("s1", "nobody") == []


def _stricter_mnpi():
    from dataclasses import replace

    from src.session_sensitivity.policy import DEFAULT_BUILTIN_CATEGORIES, SensitivityConfig

    return SensitivityConfig(
        builtin_categories={
            **DEFAULT_BUILTIN_CATEGORIES,
            "mnpi": replace(DEFAULT_BUILTIN_CATEGORIES["mnpi"], threshold=50.0),
        }
    )


SCORED = {
    "mnpi": {"score": 60.0, "decision": "no"},
    "personal": {"score": 0.0, "decision": "no"},
    "pii_high": {"score": 0.0, "decision": "no"},
}
SCORED_CHUNKS = [
    {"idx": 0, "sha256": "a", "chars": 10, "details": {"scores": {"mnpi": 60.0, "personal": 0.0, "pii_high": 0.0}}}
]


def test_a_threshold_change_redecides_stored_scores_without_touching_erased_or_overridden_rows(
    pg_engine_at_head, monkeypatch
):
    from app import instance_config
    from src import session_purge, session_sensitivity_purge

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    for thread in ("borderline", "erased", "overridden", "probe"):
        _rate(
            repo,
            thread,
            "normal",
            categories={} if thread == "probe" else SCORED,
            chunks=SCORED_CHUNKS,
        )
    repo.mark_purged("analyst", "erased")
    repo.set_override("analyst", "overridden", "normal", "super")
    monkeypatch.setattr(instance_config, "get_session_sensitivity_config", _stricter_mnpi)
    monkeypatch.setattr("src.repositories.session_classification_repo", lambda: repo)
    withdrawn: list[str] = []
    monkeypatch.setattr(session_purge, "withdraw_held_signals", lambda ids: withdrawn.extend(ids))

    result = session_sensitivity_purge.redecide_stored()

    rows = repo.rows_for_threads("analyst", ["borderline", "erased", "overridden", "probe"])
    assert rows["borderline"]["decision"] == "restrict"
    assert rows["borderline"]["categories"]["mnpi"] == {"score": 60.0, "decision": "yes"}
    assert rows["borderline"]["versions"]["thresholds"]
    assert rows["erased"]["decision"] == "normal"
    assert repo.effective_decisions("analyst", ["overridden"]) == {"overridden": "normal"}
    assert rows["probe"]["decision"] == "normal"
    assert rows["overridden"]["decision"] == "normal"
    assert withdrawn == ["borderline"]
    assert result["changed"] == 1


def test_save_rating_keeps_history_and_replaces_chunks(pg_engine_at_head):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    first = [{"idx": 0, "sha256": "a", "chars": 5, "details": {"k": 1}}, {"idx": 1, "sha256": "b", "chars": 6}]
    second = [{"idx": 0, "sha256": "c", "chars": 7, "details": {"k": 2}}]
    _rate(repo, "t1", "normal", chunks=first)
    _rate(repo, "t1", "restrict", categories={"mnpi": {"score": 0.9, "decision": "yes"}}, chunks=second)
    with pg_engine_at_head.connect() as conn:
        history = conn.execute(sa.text("select decision, status from session_classification_history")).all()
    assert [tuple(row) for row in history] == [("normal", "ok")]
    details = repo.chunk_details("analyst", "t1")
    assert [(row["idx"], row["sha256"]) for row in details] == [(0, "c")]
    assert repo.get("analyst", "t1")["decision"] == "restrict"


def test_a_stale_save_is_refused_and_keeps_the_newer_rating(pg_engine_at_head):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _rate(repo, "t2", "normal")
    stale = repo.get("analyst", "t2")["rated_at"]
    _rate(repo, "t2", "restrict")
    saved = repo.save_rating(
        "analyst",
        "t2",
        user_id="owner",
        provider="builtin",
        status="ok",
        error=None,
        categories={},
        extras={},
        versions={},
        checked=[],
        checked_chars=0,
        decision="normal",
        last_event_at=None,
        chunks=[],
        was_rated_at=stale,
    )
    assert saved is False
    assert repo.get("analyst", "t2")["decision"] == "restrict"


def test_record_error_sets_the_mark_at_the_limit(pg_engine_at_head):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    counts = [
        repo.record_error("analyst", "t1", user_id="owner", provider="p", error="boom", error_after=3) for _ in range(3)
    ]
    assert counts == [1, 2, 3]
    row = repo.get("analyst", "t1")
    assert (row["status"], row["decision"], row["error_mark"]) == ("error", "pending", True)
    _rate(repo, "t1", "normal")
    row = repo.get("analyst", "t1")
    assert (row["attempts"], row["error_mark"], row["status"]) == (0, False, "ok")


def test_enabled_since_is_set_once(pg_engine_at_head):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    assert repo.enabled_since() == repo.enabled_since()


def test_redecide_leaves_other_providers_rows_alone(pg_engine_at_head, monkeypatch):
    from app import instance_config
    from src import session_purge, session_sensitivity_purge

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _rate(repo, "builtin-row", "normal", categories=SCORED, chunks=SCORED_CHUNKS)
    _rate(repo, "http-row", "normal", categories=SCORED, chunks=SCORED_CHUNKS, provider="http")
    monkeypatch.setattr(instance_config, "get_session_sensitivity_config", _stricter_mnpi)
    monkeypatch.setattr("src.repositories.session_classification_repo", lambda: repo)
    monkeypatch.setattr(session_purge, "withdraw_held_signals", lambda ids: None)
    session_sensitivity_purge.redecide_stored()
    assert repo.get("analyst", "builtin-row")["decision"] == "restrict"
    assert repo.get("analyst", "http-row")["decision"] == "normal"


def _redecide(repo, monkeypatch, config):
    from app import instance_config
    from src import session_purge, session_sensitivity_purge

    monkeypatch.setattr(instance_config, "get_session_sensitivity_config", lambda: config)
    monkeypatch.setattr("src.repositories.session_classification_repo", lambda: repo)
    monkeypatch.setattr(session_purge, "withdraw_held_signals", lambda ids: None)
    return session_sensitivity_purge.redecide_stored()


def _chunks(**scores):
    return [
        {
            "idx": 0,
            "sha256": "a",
            "chars": 10,
            "details": {"scores": {"mnpi": 0.0, "personal": 0.0, "pii_high": 0.0, **scores}},
        }
    ]


def test_redecide_skips_rows_already_on_the_current_thresholds(pg_engine_at_head, monkeypatch):
    from src.session_sensitivity.builtin import thresholds_digest
    from src.session_sensitivity.policy import SensitivityConfig

    config = SensitivityConfig()
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    current = {"thresholds": thresholds_digest(config.builtin_categories)}
    _rate(repo, "held", "restrict", categories=SCORED, chunks=SCORED_CHUNKS, versions=current)
    _redecide(repo, monkeypatch, config)
    assert repo.get("analyst", "held")["decision"] == "restrict"


def test_redecide_never_loosens_a_running_session(pg_engine_at_head, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from src.session_sensitivity.policy import SensitivityConfig

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    now = datetime.now(UTC)
    for thread, last in (("running", now - timedelta(minutes=5)), ("ended", now - timedelta(hours=2))):
        _rate(
            repo,
            thread,
            "restrict",
            categories=SCORED,
            chunks=SCORED_CHUNKS,
            versions={"thresholds": "old"},
            last_event_at=last,
        )
    _redecide(repo, monkeypatch, SensitivityConfig())
    assert repo.get("analyst", "running")["decision"] == "restrict"
    assert repo.get("analyst", "ended")["decision"] == "normal"


def test_redecide_keeps_and_sets_erase_due_dates(pg_engine_at_head, monkeypatch):
    from dataclasses import replace
    from datetime import UTC, datetime, timedelta

    from src.session_sensitivity.policy import DEFAULT_BUILTIN_CATEGORIES, SensitivityConfig

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    ended = datetime.now(UTC) - timedelta(hours=2)
    due = datetime.now(UTC) + timedelta(days=3)
    _rate(
        repo,
        "still",
        "erase",
        categories=SCORED,
        chunks=_chunks(pii_high=95.0),
        versions={"thresholds": "old"},
        last_event_at=ended,
    )
    repo.set_erase_due("analyst", "still", due)
    _rate(
        repo,
        "newly",
        "normal",
        categories=SCORED,
        chunks=_chunks(pii_high=60.0),
        versions={"thresholds": "old"},
        last_event_at=ended,
    )
    config = SensitivityConfig(
        builtin_categories={
            **DEFAULT_BUILTIN_CATEGORIES,
            "pii_high": replace(DEFAULT_BUILTIN_CATEGORIES["pii_high"], threshold=50.0),
        }
    )
    _redecide(repo, monkeypatch, config)
    still, newly = repo.get("analyst", "still"), repo.get("analyst", "newly")
    assert (still["decision"], still["erase_due_at"]) == ("erase", due)
    assert newly["decision"] == "erase"
    assert newly["erase_due_at"] == ended + timedelta(minutes=config.quiet_minutes, days=config.erase_hold_days)


def test_a_newer_rating_wins_over_redecide(pg_engine_at_head, monkeypatch):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _rate(repo, "t1", "normal", categories=SCORED, chunks=SCORED_CHUNKS)
    newer = {**SCORED, "mnpi": {"score": 10.0, "decision": "no"}}
    read = repo.chunk_details

    def racing_read(source, thread_id):
        chunks = read(source, thread_id)
        _rate(repo, thread_id, "normal", categories=newer, chunks=_chunks(mnpi=10.0), versions={"thresholds": "new"})
        return chunks

    monkeypatch.setattr(repo, "chunk_details", racing_read)
    _redecide(repo, monkeypatch, _stricter_mnpi())
    row = repo.get("analyst", "t1")
    assert (row["decision"], row["categories"], row["versions"]) == ("normal", newer, {"thresholds": "new"})


def _purge_run(repo, monkeypatch, config=None):
    from datetime import UTC, datetime

    from app import instance_config
    from src import session_sensitivity_purge as purge
    from src.session_sensitivity.policy import SensitivityConfig

    erased = []

    def fake_purge_one(thread_id, user_id, failed):
        erased.append(thread_id)
        return True

    monkeypatch.setattr(purge, "_purge_one", fake_purge_one)
    monkeypatch.setattr(instance_config, "get_session_sensitivity_config", lambda: config or SensitivityConfig())
    monkeypatch.setattr("src.repositories.session_classification_repo", lambda: repo)
    purge.purge_not_saved(7, now=datetime.now(UTC))
    return erased


def test_erase_waits_for_the_end_and_the_hold(pg_engine_at_head, monkeypatch):
    from datetime import UTC, datetime, timedelta

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    now = datetime.now(UTC)
    ended = now - timedelta(days=8)
    _rate(repo, "held", "erase", last_event_at=now, content_seen_at=now)
    _rate(repo, "past", "erase", last_event_at=ended, content_seen_at=ended)
    repo.set_erase_due("analyst", "held", now + timedelta(days=7, minutes=30))
    repo.set_erase_due("analyst", "past", ended + timedelta(days=7, minutes=30))
    assert _purge_run(repo, monkeypatch) == ["past"]
    assert repo.get("analyst", "held")["purged_at"] is None
    assert repo.get("analyst", "past")["purged_at"] is not None


def test_resumed_session_moves_the_erase(pg_engine_at_head, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from src.session_sensitivity.policy import SensitivityConfig

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    config = SensitivityConfig()
    ended = datetime.now(UTC) - timedelta(days=9)
    resumed = datetime.now(UTC) - timedelta(minutes=5)
    _rate(repo, "resumed", "erase", last_event_at=ended, content_seen_at=ended)
    repo.set_erase_due("analyst", "resumed", ended + timedelta(days=7, minutes=30))
    _insert_store_session(pg_engine_at_head, "resumed", resumed)
    assert _purge_run(repo, monkeypatch, config) == []
    row = repo.get("analyst", "resumed")
    assert row["purged_at"] is None
    expected = resumed + timedelta(minutes=config.quiet_minutes, days=config.erase_hold_days)
    assert abs(row["erase_due_at"] - expected) < timedelta(seconds=1)


def test_unseen_row_with_old_activity_is_erased(pg_engine_at_head, monkeypatch):
    from datetime import UTC, datetime, timedelta

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    old = datetime.now(UTC) - timedelta(days=9)
    _rate(repo, "unseen", "erase", last_event_at=old)
    _insert_store_session(pg_engine_at_head, "unseen", old)
    _due_all(repo, ["unseen"])
    assert _purge_run(repo, monkeypatch) == ["unseen"]


def test_activity_after_the_baseline_but_past_the_hold_is_erased(pg_engine_at_head, monkeypatch):
    from datetime import UTC, datetime, timedelta

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    seen = datetime.now(UTC) - timedelta(days=20)
    _rate(repo, "late", "erase", last_event_at=seen, content_seen_at=seen)
    _insert_store_session(pg_engine_at_head, "late", datetime.now(UTC) - timedelta(days=10))
    _due_all(repo, ["late"])
    assert _purge_run(repo, monkeypatch) == ["late"]


def test_erase_drops_provider_details_keeps_scores(pg_engine_at_head, monkeypatch):
    from datetime import UTC, datetime, timedelta

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    ended = datetime.now(UTC) - timedelta(days=9)
    _rate(
        repo,
        "gone",
        "erase",
        categories=SCORED,
        chunks=SCORED_CHUNKS,
        versions={"thresholds": "v"},
        last_event_at=ended,
        content_seen_at=ended,
    )
    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text('update session_classification set extras = \'{"note": "excerpt"}\'::jsonb'))
    _due_all(repo, ["gone"])
    assert _purge_run(repo, monkeypatch) == ["gone"]
    row = repo.get("analyst", "gone")
    assert row["purged_at"] is not None
    assert row["extras"] == {}
    assert row["categories"] == SCORED
    assert (row["decision"], row["versions"]) == ("erase", {"thresholds": "v"})
    chunks = repo.chunk_details("analyst", "gone")
    assert chunks and all(chunk["details"] == {} and chunk["sha256"] and chunk["chars"] for chunk in chunks)
