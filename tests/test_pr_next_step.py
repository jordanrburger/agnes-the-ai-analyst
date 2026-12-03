from __future__ import annotations

import dataclasses
import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from scripts.dev.pr_next_step import (
    CI_WORKFLOW,
    DEVIN_SETTLE,
    DEVIN_STATUS_CONTEXT,
    REQUIRED_CHECKS,
    Check,
    DevinStatus,
    DevinVerdict,
    Removal,
    Signals,
    SignalsUnavailable,
    State,
    Thread,
    Verdict,
    classify,
    collect,
    hook_context,
    main,
    parse_signals,
    pr_target,
    pushed_at_of,
    render,
    unpushed_commits,
    watch,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / "fixtures" / "pr_next_step"
DEVIN = "devin-ai-integration"
DEVIN_BOT = "devin-ai-integration[bot]"
AUTHOR = "an-author"
TEAMMATE = "a-teammate"
PUSHED = datetime(2026, 10, 7, 12, 0, tzinfo=UTC)


def _at(minutes: float) -> datetime:
    return PUSHED + timedelta(minutes=minutes)


def _green(minutes: float = 20) -> tuple[Check, ...]:
    return tuple(Check(name, "SUCCESS", _at(1), _at(minutes)) for name in REQUIRED_CHECKS)


def _devin_thread(
    resolver: str | None = DEVIN_BOT, *, resolved: bool = True, last_by: str = DEVIN, last_minutes: float = 1
) -> Thread:
    return Thread(
        resolved=resolved,
        resolver=resolver if resolved else None,
        opened_by=DEVIN,
        last_by=last_by,
        last_at=_at(last_minutes),
    )


def _ready(**changes: object) -> Signals:
    base = Signals(
        number=1,
        state="OPEN",
        is_draft=False,
        author=AUTHOR,
        head_sha="f" * 40,
        pushed_at=PUSHED,
        mergeable="MERGEABLE",
        review_decision="APPROVED",
        auto_merge_since=None,
        queued_since=None,
        last_removal=None,
        checks=_green(),
        devin_status=DevinStatus("SUCCESS", "Completed analysis in 2m 16s", _at(3)),
        threads=(),
        bridge_last_success_at=_at(25),
    )
    return dataclasses.replace(base, **changes)


def _decide(signals: Signals, minutes: float = 30):
    return classify(signals, now=_at(minutes))


def test_pr_3526_author_resolved_threads_with_a_reply_count():
    signals = _ready(
        devin_status=DevinStatus("SUCCESS", "Completed analysis in 2s", _at(0.1)),
        threads=tuple(_devin_thread(AUTHOR, last_by=AUTHOR) for _ in range(4)),
    )
    assert _decide(signals).state == State.AUTO_MERGE_OFF


def test_a_thread_the_author_resolved_without_a_reply_asks_for_the_reason():
    signals = _ready(threads=(_devin_thread(AUTHOR), _devin_thread(AUTHOR, last_by=AUTHOR)))
    decision = _decide(signals)
    assert (decision.state, decision.verdict) == (State.DEVIN_THREAD_RESOLVED_SILENTLY, Verdict.ACT)
    assert decision.step.startswith("1 Devin thread(s)")


def test_pr_3526_a_two_second_analysis_is_done_not_something_to_wait_for():
    signals = _ready(devin_status=DevinStatus("SUCCESS", "Completed analysis in 2s", _at(0.1)))
    decision = _decide(signals)
    assert (decision.state, decision.verdict) == (State.AUTO_MERGE_OFF, Verdict.ACT)
    assert "gh pr merge 1 --merge --auto" in decision.step


def test_pr_3626_devin_resolved_every_thread_without_a_new_review_so_wait_for_the_bridge_not_a_review():
    signals = _ready(
        review_decision="REVIEW_REQUIRED",
        auto_merge_since=_at(4),
        devin_status=DevinStatus("SUCCESS", "Completed analysis in 7m 9s", _at(7)),
        threads=tuple(_devin_thread(DEVIN_BOT) for _ in range(7)),
        bridge_last_success_at=_at(10),
    )
    decision = _decide(signals, minutes=12)
    assert (decision.state, decision.verdict) == (State.AWAITING_APPROVAL, Verdict.WAIT)
    assert decision.wait_until == _at(37)


def test_pr_3626_once_the_bridge_approved_arm_auto_merge():
    signals = _ready(threads=tuple(_devin_thread(DEVIN_BOT) for _ in range(7)))
    assert _decide(signals).state == State.AUTO_MERGE_OFF


def test_pr_3643_red_ci_on_own_head_is_act_even_when_approved_and_armed():
    raw = json.loads((FIXTURES / "pr_3643_graphql.json").read_text())
    signals = parse_signals(
        raw,
        pushed_at=datetime(2026, 10, 8, 10, 46, 51, tzinfo=UTC),
        bridge_last_success_at=datetime(2026, 10, 8, 10, 50, tzinfo=UTC),
    )
    assert signals.review_decision == "APPROVED"
    assert signals.auto_merge_since is not None
    decision = classify(signals, now=datetime(2026, 10, 8, 11, 5, tzinfo=UTC))
    assert (decision.state, decision.verdict) == (State.CI_FAILED, Verdict.ACT)
    assert "test-shard (4)" in decision.step


def test_issue_3619_a_rebuttal_devin_never_answers_is_resolved_by_its_author():
    signals = _ready(
        review_decision="REVIEW_REQUIRED",
        threads=(
            dataclasses.replace(_devin_thread(resolved=False, last_by=AUTHOR), id="PRRT_a"),
            _devin_thread(DEVIN_BOT),
        ),
    )
    decision = _decide(signals)
    assert (decision.state, decision.verdict) == (State.DEVIN_REPLY_UNRESOLVED, Verdict.ACT)
    assert "PRRT_a" in decision.step
    assert 'threadId:"<id>"' in decision.step


def test_a_thread_resolved_by_a_teammate_counts():
    signals = _ready(threads=(_devin_thread(TEAMMATE, last_by=AUTHOR),))
    assert _decide(signals).state == State.AUTO_MERGE_OFF


def test_a_thread_resolved_by_an_unknown_account_without_a_reply_asks_for_the_reason():
    signals = _ready(threads=(_devin_thread(None),))
    assert _decide(signals).state == State.DEVIN_THREAD_RESOLVED_SILENTLY


def test_a_devin_success_from_before_the_last_push_does_not_count():
    signals = _ready(devin_status=DevinStatus("SUCCESS", "Completed analysis in 2m", _at(-5)))
    decision = _decide(signals, minutes=4)
    assert (decision.state, decision.verdict) == (State.DEVIN_NOT_STARTED, Verdict.WAIT)
    assert _decide(signals, minutes=11).verdict == Verdict.ACT


STATE_CASES = [
    ({"base_ref": "feature-parent", "parent_pr": 7, "auto_merge_since": _at(21)}, 30, State.STACKED_ARMED, Verdict.ACT),
    ({"base_ref": "integration"}, 30, State.BASE_WITHOUT_PARENT, Verdict.ESCALATE),
    ({"base_ref": "feature-parent", "parent_pr": 7, "checks": ()}, 90, State.STACKED, Verdict.WAIT),
    (
        {"base_changed_at": _at(10), "ci_run_at": _at(2), "checks": (Check("test", "FAILURE", _at(2), _at(8)),)},
        30,
        State.RETARGETED_NO_CI,
        Verdict.ACT,
    ),
    (
        {"base_changed_at": _at(10), "ci_run_at": _at(12), "checks": (Check("test", "FAILURE", _at(12), _at(20)),)},
        30,
        State.CI_FAILED,
        Verdict.ACT,
    ),
    (
        {"base_ref": "feature-parent", "threads": (_devin_thread(resolved=False),)},
        30,
        State.DEVIN_FINDINGS_OPEN,
        Verdict.ACT,
    ),
    (
        {"auto_merge_since": _at(4), "checks": (Check("test", "IN_PROGRESS", _at(-20), None),)},
        41,
        State.CI_PENDING,
        Verdict.WAIT,
    ),
    (
        {"auto_merge_since": _at(4), "base_changed_at": _at(100), "ci_run_at": _at(110), "checks": ()},
        130,
        State.CI_PENDING,
        Verdict.WAIT,
    ),
    ({"state": "MERGED"}, 30, State.MERGED, Verdict.DONE),
    ({"state": "CLOSED"}, 30, State.CLOSED, Verdict.DONE),
    ({"is_draft": True}, 30, State.DRAFT, Verdict.ESCALATE),
    ({"is_draft": True, "ship_intent": True}, 30, State.DRAFT_TO_SHIP, Verdict.ACT),
    ({"mergeable": "CONFLICTING"}, 30, State.CONFLICTS, Verdict.ACT),
    ({"checks": (*_green(), Check("lint", "CANCELLED", _at(1), _at(5)))}, 30, State.CI_FAILED, Verdict.ACT),
    ({"last_removal": Removal("failed_checks", _at(40))}, 45, State.QUEUE_EJECTED_CHECKS, Verdict.ACT),
    ({"last_removal": Removal("merge_conflict", _at(40))}, 45, State.QUEUE_EJECTED_CONFLICT, Verdict.ACT),
    ({"last_removal": Removal("manual", _at(40))}, 45, State.QUEUE_EJECTED_MANUAL, Verdict.ESCALATE),
    ({"last_removal": Removal("failed_checks", _at(-1))}, 30, State.AUTO_MERGE_OFF, Verdict.ACT),
    ({"review_decision": "CHANGES_REQUESTED"}, 30, State.CHANGES_REQUESTED, Verdict.ACT),
    ({"devin_status": None}, 5, State.DEVIN_NOT_STARTED, Verdict.WAIT),
    ({"devin_status": None}, 11, State.DEVIN_NOT_STARTED, Verdict.ACT),
    (
        {"devin_status": DevinStatus("PENDING", "Analyzing your changes", _at(0.5))},
        10,
        State.DEVIN_ANALYSING,
        Verdict.WAIT,
    ),
    (
        {"devin_status": DevinStatus("PENDING", "Analyzing your changes", _at(0.5))},
        16,
        State.DEVIN_ANALYSING,
        Verdict.ESCALATE,
    ),
    ({"devin_status": DevinStatus("ERROR", "Review failed", _at(1))}, 30, State.DEVIN_ERRORED, Verdict.ESCALATE),
    (
        {
            "devin_status": DevinStatus("FAILURE", "Review skipped: diff exceeds the size limit", _at(1)),
            "review_decision": "REVIEW_REQUIRED",
        },
        30,
        State.DEVIN_TOO_LARGE,
        Verdict.ACT,
    ),
    (
        {"devin_status": DevinStatus("FAILURE", "Review skipped: diff exceeds the size limit", _at(1))},
        30,
        State.AUTO_MERGE_OFF,
        Verdict.ACT,
    ),
    (
        {
            "devin_status": DevinStatus(
                "SUCCESS", "Full review skipped: trial expired and no credits remaining", _at(1)
            ),
            "review_decision": "REVIEW_REQUIRED",
        },
        30,
        State.DEVIN_SKIPPED,
        Verdict.ESCALATE,
    ),
    ({}, 4, State.DEVIN_SETTLING, Verdict.WAIT),
    ({"threads": (_devin_thread(resolved=False),)}, 30, State.DEVIN_FINDINGS_OPEN, Verdict.ACT),
    (
        {"auto_merge_since": _at(4), "checks": (Check("docker-build", "SUCCESS", _at(1), _at(3)),)},
        30,
        State.CI_PENDING,
        Verdict.WAIT,
    ),
    (
        {"auto_merge_since": _at(4), "checks": (Check("test", "IN_PROGRESS", _at(1), None),)},
        62,
        State.CI_PENDING,
        Verdict.ESCALATE,
    ),
    (
        {
            "auto_merge_since": _at(4),
            "checks": (Check("docker-build", "SUCCESS", _at(1), _at(3)), Check("test", "IN_PROGRESS", _at(65), None)),
        },
        70,
        State.CI_PENDING,
        Verdict.WAIT,
    ),
    ({"devin_status": None, "devin_retry_at": _at(11)}, 15, State.DEVIN_RETRIED, Verdict.WAIT),
    ({"devin_status": None, "devin_retry_at": _at(11)}, 22, State.DEVIN_RETRIED, Verdict.ESCALATE),
    ({"devin_verdict": DevinVerdict("security", "f" * 40, _at(2))}, 30, State.DEVIN_SECURITY_VERDICT, Verdict.ESCALATE),
    ({"devin_verdict": DevinVerdict("issues", "f" * 40, _at(2))}, 30, State.DEVIN_VERDICT_UNTHREADED, Verdict.ESCALATE),
    (
        {"devin_verdict": DevinVerdict("issues", "f" * 40, _at(2)), "approved_at": _at(25)},
        30,
        State.AUTO_MERGE_OFF,
        Verdict.ACT,
    ),
    (
        {
            "devin_verdict": DevinVerdict("security", "f" * 40, _at(2)),
            "approved_at": _at(25),
            "review_decision": "REVIEW_REQUIRED",
        },
        30,
        State.DEVIN_SECURITY_VERDICT,
        Verdict.ESCALATE,
    ),
    (
        {
            "auto_merge_since": _at(4),
            "checks": (Check("test", "IN_PROGRESS", _at(1), None), Check("docker-build", "IN_PROGRESS", _at(59), None)),
        },
        62,
        State.CI_PENDING,
        Verdict.ESCALATE,
    ),
    (
        {
            "auto_merge_since": _at(4),
            "devin_verdict": DevinVerdict("issues", "f" * 40, _at(2)),
            "threads": (dataclasses.replace(_devin_thread(), review_commit="f" * 40),),
            "review_decision": "REVIEW_REQUIRED",
        },
        30,
        State.AWAITING_APPROVAL,
        Verdict.WAIT,
    ),
    (
        {"auto_merge_since": _at(4), "review_decision": "REVIEW_REQUIRED", "bridge_last_success_at": _at(-40)},
        30,
        State.BRIDGE_STALLED,
        Verdict.ESCALATE,
    ),
    ({"auto_merge_since": _at(4), "review_decision": "REVIEW_REQUIRED"}, 30, State.AWAITING_APPROVAL, Verdict.WAIT),
    (
        {"auto_merge_since": _at(4), "review_decision": "REVIEW_REQUIRED", "author_association": "COLLABORATOR"},
        30,
        State.APPROVAL_NEEDS_HUMAN,
        Verdict.ESCALATE,
    ),
    (
        {
            "auto_merge_since": _at(4),
            "review_decision": "REVIEW_REQUIRED",
            "author_type": "Bot",
            "author_association": "CONTRIBUTOR",
        },
        30,
        State.APPROVAL_NEEDS_HUMAN,
        Verdict.ESCALATE,
    ),
    (
        {"auto_merge_since": _at(4), "review_decision": "REVIEW_REQUIRED", "bridge_last_success_at": _at(30)},
        34,
        State.AWAITING_APPROVAL,
        Verdict.ESCALATE,
    ),
    ({}, 30, State.AUTO_MERGE_OFF, Verdict.ACT),
    (
        {"review_decision": "REVIEW_REQUIRED", "checks": (Check("test", "IN_PROGRESS", _at(1), None),)},
        6,
        State.AUTO_MERGE_OFF,
        Verdict.ACT,
    ),
    ({"release_cut": True, "author_type": "Bot"}, 30, State.RELEASE_CUT_TO_QUEUE, Verdict.ESCALATE),
    ({"release_cut": True, "auto_merge_since": _at(21)}, 30, State.RELEASE_CUT_ARMED, Verdict.ACT),
    ({"release_cut": True, "mergeable": "CONFLICTING"}, 30, State.RELEASE_CUT_CONFLICTS, Verdict.ESCALATE),
    ({"release_cut": True, "review_decision": "REVIEW_REQUIRED"}, 30, State.RELEASE_CUT_UNAPPROVED, Verdict.WAIT),
    (
        {"release_cut": True, "review_decision": "REVIEW_REQUIRED"},
        34,
        State.RELEASE_CUT_UNAPPROVED,
        Verdict.ESCALATE,
    ),
    (
        {
            "release_cut": True,
            "review_decision": "REVIEW_REQUIRED",
            "checks": (Check("test", "ACTION_REQUIRED", None, _at(1)),),
            "devin_status": None,
        },
        10,
        State.RELEASE_CUT_UNAPPROVED,
        Verdict.WAIT,
    ),
    (
        {"release_cut": True, "last_removal": Removal("failed_checks", _at(40))},
        45,
        State.RELEASE_CUT_EJECTED,
        Verdict.ESCALATE,
    ),
    (
        {"release_cut": True, "last_removal": Removal("merge_conflict", _at(40))},
        45,
        State.RELEASE_CUT_CONFLICTS,
        Verdict.ESCALATE,
    ),
    ({"auto_merge_since": _at(21), "queued_since": _at(22)}, 30, State.IN_QUEUE, Verdict.WAIT),
    ({"auto_merge_since": _at(21), "queued_since": _at(22)}, 83, State.IN_QUEUE, Verdict.ESCALATE),
    ({"auto_merge_since": _at(21)}, 30, State.AWAITING_QUEUE, Verdict.WAIT),
    ({"auto_merge_since": _at(21)}, 37, State.AWAITING_QUEUE, Verdict.ESCALATE),
    (
        {"threads": (_devin_thread(resolved=False, last_by=AUTHOR, last_minutes=29),)},
        30,
        State.DEVIN_REPLY_UNRESOLVED,
        Verdict.ACT,
    ),
    ({"threads": (_devin_thread(AUTHOR),)}, 30, State.DEVIN_THREAD_RESOLVED_SILENTLY, Verdict.ACT),
]


@pytest.mark.parametrize(("changes", "minutes", "state", "verdict"), STATE_CASES)
def test_state_table(changes, minutes, state, verdict):
    decision = _decide(_ready(**changes), minutes=minutes)
    assert (decision.state, decision.verdict) == (state, verdict)
    assert decision.step


def test_every_reachable_state_has_a_case():
    covered = {state for _, _, state, _ in STATE_CASES}
    assert covered == set(State) - {State.UNRECOGNISED}


def test_a_status_named_devin_review_from_anyone_else_is_ignored():
    raw = json.loads((FIXTURES / "pr_3643_graphql.json").read_text())
    contexts = raw["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"]
    for node in contexts:
        if node.get("context") == DEVIN_STATUS_CONTEXT:
            node["creator"] = {"login": AUTHOR}
    signals = parse_signals(raw, pushed_at=datetime(2026, 10, 8, 10, 46, 51, tzinfo=UTC), bridge_last_success_at=None)
    assert signals.devin_status is None


def test_parse_reads_resolver_and_last_reply_of_each_thread():
    raw = json.loads((FIXTURES / "pr_3643_graphql.json").read_text())
    signals = parse_signals(raw, pushed_at=datetime(2026, 10, 8, 10, 46, 51, tzinfo=UTC), bridge_last_success_at=None)
    resolvers = {t.resolver for t in signals.threads}
    assert DEVIN_BOT in resolvers
    assert signals.author in resolvers
    assert all(t.opened_by == DEVIN for t in signals.threads)


@pytest.mark.parametrize("connection", ["reviewThreads", "labels"])
def test_more_than_one_page_of_threads_or_labels_refuses_to_classify(connection):
    raw = json.loads((FIXTURES / "pr_3643_graphql.json").read_text())
    raw[connection]["pageInfo"]["hasNextPage"] = True
    with pytest.raises(SignalsUnavailable):
        parse_signals(raw, pushed_at=PUSHED, bridge_last_success_at=None)


def test_push_time_comes_from_the_push_or_force_push_that_set_the_head():
    activity = [
        {"activity_type": "push", "after": "b" * 40, "timestamp": "2026-10-08T10:46:51Z"},
        {"activity_type": "force_push", "after": "a" * 40, "timestamp": "2026-10-08T09:12:20Z"},
    ]
    assert pushed_at_of(activity, "a" * 40) == datetime(2026, 10, 8, 9, 12, 20, tzinfo=UTC)
    with pytest.raises(SignalsUnavailable):
        pushed_at_of(activity, "c" * 40)


def test_the_constants_still_match_the_workflows():
    bridge = (REPO_ROOT / ".github/workflows/devin-clean-approves.yml").read_text()
    assert f'.context == "{DEVIN_STATUS_CONTEXT}"' in bridge
    assert f'"{DEVIN_BOT}", "{DEVIN}"' in bridge
    assert f'"$age" -lt {int(DEVIN_SETTLE.total_seconds())}' in bridge
    assert 'cron: "*/10 * * * *"' in bridge
    starter = yaml.safe_load((REPO_ROOT / ".github/workflows/devin-status-approves.yml").read_text())
    assert starter["env"]["DEVIN_SETTLE_SECONDS"] == str(int(DEVIN_SETTLE.total_seconds()))
    assert f"github.event.context == '{DEVIN_STATUS_CONTEXT}'" in starter["jobs"]["start-bridge"]["if"]
    jobs = yaml.safe_load((REPO_ROOT / ".github/workflows/ci.yml").read_text())["jobs"]
    assert all(name in jobs for name in REQUIRED_CHECKS)
    assert yaml.safe_load((REPO_ROOT / ".github/workflows/ci.yml").read_text())["name"] == CI_WORKFLOW


def test_the_skill_documents_every_state():
    skill = (REPO_ROOT / ".claude/skills/pr-next-step/SKILL.md").read_text()
    missing = [state.value for state in State if f"`{state.value}`" not in skill]
    assert not missing


def _fake_gh(monkeypatch, responses):
    calls = []

    def fake(*args):
        calls.append(args)
        return json.dumps(responses[args[1] if args[0] == "api" and args[1] == "graphql" else args[0]])

    monkeypatch.setattr("scripts.dev.pr_next_step._gh", fake)
    return calls


def test_a_merged_pr_whose_branch_is_gone_is_done_without_reading_branch_activity(monkeypatch):
    raw = json.loads((FIXTURES / "pr_3643_graphql.json").read_text())
    raw.update(state="MERGED", closedAt="2026-10-08T12:00:00Z")
    calls = _fake_gh(monkeypatch, {"graphql": {"data": {"repository": {"pullRequest": raw}}}})
    decision = classify(collect("o/r", 3643), now=datetime(2026, 10, 8, 13, 0, tzinfo=UTC))
    assert (decision.state, decision.verdict) == (State.MERGED, Verdict.DONE)
    assert len(calls) == 1


def test_an_unknown_pr_number_is_signals_unavailable(monkeypatch):
    _fake_gh(monkeypatch, {"graphql": {"data": {"repository": {"pullRequest": None}}}})
    with pytest.raises(SignalsUnavailable):
        collect("o/r", 99999)


def test_parse_reads_the_latest_devin_verdict_and_the_approval_after_it():
    raw = json.loads((FIXTURES / "pr_3643_graphql.json").read_text())
    signals = parse_signals(raw, pushed_at=datetime(2026, 10, 8, 10, 46, 51, tzinfo=UTC), bridge_last_success_at=None)
    assert signals.devin_verdict is not None and signals.devin_verdict.kind == "issues"
    assert signals.approved_at is not None and signals.approved_at > signals.devin_verdict.at
    assert signals.unanswered_devin_verdict is None


def test_parse_reads_who_the_bridge_would_approve():
    raw = json.loads((FIXTURES / "pr_3643_graphql.json").read_text())
    pushed = datetime(2026, 10, 8, 10, 46, 51, tzinfo=UTC)
    assert not parse_signals(raw, pushed_at=pushed, bridge_last_success_at=None).bridge_skips_author
    raw.update(author={"login": "dependabot", "__typename": "Bot"}, authorAssociation="CONTRIBUTOR")
    assert parse_signals(raw, pushed_at=pushed, bridge_last_success_at=None).bridge_skips_author


def test_an_unapproved_release_cut_waits_for_its_own_approver_not_the_bridge():
    decision = _decide(_ready(release_cut=True, author_type="Bot", review_decision="REVIEW_REQUIRED"))
    assert (decision.state, decision.verdict) == (State.RELEASE_CUT_UNAPPROVED, Verdict.WAIT)
    assert "release-cut-approve.yml" in decision.step


@pytest.mark.parametrize(
    ("changes", "minutes", "author_can_clear"),
    [
        ({"auto_merge_since": _at(21), "queued_since": _at(22)}, 83, False),
        ({"devin_status": None}, 30, True),
    ],
)
def test_an_overdue_escalation_is_for_a_person_and_an_overdue_act_stays_with_the_author(
    changes, minutes, author_can_clear
):
    decision = _decide(_ready(**changes), minutes=minutes)
    assert decision.author_can_clear is author_can_clear


def test_a_release_cut_is_never_told_to_arm_auto_merge():
    decision = _decide(_ready(release_cut=True, author_type="Bot"))
    assert "--auto" not in decision.step
    assert f"gh pr merge {decision.pr} --merge" in decision.step


def test_parse_reads_the_release_cut_label():
    raw = json.loads((FIXTURES / "pr_3643_graphql.json").read_text())
    raw["labels"]["nodes"] = [{"name": "release-cut"}]
    assert parse_signals(
        raw, pushed_at=datetime(2026, 10, 8, 10, 46, 51, tzinfo=UTC), bridge_last_success_at=None
    ).release_cut


def test_an_approved_pr_by_an_outside_collaborator_goes_on_to_the_queue():
    decision = _decide(_ready(author_association="COLLABORATOR"))
    assert decision.state == State.AUTO_MERGE_OFF


def test_a_merged_pr_with_more_than_a_page_of_threads_is_still_done(monkeypatch):
    raw = json.loads((FIXTURES / "pr_3643_graphql.json").read_text())
    raw.update(state="MERGED", closedAt="2026-10-08T12:00:00Z")
    raw["reviewThreads"]["pageInfo"]["hasNextPage"] = True
    _fake_gh(monkeypatch, {"graphql": {"data": {"repository": {"pullRequest": raw}}}})
    assert classify(collect("o/r", 3643), now=datetime(2026, 10, 8, 13, 0, tzinfo=UTC)).state == State.MERGED


def test_a_retry_hidden_behind_a_full_page_of_newer_comments_refuses_to_classify():
    raw = json.loads((FIXTURES / "pr_3643_graphql.json").read_text())
    raw["comments"] = {
        "pageInfo": {"hasPreviousPage": True},
        "nodes": [{"body": "a comment", "createdAt": "2026-10-08T11:00:00Z"}],
    }
    with pytest.raises(SignalsUnavailable):
        parse_signals(raw, pushed_at=datetime(2026, 10, 8, 10, 46, 51, tzinfo=UTC), bridge_last_success_at=None)


def test_a_stacked_pr_names_its_parent_and_never_says_arm():
    decision = _decide(_ready(base_ref="feature-parent", parent_pr=7))
    assert "PR #7" in decision.step
    assert "gh pr merge" not in decision.step


def test_unpushed_commits_are_a_note_not_a_verdict(tmp_path, monkeypatch):
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q", "-b", "topic")
    git("-c", "user.email=a@example.com", "-c", "user.name=a", "commit", "-q", "--allow-empty", "-m", "pushed")
    pushed = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=tmp_path, capture_output=True, text=True, check=True
    ).stdout.strip()
    git("-c", "user.email=a@example.com", "-c", "user.name=a", "commit", "-q", "--allow-empty", "-m", "local")
    monkeypatch.chdir(tmp_path)
    assert unpushed_commits("topic", pushed) == 1
    assert unpushed_commits("other-branch", pushed) == 0
    decision = _decide(_ready(head_sha=pushed))
    assert "not pushed" in render(decision, as_json=False, unpushed=1)
    assert decision.verdict == Verdict.ACT


