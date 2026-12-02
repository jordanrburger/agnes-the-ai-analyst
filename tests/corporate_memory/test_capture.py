from datetime import UTC, datetime

import pytest
import src.corporate_memory.capture as capture_mod

from connectors.llm.exceptions import LLMError
from src.repository_errors import RequiresPostgresBackend
from src.session_analysis.extract import extract_facets
from src.session_analysis.record import ConversationRecord, Message

FACETS_REPLY = {
    "task_summary": "s",
    "task_label": "l",
    "task_category": "data-analysis",
    "outcome_type": "query-result",
    "task_succeeded": True,
    "failure_type": "",
    "failure_detail": "",
    "improvement_suggestion": "",
    "conversation_completed": True,
    "user_acknowledgment": True,
    "follow_up_question": False,
    "task_completed": True,
    "user_sentiment": "positive",
    "task_success_confidence": 0.9,
    "explicit_feedback": "",
    "knowledge_signals": [
        {"kind": "user_corrected", "subject": "definition of bench", "turn_ids": [2]},
        {"kind": "knowledge_missing", "subject": "where utilisation lives", "turn_ids": [3]},
    ],
}

SIGNAL_REPLY = {
    "statement": "Bench means the is_bench flag in the staffing assignments table.",
    "evidence_quote": "bench is the is_bench flag",
    "audience_hint": "org-wide",
    "entities": ["is_bench"],
}

MESSAGES = (
    Message("user", "how many on bench?"),
    Message("assistant", "41 with zero hours."),
    Message("user", "No - bench is the is_bench flag."),
    Message("assistant", "Then 12."),
)


class Sequenced:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = 0

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        self.calls += 1
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class FakeRepo:
    def __init__(self, error=None, incomplete_status="pending"):
        self.calls = []
        self.incomplete = []
        self.personal = []
        self.error = error
        self.incomplete_status = incomplete_status

    def replace_for_conversation(self, **kwargs):
        if self.error:
            raise self.error
        self.calls.append(kwargs)
        return True

    def captured_at_end(self, **kwargs):
        return False

    def record_incomplete(self, **kwargs):
        self.incomplete.append(kwargs)
        return self.incomplete_status

    def record_personal_signals(self, **kwargs):
        self.personal.extend(kwargs["rows"])
        return len(kwargs["rows"])


def _record():
    return ConversationRecord(
        source="chat",
        thread_id="c1",
        conversation_start=datetime(2026, 10, 1, 10, tzinfo=UTC),
        conversation_end=datetime(2026, 10, 1, 10, 5, tzinfo=UTC),
        transcript="",
        messages=MESSAGES,
        turn_count=2,
        message_count=4,
        tool_call_count=0,
        tool_names=(),
        tool_error_count=0,
        last_run_status=None,
        error_types=(),
        explicit_feedback_rating=None,
        total_tokens=None,
        total_cost=None,
        primary_model=None,
        user_id="u-7",
    )


def _facets(extractor):
    return extract_facets(_record(), extractor, model="m", knowledge_signals=True)


@pytest.fixture
def memory_on(monkeypatch):
    monkeypatch.setattr(capture_mod, "get_memory_config", lambda: {"enabled": True})


def test_memory_off_makes_no_calls_and_stores_nothing(monkeypatch):
    monkeypatch.setattr(capture_mod, "get_memory_config", lambda: None)
    extractor = Sequenced(FACETS_REPLY)
    facets = _facets(extractor)
    repo = FakeRepo()
    status = capture_mod.capture_memory_signals(facets, extractor, model="m", repo_factory=lambda: repo)
    assert status is capture_mod.CaptureStatus.OFF
    assert extractor.calls == 1
    assert repo.calls == []


def test_each_excerptable_lesson_gets_one_call_and_missing_knowledge_gets_none(memory_on):
    extractor = Sequenced(FACETS_REPLY, SIGNAL_REPLY)
    facets = _facets(extractor)
    repo = FakeRepo()
    status = capture_mod.capture_memory_signals(facets, extractor, model="m", repo_factory=lambda: repo)
    assert status is capture_mod.CaptureStatus.STORED
    assert extractor.calls == 2
    call = repo.calls[0]
    assert call["source"] == "chat" and call["thread_id"] == "c1"
    assert call["prompt_version"] == facets.prompt_version
    kinds = [row["signal_kind"] for row in call["rows"]]
    assert kinds == ["user_corrected", "knowledge_missing"]
    assert [row["signal_ordinal"] for row in call["rows"]] == [0, 1]
    assert call["rows"][0]["user_id"] == "u-7"


