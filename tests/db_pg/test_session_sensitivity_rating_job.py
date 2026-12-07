from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.session_sensitivity.contract import CategoryResult, Rating, error_rating, one_call
from src.session_sensitivity.policy import SensitivityConfig

NOW = datetime.now(UTC)
ENDED = NOW - timedelta(hours=2)
RUNNING = NOW - timedelta(minutes=3)


class FakeProvider:
    name = "fake"

    def __init__(self):
        self.calls = []
        self.texts = []
        self.answer = {}
        self.extra = {}
        self.covered = None
        self.fail = False

    def rate(self, *, content_id, source, events, raw_lines, previous, origin=None):
        self.calls.append([event.key for event in events])
        self.texts.extend([event.text for event in events] + list(raw_lines))
        if self.fail:
            return error_rating("provider down")
        categories = {
            name: CategoryResult(score=90.0, decision="yes") if name in self.answer else CategoryResult(1.0, "no")
            for name in ("mnpi", "personal", "pii_high")
        } | self.extra
        position = len(events) - 1 if self.covered is None else self.covered
        return Rating(
            status="ok",
            covered_through_key=events[position].key,
            categories=categories,
            versions={"model": "m"},
        )

    def plan(self, **request):
        return one_call(lambda: self.rate(**request))


@pytest.fixture
def job(pg_engine_at_head, monkeypatch):
    from app import instance_config
    from app.worker import kinds_session_sensitivity
    from src import session_purge
    from src.repositories.chat_messages_pg import ChatMessagePgRepository
    from src.repositories.client_sessions_pg import ClientSessionsPgRepository
    from src.repositories.session_classification_pg import SessionClassificationPgRepository
    from src.repositories.usage_pg import UsagePgRepository

    state = {"config": SensitivityConfig(), "withdrawn": []}
    provider = FakeProvider()
    repo = SessionClassificationPgRepository(pg_engine_at_head)
    monkeypatch.setattr(instance_config, "get_session_sensitivity_config", lambda: state["config"])
    monkeypatch.setattr("src.repositories.session_classification_repo", lambda: repo)
    monkeypatch.setattr("src.repositories.client_sessions_repo", lambda: ClientSessionsPgRepository(pg_engine_at_head))
    monkeypatch.setattr("src.repositories.usage_repo", lambda: UsagePgRepository(pg_engine_at_head))
    monkeypatch.setattr("src.repositories.chat_message_repo", lambda: ChatMessagePgRepository(pg_engine_at_head))
    monkeypatch.setattr(kinds_session_sensitivity, "provider_for", lambda config, deadline=None: provider)
    monkeypatch.setattr(
        session_purge, "withdraw_held_signals", lambda ids, source="analyst": state["withdrawn"].extend(ids)
    )
    _enabled_since(pg_engine_at_head, NOW - timedelta(days=1))

    class Job:
        engine = pg_engine_at_head

        def __init__(self):
            self.repo = repo
            self.provider = provider
            self.state = state

        def run(self, payload=None, **config):
            state["config"] = replace(SensitivityConfig(), **config)
            return kinds_session_sensitivity.run_session_sensitivity(payload or {})

        def row(self, thread_id):
            return repo.get("analyst", thread_id)

    return Job()


def _enabled_since(engine, at):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "insert into session_sensitivity_state (key, value, updated_at) values ('enabled_since', cast(:v as jsonb), now()) "
                "on conflict (key) do update set value = excluded.value"
            ),
            {"v": f'"{at.isoformat()}"'},
        )


def _append(engine, thread_id, texts, start, *, source="telemetry", first=0):
    from src.repositories.client_sessions_pg import ClientSessionsPgRepository, Owner
    from src.session_telemetry.events import SessionEvent

    events = [
        SessionEvent(
            client="claude_code",
            client_session_id=thread_id,
            event_key=f"k{first + index}",
            kind="prompt" if (first + index) % 2 == 0 else "response",
            occurred_at=start + timedelta(seconds=first + index),
            rank=0,
            seq=first + index,
            content=text,
        )
        for index, text in enumerate(texts)
    ]
    ClientSessionsPgRepository(engine).append(events, source=source, owner=Owner("owner", "token"))


def _attempted(engine, thread_id, *, minutes):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "update session_classification set attempted_at = now() - make_interval(mins => :m) "
                "where thread_id = :t"
            ),
            {"m": minutes, "t": thread_id},
        )


def _received(engine, thread_id, at):
    with engine.begin() as conn:
        conn.execute(
            sa.text("update client_sessions set last_received_at = :at where client_session_id = :t"),
            {"at": at, "t": thread_id},
        )


def _keys(row):
    return [pair[0] for pair in row["checked"]]


def test_unrated_session_is_rated_and_checked_part_stored(job):
    _append(job.engine, "s1", ["hello", "world", "again"], ENDED)
    assert job.run()["rated"] == 1
    row = job.row("s1")
    assert (row["status"], row["decision"], row["provider"]) == ("ok", "normal", "fake")
    assert _keys(row) == ["k0", "k1", "k2"]
    assert row["checked_chars"] == len("hello" + "world" + "again")
    assert row["last_event_at"] is not None and row["content_seen_at"] is not None
    assert "actions" in row["versions"]
    assert job.run()["rated"] == 0
    assert len(job.provider.calls) == 1


def test_a_session_with_a_token_stores_secrets_yes_and_the_provider_never_sees_it(job):
    token = "ghp_" + "a" * 36
    _append(job.engine, "s-secret", [f"use {token} please", "ok"], ENDED)
    assert job.run()["rated"] == 1
    row = job.row("s-secret")
    assert (row["categories"]["secrets"]["decision"], row["decision"]) == ("yes", "normal")
    assert job.provider.texts and not any(token in text for text in job.provider.texts)


@pytest.mark.parametrize(
    "key",
    [
        "AKIA" + "ABCDEFGHIJKLMNOP",
        "-----BEGIN " + "PRIVATE KEY-----\nMIIBOgIBAAJBAKj34GkxFhD90vcN\n-----END " + "PRIVATE KEY-----",
    ],
)
def test_an_aws_or_private_key_stores_secrets_yes_and_the_provider_never_sees_it(job, key):
    _append(job.engine, "s-key", [f"use {key} please", "ok"], ENDED)
    assert job.run()["rated"] == 1
    assert job.row("s-key")["categories"]["secrets"]["decision"] == "yes"
    assert job.provider.texts and not any("ABCDEFGHIJKLMNOP" in t or "MIIBOg" in t for t in job.provider.texts)


def test_a_completed_session_rated_before_the_upgrade_is_not_rated_again_and_its_coverage_still_verifies(job):
    import hashlib

    from src.session_sensitivity import events as ev

    aws = "AKIA" + "ABCDEFGHIJKLMNOP"
    _append(job.engine, "s-mask", ["the task-management-service is down", f"use {aws} please", "ok"], ENDED)
    _received(job.engine, "s-mask", ENDED)
    assert job.run()["rated"] == 1
    before = [("k0", "user\nthe ta<secret> is down"), ("k1", f"assistant\nuse {aws} please"), ("k2", "user\nok")]
    main_checked = [[key, hashlib.sha256(text.encode()).hexdigest()] for key, text in before]
    assert job.row("s-mask")["checked"] == main_checked
    calls = len(job.provider.calls)
    assert job.run()["rated"] == 0 and len(job.provider.calls) == calls
    events = ev.session_events("s-mask", "owner")[0]
    assert ev.checked_prefix(events, job.row("s-mask")["checked"]) == len(events) == 3
    assert [event.text for event in events] == ["the ta<secret> is down", "use <secret> please", "ok"]


