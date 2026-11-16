from __future__ import annotations

from datetime import UTC, datetime, timedelta

from src.corporate_memory.knowledge_scope import KnowledgeGroups
from src.corporate_memory.open_questions import OpenQuestion
from src.corporate_memory.question_asks import Directory, _excluded_keys, match, question_is_offerable, reaches
from src.corporate_memory.question_screen import People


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


GROUPS = {"a": ["sales"], "b": ["ops"], "u": ["sales"], "w": ["sales", "ops"], "v": ["finance"]}
DIRECTORY = Directory(group_ids_of=lambda p: GROUPS.get(p, []), group_names_of=lambda p: GROUPS.get(p, []))


def _reaches(question: OpenQuestion, user: str, directory: Directory = DIRECTORY, domains=None) -> bool:
    return reaches(question, user, domain_ids=domains, directory=directory)


def test_audience_is_the_intersection_of_every_signal():
    org = _question(
        "q1", "Does won count as sold?", asker_ids=frozenset({"a"}), audiences=frozenset({("org-wide", "a")})
    )
    team = _question("q2", "Who owns refunds?", asker_ids=frozenset({"a"}), audiences=frozenset({("team", "a")}))
    both = _question(
        "q3",
        "Which board owns refunds?",
        asker_ids=frozenset({"a", "b"}),
        audiences=frozenset({("team", "a"), ("team", "b"), ("org-wide", "a")}),
    )
    personal = _question(
        "q4", "Where is my draft?", asker_ids=frozenset({"a"}), audiences=frozenset({("personal", "a")})
    )
    domain = _question(
        "q5", "What is net revenue?", asker_ids=frozenset({"a"}), audiences=frozenset({(None, "a")}), domain_id="fin"
    )
    assert _reaches(org, "u") and _reaches(org, "v")
    assert not _reaches(org, "a")
    assert _reaches(team, "u") and not _reaches(team, "v")
    assert _reaches(both, "w") and not _reaches(both, "u")
    assert not _reaches(personal, "u")
    assert _reaches(domain, "u", domains=frozenset({"fin"})) and not _reaches(domain, "u", domains=frozenset({"hr"}))
    listed = Directory(DIRECTORY.group_ids_of, DIRECTORY.group_names_of, KnowledgeGroups(ids={"sales": "sales"}))
    assert _reaches(org, "u", listed) and not _reaches(org, "v", listed)


def test_screen_blocks_sensitive_individual_and_one_engagement_subjects():
    people = People.from_names(["Dana Novak"])
    offerable = [
        "Does won-but-not-started count as sold?",
        "What counts as an engaged user?",
        "Is net income tracked separately from EBITDA?",
    ]
    blocked = [
        "What is the salary band for senior analysts?",
        "Where is vacation balance data for employees stored?",
        "Is an NDA required before sharing the SOC2 report?",
        "How was her performance review scored?",
        "What did Dana Novak decide about renewals?",
        "Has a dedicated instance been created for the Acme Corp POC?",
        "Does unused allowance roll over under the client's contract?",
    ]
    for subject in offerable:
        assert question_is_offerable(_question("q", subject), people), subject
    for subject in blocked:
        assert not question_is_offerable(_question("q", subject), people), subject
    assert not question_is_offerable(_question("q", "No canonical definition for churn exists"), people)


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