def test_a_failed_signal_call_keeps_the_stored_set_and_records_a_pending_capture(memory_on):
    personal = {"kind": "user_stated_self", "subject": "user's role", "turn_ids": [0]}
    reply = dict(FACETS_REPLY, knowledge_signals=[*FACETS_REPLY["knowledge_signals"], personal])
    extractor = Sequenced(reply, LLMError("boom"))
    facets = _facets(extractor)
    repo = FakeRepo()
    status = capture_mod.capture_memory_signals(facets, extractor, model="m", repo_factory=lambda: repo)
    assert status is capture_mod.CaptureStatus.PENDING
    assert repo.calls == []
    pending = repo.incomplete[0]
    assert pending["max_attempts"] == capture_mod.MAX_CAPTURE_ATTEMPTS
    assert [ref["subject"] for ref in pending["knowledge_signals"]] == [
        "definition of bench",
        "where utilisation lives",
    ]


def test_a_capture_out_of_attempts_is_abandoned(memory_on):
    extractor = Sequenced(FACETS_REPLY, LLMError("boom"))
    facets = _facets(extractor)
    repo = FakeRepo(incomplete_status="abandoned")
    status = capture_mod.capture_memory_signals(facets, extractor, model="m", repo_factory=lambda: repo)
    assert status is capture_mod.CaptureStatus.ABANDONED


def test_an_incomplete_capture_of_an_older_state_is_stale(memory_on):
    extractor = Sequenced(FACETS_REPLY, LLMError("boom"))
    facets = _facets(extractor)
    repo = FakeRepo(incomplete_status=None)
    status = capture_mod.capture_memory_signals(facets, extractor, model="m", repo_factory=lambda: repo)
    assert status is capture_mod.CaptureStatus.STALE


def test_a_retry_rebuilds_the_lessons_from_the_stored_references(memory_on):
    extractor = Sequenced(SIGNAL_REPLY)
    repo = FakeRepo()
    stored_refs = [
        {"kind": "user_corrected", "subject": "definition of bench", "turn_ids": [2]},
        {"kind": "knowledge_missing", "subject": "where utilisation lives", "turn_ids": [3]},
    ]
    status = capture_mod.retry_capture(
        _record(), stored_refs, extractor, model="m", arrived_at=None, repo_factory=lambda: repo
    )
    assert status is capture_mod.CaptureStatus.STORED
    assert extractor.calls == 1
    assert [row["signal_kind"] for row in repo.calls[0]["rows"]] == ["user_corrected", "knowledge_missing"]


def test_facets_from_the_base_prompt_are_never_captured(memory_on):
    extractor = Sequenced(FACETS_REPLY)
    facets = extract_facets(_record(), extractor, model="m")
    repo = FakeRepo()
    status = capture_mod.capture_memory_signals(facets, extractor, model="m", repo_factory=lambda: repo)
    assert status is capture_mod.CaptureStatus.OFF
    assert repo.calls == [] and repo.incomplete == []


def test_pending_captures_is_empty_when_memory_is_off(monkeypatch):
    monkeypatch.setattr(capture_mod, "get_memory_config", lambda: None)
    assert capture_mod.pending_captures("chat", ["c1"], repo_factory=FakeRepo) == {}


def test_a_conversation_without_lessons_still_replaces_the_stored_set(memory_on):
    extractor = Sequenced(dict(FACETS_REPLY, knowledge_signals=[]))
    facets = _facets(extractor)
    repo = FakeRepo()
    status = capture_mod.capture_memory_signals(facets, extractor, model="m", repo_factory=lambda: repo)
    assert status is capture_mod.CaptureStatus.STORED
    assert repo.calls[0]["rows"] == []


def test_a_spent_deadline_keeps_the_previously_stored_set(memory_on):
    extractor = Sequenced(FACETS_REPLY)
    facets = _facets(extractor)
    repo = FakeRepo()
    status = capture_mod.capture_memory_signals(facets, extractor, model="m", deadline=0.0, repo_factory=lambda: repo)
    assert extractor.calls == 1
    assert status is capture_mod.CaptureStatus.PENDING
    assert repo.calls == []