def test_partial_coverage_never_marks_more_than_covered(job):
    _append(job.engine, "s2", ["a", "b", "c", "d", "e"], ENDED)
    job.provider.covered = 2
    job.run()
    assert _keys(job.row("s2")) == ["k0", "k1", "k2"]


def test_rewritten_event_shrinks_checked_part(job):
    _append(job.engine, "s3", ["one", "two", "three"], RUNNING)
    job.run(seal_chars=1)
    assert _keys(job.row("s3")) == ["k0", "k1", "k2"]
    _append(job.engine, "s3", ["TWO rewritten"], RUNNING, source="file", first=1)
    job.provider.fail = True
    job.run()
    assert len(job.provider.calls) == 2
    assert _keys(job.row("s3")) == ["k0"]


def test_error_keeps_previous_rating_and_counts_attempts(job):
    _append(job.engine, "s4", ["a", "b"], ENDED)
    job.provider.answer = {"mnpi"}
    job.run()
    _append(job.engine, "s4", ["c"], ENDED, first=2)
    job.provider.fail = True
    assert job.run()["errors"] == 1
    assert job.run()["errors"] == 0
    _attempted(job.engine, "s4", minutes=11)
    assert job.run()["errors"] == 1
    row = job.row("s4")
    assert (row["status"], row["attempts"], row["decision"]) == ("error", 2, "restrict")
    assert _keys(row) == ["k0", "k1"]
    assert len(job.provider.calls) == 3


def test_new_sessions_go_before_retries(job, monkeypatch):
    from app.worker import kinds_session_sensitivity

    _append(job.engine, "old", ["a"], ENDED - timedelta(hours=1))
    job.provider.fail = True
    job.run()
    _attempted(job.engine, "old", minutes=60)
    _append(job.engine, "new", ["b"], ENDED)
    job.provider.fail = False
    monkeypatch.setattr(kinds_session_sensitivity, "CANDIDATE_LIMIT", 1)
    job.run()
    assert job.provider.calls[-1] == ["k0"] and job.row("new")["status"] == "ok"
    assert job.row("old")["status"] == "error"


def test_a_failing_session_records_an_error(job, monkeypatch):
    from app.worker import kinds_session_sensitivity

    def broken(thread_id, user_id):
        raise OSError("unreadable")

    _append(job.engine, "s11", ["a"], ENDED)
    monkeypatch.setattr(kinds_session_sensitivity, "session_events", broken)
    assert job.run()["errors"] == 1
    row = job.row("s11")
    assert (row["status"], row["attempts"], row["error"]) == ("error", 1, "rating failed")
    assert job.run()["errors"] == 0


def test_a_second_run_skips_while_one_holds_the_lease(job):
    _append(job.engine, "s12", ["a"], ENDED)
    with job.repo.rating_lease() as acquired:
        assert acquired
        assert job.run()["skipped"] == "already_running"
    assert job.provider.calls == []


def test_running_session_never_loosens(job):
    _append(job.engine, "s5", ["a", "b"], RUNNING)
    job.provider.answer = {"mnpi"}
    job.run(seal_chars=1)
    assert job.row("s5")["decision"] == "restrict"
    assert job.state["withdrawn"] == ["s5"]
    _append(job.engine, "s5", ["c"], RUNNING, first=2)
    job.provider.answer = set()
    job.run(seal_chars=1)
    row = job.row("s5")
    assert row["decision"] == "restrict"
    assert row["categories"]["mnpi"]["decision"] == "no"
    assert row["content_seen_at"] is None


def test_sessions_before_switch_on_are_skipped(job):
    _append(job.engine, "s6", ["old", "talk"], ENDED)
    _enabled_since(job.engine, NOW - timedelta(minutes=30))
    assert job.run()["rated"] == 0
    assert job.row("s6") is None
    window = {"from": (ENDED - timedelta(hours=1)).isoformat(), "to": (ENDED + timedelta(hours=1)).isoformat()}
    assert job.run(window)["rated"] == 1


def test_changed_actions_redecide_stored_ratings_without_the_provider(job):
    _append(job.engine, "s7", ["a", "b"], ENDED)
    _received(job.engine, "s7", ENDED)
    job.provider.answer = {"personal"}
    job.run()
    row = job.row("s7")
    assert row["decision"] == "erase"
    assert row["erase_due_at"] == row["last_event_at"] + timedelta(minutes=30, days=7)
    result = job.run(actions={"personal": "restrict", "pii_high": "erase", "mnpi": "restrict"})
    row = job.row("s7")
    assert (result["redecided"], row["decision"], row["erase_due_at"]) == (1, "restrict", None)
    assert len(job.provider.calls) == 1
    assert job.run(actions={"personal": "erase", "pii_high": "erase", "mnpi": "restrict"})["redecided"] == 1
    assert job.row("s7")["decision"] == "erase"


def _three_rated_and_actions_changed(job):
    for thread_id in ("cap-1", "cap-2", "cap-3"):
        _append(job.engine, thread_id, ["a", "b"], ENDED)
        _received(job.engine, thread_id, ENDED)
    job.run()
    return {"personal": "restrict", "pii_high": "erase", "mnpi": "restrict"}


def test_a_capped_run_redecides_up_to_the_cap_and_the_next_run_continues(job):
    changed = _three_rated_and_actions_changed(job)
    job.run(actions=changed, redecide_max_per_run=2)
    assert len(_stale_for(job, changed)) == 1
    job.run(actions=changed, redecide_max_per_run=2)
    assert _stale_for(job, changed) == []


def test_the_redecide_wave_takes_at_most_half_the_run_and_never_pauses_after_its_cap(job, monkeypatch):
    from app.worker import kinds_session_sensitivity

    pauses, deadlines = [], []
    monkeypatch.setattr(kinds_session_sensitivity, "REDECIDE_PAGE", 1)
    monkeypatch.setattr(kinds_session_sensitivity.time, "sleep", pauses.append)
    real = kinds_session_sensitivity._Run.redecide_on_actions

    def spy(self, deadline):
        deadlines.append(deadline - kinds_session_sensitivity.time.monotonic())
        return real(self, deadline)

    monkeypatch.setattr(kinds_session_sensitivity._Run, "redecide_on_actions", spy)
    changed = _three_rated_and_actions_changed(job)
    job.run(actions=changed, redecide_max_per_run=2, redecide_pause_ms=50)
    assert pauses == [0.05]
    assert deadlines[-1] <= kinds_session_sensitivity.BUDGET_SECONDS * 0.5