@pytest.mark.parametrize(
    ("changes", "state"),
    [
        ({"checks": (Check("test", "FAILURE", _at(1), _at(9)),)}, State.CI_FAILED),
        ({"mergeable": "CONFLICTING"}, State.CONFLICTS),
        ({"review_decision": "CHANGES_REQUESTED"}, State.CHANGES_REQUESTED),
        ({"checks": (Check("test", "IN_PROGRESS", _at(1), None),)}, State.DRAFT_TO_SHIP),
        ({}, State.DRAFT_TO_SHIP),
    ],
)
def test_a_draft_to_ship_is_repaired_before_it_is_marked_ready(changes, state):
    base = {"is_draft": True, "ship_intent": True, "devin_status": None, "review_decision": "REVIEW_REQUIRED"}
    signals = _ready(**{**base, **changes})
    assert _decide(signals).state == state


def test_a_red_draft_without_ship_intent_still_gets_its_repair_action():
    signals = _ready(is_draft=True, devin_status=None, checks=(Check("test", "FAILURE", _at(1), _at(9)),))
    assert _decide(signals).state == State.CI_FAILED


@pytest.mark.parametrize("reason", ["failed_checks", "merge_conflict", "manual"])
def test_a_pr_put_back_in_draft_after_a_queue_ejection_is_a_draft(reason):
    signals = _ready(is_draft=True, devin_status=None, last_removal=Removal(reason, _at(25)))
    assert _decide(signals).state == State.DRAFT