def test_a_personal_signal_is_never_stored_as_an_organisation_signal(memory_on, monkeypatch):
    from src.corporate_memory.signal_pass import MemorySignalDraft

    facets_reply = dict(
        FACETS_REPLY,
        knowledge_signals=[
            {"kind": "user_corrected", "subject": "definition of bench", "turn_ids": [2]},
            {"kind": "user_taught", "subject": "personal preference", "turn_ids": [2]},
            {"kind": "user_stated_self", "subject": "user's team", "turn_ids": [0]},
        ],
    )
    personal_reply = dict(SIGNAL_REPLY, audience_hint="personal")

    monkeypatch.setattr(capture_mod, "personal_owner", lambda record, *, arrived_at: None)
    off = Sequenced(facets_reply, SIGNAL_REPLY, personal_reply)
    repo = FakeRepo()
    capture_mod.capture_memory_signals(_facets(off), off, model="m", repo_factory=lambda: repo)
    assert [row["signal_kind"] for row in repo.calls[0]["rows"]] == ["user_corrected"]
    assert off.calls == 3
    off_ledger = repo.calls[0]["knowledge_signals"]
    assert repo.personal == []

    passes, routed = [], []

    def personal_pass(record, ref, ordinal, extractor, *, owner_user_id, timeout_s=None):
        passes.append((ref.kind, ordinal))
        return (
            MemorySignalDraft(
                ordinal,
                ref.kind,
                ref.subject,
                f"note {('alpha', 'bravo', 'charlie')[ordinal]}",
                "q q q",
                ref.turn_ids,
                "personal",
                (),
                (),
                owner_user_id=owner_user_id,
            ),
        )

    monkeypatch.setattr(capture_mod, "personal_owner", lambda record, *, arrived_at: "u1")
    monkeypatch.setattr(capture_mod, "run_personal_signal_pass", personal_pass)
    monkeypatch.setattr(capture_mod, "route_personal", lambda owner: routed.append(owner) or {})
    on = Sequenced(facets_reply, SIGNAL_REPLY, personal_reply)
    repo = FakeRepo()
    capture_mod.capture_memory_signals(
        _facets(on), on, model="m", arrived_at=datetime.now(UTC), repo_factory=lambda: repo
    )
    assert [(row["signal_kind"], row["owner_user_id"]) for row in repo.calls[0]["rows"]] == [("user_corrected", None)]
    assert [(row["signal_kind"], row["owner_user_id"]) for row in repo.personal] == [
        ("user_stated_self", "u1"),
        ("user_stated_self", "u1"),
    ]
    assert passes == [("user_stated_self", 2), ("user_stated_self", 1)]
    assert routed == ["u1"]
    ledger = repo.calls[0]["knowledge_signals"]
    assert ledger == off_ledger == [
        {"kind": "user_corrected", "subject": "definition of bench", "turn_ids": [2], "outcome": "stored"},
        {"kind": "user_taught", "outcome": "dropped:personal_audience"},
    ]