def test_the_redecide_wave_pauses_between_pages(job, monkeypatch):
    from app.worker import kinds_session_sensitivity

    pauses = []
    monkeypatch.setattr(kinds_session_sensitivity, "REDECIDE_PAGE", 1)
    monkeypatch.setattr(kinds_session_sensitivity.time, "sleep", pauses.append)
    changed = _three_rated_and_actions_changed(job)
    job.run(actions=changed, redecide_pause_ms=50)
    assert (pauses, _stale_for(job, changed)) == ([0.05] * 3, [])


def test_a_providers_secrets_answer_is_ignored_while_the_action_is_off(job):
    _append(job.engine, "s-prov", ["a", "b"], ENDED)
    _received(job.engine, "s-prov", ENDED)
    job.provider.extra = {"secrets": CategoryResult(score=95.0, decision="yes")}
    off = {"personal": "erase", "pii_high": "erase", "mnpi": "restrict", "secrets": "off"}
    job.run(actions=off)
    row = job.row("s-prov")
    assert ("secrets" not in row["categories"], row["decision"]) == (True, "normal")
    job.run(actions={**off, "secrets": "erase"})
    row = job.row("s-prov")
    assert (row["decision"], row["erase_due_at"]) == ("normal", None)


def test_an_upgrade_never_releases_a_session_a_providers_secrets_answer_restricted(job):
    _append(job.engine, "s-old", ["a", "b"], ENDED)
    _received(job.engine, "s-old", ENDED)
    job.run()
    with job.engine.begin() as conn:
        conn.execute(
            sa.text(
                "update session_classification set decision = 'restrict', versions = versions - 'actions', "
                """categories = categories || '{"secrets": {"score": 95, "decision": "yes"}}' where thread_id = 's-old'"""
            )
        )
    job.run()
    assert job.row("s-old")["decision"] == "restrict"


def test_a_re_rating_never_releases_a_session_a_providers_secrets_answer_restricted(job):
    _append(job.engine, "s-retry", ["a", "b"], ENDED)
    _received(job.engine, "s-retry", ENDED)
    job.run()
    with job.engine.begin() as conn:
        conn.execute(
            sa.text(
                "update session_classification set decision = 'restrict', status = 'error', "
                """categories = categories || '{"secrets": {"score": 95, "decision": "yes"}}' """
                "where thread_id = 's-retry'"
            )
        )
    for _ in range(2):
        job.run()
        row = job.row("s-retry")
        assert (row["status"], row["decision"]) == ("ok", "restrict")
        assert row["categories"]["secrets"] == {"score": 0.0, "decision": "no", "by": "rule", "floor": True}
        with job.engine.begin() as conn:
            conn.execute(sa.text("update session_classification set status = 'error' where thread_id = 's-retry'"))


def test_a_rule_made_secrets_yes_follows_the_configured_action_on_redecide(job):
    _append(job.engine, "s-rule", [f"use {'ghp_' + 'a' * 36} please", "ok"], ENDED)
    _received(job.engine, "s-rule", ENDED)
    strict = {"personal": "erase", "pii_high": "erase", "mnpi": "restrict", "secrets": "restrict"}
    job.run(actions=strict)
    assert job.row("s-rule")["decision"] == "restrict"
    job.run()
    assert job.row("s-rule")["decision"] == "normal"


STRICT = {"personal": "erase", "pii_high": "erase", "mnpi": "restrict", "secrets": "restrict"}
OFF_SECRETS = {"personal": "erase", "pii_high": "erase", "mnpi": "restrict", "secrets": "off"}


def test_a_providers_secrets_yes_restricts_when_the_scan_finds_nothing(job):
    _append(job.engine, "s-pyes", ["a", "b"], ENDED)
    _received(job.engine, "s-pyes", ENDED)
    job.provider.extra = {"secrets": CategoryResult(score=95.0, decision="yes")}
    job.run(actions=STRICT)
    row = job.row("s-pyes")
    assert (row["decision"], row["categories"]["secrets"]) == (
        "restrict",
        {"score": 95.0, "decision": "yes", "by": "provider"},
    )


def test_a_tightened_secrets_action_rescans_sessions_without_a_verdict_once(job):
    _append(job.engine, "s-late", [f"use {'ghp_' + 'a' * 36} please", "ok"], ENDED)
    _received(job.engine, "s-late", ENDED)
    job.run(actions=OFF_SECRETS)
    assert ("secrets" in job.row("s-late")["categories"], job.row("s-late")["decision"]) == (False, "normal")
    job.run(actions={**OFF_SECRETS, "secrets": "record"})
    assert "secrets" not in job.row("s-late")["categories"]
    assert job.run(actions=STRICT)["redecided"] == 1
    row = job.row("s-late")
    assert (row["decision"], row["categories"]["secrets"]["by"]) == ("restrict", "rule")
    assert job.run(actions=STRICT)["redecided"] == 0
    assert len(job.provider.calls) == 1


ALL_OFF = {"personal": "off", "pii_high": "off", "mnpi": "off", "secrets": "off"}
TOKEN = f"use {'ghp_' + 'a' * 36} please"


def _set_categories(job, thread_id, sql):
    with job.engine.begin() as conn:
        conn.execute(
            sa.text(f"update session_classification set categories = {sql} where thread_id = :t"), {"t": thread_id}
        )


def _stale_for(job, actions):
    from app.worker.kinds_session_sensitivity import actions_digest

    return job.repo.actions_stale_page(actions_digest(actions), 10)


def test_a_providers_reconfirmed_secrets_yes_on_a_legacy_rating_reaches_a_raised_action(job):
    _append(job.engine, "s-reconf", ["a", "b"], ENDED)
    _received(job.engine, "s-reconf", ENDED)
    job.run()
    with job.engine.begin() as conn:
        conn.execute(
            sa.text(
                "update session_classification set decision = 'restrict', status = 'error', "
                """categories = categories || '{"secrets": {"score": 95, "decision": "yes"}}' """
                "where thread_id = 's-reconf'"
            )
        )
    job.provider.extra = {"secrets": CategoryResult(score=97.0, decision="yes")}
    job.run()
    row = job.row("s-reconf")
    assert (row["decision"], row["categories"]["secrets"]) == (
        "restrict",
        {"score": 97.0, "decision": "yes", "by": "provider", "floor": True},
    )
    job.run(actions={**SensitivityConfig().actions, "secrets": "erase"})
    row = job.row("s-reconf")
    assert (row["decision"], row["erase_due_at"] is not None) == ("erase", True)
    assert len(job.provider.calls) == 2


def test_a_rating_without_categories_is_scanned_once_when_secrets_go_to_erase(job):
    _append(job.engine, "s-empty", [TOKEN, "ok"], ENDED)
    _received(job.engine, "s-empty", ENDED)
    job.run(actions=ALL_OFF)
    _set_categories(job, "s-empty", "'{}'::jsonb")
    erase = {**ALL_OFF, "secrets": "erase"}
    assert job.run(actions=erase)["redecided"] == 1
    row = job.row("s-empty")
    assert (row["decision"], row["erase_due_at"] is not None, row["categories"]["secrets"]["by"]) == (
        "erase",
        True,
        "rule",
    )
    assert (_stale_for(job, erase), job.run(actions=erase)["redecided"], len(job.provider.calls)) == ([], 0, 1)


