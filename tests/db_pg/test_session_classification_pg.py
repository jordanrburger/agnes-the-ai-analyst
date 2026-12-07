from datetime import UTC, datetime

import pytest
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
    assert _visible(pg_engine_at_head, monkeypatch, gate=False) == {"clean", "pending", "secret", "junk"}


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


def _insert_store_session(engine, thread_id, received_at, client="claude_code"):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "insert into client_sessions (id, client, client_session_id, owner_user_id, first_received_at, part, "
                "last_received_at) values (:t, :c, :t, 'owner', :at, current_date, :at)"
            ),
            {"t": thread_id, "c": client, "at": received_at},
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
    monkeypatch.setattr(session_purge, "withdraw_held_signals", lambda ids, source="analyst": withdrawn.extend(ids))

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


def test_a_threshold_redecide_keeps_a_providers_secrets_floor_and_the_rule_marker(pg_engine_at_head, monkeypatch):
    from src.session_sensitivity.policy import SensitivityConfig

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    floor = {"score": 95, "decision": "yes"}
    marked = {"score": 100.0, "decision": "yes", "by": "rule"}
    for thread, decision, secrets in (("legacy", "restrict", floor), ("marked", "restrict", marked)):
        _rate(
            repo,
            thread,
            decision,
            categories={**SCORED, "secrets": secrets},
            chunks=SCORED_CHUNKS,
            content_seen_at=datetime.now(UTC),
        )
    _redecide(repo, monkeypatch, SensitivityConfig())
    rows = repo.rows_for_threads("analyst", ["legacy", "marked"])
    assert (rows["legacy"]["decision"], rows["legacy"]["categories"]["secrets"]) == ("restrict", floor)
    assert (rows["marked"]["decision"], rows["marked"]["categories"]["secrets"]) == ("normal", marked)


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


def test_history_page_lists_earlier_ratings_newest_first_with_the_owner(pg_engine_at_head):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _rate(repo, "t1", "normal")
    _rate(repo, "t1", "restrict")
    _rate(repo, "t1", "normal")
    rows, more = repo.history_page(source=None, thread_id=None, limit=50)
    assert not more
    assert [row["decision"] for row in rows] == ["restrict", "normal"]
    assert rows[0]["id"] > rows[1]["id"]
    assert {row["user_id"] for row in rows} == {"owner"}
    assert repo.history_page(source="chat", thread_id="t1", limit=50) == ([], False)


def test_history_page_is_empty_for_a_session_rated_once(pg_engine_at_head):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _rate(repo, "once", "normal")
    assert repo.history_page(source=None, thread_id=None, limit=50) == ([], False)


def test_history_page_orders_by_when_a_rating_was_made_not_when_it_was_replaced(pg_engine_at_head):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _rate(repo, "a", "normal")
    _rate(repo, "b", "normal")
    _rate(repo, "b", "restrict")
    _rate(repo, "a", "restrict")
    rows, _ = repo.history_page(source=None, thread_id=None, limit=10)
    assert [row["thread_id"] for row in rows] == ["b", "a"]


def test_history_page_resumes_after_the_last_row_of_the_previous_page(pg_engine_at_head):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    for thread in ("a", "b", "c"):
        _rate(repo, thread, "normal")
        _rate(repo, thread, "restrict")
    first, more = repo.history_page(source=None, thread_id=None, limit=2)
    assert ([row["thread_id"] for row in first], more) == (["c", "b"], True)
    last = first[-1]
    rest, more = repo.history_page(source=None, thread_id=None, limit=2, after=(last["rated_at"], last["id"]))
    assert ([row["thread_id"] for row in rest], more) == (["a"], False)


def test_history_page_for_one_user_never_lists_another_users_ratings(pg_engine_at_head):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    for thread, user in (("mine", "me"), ("theirs", "you")):
        _rate(repo, thread, "normal", user_id=user)
        _rate(repo, thread, "restrict", user_id=user)
    rows, _ = repo.history_page(source=None, thread_id=None, limit=50, user_id="me")
    assert [row["thread_id"] for row in rows] == ["mine"]
    assert repo.history_page(source=None, thread_id=None, limit=50, user_id="nobody") == ([], False)


def test_history_page_for_a_new_owner_never_lists_the_previous_owners_ratings(pg_engine_at_head):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _rate(repo, "t", "restrict", user_id="old")
    _rate(repo, "t", "normal", user_id="new")
    assert repo.history_page(source=None, thread_id=None, limit=50, user_id="new") == ([], False)
    rows, _ = repo.history_page(source=None, thread_id=None, limit=50, user_id="old")
    assert [(row["decision"], row["user_id"]) for row in rows] == [("restrict", "old")]


def test_a_rating_replaced_after_an_error_under_a_new_owner_is_kept_from_that_owner(pg_engine_at_head):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _rate(repo, "t", "restrict", user_id="old")
    repo.record_error("analyst", "t", user_id="new", provider="builtin", error="boom", error_after=3)
    _rate(repo, "t", "normal", user_id="new")
    assert repo.history_page(source=None, thread_id=None, limit=50, user_id="new") == ([], False)
    rows, _ = repo.history_page(source=None, thread_id=None, limit=50)
    assert [(row["status"], row["user_id"]) for row in rows] == [("error", "old")]