def test_a_conversation_keeps_at_most_six_personal_notes_its_own_first_no_near_duplicates_and_the_later_correction(
    memory_on, monkeypatch
):
    from src.corporate_memory.signal_pass import MemorySignalDraft

    facets_reply = dict(
        FACETS_REPLY,
        knowledge_signals=[
            {"kind": "user_taught", "subject": f"preference {n}", "turn_ids": [2]} for n in range(3)
        ]
        + [{"kind": "user_stated_self", "subject": f"user's role {n}", "turn_ids": [0]} for n in range(2)],
    )
    moved = "The user moved from their home country to Prague with their partner in {}."
    statements = {
        3: [
            ("The user is learning the piano as a creative outlet.", "q q q"),
            ("The user's home country is Sweden.", "q q q"),
            (moved.format(2019), "how many on bench?"),
            ("The user runs every morning before work.", "q q q"),
        ],
        4: [
            ("The user is learning the piano as a creative outlet in the evenings.", "q q q"),
            (moved.format(2018), "bench is the is_bench flag"),
            ("The user's 18th birthday was in 2013.", "q q q"),
            ("The user is learning Czech at an evening course.", "q q q"),
        ],
        0: [("The user leads the pricing team.", "q q q")],
    }
    passes = []

    def personal_pass(record, ref, ordinal, extractor, *, owner_user_id, timeout_s=None):
        passes.append(ordinal)
        return tuple(
            MemorySignalDraft(
                ordinal, ref.kind, ref.subject, statement, quote, ref.turn_ids, "personal", (), (),
                owner_user_id=owner_user_id,
            )
            for statement, quote in statements[ordinal]
        )

    monkeypatch.setattr(capture_mod, "personal_owner", lambda record, *, arrived_at: "u1")
    monkeypatch.setattr(capture_mod, "run_personal_signal_pass", personal_pass)
    monkeypatch.setattr(capture_mod, "route_personal", lambda owner: {})
    personal_reply = dict(SIGNAL_REPLY, audience_hint="personal")
    extractor = Sequenced(facets_reply, personal_reply, personal_reply, personal_reply)
    repo = FakeRepo()
    capture_mod.capture_memory_signals(
        _facets(extractor), extractor, model="m", arrived_at=datetime.now(UTC), repo_factory=lambda: repo
    )
    assert passes == [3, 4]
    assert [row["statement"] for row in repo.personal] == [
        "The user is learning the piano as a creative outlet in the evenings.",
        "The user's home country is Sweden.",
        moved.format(2018),
        "The user runs every morning before work.",
        "The user's 18th birthday was in 2013.",
        "The user is learning Czech at an evening course.",
    ]
    assert len({row["content_hash"] for row in repo.personal}) == 6
    assert not capture_mod._same_fact("The user lives in Prague.", "The user's sister lives in Prague.")
    assert not capture_mod._same_fact("The user lives in Prague.", "The user lives in Prague and studies Czech.")
    assert capture_mod._same_fact("The user moved to Prague in 2018.", "The user moved to Prague in 2019.")
    assert repo.calls[0]["rows"] == []


def test_a_duckdb_backend_is_a_quiet_no_op(memory_on):
    extractor = Sequenced(dict(FACETS_REPLY, knowledge_signals=[]))
    facets = _facets(extractor)

    def _raise():
        raise RequiresPostgresBackend("memory_signals")

    status = capture_mod.capture_memory_signals(facets, extractor, model="m", repo_factory=_raise)
    assert status is capture_mod.CaptureStatus.OFF


def test_a_failing_personal_lookup_or_store_never_costs_the_organisation_signals(memory_on, monkeypatch):
    facets_reply = dict(
        FACETS_REPLY,
        knowledge_signals=[
            {"kind": "user_corrected", "subject": "definition of bench", "turn_ids": [2]},
            {"kind": "user_stated_self", "subject": "user's team", "turn_ids": [0]},
        ],
    )

    def broken_owner(record, *, arrived_at):
        raise RuntimeError("chat session lookup failed")

    monkeypatch.setattr(capture_mod, "personal_owner", broken_owner)
    extractor = Sequenced(facets_reply, SIGNAL_REPLY)
    repo = FakeRepo()
    status = capture_mod.capture_memory_signals(_facets(extractor), extractor, model="m", repo_factory=lambda: repo)
    assert status is capture_mod.CaptureStatus.STORED
    assert [row["signal_kind"] for row in repo.calls[0]["rows"]] == ["user_corrected"]

    class BrokenPersonalStore(FakeRepo):
        def record_personal_signals(self, **kwargs):
            raise RuntimeError("personal insert failed")

    monkeypatch.setattr(capture_mod, "personal_owner", lambda record, *, arrived_at: "u1")
    monkeypatch.setattr(capture_mod, "route_personal", lambda owner: {})
    monkeypatch.setattr(
        capture_mod,
        "run_personal_signal_pass",
        lambda record, ref, ordinal, extractor, *, owner_user_id, timeout_s=None: (
            capture_mod.MemorySignalDraft(
                ordinal, ref.kind, ref.subject, "note", "q q q", ref.turn_ids, "personal", (), (), owner_user_id="u1"
            ),
        ),
    )
    extractor = Sequenced(facets_reply, SIGNAL_REPLY)
    repo = BrokenPersonalStore()
    status = capture_mod.capture_memory_signals(_facets(extractor), extractor, model="m", repo_factory=lambda: repo)
    assert status is capture_mod.CaptureStatus.STORED
    assert [row["signal_kind"] for row in repo.calls[0]["rows"]] == ["user_corrected"]


