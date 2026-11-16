from __future__ import annotations

from datetime import UTC, datetime, timedelta

from src.corporate_memory.open_questions import OpenQuestion
from src.corporate_memory.question_asks import _excluded_keys, match, reaches


def _question(qid: str, subject: str, **fields) -> OpenQuestion:
    return OpenQuestion(
        question_id=qid,
        question_key=subject.lower(),
        subject=subject,
        status="open",
        reopened=False,
        signals=1,
        distinct_users=1,
        conversations=1,
        first_seen_at=None,
        last_seen_at=None,
        **fields,
    )


def _groups(table: dict[str, list[str]]):
    return lambda person: table.get(person, [])


def test_audience_rules():
    org = _question(
        "q1",
        "Does won-but-not-started count as sold?",
        asker_ids=frozenset({"a"}),
        audience_hints=frozenset({"org-wide"}),
    )
    team = _question("q2", "Which board owns refunds?", asker_ids=frozenset({"a"}), audience_hints=frozenset({"team"}))
    personal = _question("q3", "Where is my draft?", asker_ids=frozenset({"a"}), audience_hints=frozenset({"personal"}))
    domain = _question("q4", "What is net revenue?", asker_ids=frozenset({"a"}), domain_id="finance")
    groups = _groups({"a": ["sales"], "u": ["sales"], "v": ["ops"]})
    assert reaches(org, "u", domain_ids=None, groups_of=groups)
    assert not reaches(org, "a", domain_ids=None, groups_of=groups)
    assert reaches(team, "u", domain_ids=None, groups_of=groups)
    assert not reaches(team, "v", domain_ids=None, groups_of=groups)
    assert not reaches(personal, "u", domain_ids=None, groups_of=groups)
    assert reaches(domain, "u", domain_ids=frozenset({"finance"}), groups_of=groups)
    assert not reaches(domain, "u", domain_ids=frozenset({"people"}), groups_of=groups)


def test_weekly_cap_and_not_me_exclusions():
    now = datetime(2026, 11, 16, tzinfo=UTC)
    history = [
        {"question_key": "recent", "asked_at": now - timedelta(days=2), "outcome": None},
        {"question_key": "declined", "asked_at": now - timedelta(days=30), "outcome": "not_me"},
        {"question_key": "old", "asked_at": now - timedelta(days=30), "outcome": None},
    ]
    excluded, asked = _excluded_keys(history, now)
    assert excluded == {"recent", "declined"}
    assert asked == 1


def test_match_by_topic_then_wording():
    sold = _question("q1", "Does won-but-not-started count as sold?", topics=[{"topic_id": "t9"}])
    other = _question("q2", "Which warehouse ships to Austria?")
    assert match("anything", [other, sold], topic_ids=frozenset({"t9"})) == (sold, "topic")
    assert match("does a won but not started deal count as sold this quarter", [other, sold]) == (sold, "lexical")
    assert match("draw me a chart of signups", [other, sold]) is None