def test_a_rating_missing_a_newly_required_provider_score_still_gets_the_secrets_scan(job):
    _append(job.engine, "s-gap", [TOKEN, "ok"], ENDED)
    _received(job.engine, "s-gap", ENDED)
    job.run(actions={**ALL_OFF, "personal": "erase", "pii_high": "erase"})
    _set_categories(job, "s-gap", "categories - 'mnpi'")
    erase = {**STRICT, "secrets": "erase"}
    assert job.run(actions=erase)["redecided"] == 1
    row = job.row("s-gap")
    assert (row["decision"], row["erase_due_at"] is not None, "mnpi" in row["categories"]) == ("erase", True, False)
    assert (_stale_for(job, erase), job.run(actions=erase)["redecided"], len(job.provider.calls)) == ([], 0, 1)


def _legacy_secrets_yes(job, thread_id, status="ok"):
    with job.engine.begin() as conn:
        conn.execute(
            sa.text(
                "update session_classification set decision = 'restrict', status = :s, "
                """categories = categories || '{"secrets": {"score": 95, "decision": "yes"}}' where thread_id = :t"""
            ),
            {"s": status, "t": thread_id},
        )


def test_a_session_flagged_while_a_provider_score_is_missing_is_erased_when_secrets_rise_to_erase(job):
    _append(job.engine, "s-rise", [TOKEN, "ok"], ENDED)
    _received(job.engine, "s-rise", ENDED)
    job.run(actions={**ALL_OFF, "personal": "erase", "pii_high": "erase"})
    _set_categories(job, "s-rise", "categories - 'mnpi'")
    job.run(actions=STRICT)
    assert job.row("s-rise")["decision"] == "restrict"
    job.run(actions={**STRICT, "secrets": "erase"})
    row = job.row("s-rise")
    assert (row["decision"], row["erase_due_at"] is not None, len(job.provider.calls)) == ("erase", True, 1)


def test_content_rated_while_secrets_are_off_is_scanned_when_they_act_again(job):
    _append(job.engine, "s-off", ["a", "b"], ENDED)
    _received(job.engine, "s-off", ENDED)
    job.run()
    _legacy_secrets_yes(job, "s-off", status="error")
    job.run()
    assert job.row("s-off")["categories"]["secrets"]["floor"] is True
    _append(job.engine, "s-off", [TOKEN, "ok"], ENDED, first=2)
    job.run(actions=OFF_SECRETS)
    assert (job.row("s-off")["categories"]["secrets"], job.row("s-off")["decision"]) == ({"floor": True}, "restrict")
    job.run(actions={**OFF_SECRETS, "secrets": "erase"})
    row = job.row("s-off")
    assert (row["decision"], row["erase_due_at"] is not None, len(job.provider.calls)) == ("erase", True, 3)


def test_a_rescanned_legacy_provider_answer_stays_in_the_rating_history(job):
    _append(job.engine, "s-hist", ["a", "b"], ENDED)
    _received(job.engine, "s-hist", ENDED)
    job.run()
    _legacy_secrets_yes(job, "s-hist")
    job.run(actions=STRICT)
    with job.engine.connect() as conn:
        history = conn.execute(
            sa.text("select categories, decision from session_classification_history where thread_id = 's-hist'")
        ).all()
    assert [(row.categories["secrets"], row.decision) for row in history] == [
        ({"score": 95, "decision": "yes"}, "restrict")
    ]
    row = job.row("s-hist")
    assert (row["decision"], row["categories"]["secrets"], len(job.provider.calls)) == (
        "restrict",
        {"score": 95.0, "decision": "yes", "by": "provider", "floor": True},
        1,
    )


def test_the_builtin_providers_own_secrets_score_never_replaces_the_scan(job, monkeypatch):
    _append(job.engine, "s-builtin", ["a", "b"], ENDED)
    _received(job.engine, "s-builtin", ENDED)
    monkeypatch.setattr(job.provider, "name", "builtin")
    job.provider.extra = {"secrets": CategoryResult(score=95.0, decision="yes")}
    job.run(actions=STRICT)
    row = job.row("s-builtin")
    assert (row["decision"], row["categories"]["secrets"]) == (
        "normal",
        {"score": 0.0, "decision": "no", "by": "rule"},
    )


def _stale(job):
    from app.worker.kinds_session_sensitivity import actions_digest

    return job.repo.actions_stale_page(actions_digest(SensitivityConfig().actions), 10)


def test_a_loosened_action_met_while_running_takes_effect_once_the_session_ends(job):
    _append(job.engine, "s-loose", [f"use {'ghp_' + 'a' * 36} please", "ok"], RUNNING)
    _received(job.engine, "s-loose", RUNNING)
    job.run(actions=STRICT, quiet_minutes=1)
    assert job.row("s-loose")["decision"] == "restrict"
    job.run()
    assert job.row("s-loose")["decision"] == "restrict"
    assert [row["thread_id"] for row in _stale(job)] == ["s-loose"]
    assert job.run(quiet_minutes=1)["redecided"] == 1
    assert job.row("s-loose")["decision"] == "normal"
    assert _stale(job) == []
    assert len(job.provider.calls) == 1


def test_a_providers_secrets_floor_holds_after_the_session_ends_and_is_not_redecided_each_run(job):
    _append(job.engine, "s-floor", ["a", "b"], RUNNING)
    _received(job.engine, "s-floor", RUNNING)
    job.run(actions=STRICT, quiet_minutes=1)
    with job.engine.begin() as conn:
        conn.execute(
            sa.text(
                "update session_classification set decision = 'restrict', versions = versions - 'actions', "
                """categories = categories || '{"secrets": {"score": 95, "decision": "yes"}}' where thread_id = 's-floor'"""
            )
        )
    job.run()
    assert (job.row("s-floor")["decision"], _stale(job)) == ("restrict", [])
    assert job.run(quiet_minutes=1)["redecided"] == 0
    assert (job.row("s-floor")["decision"], _stale(job)) == ("restrict", [])


def test_an_action_switched_and_switched_back_between_runs_leaves_nothing_stale(job):
    _append(job.engine, "s-flip", [f"use {'ghp_' + 'a' * 36} please", "ok"], ENDED)
    _received(job.engine, "s-flip", ENDED)
    job.run()
    assert job.run()["redecided"] == 0
    assert (job.row("s-flip")["decision"], _stale(job)) == ("normal", [])


def test_session_without_events_is_not_due(job):
    _append(job.engine, "s8", ["<system-reminder>only injected</system-reminder>"], ENDED)
    result = job.run()
    assert (result["rated"], result["errors"]) == (0, 0)
    assert job.provider.calls == []
    row = job.row("s8")
    assert (row["rated_at"], row["decision"], row["content_seen_at"] is not None) == (None, "pending", True)
    assert job.repo.due_candidates(10, since=NOW - timedelta(days=1)) == []


def test_partly_covered_ended_session_is_rated_again_without_new_content(job):
    _append(job.engine, "s9", ["a", "b", "c", "d", "e"], ENDED)
    job.provider.covered = 2
    job.run()
    assert _keys(job.row("s9")) == ["k0", "k1", "k2"]
    job.provider.covered = None
    assert job.run()["rated"] == 1
    assert _keys(job.row("s9")) == ["k0", "k1", "k2", "k3", "k4"]
    assert job.run()["rated"] == 0