def test_a_degraded_capture_never_stores_a_personal_subject_in_the_shared_ledger(memory_on, monkeypatch):
    facets_reply = dict(
        FACETS_REPLY,
        knowledge_signals=[
            {"kind": "user_corrected", "subject": "definition of bench", "turn_ids": [2]},
            {"kind": "user_stated_self", "subject": "user's role", "turn_ids": [0]},
        ],
    )
    monkeypatch.setattr(capture_mod, "personal_owner", lambda record, *, arrived_at: "u1")
    extractor = Sequenced(facets_reply)
    repo = FakeRepo()
    capture_mod.capture_memory_signals(_facets(extractor), extractor, model="m", deadline=0.0, repo_factory=lambda: repo)
    assert [ref["kind"] for ref in repo.incomplete[0]["knowledge_signals"]] == ["user_corrected"]


def test_a_conversation_read_with_the_personal_prompt_is_cached_at_its_version_and_still_captured(memory_on):
    from src.session_analysis.record import PERSONAL_SIGNALS_PROMPT_VERSION, SIGNALS_PROMPT_VERSION

    extractor = Sequenced(FACETS_REPLY, SIGNAL_REPLY)
    facets = extract_facets(_record(), extractor, model="m", knowledge_signals=True, personal_signals=True)
    assert facets.prompt_version == PERSONAL_SIGNALS_PROMPT_VERSION
    repo = FakeRepo()
    status = capture_mod.capture_memory_signals(facets, extractor, model="m", repo_factory=lambda: repo)
    assert status is capture_mod.CaptureStatus.STORED
    assert repo.calls[0]["prompt_version"] == SIGNALS_PROMPT_VERSION


def test_a_named_agents_lesson_goes_to_the_agent_and_its_open_question_to_the_organisation(memory_on, monkeypatch):
    facets_reply = dict(
        FACETS_REPLY,
        knowledge_signals=[
            {"kind": "user_corrected", "subject": "definition of bench", "turn_ids": [2]},
            {"kind": "user_taught", "subject": "team bench report", "turn_ids": [2]},
            {"kind": "knowledge_missing", "subject": "who owns pricing?", "turn_ids": [2]},
        ],
    )
    team_reply = dict(SIGNAL_REPLY, statement="The team's bench report uses the is_bench flag.", audience_hint="team")
    routed = []
    monkeypatch.setattr(capture_mod, "personal_owner", lambda record, *, arrived_at: None)
    monkeypatch.setattr(capture_mod, "capturing_agent", lambda record, *, arrived_at: {"id": "agent_7"})
    monkeypatch.setattr(capture_mod, "route_agent", lambda agent_id: routed.append(agent_id) or {})
    extractor = Sequenced(facets_reply, SIGNAL_REPLY, team_reply)
    repo = FakeRepo()
    status = capture_mod.capture_memory_signals(
        _facets(extractor), extractor, model="m", arrived_at=datetime.now(UTC), repo_factory=lambda: repo
    )
    assert status is capture_mod.CaptureStatus.STORED
    assert sorted((row["signal_kind"], row["agent_id"]) for row in repo.calls[0]["rows"]) == [
        ("knowledge_missing", "agent_7"),
        ("user_corrected", "agent_7"),
        ("user_taught", "agent_7"),
    ]
    assert [(row["signal_kind"], row["agent_id"]) for row in repo.calls[0]["agent_rows"]] == [
        ("user_corrected", "agent_7")
    ]
    assert routed == ["agent_7"]

    def fail(agent_id):
        raise RuntimeError("router down")

    monkeypatch.setattr(capture_mod, "route_agent", fail)
    extractor = Sequenced(facets_reply, SIGNAL_REPLY, team_reply)
    repo = FakeRepo()
    status = capture_mod.capture_memory_signals(
        _facets(extractor), extractor, model="m", arrived_at=datetime.now(UTC), repo_factory=lambda: repo
    )
    assert status is capture_mod.CaptureStatus.STORED
    assert [row["signal_kind"] for row in repo.calls[0]["agent_rows"]] == ["user_corrected"]

    monkeypatch.setattr(capture_mod, "capturing_agent", lambda record, *, arrived_at: None)
    extractor = Sequenced(facets_reply, SIGNAL_REPLY, team_reply)
    repo = FakeRepo()
    capture_mod.capture_memory_signals(_facets(extractor), extractor, model="m", repo_factory=lambda: repo)
    assert sorted(row["signal_kind"] for row in repo.calls[0]["rows"]) == ["knowledge_missing", "user_corrected", "user_taught"]
    assert {row["agent_id"] for row in repo.calls[0]["rows"]} == {None}
    assert list(repo.calls[0]["agent_rows"]) == []

    monkeypatch.setattr(capture_mod, "capturing_agent", lambda record, *, arrived_at: {"id": "agent_7"})
    contact_reply = dict(
        SIGNAL_REPLY, statement="Bench means the is_bench flag; questions go to bench-owner@example.com.", entities=[]
    )
    extractor = Sequenced(facets_reply, contact_reply, team_reply)
    repo = FakeRepo()
    capture_mod.capture_memory_signals(
        _facets(extractor), extractor, model="m", arrived_at=datetime.now(UTC), repo_factory=lambda: repo
    )
    corrected = [row for row in repo.calls[0]["rows"] if row["signal_kind"] == "user_corrected"]
    assert corrected and corrected[0]["pii_findings"]
    assert list(repo.calls[0]["agent_rows"]) == []