def test_a_rating_replaced_after_an_error_stays_in_its_owners_history(pg_engine_at_head):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _rate(repo, "t", "restrict", user_id="owner")
    repo.record_error("analyst", "t", user_id="owner", provider="builtin", error="boom", error_after=3)
    _rate(repo, "t", "normal", user_id="owner")
    rows, _ = repo.history_page(source=None, thread_id=None, limit=50, user_id="owner")
    assert [(row["status"], row["decision"], row["user_id"]) for row in rows] == [("error", "restrict", "owner")]


def test_an_error_on_a_rating_without_an_owner_does_not_give_it_one(pg_engine_at_head):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _rate(repo, "t", "restrict", user_id=None)
    repo.record_error("analyst", "t", user_id="new", provider="builtin", error="boom", error_after=3)
    assert repo.get("analyst", "t")["user_id"] is None
    _rate(repo, "t", "normal", user_id="new")
    assert repo.history_page(source=None, thread_id=None, limit=50, user_id="new") == ([], False)


def test_an_error_under_a_new_owner_never_hands_over_the_previous_owners_rating(pg_engine_at_head):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _rate(repo, "t", "restrict", user_id="old")
    repo.record_error("analyst", "t", user_id="new", provider="builtin", error="boom", error_after=3)
    assert repo.ratings_page(user_id="new", limit=50, offset=0) == (0, [])
    total, rows = repo.ratings_page(user_id="old", limit=50, offset=0)
    assert (total, rows[0]["status"], rows[0]["decision"]) == (1, "error", "restrict")
    repo.record_error("analyst", "fresh", user_id="first", provider="builtin", error="boom", error_after=3)
    assert repo.get("analyst", "fresh")["user_id"] == "first"


def test_history_rows_archived_without_an_owner_are_listed_only_unfiltered(pg_engine_at_head):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _rate(repo, "t", "normal", user_id="owner")
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "insert into session_classification_history (source, thread_id, rated_at, status, decision) "
                "values ('analyst', 't', now(), 'ok', 'restrict')"
            )
        )
    assert repo.history_page(source=None, thread_id=None, limit=50, user_id="owner") == ([], False)
    rows, _ = repo.history_page(source=None, thread_id=None, limit=50)
    assert [(row["decision"], row["user_id"]) for row in rows] == [("restrict", None)]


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


def test_turning_the_switch_on_records_the_floor_at_save_time(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only")
    from src.repositories import session_classification_repo

    monkeypatch.delenv("STATE_DIR", raising=False)
    client, admin = seeded_app_both["client"], {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
    repo = session_classification_repo()
    assert repo.enabled_floor() is None
    before = datetime.now(UTC)
    saved = client.post(
        "/api/admin/server-config",
        json={"sections": {"session_analysis": {"sensitivity": {"enabled": True}}}},
        headers=admin,
    )
    assert saved.status_code == 200, saved.text
    floor = repo.enabled_floor()
    assert floor is not None and before <= floor <= datetime.now(UTC)
    assert repo.enabled_since() == floor


def test_redecide_leaves_other_providers_rows_alone(pg_engine_at_head, monkeypatch):
    from app import instance_config
    from src import session_purge, session_sensitivity_purge

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _rate(repo, "builtin-row", "normal", categories=SCORED, chunks=SCORED_CHUNKS)
    _rate(repo, "http-row", "normal", categories=SCORED, chunks=SCORED_CHUNKS, provider="http")
    monkeypatch.setattr(instance_config, "get_session_sensitivity_config", _stricter_mnpi)
    monkeypatch.setattr("src.repositories.session_classification_repo", lambda: repo)
    monkeypatch.setattr(session_purge, "withdraw_held_signals", lambda ids, source="analyst": None)
    session_sensitivity_purge.redecide_stored()
    assert repo.get("analyst", "builtin-row")["decision"] == "restrict"
    assert repo.get("analyst", "http-row")["decision"] == "normal"


def _meanwhile(repo, monkeypatch, write):
    real = repo.update_decision

    def raced(source, thread_id, compute, **kwargs):
        write()
        return real(source, thread_id, compute, **kwargs)

    monkeypatch.setattr(repo, "update_decision", raced)


def _actions(**changed):
    from src.session_sensitivity.policy import DEFAULT_ACTIONS, actions_digest

    return actions_digest({**DEFAULT_ACTIONS, **changed})


def _set_actions_digest(engine, thread_id, digest):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "update session_classification set versions = versions || jsonb_build_object('actions', "
                "cast(:d as text)) where thread_id = :t"
            ),
            {"d": digest, "t": thread_id},
        )


def test_a_threshold_redecide_that_loses_to_an_actions_change_writes_nothing(pg_engine_at_head, monkeypatch):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _rate(repo, "racing", "normal", categories=SCORED, chunks=SCORED_CHUNKS, versions={"actions": _actions()})
    _meanwhile(repo, monkeypatch, lambda: _set_actions_digest(pg_engine_at_head, "racing", _actions(mnpi="record")))
    result = _redecide(repo, monkeypatch, _stricter_mnpi())
    row = repo.get("analyst", "racing")
    assert (result["changed"], row["decision"], row["categories"]["mnpi"]["decision"]) == (0, "normal", "no")
    assert row["versions"] == {"actions": _actions(mnpi="record")}