def test_held_decision_is_finalized_only_after_the_session_ends(job):
    _append(job.engine, "s10", ["a", "b"], RUNNING)
    job.provider.answer = {"mnpi"}
    job.run(seal_chars=1)
    _append(job.engine, "s10", ["c"], RUNNING, first=2)
    job.provider.answer = set()
    job.run(seal_chars=1)
    job.run()
    assert job.row("s10")["decision"] == "restrict"
    job.run(quiet_minutes=1)
    row = job.row("s10")
    assert (row["decision"], row["content_seen_at"] is not None) == ("normal", True)
    assert len(job.provider.calls) == 2


def _uploaded(engine, thread_id, *, started_at, ended_at):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "insert into usage_session_summary (session_file, session_id, user_id, processor_version, "
                "started_at, ended_at, uploaded_at) values (:f, :t, 'owner', 1, :s, :e, :e)"
            ),
            {"f": f"owner/{thread_id}.jsonl", "t": thread_id, "s": started_at, "e": ended_at},
        )


@pytest.fixture
def uploaded_events(monkeypatch):
    from app.worker import kinds_session_sensitivity
    from src.session_sensitivity.events import SessionEvent

    real = kinds_session_sensitivity.session_events

    def fake(thread_id, user_id):
        if not thread_id.startswith("f"):
            return real(thread_id, user_id)
        return [SessionEvent(f"f:{thread_id}:0", "user", "uploaded text", ENDED, "x")], []

    monkeypatch.setattr(kinds_session_sensitivity, "session_events", fake)


def test_uploaded_session_without_a_start_time_is_rated(job, uploaded_events):
    _uploaded(job.engine, "f1", started_at=None, ended_at=NOW - timedelta(hours=1))
    assert job.run()["rated"] == 1
    assert job.row("f1")["status"] == "ok"


def test_backfill_takes_sessions_that_end_in_the_window(job, uploaded_events):
    _enabled_since(job.engine, NOW - timedelta(minutes=10))
    _uploaded(job.engine, "f2", started_at=ENDED - timedelta(days=3), ended_at=ENDED)
    _append(job.engine, "s13", ["early"], ENDED - timedelta(days=3))
    _append(job.engine, "s13", ["late"], ENDED, first=1)
    _received(job.engine, "s13", ENDED)
    assert job.run()["rated"] == 0
    window = {"from": (ENDED - timedelta(hours=1)).isoformat(), "to": (ENDED + timedelta(hours=1)).isoformat()}
    assert job.run(window)["rated"] == 2
    assert {job.row("f2")["status"], job.row("s13")["status"]} == {"ok"}


def test_a_backfill_run_is_deferred_while_one_holds_the_lease(job):
    from app.worker.registry import Deferred

    window = {"from": (ENDED - timedelta(hours=1)).isoformat(), "to": (ENDED + timedelta(hours=1)).isoformat()}
    with job.repo.rating_lease() as acquired:
        assert acquired
        deferred = job.run(window)
        assert job.run()["skipped"] == "already_running"
    assert isinstance(deferred, Deferred)
    assert deferred.run_after > NOW + timedelta(minutes=4)


def _rated(job, thread_id, user_id, *, chunks=1, seen=None):
    job.repo.save_rating(
        "analyst",
        thread_id,
        user_id=user_id,
        provider="builtin",
        status="ok",
        error=None,
        categories={"mnpi": {"score": 81.5, "decision": "yes"}},
        extras={"reason": "EXTRATEXT"},
        versions={"model": "m", "questions": 1},
        checked=[],
        checked_chars=0,
        decision="restrict",
        last_event_at=ENDED,
        chunks=[{"idx": i, "sha256": f"h{i}", "chars": 10, "details": {"why": "CHUNKTEXT"}} for i in range(chunks)],
        content_seen_at=seen,
    )


def _route_on(monkeypatch, module, job):
    monkeypatch.setattr(module, "session_classification_repo", lambda: job.repo)
    monkeypatch.setattr(module, "get_session_sensitivity_config", lambda: SensitivityConfig())


def test_owner_sees_own_scores_only(job, monkeypatch):
    from app.api import me_session_ratings

    _route_on(monkeypatch, me_session_ratings, job)
    _rated(job, "t-own", "owner")
    _rated(job, "t-other", "other")
    page = me_session_ratings.own_ratings(limit=50, offset=0, q=None, user={"id": "owner"})
    assert page.total == 1
    assert [row.thread_id for row in page.rows] == ["t-own"]
    assert page.rows[0].categories["mnpi"].score == 81.5
    dumped = page.model_dump_json()
    assert "EXTRATEXT" not in dumped and "CHUNKTEXT" not in dumped


def test_backfill_estimate_counts_sessions_in_range(job, monkeypatch, uploaded_events):
    from app.api import admin_session_sensitivity as route

    _route_on(monkeypatch, route, job)
    monkeypatch.setattr(route, "actor_reaches_restricted", lambda actor, conn=None: True)
    _uploaded(job.engine, "f3", started_at=ENDED - timedelta(days=2), ended_at=ENDED)
    _uploaded(job.engine, "f4", started_at=None, ended_at=ENDED)
    _uploaded(job.engine, "f5", started_at=None, ended_at=ENDED - timedelta(days=5))
    _uploaded(job.engine, "f6", started_at=None, ended_at=ENDED)
    _rated(job, "f6", "owner", chunks=3, seen=NOW + timedelta(days=1))
    _append(job.engine, "s20", ["in window"], ENDED)
    window = route.BackfillWindow.model_validate(
        {"from": (ENDED - timedelta(hours=1)).isoformat(), "to": (ENDED + timedelta(hours=1)).isoformat()}
    )
    estimate = route.backfill_estimate(window, user={"id": "a"})
    assert estimate.sessions == 3
    assert estimate.chunks_estimate == 9
    assert estimate.provider == "builtin"
    assert estimate.estimated_usd is not None and estimate.estimated_usd > 0


def test_a_backfill_requeues_itself_until_its_window_is_rated(job, uploaded_events, monkeypatch):
    from app.worker import kinds_session_sensitivity
    from app.worker.registry import Deferred

    monkeypatch.setattr(kinds_session_sensitivity, "CANDIDATE_LIMIT", 1)
    _enabled_since(job.engine, NOW - timedelta(minutes=10))
    for thread_id in ("f7", "f8"):
        _uploaded(job.engine, thread_id, started_at=None, ended_at=ENDED)
    window = {"from": (ENDED - timedelta(hours=1)).isoformat(), "to": (ENDED + timedelta(hours=1)).isoformat()}
    passes = [job.run(window) for _ in range(3)]
    assert [isinstance(result, Deferred) for result in passes] == [True, True, False]
    assert passes[0].payload == window
    assert passes[2]["rated"] == 0
    assert {job.row("f7")["status"], job.row("f8")["status"]} == {"ok"}