@pytest.mark.parametrize(
    ("reason", "state"), [("failed_checks", State.QUEUE_EJECTED_CHECKS), ("manual", State.QUEUE_EJECTED_MANUAL)]
)
def test_the_ejection_reason_is_read_as_github_reports_it(reason, state):
    raw = json.loads((FIXTURES / "pr_3643_graphql.json").read_text())
    raw["timelineItems"] = {"nodes": [{"createdAt": "2026-10-08T11:00:00Z", "reason": reason}]}
    raw["autoMergeRequest"] = None
    raw["mergeQueueEntry"] = None
    for check in raw["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"]:
        if check.get("conclusion") == "FAILURE":
            check["conclusion"] = "SUCCESS"
    signals = parse_signals(
        raw,
        pushed_at=datetime(2026, 10, 8, 10, 46, 51, tzinfo=UTC),
        bridge_last_success_at=datetime(2026, 10, 8, 10, 50, tzinfo=UTC),
    )
    assert signals.last_removal is not None and signals.last_removal.reason == reason
    assert signals.ejection == reason
    assert classify(signals, now=datetime(2026, 10, 8, 11, 5, tzinfo=UTC)).state == state


class _Clock:
    def __init__(self) -> None:
        self.now = _at(30)
        self.slept: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += timedelta(seconds=seconds)