def test_a_threshold_redecide_under_a_superseded_action_never_makes_a_session_erasable(pg_engine_at_head, monkeypatch):
    from dataclasses import replace
    from datetime import UTC, datetime, timedelta

    from src.session_sensitivity.policy import DEFAULT_BUILTIN_CATEGORIES, SensitivityConfig

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    ended = datetime.now(UTC) - timedelta(days=9)
    _rate(
        repo,
        "pii",
        "normal",
        categories={**SCORED, "pii_high": {"score": 85.0, "decision": "no"}},
        chunks=_chunks(pii_high=85.0),
        versions={"actions": _actions()},
        last_event_at=ended,
        content_seen_at=ended,
    )
    lowered = SensitivityConfig(
        builtin_categories={
            **DEFAULT_BUILTIN_CATEGORIES,
            "pii_high": replace(DEFAULT_BUILTIN_CATEGORIES["pii_high"], threshold=80.0),
        }
    )
    _meanwhile(repo, monkeypatch, lambda: _set_actions_digest(pg_engine_at_head, "pii", _actions(pii_high="record")))
    _redecide(repo, monkeypatch, lowered)
    row = repo.get("analyst", "pii")
    assert (row["decision"], row["erase_due_at"]) == ("normal", None)
    recorded = replace(lowered, actions={**lowered.actions, "pii_high": "record"})
    assert _purge_run(repo, monkeypatch, recorded) == []