def _chat(engine, chat_id, *, started, channel_thread_id=None, private_since=None):
    with engine.begin() as conn:
        conn.execute(
            sa.text("insert into users (id, email) values ('owner', 'owner@example.com') on conflict do nothing")
        )
        conn.execute(
            sa.text(
                "insert into chat_sessions (id, user_email, surface, started_at, channel_thread_id, private_since) "
                "values (:id, 'owner@example.com', 'web', :s, :c, :p)"
            ),
            {"id": chat_id, "s": started, "c": channel_thread_id, "p": private_since},
        )


def _say(engine, chat_id, message_id, role, at, *, content="", parts=None):
    import json

    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "insert into chat_messages (id, session_id, role, content, parts, created_at) "
                "values (:id, :c, :r, :t, cast(:p as jsonb), :at)"
            ),
            {
                "id": message_id,
                "c": chat_id,
                "r": role,
                "t": content,
                "p": json.dumps(parts) if parts else None,
                "at": at,
            },
        )
        conn.execute(sa.text("update chat_sessions set last_message_at = :at where id = :c"), {"at": at, "c": chat_id})


def _tool_turn(engine, chat_id, message_id, at):
    _say(
        engine,
        chat_id,
        message_id,
        "assistant",
        at,
        content="Let me look.",
        parts=[
            {"type": "text", "text": "Let me look."},
            {
                "type": "tool",
                "tool_use_id": "t1",
                "tool": "query",
                "args": {"sql": "select 1"},
                "state": "output-available",
                "result": "1 row",
                "is_error": False,
            },
        ],
    )


def test_web_chat_with_a_tool_result_is_rated_and_checked_part_stored(job):
    _chat(job.engine, "c1", started=ENDED)
    _say(job.engine, "c1", "m1", "user", ENDED, content="what is in the table?")
    _tool_turn(job.engine, "c1", "m2", ENDED + timedelta(seconds=1))
    assert job.run()["rated"] == 1
    row = job.repo.get("chat", "c1")
    assert (row["status"], row["decision"], row["user_id"]) == ("ok", "normal", "owner")
    assert _keys(row) == ["c:m1:0", "c:m2:0", "c:m2:1", "c:m2:1:result"]
    assert row["content_seen_at"] is not None
    assert job.run()["rated"] == 0
    assert len(job.provider.calls) == 1


def test_resumed_chat_is_due_again(job):
    _chat(job.engine, "c2", started=ENDED)
    _say(job.engine, "c2", "m1", "user", ENDED, content="first question")
    job.run()
    _say(job.engine, "c2", "m2", "assistant", NOW - timedelta(hours=1), parts=[{"type": "text", "text": "an answer"}])
    assert job.run()["rated"] == 1
    assert _keys(job.repo.get("chat", "c2")) == ["c:m1:0", "c:m2:0"]
    assert len(job.provider.calls) == 2


def test_channel_seat_is_never_a_candidate(job):
    _chat(job.engine, "c3", started=ENDED, channel_thread_id="thread-1")
    _say(job.engine, "c3", "m1", "user", ENDED, content="in a channel")
    assert job.run()["rated"] == 0
    assert job.repo.get("chat", "c3") is None
    assert job.repo.due_candidates(10, since=NOW - timedelta(days=1)) == []


def test_edited_chat_message_shrinks_checked_part(job):
    _chat(job.engine, "c4", started=RUNNING)
    _say(job.engine, "c4", "m1", "user", RUNNING, content="one")
    _say(job.engine, "c4", "m2", "assistant", RUNNING, parts=[{"type": "text", "text": "two"}])
    job.run(seal_chars=1)
    assert _keys(job.repo.get("chat", "c4")) == ["c:m1:0", "c:m2:0"]
    with job.engine.begin() as conn:
        conn.execute(
            sa.text("update chat_messages set parts = cast(:p as jsonb) where id = 'm2'"),
            {"p": '[{"type": "text", "text": "TWO rewritten"}]'},
        )
    job.provider.fail = True
    job.run()
    assert len(job.provider.calls) == 2
    assert _keys(job.repo.get("chat", "c4")) == ["c:m1:0"]


def test_backfill_window_includes_chats(job):
    _enabled_since(job.engine, NOW - timedelta(minutes=10))
    _chat(job.engine, "c5", started=ENDED - timedelta(days=3))
    _say(job.engine, "c5", "m1", "user", ENDED - timedelta(days=3), content="early")
    _say(job.engine, "c5", "m2", "user", ENDED, content="late")
    assert job.run()["rated"] == 0
    window = {"from": (ENDED - timedelta(hours=1)).isoformat(), "to": (ENDED + timedelta(hours=1)).isoformat()}
    bounds = (ENDED - timedelta(hours=1), ENDED + timedelta(hours=1))
    assert job.repo.backfill_scope(bounds)["sessions"] == 1
    assert job.run(window)["rated"] == 1
    assert job.repo.get("chat", "c5")["status"] == "ok"


def test_private_chat_is_still_rated(job):
    _chat(job.engine, "c6", started=ENDED, private_since=ENDED)
    _say(job.engine, "c6", "m1", "user", ENDED, content="private question")
    assert job.run()["rated"] == 1
    assert job.repo.get("chat", "c6")["status"] == "ok"


def test_only_a_backfill_asks_a_stored_session_again_after_a_questions_version_bump(job):
    _append(job.engine, "s9", ["hello", "world"], ENDED)
    job.run()
    with job.engine.begin() as conn:
        conn.execute(
            sa.text(
                "update session_classification set provider = 'builtin', "
                "versions = cast('{\"questions\": 1}' as jsonb) where thread_id = 's9'"
            )
        )
    window = {"from": (ENDED - timedelta(hours=1)).isoformat(), "to": (ENDED + timedelta(hours=1)).isoformat()}
    job.run(builtin_questions_version=2)
    job.run(window, builtin_questions_version=2)
    assert len(job.provider.calls) == 2


class _Overlap:
    def __init__(self, together=0):
        import threading

        self.lock = threading.Lock()
        self.now = 0
        self.peak = 0
        self.calls = 0
        self.barrier = threading.Barrier(together, timeout=10) if together else None

    def __enter__(self):
        with self.lock:
            self.now += 1
            self.calls += 1
            self.peak = max(self.peak, self.now)

    def __exit__(self, *exc):
        with self.lock:
            self.now -= 1


class SleepyModel:
    model = "test-model"

    def __init__(self, overlap, clock=None, step=0.0, fail_on=None):
        self.overlap = overlap
        self.clock = clock
        self.step = step
        self.fail_on = fail_on
        self.asked = []

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, **kwargs):
        with self.overlap:
            if self.overlap.barrier is not None:
                self.overlap.barrier.wait()
            self.asked.append(prompt.rsplit(">>>\n", 1)[1].rsplit("\n<<<end-", 1)[0])
            if self.clock is not None:
                self.clock[0] += self.step
        if self.fail_on is not None and self.fail_on in prompt:
            raise ValueError("answer misses a category")
        return {name: {"probability": 0.0} for name in ("mnpi", "personal", "pii_high")}


def _builtin(monkeypatch, model, answers=None):
    from app.worker import kinds_session_sensitivity
    from src.session_sensitivity.builtin import BuiltinProvider

    monkeypatch.setattr(
        kinds_session_sensitivity,
        "provider_for",
        lambda config, deadline=None: BuiltinProvider(
            config, extractor_factory=lambda: model, deadline=deadline, answers=answers
        ),
    )