def test_watch_returns_once_the_verdict_is_no_longer_wait():
    clock = _Clock()
    waiting = _ready(review_decision="REVIEW_REQUIRED", auto_merge_since=_at(4))
    states = iter([waiting, waiting, _ready()])
    decision, _, gave_up = watch(lambda: next(states), clock=lambda: clock.now, sleep=clock.sleep)
    assert not gave_up
    assert (decision.state, decision.verdict) == (State.AUTO_MERGE_OFF, Verdict.ACT)
    assert clock.slept == [60.0, 60.0]


def test_watch_returns_when_a_wait_moves_into_the_merge_queue():
    clock = _Clock()
    armed = _ready(auto_merge_since=_at(25))
    states = iter([armed, armed, dataclasses.replace(armed, queued_since=_at(31))])
    decision, _, gave_up = watch(lambda: next(states), clock=lambda: clock.now, sleep=clock.sleep)
    assert not gave_up
    assert (decision.state, decision.verdict) == (State.IN_QUEUE, Verdict.WAIT)
    assert clock.slept == [60.0, 60.0]


def test_watch_outlasts_its_limit_until_the_queue_deadline_escalates():
    clock = _Clock()
    queued = _ready(auto_merge_since=_at(25), queued_since=_at(30))
    decision, _, gave_up = watch(lambda: queued, clock=lambda: clock.now, sleep=clock.sleep)
    assert not gave_up
    assert (decision.state, decision.verdict) == (State.IN_QUEUE, Verdict.ESCALATE)
    assert clock.now == _at(91)