def test_a_threshold_redecide_never_rates_a_row_a_provider_took_over_meanwhile(pg_engine_at_head, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from src.session_sensitivity.policy import SensitivityConfig

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    ended = datetime.now(UTC) - timedelta(days=9)
    _rate(repo, "taken", "erase", categories=SCORED, chunks=_chunks(personal=100.0), versions={"thresholds": "old"})
    clean = {**SCORED, "personal": {"score": 0.0, "decision": "no"}}

    def provider_rates():
        _rate(
            repo,
            "taken",
            "normal",
            categories=clean,
            chunks=_chunks(personal=100.0, pii_high=100.0),
            provider="http",
            last_event_at=ended,
            content_seen_at=ended,
        )

    _meanwhile(repo, monkeypatch, provider_rates)
    _redecide(repo, monkeypatch, SensitivityConfig())
    row = repo.get("analyst", "taken")
    assert (row["provider"], row["decision"], row["erase_due_at"], row["categories"]) == ("http", "normal", None, clean)


def test_the_purge_defers_a_decision_made_under_a_policy_that_is_no_longer_current(pg_engine_at_head, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from src.session_sensitivity.builtin import thresholds_digest
    from src.session_sensitivity.policy import SensitivityConfig

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    ended = datetime.now(UTC) - timedelta(days=9)
    current = thresholds_digest(SensitivityConfig().builtin_categories)
    for thread, versions in (
        ("old-actions", {"actions": "old", "thresholds": current}),
        ("old-thresholds", {"actions": _actions(), "thresholds": "old"}),
        ("current", {"actions": _actions(), "thresholds": current}),
        ("unstamped", {}),
    ):
        _rate(
            repo,
            thread,
            "erase",
            categories=SCORED,
            chunks=SCORED_CHUNKS,
            versions=versions,
            last_event_at=ended,
            content_seen_at=ended,
        )
    _due_all(repo, ["old-actions", "old-thresholds", "current", "unstamped"])
    assert sorted(_purge_run(repo, monkeypatch)) == ["current", "unstamped"]
    _set_actions_digest(pg_engine_at_head, "old-actions", _actions())
    assert _purge_run(repo, monkeypatch) == ["old-actions"]


def test_a_decision_write_waits_for_an_erase_in_progress(pg_engine_at_head):
    import threading
    from datetime import timedelta

    from src.session_sensitivity.policy import DecisionChange

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _rate(repo, "erasing", "normal")
    seen = []

    def write():
        seen.append(
            repo.update_decision(
                "analyst", "erasing", lambda row: DecisionChange("restrict"), erase_after=timedelta(days=1)
            )
        )

    with repo.erase_lock("analyst", "erasing"):
        writer = threading.Thread(target=write)
        writer.start()
        writer.join(timeout=1.5)
        assert writer.is_alive()
        repo.mark_purged("analyst", "erasing")
    writer.join(timeout=30)
    assert seen == [None]
    assert repo.get("analyst", "erasing")["decision"] == "normal"


def _with_a_new_category(actions=None):
    from src.session_sensitivity.policy import (
        DEFAULT_ACTIONS,
        DEFAULT_BUILTIN_CATEGORIES,
        BuiltinCategory,
        SensitivityConfig,
    )

    return SensitivityConfig(
        builtin_categories={**DEFAULT_BUILTIN_CATEGORIES, "legal": BuiltinCategory("legal?", 50.0, "max")},
        actions={**DEFAULT_ACTIONS, "legal": "off", **(actions or {})},
    )


def _quiet_erase(repo, thread_id):
    from datetime import timedelta

    ended = datetime.now(UTC) - timedelta(days=30)
    _rate(
        repo,
        thread_id,
        "erase",
        categories={**SCORED, "pii_high": {"score": 92.0, "decision": "yes"}},
        chunks=[
            {
                "idx": 0,
                "sha256": "a",
                "chars": 10,
                "details": {"scores": {"mnpi": 60.0, "personal": 0.0, "pii_high": 92.0}},
            }
        ],
        versions={"thresholds": "old"},
        last_event_at=ended,
        content_seen_at=ended,
    )


def test_a_rating_the_new_thresholds_cannot_recompute_is_stamped_and_keeps_its_verdicts(pg_engine_at_head, monkeypatch):
    from src.session_sensitivity.builtin import thresholds_digest

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _quiet_erase(repo, "kept")
    config = _with_a_new_category()
    _redecide(repo, monkeypatch, config)
    row = repo.get("analyst", "kept")
    assert row["decision"] == "erase"
    assert row["versions"]["thresholds"] == thresholds_digest(config.builtin_categories)


def test_a_rating_the_new_thresholds_cannot_recompute_follows_a_looser_action(pg_engine_at_head, monkeypatch):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _quiet_erase(repo, "released")
    _redecide(repo, monkeypatch, _with_a_new_category({"pii_high": "record"}))
    row = repo.get("analyst", "released")
    assert (row["decision"], row["erase_due_at"]) == ("normal", None)


def test_changed_actions_never_release_a_rating_that_waits_for_new_thresholds(pg_engine_at_head, monkeypatch):
    from datetime import timedelta

    from app.worker import kinds_session_sensitivity as worker
    from src.session_sensitivity.policy import DEFAULT_ACTIONS, SensitivityConfig, erase_delay

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    ended = datetime.now(UTC) - timedelta(days=2)
    _rate(
        repo,
        "held",
        "restrict",
        categories={
            **SCORED,
            "mnpi": {"score": 60.0, "decision": "yes"},
            "secrets": {"score": 0.0, "decision": "no", "by": "rule"},
        },
        chunks=SCORED_CHUNKS,
        versions={"thresholds": "old", "actions": "old"},
        last_event_at=ended,
        content_seen_at=ended,
    )
    base = _stricter_mnpi()
    config = SensitivityConfig(
        builtin_categories=base.builtin_categories, actions={**DEFAULT_ACTIONS, "mnpi": "record"}
    )
    run = worker._Run(repo, None, config)
    run.redecide_row(repo.actions_stale_page(run.digest, 10)[0], datetime.now(UTC), erase_delay(config))
    row = repo.get("analyst", "held")
    assert (row["decision"], row["versions"]["actions"]) == ("restrict", run.digest)
    _redecide(repo, monkeypatch, config)
    assert repo.get("analyst", "held")["decision"] == "normal"


def test_a_new_category_without_scores_still_applies_changed_thresholds_to_the_others(pg_engine_at_head, monkeypatch):
    from dataclasses import replace

    from src.session_sensitivity.policy import DEFAULT_BUILTIN_CATEGORIES

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _quiet_erase(repo, "raised")
    config = _with_a_new_category()
    config = replace(
        config,
        builtin_categories={
            **config.builtin_categories,
            "pii_high": replace(DEFAULT_BUILTIN_CATEGORIES["pii_high"], threshold=95.0),
        },
    )
    _redecide(repo, monkeypatch, config)
    row = repo.get("analyst", "raised")
    assert (row["decision"], row["erase_due_at"]) == ("normal", None)
    assert row["categories"]["pii_high"] == {"score": 92.0, "decision": "no"}


def test_a_looser_action_on_a_running_session_is_not_stamped_until_it_ends(pg_engine_at_head):
    from datetime import timedelta

    from app.worker import kinds_session_sensitivity as worker
    from src.session_sensitivity.policy import DEFAULT_ACTIONS, SensitivityConfig, erase_delay

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    now = datetime.now(UTC)
    _rate(
        repo,
        "live",
        "erase",
        categories={
            **SCORED,
            "personal": {"score": 90.0, "decision": "yes"},
            "secrets": {"score": 0.0, "decision": "no", "by": "rule"},
        },
        chunks=SCORED_CHUNKS,
        versions={"thresholds": "old", "actions": "old"},
        last_event_at=now - timedelta(minutes=2),
        content_seen_at=now - timedelta(minutes=2),
    )
    config = SensitivityConfig(
        builtin_categories=_stricter_mnpi().builtin_categories, actions={**DEFAULT_ACTIONS, "personal": "record"}
    )
    run = worker._Run(repo, None, config)
    run.redecide_row(repo.actions_stale_page(run.digest, 10)[0], now, erase_delay(config))
    row = repo.get("analyst", "live")
    assert (row["decision"], row["versions"]["actions"]) == ("erase", "old")


def _redecide(repo, monkeypatch, config):
    from app import instance_config
    from src import session_purge, session_sensitivity_purge

    monkeypatch.setattr(instance_config, "get_session_sensitivity_config", lambda: config)
    monkeypatch.setattr("src.repositories.session_classification_repo", lambda: repo)
    monkeypatch.setattr(session_purge, "withdraw_held_signals", lambda ids, source="analyst": None)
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


def test_redecide_never_loosens_a_running_or_partly_checked_session(pg_engine_at_head, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from src.session_sensitivity.policy import SensitivityConfig

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    now = datetime.now(UTC)
    ended = now - timedelta(hours=2)
    for thread, last, seen in (
        ("running", now - timedelta(minutes=5), None),
        ("ended", ended, ended),
        ("partly-checked", ended, None),
    ):
        _rate(
            repo,
            thread,
            "restrict",
            categories=SCORED,
            chunks=SCORED_CHUNKS,
            versions={"thresholds": "old"},
            last_event_at=last,
            content_seen_at=seen,
        )
    _redecide(repo, monkeypatch, SensitivityConfig())
    assert repo.get("analyst", "running")["decision"] == "restrict"
    assert repo.get("analyst", "ended")["decision"] == "normal"
    assert repo.get("analyst", "partly-checked")["decision"] == "restrict"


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


def test_an_erase_override_waits_for_a_rated_resumed_session_to_go_quiet(pg_engine_at_head, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from app import instance_config
    from src import session_sensitivity_purge as purge
    from src.session_sensitivity.policy import SensitivityConfig

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    config = SensitivityConfig()
    now = datetime.now(UTC)
    ended = now - timedelta(days=9)
    _rate(repo, "active", "normal", last_event_at=ended, content_seen_at=ended)
    repo.set_override("analyst", "active", "erase", "admin", erase_after=timedelta(days=7))
    repo.set_erase_due("analyst", "active", now - timedelta(minutes=1))
    _insert_store_session(pg_engine_at_head, "active", now - timedelta(minutes=5))
    _rate(repo, "active", "normal", last_event_at=now - timedelta(minutes=5), content_seen_at=now)
    erased = []

    def fake_purge_one(thread_id, user_id, failed):
        erased.append(thread_id)
        return True

    monkeypatch.setattr(purge, "_purge_one", fake_purge_one)
    monkeypatch.setattr(instance_config, "get_session_sensitivity_config", lambda: config)
    monkeypatch.setattr("src.repositories.session_classification_repo", lambda: repo)
    assert purge.purge_not_saved(7, now=now)["deferred"] == 1
    assert erased == []
    assert repo.get("analyst", "active")["erase_due_at"] < now
    later = now + timedelta(minutes=config.quiet_minutes)
    assert purge.purge_not_saved(7, now=later)["purged"] == 1
    assert erased == ["active"]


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

    from src.session_sensitivity.builtin import thresholds_digest
    from src.session_sensitivity.policy import SensitivityConfig

    current = thresholds_digest(SensitivityConfig().builtin_categories)
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    ended = datetime.now(UTC) - timedelta(days=9)
    _rate(
        repo,
        "gone",
        "erase",
        categories=SCORED,
        chunks=SCORED_CHUNKS,
        versions={"thresholds": current},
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
    assert (row["decision"], row["versions"]) == ("erase", {"thresholds": current})
    chunks = repo.chunk_details("analyst", "gone")
    assert chunks and all(chunk["details"] == {} and chunk["sha256"] and chunk["chars"] for chunk in chunks)


def test_a_rating_saved_after_the_erase_keeps_no_provider_details(pg_engine_at_head):
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _rate(repo, "gone", "erase", categories=SCORED, chunks=SCORED_CHUNKS)
    started = repo.get("analyst", "gone")["rated_at"]
    repo.mark_purged("analyst", "gone")
    repo.drop_provider_details("analyst", "gone")
    saved = repo.save_rating(
        "analyst",
        "gone",
        user_id="owner",
        provider="builtin",
        status="ok",
        error=None,
        categories=SCORED,
        extras={"note": "excerpt"},
        versions={},
        checked=[],
        checked_chars=0,
        decision="erase",
        last_event_at=None,
        chunks=SCORED_CHUNKS,
        was_rated_at=started,
    )
    assert saved
    assert repo.get("analyst", "gone")["extras"] == {}
    assert [(c["sha256"], c["details"]) for c in repo.chunk_details("analyst", "gone")] == [("a", {})]


def test_the_purge_skips_a_row_no_longer_erase_when_it_gets_to_it(pg_engine_at_head, monkeypatch):
    from datetime import UTC, datetime

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _classify(repo, "flipped", "erase")
    _due_all(repo, ["flipped"])
    due = repo.due_for_purge(datetime.now(UTC), 10)
    repo.set_override("analyst", "flipped", "normal", "admin")
    monkeypatch.setattr(repo, "due_for_purge", lambda now, limit, after=None: due if after is None else [])
    assert _purge_run(repo, monkeypatch) == []
    assert repo.get("analyst", "flipped")["purged_at"] is None


@pytest.fixture
def chat_store(pg_engine_at_head, monkeypatch, tmp_path):
    from src import db_pg

    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SESSION_DATA_DIR", str(tmp_path / "user_sessions"))
    db_pg.dispose()
    try:
        yield pg_engine_at_head
    finally:
        db_pg.dispose()


def _chat_with_signals(engine, chat_id, ended):
    with engine.begin() as conn:
        conn.execute(sa.text("insert into users (id, email) values ('owner', 'owner@example.com')"))
        conn.execute(
            sa.text(
                "insert into chat_sessions (id, user_email, surface, started_at, last_message_at) "
                "values (:id, 'owner@example.com', 'web', :at, :at)"
            ),
            {"id": chat_id, "at": ended},
        )
        for source in ("chat", "analyst"):
            conn.execute(
                sa.text(
                    "insert into memory_signals (id, source, thread_id, signal_ordinal, prompt_version, signal_kind, "
                    "subject) values (:id, :s, :t, 0, 1, 'fact', 'x')"
                ),
                {"id": f"{source}-signal", "s": source, "t": chat_id},
            )


def _signal_sources(engine):
    with engine.connect() as conn:
        return {row[0] for row in conn.execute(sa.text("select source from memory_signals"))}


def test_a_held_chat_withdraws_its_signals(chat_store, monkeypatch):
    from datetime import UTC, datetime

    from app.api import admin_session_sensitivity as route
    from src.session_sensitivity.policy import SensitivityConfig

    pg_engine_at_head = chat_store
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _chat_with_signals(pg_engine_at_head, "c1", datetime.now(UTC))
    repo.save_rating(
        "chat",
        "c1",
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
        chunks=(),
    )
    monkeypatch.setattr(route, "get_session_sensitivity_config", lambda: SensitivityConfig())
    monkeypatch.setattr(route, "actor_reaches_restricted", lambda actor, conn=None: True)
    route.set_override("chat", "c1", route.OverrideBody(decision="restrict"), user={"id": "admin"})
    assert _signal_sources(pg_engine_at_head) == {"analyst"}


def test_chat_erase_keeps_usage_and_removes_text_and_export(chat_store, monkeypatch, tmp_path):
    import json
    from datetime import UTC, datetime, timedelta

    from app import instance_config
    from app.chat.workdir import upload_storage_path
    from src import session_sensitivity_purge as purge
    from src.session_sensitivity.policy import SensitivityConfig

    pg_engine_at_head = chat_store
    monkeypatch.setattr(instance_config, "get_session_sensitivity_config", lambda: SensitivityConfig())
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    ended = datetime.now(UTC) - timedelta(days=9)
    _chat_with_signals(pg_engine_at_head, "c1", ended)
    parts = [{"type": "text", "text": "the secret plan"}, {"type": "tool", "tool": "q", "args": {"sql": "x"}}]
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "insert into chat_messages (id, session_id, role, content, parts, tokens_in, tokens_out, created_at) "
                "values ('m1', 'c1', 'user', 'tell me the secret', null, null, null, :at), "
                "('m2', 'c1', 'assistant', 'the secret plan', cast(:p as jsonb), 120, 30, :at)"
            ),
            {"at": ended, "p": json.dumps(parts)},
        )
        conn.execute(
            sa.text(
                "insert into llm_usage (id, session_id, model, input_tokens, output_tokens) "
                "values ('u1', 'c1', 'm', 120, 30)"
            )
        )
        conn.execute(
            sa.text(
                "insert into agent_runs (id, agent_id, owner_user_id, trigger_kind, prompt, status, session_id, "
                "summary, tokens_input, started_at) values ('r1', 'a1', 'owner', 'chat', 'tell me the secret', "
                "'succeeded', 'c1', 'the secret plan', 120, :at)"
            ),
            {"at": ended},
        )
        conn.execute(sa.text("update chat_sessions set title = 'the secret plan' where id = 'c1'"))
        conn.execute(
            sa.text(
                "insert into chat_turn_outputs (session_id, turn_id, path, name, size_bytes, change_token) "
                "values ('c1', 't1', 'outputs/plan.csv', 'plan.csv', 5, 'x')"
            )
        )
        conn.execute(
            sa.text(
                "insert into session_facets (source, thread_id, user_id, prompt_version, extracted_at, model) "
                "values ('chat', 'c1', 'owner', 1, now(), 'm')"
            )
        )
        conn.execute(
            sa.text(
                "insert into chat_uploads (id, owner_email, owner_chat_id, filename, storage) "
                "values ('cup_0123456789abcdef', 'owner@example.com', 'c1', 'plan.csv', 'by_id')"
            )
        )
        conn.execute(
            sa.text(
                "insert into chat_upload_conversions (upload_id, owner_email, chat_id, status, derived_name) "
                "values ('cup_0123456789abcdef', 'owner@example.com', 'c1', 'ready', 'plan.pdf'), "
                "('cup_fedcba9876543210', 'owner@example.com', 'c1', 'ready', 'plan.pdf')"
            )
        )
    upload = upload_storage_path("owner@example.com", "cup_0123456789abcdef", "plan.csv")
    upload.parent.mkdir(parents=True)
    upload.write_text("a,b\n")
    export = tmp_path / "user_sessions" / "owner" / "chat-c1.jsonl"
    export.parent.mkdir(parents=True)
    export.write_text('{"type": "user"}\n')
    sidecar = export.with_name(export.name + ".watermark")
    sidecar.write_text("{}")
    repo.save_rating(
        "chat",
        "c1",
        user_id="owner",
        provider="builtin",
        status="ok",
        error=None,
        categories={},
        extras={},
        versions={},
        checked=[],
        checked_chars=0,
        decision="erase",
        last_event_at=ended,
        chunks=(),
        content_seen_at=ended,
    )
    repo.set_erase_due("chat", "c1", ended + timedelta(days=7, minutes=30))

    result = purge.purge_not_saved(7, now=datetime.now(UTC))

    assert (result["purged"], result["failed"]) == (1, [])
    with pg_engine_at_head.connect() as conn:
        messages = conn.execute(
            sa.text("select role, content, parts, tokens_in, tokens_out from chat_messages order by id")
        ).all()
        usage = conn.execute(sa.text("select session_id, input_tokens from llm_usage")).all()
        outputs = conn.execute(sa.text("select count(*) from chat_turn_outputs")).scalar()
        facets = conn.execute(sa.text("select count(*) from session_facets")).scalar()
        sessions = conn.execute(sa.text("select count(*) from chat_sessions")).scalar()
        uploads = conn.execute(sa.text("select count(*) from chat_uploads")).scalar()
        conversions = conn.execute(sa.text("select count(*) from chat_upload_conversions")).scalar()
        title = conn.execute(sa.text("select title from chat_sessions")).scalar()
        run = conn.execute(sa.text("select prompt, summary, status, tokens_input from agent_runs")).one()
    assert [(m.role, m.tokens_in, m.tokens_out) for m in messages] == [("user", None, None), ("assistant", 120, 30)]
    assert all(m.content == purge.ERASED and m.parts == [{"type": "text", "text": purge.ERASED}] for m in messages)
    assert "secret" not in json.dumps([list(m) for m in messages])
    assert [tuple(row) for row in usage] == [("c1", 120)]
    assert (outputs, facets, uploads, conversions, sessions) == (0, 0, 0, 0, 1)
    assert not upload.exists()
    assert title == purge.ERASED
    assert (run.prompt, run.summary, run.status, run.tokens_input) == ("", None, "succeeded", 120)
    assert _signal_sources(pg_engine_at_head) == {"analyst"}
    assert not export.exists() and not sidecar.exists()
    assert repo.get("chat", "c1")["purged_at"] is not None


def test_a_chat_the_rater_can_never_reach_is_never_and_a_continued_one_is_not(pg_engine_at_head):
    from datetime import UTC, datetime, timedelta

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    now = datetime.now(UTC)
    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("insert into users (id, email) values ('owner', 'owner@example.com')"))
        conn.execute(
            sa.text(
                "insert into chat_sessions (id, user_email, surface, started_at, last_message_at) values "
                "('ghost', 'gone@example.com', 'web', :now, :now), "
                "('continued', 'owner@example.com', 'web', :old, :now)"
            ),
            {"now": now, "old": now - timedelta(days=90)},
        )
    assert repo.unratable_chats(["ghost", "continued"]) == set()
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "insert into session_sensitivity_state (key, value, updated_at) "
                "values ('enabled_since', cast(:v as jsonb), now())"
            ),
            {"v": f'"{(now - timedelta(days=1)).isoformat()}"'},
        )
    assert repo.unratable_chats(["ghost", "continued"]) == {"ghost"}