def _draft(kind="user_taught", audience="org-wide", pii=(), owner=None):
    from src.corporate_memory.signal_pass import MemorySignalDraft

    return MemorySignalDraft(0, kind, "s", "a statement", "q q q", (0,), audience, (), pii, owner_user_id=owner)


@pytest.mark.parametrize(
    ("draft", "owner", "agent", "source", "expected"),
    [
        (_draft(owner="u1", audience="personal", kind="user_stated_self"), "u1", None, "conversation", ("personal_note",)),
        (_draft(audience="personal"), "u1", {"id": "a"}, "conversation", ("personal_note",)),
        (_draft(audience="personal"), None, {"id": "a"}, "conversation", ("dropped",)),
        (_draft(kind="knowledge_missing", audience=None), "u1", {"id": "a"}, "conversation", ("open_question",)),
        (_draft(), None, {"id": "a"}, "conversation", ("organisation", "agent_lesson")),
        (_draft(pii=("email",)), None, {"id": "a"}, "conversation", ("organisation",)),
        (_draft(audience="team"), None, {"id": "a"}, "conversation", ("organisation",)),
        (_draft(), "u1", None, "conversation", ("organisation",)),
        (_draft(), "u1", {"id": "a"}, "personal_repo", ("personal_note",)),
        (_draft(kind="knowledge_missing", audience=None), None, {"id": "a"}, "personal_repo", ("dropped",)),
    ],
)
def test_route_signal_sends_each_draft_to_one_place_and_never_a_personal_one_to_the_organisation(
    draft, owner, agent, source, expected
):
    from src.corporate_memory.signal_routing import route_signal

    assert route_signal(draft, owner=owner, agent=agent, source=source) == expected


def test_a_user_fact_in_the_middle_of_a_long_chat_reaches_the_personal_pass(memory_on, monkeypatch):
    import dataclasses

    fact = "I've known these friends for 4 years, since I moved from my home country, Sweden."
    messages = []
    for n in range(10):
        messages += [Message("user", fact if n == 5 else f"Next question number {n}?"), Message("assistant", "a" * 1500)]
    record = dataclasses.replace(_record(), messages=tuple(messages), message_count=len(messages), turn_count=10)
    flagged = f"[t10] user: {fact}"

    class Reading:
        def __init__(self):
            self.prompts = []

        def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
            self.prompts.append(prompt)
            if schema_name == "conversation_facets":
                refs = [{"kind": "user_stated_self", "subject": "user's move", "turn_ids": [10]}] if flagged in prompt else []
                return dict(FACETS_REPLY, knowledge_signals=refs)
            statement = "The user has known their current friends for 4 years, since moving from their home country, Sweden."
            return {"notes": [{"statement": statement, "evidence_quote": "I've known these friends for 4 years"}]}

    organisation_only = Reading()
    extract_facets(record, organisation_only, model="m", knowledge_signals=True)
    assert flagged not in organisation_only.prompts[0]

    monkeypatch.setattr(capture_mod, "personal_owner", lambda record, *, arrived_at: "u1")
    monkeypatch.setattr(capture_mod, "route_personal", lambda owner: {})
    reading = Reading()
    facets = extract_facets(record, reading, model="m", knowledge_signals=True, personal_signals=True)
    assert flagged in reading.prompts[0] and f"[t1] assistant: {'a' * 300} [...]\n" in reading.prompts[0]
    repo = FakeRepo()
    capture_mod.capture_memory_signals(facets, reading, model="m", arrived_at=datetime.now(UTC), repo_factory=lambda: repo)
    assert [row["evidence_quote"] for row in repo.personal] == ["I've known these friends for 4 years"]
