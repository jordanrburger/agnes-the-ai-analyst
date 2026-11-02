from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.personal_agent.provisioning import AGENT_INSTRUCTIONS as BUILT_IN
from src.session_analysis.agent_findings import (
    AgentFindingThresholds,
    Cell,
    EditableInstructions,
    evaluate,
    qualify,
)

DEFAULTS = AgentFindingThresholds()
INLINE = EditableInstructions("inline")


def _cells(agent, topic, *, people, ok, failed, behavioural=None):
    behavioural = failed if behavioural is None else behavioural
    return [
        Cell(
            agent_id=agent,
            topic_id=topic,
            user_id=person,
            conversations=ok + failed,
            succeeded=ok,
            failures=failed,
            behavioral_failures=behavioural,
        )
        for person in people
    ]


PEOPLE = ["p1", "p2", "p3", "p4"]


def _instance(agent_t1_ok: int, agent_t2_ok: int) -> list[Cell]:
    return [
        *_cells("other", "t1", people=PEOPLE, ok=9, failed=1),
        *_cells("other", "t2", people=PEOPLE, ok=5, failed=5),
        *_cells("agent", "t1", people=PEOPLE, ok=agent_t1_ok, failed=3 - agent_t1_ok),
        *_cells("agent", "t2", people=PEOPLE, ok=agent_t2_ok, failed=3 - agent_t2_ok),
    ]


def test_an_agent_is_compared_with_the_rest_of_the_instance_on_its_own_topics():
    found = evaluate(_instance(agent_t1_ok=1, agent_t2_ok=0), DEFAULTS, subjects={"agent"})

    metrics = found["agent"]
    assert metrics["conversations"] == 24 and metrics["users"] == 4
    assert round(metrics["instance_success_rate"], 3) == 0.7
    assert metrics["gap_points"] == 53.3
    assert (metrics["failure_topics"], metrics["failure_people"], metrics["top_person_share"]) == (2, 4, 0.25)


def test_a_hard_topic_mix_alone_does_not_flag_an_agent():
    cells = [
        *_cells("other", "easy", people=PEOPLE, ok=9, failed=1),
        *_cells("other", "hard", people=PEOPLE, ok=1, failed=1),
        *_cells("agent", "hard", people=PEOPLE, ok=3, failed=3),
        *_cells("agent", "easy", people=PEOPLE[:1], ok=1, failed=0),
    ]

    assert evaluate(cells, DEFAULTS, subjects={"agent"}) == {}


def test_topics_only_the_agent_works_in_and_agents_outside_the_subjects_are_left_out():
    cells = [*_instance(agent_t1_ok=1, agent_t2_ok=0), *_cells("agent", "solo", people=PEOPLE, ok=0, failed=9)]

    assert evaluate(cells, DEFAULTS, subjects={"agent"})["agent"]["conversations"] == 24
    assert evaluate(cells, DEFAULTS, subjects=set()) == {}


def _metrics(**overrides):
    return {"failure_topics": 2, "failure_people": 4, "top_person_share": 0.25, **overrides}


def test_one_person_just_above_a_third_never_qualifies():
    above = qualify(_metrics(top_person_share=1334 / 4001), explained_by=[], instructions=INLINE, t=DEFAULTS)

    assert above["rules"]["many_people"] is False


def test_a_finding_qualifies_only_when_every_rule_holds():
    ok = qualify(_metrics(), explained_by=[], instructions=INLINE, t=DEFAULTS)
    assert ok["qualifies"] and ok["instructions"] == "inline"

    one_topic = qualify(_metrics(failure_topics=1), explained_by=[], instructions=INLINE, t=DEFAULTS)
    waiting = qualify(_metrics(), explained_by=["p2", "p1"], instructions=INLINE, t=DEFAULTS)
    built_in = qualify(
        _metrics(), explained_by=[], instructions=EditableInstructions(None, "personal_agent_built_in"), t=DEFAULTS
    )
    assert one_topic["rules"]["across_topics"] is False and not one_topic["qualifies"]
    assert waiting["rules"]["not_explained"] is False and waiting["waiting_on"] == ["p1", "p2"]
    assert built_in["rules"]["editable"] is False and built_in["not_editable_reason"] == "personal_agent_built_in"


def test_one_persons_behaviour_never_qualifies_even_under_loosened_thresholds():
    loose = AgentFindingThresholds(min_users=1, min_topics=1, max_person_share=1.0)

    dominant = qualify(_metrics(top_person_share=0.4), explained_by=[], instructions=INLINE, t=loose)
    two_people = qualify(_metrics(failure_people=2), explained_by=[], instructions=INLINE, t=loose)
    one_topic = qualify(_metrics(failure_topics=1), explained_by=[], instructions=INLINE, t=loose)

    assert not dominant["qualifies"] and dominant["rules"]["many_people"] is False
    assert not two_people["qualifies"] and two_people["rules"]["many_people"] is False
    assert not one_topic["qualifies"]


@pytest.mark.parametrize(
    ("agent", "mode", "personal", "expected"),
    [
        (None, "editor", False, EditableInstructions(None, "agent_missing")),
        ({"deleted_at": "2026-10-01"}, "editor", False, EditableInstructions(None, "agent_missing")),
        ({"is_default": True}, "editor", False, EditableInstructions(None, "default_agent")),
        ({"system_prompt": "Be brief."}, "mystery", False, EditableInstructions(None, "unknown_source")),
        ({"system_prompt": BUILT_IN}, "editor", True, EditableInstructions(None, "personal_agent_built_in")),
        ({"system_prompt": "Ask for the period first."}, "editor", True, EditableInstructions("inline")),
        ({"system_prompt": ""}, "editor", False, EditableInstructions("inline")),
        ({"system_prompt": ""}, "artifact", False, EditableInstructions("artifact")),
        ({"system_prompt": ""}, "git", False, EditableInstructions("git")),
    ],
)
def test_which_agents_have_instructions_the_loop_can_edit(monkeypatch, agent, mode, personal, expected):
    from app.worker import kinds_session_topic_findings as job

    monkeypatch.setattr(job, "agents_repo", lambda: SimpleNamespace(get_by_id=lambda _id: agent))
    monkeypatch.setattr(
        job, "agent_prompt_bindings_repo", lambda: SimpleNamespace(get=lambda _id: {"source_mode": mode})
    )
    monkeypatch.setattr("src.personal_agent.provisioning.is_personal_agent", lambda _id: personal)

    assert job.editable_instructions("a1") == expected


def test_a_dismissed_agent_finding_waits_for_a_run_that_evaluated_agents(monkeypatch):
    from datetime import UTC, datetime, timedelta

    from app.worker import kinds_session_topic_findings as job

    now = datetime(2026, 10, 30, tzinfo=UTC)
    topics_only = {"payload_json": {"result": {"status": "ok"}}, "finished_at": now - timedelta(days=1)}
    with_agents = {"payload_json": {"result": {"status": "ok", "agents": {}}}, "finished_at": now - timedelta(days=40)}
    monkeypatch.setattr(job, "jobs_repo", lambda: SimpleNamespace(list=lambda **_kw: [topics_only, with_agents]))

    assert job._last_run(now) == now - timedelta(days=1)
    assert job._last_run(now, agents=True) == now - timedelta(days=40)