def test_builtin_chunks_of_many_sessions_share_the_pool(job, monkeypatch):
    overlap = _Overlap(together=4)
    _builtin(monkeypatch, SleepyModel(overlap))
    for number in range(6):
        _append(job.engine, f"p{number}", [f"{number}" * 60, f"{number}" * 61], ENDED)
    result = job.run(seal_chars=100, concurrency=4)
    assert (result["rated"], result["errors"], result["partial"]) == (6, 0, 0)
    assert (overlap.calls, overlap.peak) == (12, 4)
    assert {_keys(job.row(f"p{number}"))[-1] for number in range(6)} == {"k1"}


def test_a_huge_session_cut_by_the_budget_is_saved_partly_and_continued(job, monkeypatch):
    import time
    from types import SimpleNamespace

    from app.worker import kinds_session_sensitivity
    from src.session_sensitivity import builtin

    clock = [0.0]
    fake = SimpleNamespace(monotonic=lambda: clock[0], sleep=time.sleep)
    monkeypatch.setattr(kinds_session_sensitivity, "time", fake)
    monkeypatch.setattr(builtin, "time", fake)
    model = SleepyModel(_Overlap(), clock=clock, step=100.0)
    _builtin(monkeypatch, model)
    _append(job.engine, "huge", [f"{index:02d}" + "x" * 58 for index in range(20)], ENDED)

    first = job.run(seal_chars=100, concurrency=1)
    row = job.row("huge")
    assert (first["rated"], first["partial"], first["budget_spent"]) == (1, 1, True)
    assert _keys(row) == [f"k{index}" for index in range(5)]
    assert row["content_seen_at"] is None
    assert [chunk["idx"] for chunk in job.repo.chunk_details("analyst", "huge")] == list(range(5))

    model.step = 0.0
    model.asked.clear()
    second = job.run(seal_chars=100, concurrency=1)
    assert (second["rated"], second["partial"]) == (1, 0)
    assert len(model.asked) == 15
    assert _keys(job.row("huge")) == [f"k{index}" for index in range(20)]
    assert job.row("huge")["content_seen_at"] is not None


def test_a_chunk_that_keeps_failing_is_an_error_once_it_adds_no_coverage(job, monkeypatch):
    _builtin(monkeypatch, SleepyModel(_Overlap(), fail_on="refused"))
    _append(job.engine, "stuck", ["a" * 60, "b" * 60, "refused" + "c" * 53, "d" * 60], ENDED)
    first = job.run(seal_chars=100, concurrency=1)
    row = job.row("stuck")
    assert (first["partial"], row["status"], _keys(row)) == (1, "ok", ["k0", "k1"])

    second = job.run(seal_chars=100, concurrency=1)
    after = job.row("stuck")
    assert (second["errors"], second["rated"]) == (1, 0)
    assert (after["status"], after["attempts"], after["rated_at"]) == ("error", 1, row["rated_at"])
    assert _keys(after) == ["k0", "k1"]


def test_a_checked_session_asked_new_questions_makes_progress_over_cut_off_runs(job, monkeypatch):
    import time
    from types import SimpleNamespace

    from app.worker import kinds_session_sensitivity
    from src.session_sensitivity import builtin

    clock = [0.0]
    fake = SimpleNamespace(monotonic=lambda: clock[0], sleep=time.sleep)
    monkeypatch.setattr(kinds_session_sensitivity, "time", fake)
    monkeypatch.setattr(builtin, "time", fake)
    model = SleepyModel(_Overlap(), clock=clock)
    _builtin(monkeypatch, model)
    _append(job.engine, "long", [f"{index:02d}" + "x" * 58 for index in range(10)], ENDED)
    every = [f"k{index}" for index in range(10)]
    window = {"from": (ENDED - timedelta(hours=1)).isoformat(), "to": (ENDED + timedelta(hours=1)).isoformat()}
    job.run(seal_chars=100, concurrency=1)
    assert _keys(job.row("long")) == every

    model.step = 100.0
    job.run(window, seal_chars=100, concurrency=1, builtin_questions_version=2)
    row = job.row("long")
    assert (row["status"], row["attempts"], row["versions"]["questions"]) == ("ok", 0, 2)
    assert _keys(row) == every[:5]
    assert row["content_seen_at"] is None

    model.step = 0.0
    final = job.run(window, seal_chars=100, concurrency=1, builtin_questions_version=2)
    row = job.row("long")
    assert (final["rated"], final["errors"], final["partial"]) == (1, 0, 0)
    assert (row["status"], _keys(row)) == ("ok", every)
    assert len(model.asked) == 20


def test_one_event_too_long_for_a_run_finishes_over_runs_without_asking_a_chunk_twice(job, monkeypatch):
    import time
    from types import SimpleNamespace

    from app.worker import kinds_session_sensitivity
    from src.session_sensitivity import builtin

    clock = [0.0]
    fake = SimpleNamespace(monotonic=lambda: clock[0], sleep=time.sleep)
    monkeypatch.setattr(kinds_session_sensitivity, "time", fake)
    monkeypatch.setattr(builtin, "time", fake)
    model = SleepyModel(_Overlap(), clock=clock, step=100.0)
    _builtin(monkeypatch, model, answers=job.repo)
    long_result = "".join(f"{index:04d}" for index in range(120))
    _append(job.engine, "tool", ["show me the table", long_result], ENDED)

    job.run(seal_chars=100, concurrency=1)
    assert _keys(job.row("tool")) == ["k0"]
    job.run(seal_chars=100, concurrency=1)
    assert job.row("tool")["status"] == "error"
    _attempted(job.engine, "tool", minutes=11)
    job.run(seal_chars=100, concurrency=1)
    row = job.row("tool")
    assert (row["status"], _keys(row)) == ("ok", ["k0", "k1"])
    assert len(model.asked) == len(set(model.asked)) > 10


def test_sessions_sharing_a_chunk_in_one_run_ask_the_model_for_it_once(job, monkeypatch):
    import threading

    class SharedModel:
        model = "test-model"

        def __init__(self):
            self.lock = threading.Lock()
            self.asked = []
            self.other_started = threading.Event()

        def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, **kwargs):
            piece = prompt.rsplit(">>>\n", 1)[1].rsplit("\n<<<end-", 1)[0]
            with self.lock:
                self.asked.append(piece)
            if "shared" in piece:
                assert self.other_started.wait(timeout=10)
            else:
                self.other_started.set()
            return {name: {"probability": 0.0} for name in ("mnpi", "personal", "pii_high")}

    model = SharedModel()
    _builtin(monkeypatch, model, answers=job.repo)
    shared = "shared" + "s" * 54
    _append(job.engine, "first", [shared, "a" * 61], ENDED)
    _append(job.engine, "second", [shared, "b" * 61], ENDED)
    result = job.run(seal_chars=100, concurrency=2)
    assert (result["rated"], result["errors"]) == (2, 0)
    assert len(model.asked) == 3
    assert sum("shared" in piece for piece in model.asked) == 1


