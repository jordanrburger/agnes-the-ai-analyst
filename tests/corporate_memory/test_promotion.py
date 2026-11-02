from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from src.corporate_memory.promotion import draft_statement, settle_link

NOW = datetime(2026, 10, 21, 12, tzinfo=UTC)


def _signal(**fields):
    return {"withdrawn_at": None, "consumed_at": None, "attempts": 0, "claimed_until": None, **fields}


def _holder(status, *, action="create", target_kind="memory", target_id=None, created=None, policy=None, at=NOW):
    return {
        "id": f"p-{status}-{action}",
        "status": status,
        "action": action,
        "target_kind": target_kind,
        "target_id": target_id,
        "created_item_id": created,
        "policy_decision": policy,
        "decided_at": at,
    }


@pytest.mark.parametrize(
    ("signal", "holders", "expected"),
    [
        (_signal(), [_holder("verified")], None),
        (_signal(), [_holder("applied", created="mi_new")], ("applied", "memory", "create", "mi_new")),
        (
            _signal(),
            [_holder("applied", action="update", target_kind="semantic_model", target_id="metric:revenue")],
            ("applied", "semantic_model", "update", "metric:revenue"),
        ),
        (_signal(), [_holder("rejected")], ("not_applied", None, None, None)),
        (_signal(), [_holder("rejected", policy="retargeted")], None),
        (_signal(), [_holder("rejected", policy="retargeted"), _holder("verified")], None),
        (_signal(consumed_at=NOW), [], ("not_applied", None, None, None)),
        (_signal(attempts=3), [], ("not_applied", None, None, None)),
        (_signal(attempts=3, claimed_until=timedelta(days=1)), [], None),
        (_signal(attempts=1), [], None),
        (None, [], ("withdrawn", None, None, None)),
        (_signal(withdrawn_at=NOW), [_holder("verified")], ("withdrawn", None, None, None)),
    ],
    ids=[
        "open",
        "applied-create",
        "applied-semantic",
        "rejected",
        "retargeted-alone",
        "retargeted-then-open",
        "consumed-without-proposal",
        "given-up",
        "still-claimed",
        "waiting",
        "signal-deleted",
        "signal-withdrawn",
    ],
)
def test_a_link_settles_by_what_last_held_its_signal(signal, holders, expected):
    if signal is not None and isinstance(signal["claimed_until"], timedelta):
        signal = {**signal, "claimed_until": datetime.now(UTC) + signal["claimed_until"]}
    outcome = settle_link(signal, holders, max_attempts=3)
    got = None if outcome is None else (outcome.status, outcome.target_kind, outcome.target_action, outcome.target_ref)
    assert got == expected


class _Scripted:
    def __init__(self, reply):
        self.reply = reply

    def extract_json(self, **_kwargs):
        if isinstance(self.reply, Exception):
            raise self.reply
        return {"statement": self.reply}


@pytest.mark.parametrize(
    ("reply", "statement", "reason"),
    [
        ("The churn report is sent every Monday.", "The churn report is sent every Monday.", None),
        ("Send the churn report to jana@example.com on Mondays.", "Send the churn report to [email] on Mondays.", None),
        ("The churn report is sent every Monday to 40 people.", None, "unsupported_number"),
        ("", None, "nothing_to_share"),
        ("x" * 601, None, "too_long"),
        (TimeoutError("slow"), None, "model_failed"),
    ],
    ids=["generalised", "contact-masked", "invented-number", "empty", "too-long", "model-failed"],
)
def test_the_draft_keeps_only_what_the_note_supports(reply, statement, reason):
    draft = draft_statement("Jana sends me the churn report every Monday.", note_id="n1", extractor=_Scripted(reply))
    assert (draft.statement, draft.reason) == (statement, reason)