def test_a_queued_pr_reports_its_queue_position():
    raw = json.loads((FIXTURES / "pr_3643_graphql.json").read_text())
    raw["mergeQueueEntry"] = {
        "enqueuedAt": "2026-10-08T11:00:00Z",
        "position": 6,
        "state": "AWAITING_CHECKS",
        "mergeQueue": {"entries": {"totalCount": 19}},
    }
    signals = parse_signals(raw, pushed_at=datetime(2026, 10, 8, 10, 46, 51, tzinfo=UTC), bridge_last_success_at=None)
    decision = classify(signals, now=datetime(2026, 10, 8, 11, 5, tzinfo=UTC))
    assert decision.as_dict()["queue"] == {"position": 6, "length": 19, "state": "AWAITING_CHECKS"}


@pytest.mark.parametrize("change", [{"queue_position": 7}, {"queue_entry_state": "UNMERGEABLE"}])
def test_watch_in_the_queue_wakes_on_a_setback_but_not_on_moving_forward(change):
    clock = _Clock()
    queued = _ready(auto_merge_since=_at(25), queued_since=_at(29), queue_entry_state="AWAITING_CHECKS")
    positions = [dataclasses.replace(queued, queue_position=n) for n in (6, 5, 4)]
    states = iter([*positions, dataclasses.replace(positions[-1], **change)])
    decision, signals, gave_up = watch(lambda: next(states), clock=lambda: clock.now, sleep=clock.sleep)
    assert not gave_up and decision.state == State.IN_QUEUE
    assert signals == dataclasses.replace(positions[-1], **change)