def test_a_chat_with_usage_and_facets_is_a_candidate_only_as_a_chat(pg_engine_at_head):
    from datetime import UTC, datetime, timedelta

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    now = datetime.now(UTC)
    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("insert into users (id, email) values ('owner', 'owner@example.com')"))
        conn.execute(
            sa.text(
                "insert into chat_sessions (id, user_email, surface, started_at, last_message_at) "
                "values ('chat_1', 'owner@example.com', 'web', :now, :now)"
            ),
            {"now": now},
        )
        conn.execute(
            sa.text(
                "insert into usage_session_summary (session_file, session_id, user_id, processor_version, started_at) "
                "values ('owner/chat-chat_1.jsonl', 'chat_1', 'owner', 1, :now)"
            ),
            {"now": now},
        )
    _facet(pg_engine_at_head, "chat_1")
    since = now - timedelta(days=1)
    due = repo.due_candidates(10, since=since)
    assert [(row["source"], row["thread_id"]) for row in due] == [("chat", "chat_1")]
    assert repo.backfill_scope((since, now + timedelta(minutes=1)))["sessions"] == 1
    assert repo.report(since, 10)["unclassified_by_source"]["analyst"] == 0


def test_an_erasing_chat_is_not_exported_and_its_text_goes_before_the_file(chat_store, monkeypatch, tmp_path):
    from datetime import UTC, datetime, timedelta

    from app.chat import session_export
    from src import session_purge
    from src import session_sensitivity_purge as purge

    engine = chat_store
    repo = SessionClassificationPgRepository(engine)
    ended = datetime.now(UTC) - timedelta(days=9)
    _chat_with_signals(engine, "c1", ended)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "insert into chat_messages (id, session_id, role, content, created_at) "
                "values ('m1', 'c1', 'user', 'the secret plan', :at)"
            ),
            {"at": ended},
        )
    _rate_chat(repo, "c1", "erase", ended)
    repo.set_erase_due("chat", "c1", ended + timedelta(days=7, minutes=30))
    monkeypatch.setattr(session_export, "transcript_expired", lambda *args: False)
    assert session_export.export_chat_session_jsonl("c1") is None
    assert not (tmp_path / "user_sessions" / "owner" / "chat-c1.jsonl").exists()

    seen = []
    real = session_purge.purge_transcript_files

    def spy(keys):
        with engine.connect() as conn:
            seen.append(conn.execute(sa.text("select content from chat_messages")).scalar())
        return real(keys)

    monkeypatch.setattr(session_purge, "purge_transcript_files", spy)
    purge.purge_not_saved(7, now=datetime.now(UTC))
    assert seen == [purge.ERASED]