def test_http_provider_sends_sessions_at_once(job, monkeypatch):
    import json
    import threading

    import httpx

    from app.worker import kinds_session_sensitivity
    from src.session_sensitivity.http_provider import HttpProvider

    overlap = _Overlap()
    together = threading.Barrier(3, timeout=5)

    def answer(request):
        with overlap:
            together.wait()
        events = json.loads(request.content)["events"]
        no = {"score": 0.0, "decision": "no"}
        return httpx.Response(
            200,
            json={
                "status": "ok",
                "covered_through_position": len(events) - 1,
                "categories": {"mnpi": no, "personal": no, "pii_high": no},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(answer))
    monkeypatch.setattr("src.session_sensitivity.http_provider.is_llm_base_url_host_allowed", lambda url: True)
    monkeypatch.setattr(
        kinds_session_sensitivity,
        "provider_for",
        lambda config, deadline=None: HttpProvider(
            "https://rater.example.com/rate", lambda: "t", 5, 0, client=client, deadline=deadline
        ),
    )
    for number in range(6):
        _append(job.engine, f"h{number}", ["question", "answer"], ENDED)
    result = job.run(provider="http", concurrency=3)
    assert (result["rated"], result["errors"]) == (6, 0)
    assert (overlap.calls, overlap.peak) == (6, 3)


def test_a_trickling_http_answer_ends_at_the_call_deadline_before_the_run_returns(job, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    import httpx

    from app.worker import kinds_session_sensitivity
    from src.session_sensitivity.http_provider import HttpProvider

    order = []
    release = threading.Event()

    class Pool(ThreadPoolExecutor):
        def shutdown(self, wait=True, *, cancel_futures=False):
            order.append("shutdown")
            release.set()
            super().shutdown(wait=wait, cancel_futures=cancel_futures)

    def trickle():
        yield b'{"status": "ok", '
        release.wait(timeout=10)
        yield b'"covered_through_position": 0}'

    original = HttpProvider._call

    def call(self, *args):
        rating = original(self, *args)
        order.append(rating.error)
        return rating

    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=trickle())))
    monkeypatch.setattr(HttpProvider, "_call", call)
    monkeypatch.setattr("src.session_sensitivity.http_provider.is_llm_base_url_host_allowed", lambda url: True)
    monkeypatch.setattr(kinds_session_sensitivity, "ThreadPoolExecutor", Pool)
    monkeypatch.setattr(kinds_session_sensitivity, "CALL_SECONDS", 1.0)
    monkeypatch.setattr(
        kinds_session_sensitivity,
        "provider_for",
        lambda config, deadline=None: HttpProvider(
            "https://rater.example.com/rate", lambda: "t", 60, 0, client=client, deadline=deadline
        ),
    )
    _append(job.engine, "slow", ["question"], ENDED)
    result = job.run(provider="http")
    order.append("returned")
    late = "provider answer took longer than allowed"
    assert order == ["shutdown", late, "returned"]
    assert (result["errors"], job.row("slow")["error"]) == (1, late)


def test_one_conversation_is_rated_at_once_while_still_running(job):
    _append(job.engine, "s30", ["no, ARR excludes one-off fees", "noted"], NOW - timedelta(seconds=20))
    _append(job.engine, "s31", ["another", "talk"], NOW - timedelta(seconds=20))
    assert job.run()["rated"] == 0
    assert job.run({"source": "analyst", "thread_id": "s30"})["rated"] == 1
    assert job.row("s30")["decision"] == "normal"
    assert job.row("s30")["content_seen_at"] is not None
    assert job.row("s31") is None


OLD = NOW - timedelta(days=9)
QUIET_ERASE = {"personal": "erase", "pii_high": "erase", "mnpi": "restrict", "secrets": "off"}


def _retention(job, monkeypatch):
    from src import session_sensitivity_purge

    erased = []
    monkeypatch.setattr(
        session_sensitivity_purge, "_purge_one", lambda thread_id, user_id, failed: erased.append(thread_id) or True
    )
    session_sensitivity_purge.purge_not_saved(7, now=datetime.now(UTC))
    return erased


def test_a_secrets_rescan_keeps_the_coverage_time_so_a_later_sync_defers_erasure(job, monkeypatch):
    _enabled_since(job.engine, NOW - timedelta(days=30))
    _append(job.engine, "s-cover", [TOKEN, "b", "c"], OLD)
    _received(job.engine, "s-cover", OLD)
    job.provider.covered = 0
    job.run(actions=OFF_SECRETS)
    with job.engine.begin() as conn:
        conn.execute(
            sa.text("update session_classification set rated_at = :at where thread_id = 's-cover'"),
            {"at": OLD + timedelta(hours=1)},
        )
    _received(job.engine, "s-cover", NOW - timedelta(days=1))
    job.run(actions={**OFF_SECRETS, "secrets": "erase"})
    row = job.row("s-cover")
    assert (row["decision"], row["content_seen_at"]) == ("erase", None)
    assert _retention(job, monkeypatch) == []
    row = job.row("s-cover")
    assert (row["rated_at"], row["erase_due_at"] > NOW) == (OLD + timedelta(hours=1), True)


def test_a_clean_rescan_of_a_quiet_session_drops_an_erase_its_action_no_longer_gives(job, monkeypatch):
    _enabled_since(job.engine, NOW - timedelta(days=30))
    _append(job.engine, "s-super", ["a", "b"], OLD)
    _received(job.engine, "s-super", OLD)
    job.provider.answer = {"personal"}
    job.run(actions=QUIET_ERASE)
    assert job.row("s-super")["decision"] == "erase"
    job.run(actions={**QUIET_ERASE, "personal": "off", "secrets": "restrict"})
    row = job.row("s-super")
    assert (row["decision"], row["erase_due_at"], row["categories"]["secrets"]["decision"]) == ("normal", None, "no")
    assert _retention(job, monkeypatch) == []


def test_a_rescan_never_writes_over_a_release_made_while_it_scanned(job, monkeypatch):
    from app.worker import kinds_session_sensitivity

    _enabled_since(job.engine, NOW - timedelta(days=30))
    _append(job.engine, "s-race", ["a", "b"], OLD)
    _received(job.engine, "s-race", OLD)
    job.provider.answer = {"personal"}
    job.run(actions=QUIET_ERASE)
    before = job.row("s-race")
    assert before["decision"] == "erase"
    scan = kinds_session_sensitivity._source_events

    def released_meanwhile(row):
        job.repo.redecide(
            "analyst",
            "s-race",
            decision="normal",
            was_decision="erase",
            was_rated_at=before["rated_at"],
            erase_after=timedelta(days=7),
            categories={**before["categories"], "personal": {"score": 40.0, "decision": "no"}},
            versions={**before["versions"], "thresholds": "raised"},
        )
        return scan(row)

    monkeypatch.setattr(kinds_session_sensitivity, "_source_events", released_meanwhile)
    job.run(actions={**QUIET_ERASE, "secrets": "restrict"})
    row = job.row("s-race")
    assert (row["decision"], row["erase_due_at"]) == ("normal", None)
    assert (row["categories"]["personal"]["decision"], row["categories"]["secrets"]["decision"]) == ("no", "no")
    assert row["versions"]["thresholds"] == "raised"
    assert _retention(job, monkeypatch) == []
