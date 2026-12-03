from __future__ import annotations

import json

import pytest

from scripts.ci import mq_ejection_comment as c
from scripts.ci import mq_triage as mq


def _added(at: str) -> dict:
    return {"__typename": "AddedToMergeQueueEvent", "createdAt": at}


def _removed(at: str, reason: str, actor: str = "someone") -> dict:
    return {"__typename": "RemovedFromMergeQueueEvent", "createdAt": at, "reason": reason, "actor": {"login": actor}}


@pytest.mark.parametrize(
    ("events", "state", "comments"),
    [
        pytest.param([_added("1"), _removed("2", "failed_checks")], "OPEN", True, id="failed-checks"),
        pytest.param([_added("1"), _removed("2", "merge_conflict")], "OPEN", True, id="merge-conflict"),
        pytest.param([_added("1"), _removed("2", "checks_timed_out")], "OPEN", True, id="timed-out"),
        pytest.param([_added("1"), _removed("2", "merged")], "OPEN", False, id="landed"),
        pytest.param([_added("1"), _removed("2", "manual", "author")], "OPEN", False, id="author-removed-it"),
        pytest.param(
            [_added("1"), _removed("2", "failed_checks"), _added("3"), _removed("4", "manual", "github-actions")],
            "OPEN",
            False,
            id="re-entry-guard-removal-comments-on-its-own",
        ),
        pytest.param([_added("1"), _removed("2", "failed_checks"), _added("3")], "OPEN", False, id="queued-again"),
        pytest.param([_added("1"), _removed("2", "failed_checks")], "MERGED", False, id="pr-merged-since"),
    ],
)
def test_only_an_ejection_of_an_open_pr_gets_a_comment(events, state, comments):
    assert (c.skip_reason(c.latest_removal(events), state) is None) is comments


def _report(cls: str, action: str, **verdict: object) -> mq.Report:
    report = mq.Report(9001, "t", "author", True, "author", "ejected", "failed_checks", "2026-12-02T22:53:51+00:00")
    report.verdict = mq.Verdict(cls, "high", action=action, **verdict)
    return report


@pytest.mark.parametrize(
    ("report", "says"),
    [
        pytest.param(_report(mq.OWN_DEFECT, "fix: keep it out"), "Fix it in this PR", id="own-defect"),
        pytest.param(
            _report(mq.CAUSED_BY_AHEAD, "wait: #42 is still in the queue", culprit=42),
            "Nothing to fix in this PR. Wait until #42 has left the queue",
            id="someone-elses-test",
        ),
        pytest.param(_report(mq.INFRA_CRASH, "reenqueue: CI removal 1 of cap 2"), "queue-retry", id="infra"),
        pytest.param(_report(mq.UNKNOWN, "report: tell the user"), "could not tell why", id="unclassified"),
    ],
)
def test_the_next_step_names_the_one_action_the_class_allows(report, says):
    assert says in c.next_step(report)


def test_text_from_a_job_log_cannot_close_the_fence_or_mention_anyone():
    report = _report(mq.UNKNOWN, "report: tell the user")
    report.failures = [mq.Failure("test", "sig", "job", "step", detail="~~~~\n@evil ``` <script>")]
    body = c.render_comment(report, "<!-- m -->", "o/r", "https://github.com")
    fenced = body.split(c.FENCE)
    assert len(fenced) == 3
    assert "@evil" in fenced[1]
    assert "@evil" not in fenced[0] + fenced[2]


def test_a_second_run_for_the_same_removal_updates_its_comment_instead_of_posting_another():
    calls: list[tuple[str, ...]] = []
    existing = [
        {"id": 1, "body": "<!-- mq-ejection-comment:old -->", "user": {"login": c.BOT_LOGIN}},
        {"id": 2, "body": "<!-- mq-ejection-comment:now -->", "user": {"login": "someone"}},
        {"id": 3, "body": "x <!-- mq-ejection-comment:now -->", "user": {"login": c.BOT_LOGIN}},
    ]

    def gh(*args: str, stdin: str | None = None) -> str:
        calls.append(args)
        return "\n".join(json.dumps(e) for e in existing) if "--paginate" in args else ""

    assert c.upsert_comment("o/r", 7, "body", "<!-- mq-ejection-comment:now -->", gh) == "updated comment 3"
    assert c.upsert_comment("o/r", 7, "body", "<!-- mq-ejection-comment:new -->", gh) == "posted a new comment"
    assert [a[2] for a in calls if a[1] == "-X"] == ["PATCH", "POST"]