def _rate_chat(repo, chat_id, decision, ended):
    repo.save_rating(
        "chat",
        chat_id,
        user_id="owner",
        provider="builtin",
        status="ok",
        error=None,
        categories={},
        extras={},
        versions={},
        checked=[],
        checked_chars=0,
        decision=decision,
        last_event_at=ended,
        chunks=(),
        content_seen_at=ended,
    )


def test_an_agent_owner_and_any_participant_can_restrict_a_chat(pg_engine_at_head):
    from datetime import UTC, datetime, timedelta

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    now = datetime.now(UTC)
    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("insert into users (id, email) values ('owner', 'owner@example.com')"))
        conn.execute(
            sa.text("insert into agents (id, owner_user_id, name, slug) values ('a1', 'builder', 'Helper', 'helper')")
        )
        conn.execute(
            sa.text(
                "insert into chat_sessions (id, user_email, surface, agent_id, started_at, last_message_at) "
                "values ('c1', 'owner@example.com', 'api', 'a1', :now, :now)"
            ),
            {"now": now},
        )
    assert repo.chat_readers(["c1"], "builder", "builder@example.com") == {"c1": "participant"}
    assert repo.chat_readers(["c1"], "stranger", "stranger@example.com") == {}
    assert repo.restrict_chat("c1")
    assert repo.effective_decisions("chat", ["c1"]) == {"c1": "restrict"}
    assert not hasattr(repo, "set_chat_restricted")
    _facet(pg_engine_at_head, "placeholder")
    assert repo.set_owner_restricted("analyst", "placeholder", "owner", True)
    repo.set_override("analyst", "placeholder", "erase", "admin", erase_after=timedelta(days=7))
    assert repo.set_owner_restricted("analyst", "placeholder", "owner", False)
    assert repo.get("analyst", "placeholder")["override_decision"] == "erase"