def test_watch_started_after_the_queue_escalation_keeps_waiting_for_the_queue():
    clock = _Clock()
    overdue = _ready(auto_merge_since=_at(-45), queued_since=_at(-40), queue_entry_state="AWAITING_CHECKS")
    states = iter([dataclasses.replace(overdue, queue_position=n) for n in (3, 3, 2, 1)])
    decision, _, gave_up = watch(lambda: next(states), clock=lambda: clock.now, sleep=clock.sleep)
    assert not gave_up
    assert decision.queue is not None
    assert (decision.verdict, decision.queue.position) == (Verdict.ESCALATE, 1)
    assert len(clock.slept) == 3

    still = dataclasses.replace(overdue, queue_position=3)
    decision, _, gave_up = watch(lambda: still, clock=lambda: clock.now, sleep=clock.sleep)
    assert not gave_up and decision.verdict == Verdict.ESCALATE


def test_watch_gives_up_after_its_limit_on_a_wait_without_a_deadline():
    clock = _Clock()
    stacked = _ready(base_ref="feature-parent", parent_pr=7)
    decision, _, gave_up = watch(lambda: stacked, clock=lambda: clock.now, sleep=clock.sleep)
    assert gave_up
    assert (decision.state, decision.verdict) == (State.STACKED, Verdict.WAIT)
    assert len(clock.slept) == 60


