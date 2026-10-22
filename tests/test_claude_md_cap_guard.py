from __future__ import annotations

import pytest

from scripts.ci.claude_md_cap_guard import cap_raises, decide, human_approver, still_queued_at

HEAD = "a" * 40
BASE_SOURCE = "MAX_LINES = 220\nMAX_BYTES = 20_000\n\n\ndef test_cap(size):\n    assert size <= MAX_BYTES\n"
TAIL = "\n\ndef test_cap(size):\n    assert size <= MAX_BYTES\n"


def _review(login: str, state: str, commit: str = HEAD, kind: str = "User") -> dict:
    return {"user": {"login": login, "type": kind}, "state": state, "commit_id": commit}


@pytest.mark.parametrize(
    ("head_source", "reviews", "action"),
    [
        pytest.param("MAX_LINES = 220\nMAX_BYTES = 21_000\n" + TAIL, [], "dequeue", id="raise-unapproved"),
        pytest.param(
            "MAX_LINES = 220\nMAX_BYTES = 21_000\n" + TAIL,
            [_review("github-actions[bot]", "APPROVED", kind="Bot")],
            "dequeue",
            id="raise-approved-by-bot-only",
        ),
        pytest.param(
            "MAX_LINES = 220\nMAX_BYTES = 21_000\n" + TAIL,
            [_review("someone", "APPROVED", commit="b" * 40)],
            "dequeue",
            id="raise-approved-on-an-older-head",
        ),
        pytest.param(
            "MAX_LINES = 220\nMAX_BYTES = 21_000\n" + TAIL,
            [_review("someone", "APPROVED"), _review("someone", "DISMISSED")],
            "dequeue",
            id="raise-approval-dismissed",
        ),
        pytest.param(
            "MAX_LINES: int = 300\nMAX_BYTES = 20_000\n" + TAIL, [], "dequeue", id="constant-hidden-behind-annotation"
        ),
        pytest.param(None, [], "dequeue", id="cap-file-deleted"),
        pytest.param(
            "MAX_LINES = 400\nMAX_BYTES = 20_000\n" + TAIL,
            [_review("someone", "APPROVED")],
            "allow",
            id="raise-approved-by-a-person",
        ),
        pytest.param("MAX_LINES = 200\nMAX_BYTES = 19_000\n" + TAIL, [], "allow", id="cap-lowered"),
        pytest.param(BASE_SOURCE, [], "allow", id="cap-unchanged"),
        pytest.param(BASE_SOURCE + "MAX_BYTES += 10_000\n", [], "dequeue", id="cap-reassigned-later"),
        pytest.param(
            BASE_SOURCE.replace("size <= MAX_BYTES", "size <= MAX_BYTES * 2"), [], "dequeue", id="assertion-weakened"
        ),
    ],
)
def test_a_cap_raise_reaches_main_only_with_a_persons_approval_on_the_head(head_source, reviews, action):
    raises = cap_raises(BASE_SOURCE, head_source)
    assert decide(raises, human_approver(reviews, HEAD) if raises else None).action == action


@pytest.mark.parametrize(
    ("current", "queued"),
    [
        pytest.param({"headRefOid": HEAD, "mergeQueueEntry": {"state": "QUEUED"}}, True, id="same-head-still-queued"),
        pytest.param({"headRefOid": "b" * 40, "mergeQueueEntry": {"state": "QUEUED"}}, False, id="pushed-and-requeued"),
        pytest.param({"headRefOid": HEAD, "mergeQueueEntry": None}, False, id="already-left-the-queue"),
    ],
)
def test_a_late_guard_run_never_dequeues_a_newer_entry(current, queued):
    assert still_queued_at(current, HEAD) is queued