def test_automatic_decisions_leave_an_override_deadline_alone(pg_engine_at_head):
    from datetime import timedelta

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    ended = datetime.now(UTC) - timedelta(days=10)
    _rate(repo, "held", "restrict", last_event_at=ended)
    repo.set_override("analyst", "held", "erase", "super", erase_after=timedelta(days=7))
    due = repo.get("analyst", "held")["erase_due_at"]
    repo.redecide(
        "analyst",
        "held",
        decision="erase",
        was_decision="restrict",
        was_rated_at=repo.get("analyst", "held")["rated_at"],
        erase_after=timedelta(days=7),
    )
    _rate(repo, "held", "normal", last_event_at=ended)
    assert repo.get("analyst", "held")["erase_due_at"] == due


def test_clearing_an_override_reschedules_an_erase_rating_from_now(pg_engine_at_head):
    from datetime import timedelta

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    now = datetime.now(UTC)
    _rate(repo, "restored", "erase", last_event_at=now - timedelta(days=10))
    repo.set_override("analyst", "restored", "restrict", "super", erase_after=timedelta(days=7), hold=timedelta(days=7))
    repo.set_override("analyst", "restored", None, "super", erase_after=timedelta(days=7), hold=timedelta(days=7))
    due = [
        [row["thread_id"] for row in repo.due_for_purge(at, 10)]
        for at in (now + timedelta(days=6), now + timedelta(days=8))
    ]
    assert due == [[], ["restored"]]