def test_watch_rides_out_a_transient_failure_but_not_a_persistent_one():
    clock = _Clock()
    calls = iter([SignalsUnavailable("blip"), _ready()])

    def flaky() -> Signals:
        item = next(calls)
        if isinstance(item, Exception):
            raise item
        return item

    assert watch(flaky, clock=lambda: clock.now, sleep=clock.sleep)[0].state == State.AUTO_MERGE_OFF

    def broken() -> Signals:
        raise SignalsUnavailable("down")

    with pytest.raises(SignalsUnavailable):
        watch(broken, clock=lambda: clock.now, sleep=clock.sleep)


@pytest.mark.parametrize("command", ["git status", "git log --oneline", "echo gh pr view 12", "pytest"])
def test_the_hook_ignores_commands_that_do_not_move_a_pr(command):
    assert hook_context({"tool_input": {"command": command}}, branch_pr=lambda cwd, head=None: 1, decide=str) is None


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("gh pr merge 3796 --merge --auto", 3796),
        ("gh pr ready #42", 42),
        ("git push -u origin HEAD", 7),
        ("git commit -m x && git push", 7),
        ("gh pr create --fill", 7),
    ],
)
def test_the_hook_reads_the_named_pr_or_the_branch_pr(command, expected):
    asked = []
    context = hook_context(
        {"tool_input": {"command": command}, "cwd": "/w"},
        branch_pr=lambda cwd, head=None: asked.append(cwd) or 7,
        decide=lambda n: f"WAIT [ci-pending] PR #{n}",
    )
    assert context is not None and context.endswith(f"PR #{expected}")
    assert asked == ([] if expected != 7 else ["/w"])


def test_the_hook_says_nothing_on_a_branch_without_a_pr():
    assert (
        hook_context({"tool_input": {"command": "git push"}}, branch_pr=lambda cwd, head=None: None, decide=str) is None
    )


def test_the_hook_retries_a_push_github_has_not_recorded_yet():
    attempts = []

    def decide(number: int) -> str:
        attempts.append(number)
        if len(attempts) < 3:
            raise SignalsUnavailable("no push of abc in the branch activity")
        return "WAIT [devin-not-started]"

    slept: list[float] = []
    context = hook_context(
        {"tool_input": {"command": "git push"}}, branch_pr=lambda cwd, head=None: 5, decide=decide, sleep=slept.append
    )
    assert context is not None and context.endswith("WAIT [devin-not-started]")
    assert len(slept) == 2


def test_the_hook_falls_back_to_a_reminder_when_github_never_answers():
    def decide(number: int) -> str:
        raise SignalsUnavailable("down")

    context = hook_context(
        {"tool_input": {"command": "git push"}}, branch_pr=lambda cwd, head=None: 5, decide=decide, sleep=lambda s: None
    )
    assert context is not None and "python3 scripts/dev/pr_next_step.py 5" in context


def test_the_hook_is_wired_into_claude_code_and_codex():
    claude = json.loads((REPO_ROOT / ".claude" / "settings.json").read_text())["hooks"]["PostToolUse"]
    commands = [h["command"] for entry in claude if entry.get("matcher") == "Bash" for h in entry["hooks"]]
    assert any('scripts/dev/pr_next_step.py" --hook' in c for c in commands)
    codex = json.loads((REPO_ROOT / ".codex" / "hooks.json").read_text())["hooks"]["PostToolUse"]
    assert "Bash" in codex[0]["matcher"].split("|")


def test_after_a_push_the_hook_waits_until_github_shows_the_pushed_head(monkeypatch):
    heads = iter(["a" * 40, "a" * 40, "b" * 40])
    monkeypatch.setattr("scripts.dev.pr_next_step._repo", lambda cwd=None: "o/r")
    monkeypatch.setattr("scripts.dev.pr_next_step._local_head", lambda cwd, head=None: "b" * 40)
    monkeypatch.setattr("scripts.dev.pr_next_step.unpushed_commits", lambda ref, sha: 0)
    monkeypatch.setattr("scripts.dev.pr_next_step.collect", lambda repo, n: _ready(head_sha=next(heads)))
    slept: list[float] = []
    context = hook_context(
        {"tool_input": {"command": "git push --force-with-lease"}},
        branch_pr=lambda cwd, head=None: 1,
        sleep=slept.append,
    )
    assert context is not None and f"at {'b' * 9}" in context
    assert len(slept) == 2


@pytest.mark.parametrize(
    ("command", "warned"),
    [
        ("gh pr create --fill", True),
        ("gh pr create --title t --body b && git status", True),
        ("gh pr create --draft --fill", False),
        ("gh pr create -d --fill", False),
        ("gh pr create --fill --draft", False),
        ("git push", False),
    ],
)
def test_the_hook_warns_when_a_pr_was_opened_ready(command, warned):
    context = hook_context(
        {"tool_input": {"command": command}}, branch_pr=lambda cwd, head=None: 9, decide=lambda n: "ok"
    )
    assert context is not None
    assert ("gh pr ready 9 --undo" in context) is warned


@pytest.mark.parametrize(
    ("command", "target"),
    [
        ("gh pr merge 3796 --merge --auto", (3796, None)),
        ("gh pr merge --merge --auto 42", (42, None)),
        ("gh pr ready --undo #42", (42, None)),
        ("gh pr merge https://github.com/o/r/pull/77 --auto", (77, None)),
        ("git add -A && gh pr ready 5 && echo done", (5, None)),
        ("gh pr create --head feature-b --fill", (None, "feature-b")),
        ("gh pr create -H feature-c --draft", (None, "feature-c")),
        ("gh pr create --head=feature-d", (None, "feature-d")),
        ("gh pr create --fill", (None, None)),
        ("git push origin HEAD", (None, None)),
        ("gh pr merge --merge --auto", (None, None)),
        ("gh pr merge --body 'Follow-up to https://github.com/o/r/pull/123' 42 --auto", (42, None)),
        ("gh pr merge --subject 7 --body-file notes.md 42", (42, None)),
        ("gh pr merge --subject=7 42", (42, None)),
        ("gh pr merge -R o/r 42", (42, None)),
        ("gh pr ready my-branch", (None, "my-branch")),
        ("gh pr create --head feature-b --fill && gh pr ready 42", (42, None)),
        ("gh pr ready 42 && gh pr create --head feature-b", (None, "feature-b")),
        ("gh pr merge --auto >merge.log", (None, None)),
        ("gh pr merge --auto > merge.log 2>&1", (None, None)),
        ("gh pr merge --auto 2>err.log 42", (42, None)),
        ("gh pr ready &> out.log", (None, None)),
    ],
)
def test_the_hook_reads_the_pr_a_command_names(command, target):
    assert pr_target(command) == target


def test_the_hook_looks_up_the_created_head_not_the_checkout():
    asked = []
    hook_context(
        {"tool_input": {"command": "gh pr create --head feature-b --fill"}, "cwd": "/w"},
        branch_pr=lambda cwd, head=None: asked.append(head) or 3,
        decide=str,
    )
    assert asked == ["feature-b"]


def test_a_watch_that_gives_up_says_so_instead_of_suggesting_another(monkeypatch, capsys):
    stacked = _ready(base_ref="feature-parent", parent_pr=7)
    monkeypatch.setattr("scripts.dev.pr_next_step._repo", lambda cwd=None: "o/r")
    monkeypatch.setattr("scripts.dev.pr_next_step.collect", lambda repo, n: stacked)
    monkeypatch.setattr("scripts.dev.pr_next_step.unpushed_commits", lambda ref, sha: 0)
    monkeypatch.setattr(
        "scripts.dev.pr_next_step.watch",
        lambda read: (classify(read(), now=_at(30)), stacked, True),
    )
    assert main(["1", "--watch"]) == 0
    out = capsys.readouterr().out
    assert "--watch stopped" in out and "Do not start another watch" in out
    assert "To wait, run" not in out


def test_watch_json_says_when_it_gave_up(monkeypatch, capsys):
    stacked = _ready(base_ref="feature-parent", parent_pr=7)
    monkeypatch.setattr("scripts.dev.pr_next_step._repo", lambda cwd=None: "o/r")
    monkeypatch.setattr("scripts.dev.pr_next_step.collect", lambda repo, n: stacked)
    monkeypatch.setattr("scripts.dev.pr_next_step.unpushed_commits", lambda ref, sha: 0)
    monkeypatch.setattr("scripts.dev.pr_next_step.watch", lambda read: (classify(read(), now=_at(30)), stacked, True))
    assert main(["1", "--watch", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["verdict"] == "WAIT" and out["watch_gave_up"] is True


@pytest.mark.parametrize(
    "changes",
    [
        {"threads": (_devin_thread(resolved=False),)},
        {"checks": (*_green(), Check("lint", "FAILURE", _at(1), _at(5)))},
        {"mergeable": "CONFLICTING"},
        {"review_decision": "CHANGES_REQUESTED"},
    ],
)
def test_a_fix_on_an_armed_pr_starts_by_disarming_auto_merge(changes):
    armed = _decide(_ready(auto_merge_since=_at(21), **changes))
    assert armed.verdict == Verdict.ACT
    assert armed.step.startswith(
        "Auto-merge is armed. Before you change anything, disarm it: gh pr merge 1 --disable-auto"
    )
    assert "--disable-auto" not in _decide(_ready(**changes)).step