def test_a_release_while_the_erase_runs_is_refused(pg_engine_at_head, monkeypatch):
    import threading

    from src import session_sensitivity_purge as purge
    from src.repositories.session_classification_pg import SessionAlreadyErased

    repo = SessionClassificationPgRepository(pg_engine_at_head)
    _classify(repo, "racing", "erase")
    _due_all(repo, ["racing"])
    outcome = []

    def release():
        try:
            outcome.append(repo.set_override("analyst", "racing", "normal", "super"))
        except SessionAlreadyErased:
            outcome.append("already erased")

    def erase(thread_id, user_id, failed):
        worker = threading.Thread(target=release)
        worker.start()
        worker.join(1)
        workers.append(worker)
        return True

    workers = []
    monkeypatch.setattr(purge, "_purge_one", erase)
    monkeypatch.setattr("src.repositories.session_classification_repo", lambda: repo)
    purge.purge_not_saved(7, now=datetime.now(UTC))
    for worker in workers:
        worker.join(10)
    assert outcome == ["already erased"]


@pytest.mark.parametrize("client", ["claude_code", "codex", "cowork"])
def test_a_stored_session_is_shown_to_others_only_rated_and_not_marked_private_by_its_owner(
    pg_engine_at_head, monkeypatch, client
):
    monkeypatch.setattr(session_taxonomy_pg, "_sensitivity_gate_active", lambda: True)
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    thread = f"{client}-session"
    _facet(pg_engine_at_head, thread, user_id=None)
    _insert_store_session(pg_engine_at_head, thread, datetime.now(UTC), client=client)

    def shown():
        with pg_engine_at_head.connect() as conn:
            rows = conn.execute(
                sa.text(f"select thread_id from session_facets f where {session_taxonomy_pg.not_private_sql('f')}")
            )
            return {row.thread_id for row in rows}

    def mark(user_id):
        with pg_engine_at_head.begin() as conn:
            conn.execute(
                sa.text(
                    "insert into private_client_sessions (client_session_id, user_id, marked_at) values (:t, :u, now())"
                ),
                {"t": thread, "u": user_id},
            )

    assert shown() == set()
    _classify(repo, thread, "normal")
    assert shown() == {thread}
    mark("stranger")
    assert shown() == {thread}
    mark("owner")
    assert shown() == set()
