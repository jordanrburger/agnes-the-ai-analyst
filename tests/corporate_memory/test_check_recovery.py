from __future__ import annotations

from datetime import UTC, datetime

from src.corporate_memory.check_recovery import MAX_BUDGET_DAYS, plan_budget_requeue


def _row(proposal_id, day, *, counted=0, budget_days=1):
    return {
        "id": proposal_id,
        "finished_at": datetime(2026, 11, day, 0, 30, tzinfo=UTC),
        "counted": counted,
        "budget_days": budget_days,
    }


def test_budget_requeue_takes_the_longest_waiting_first_and_only_what_fits():
    rows = [_row("p_new", 9), _row("p_old", 2), _row("p_mid", 5), _row("p_mid_b", 5)]
    plan = plan_budget_requeue(rows, remaining=10.0, each=4.0, max_counted=3)
    assert plan.requeue == ("p_old", "p_mid")
    assert plan.give_up == ()


def test_budget_requeue_sends_spent_proposals_to_a_person_and_gives_up_after_seven_days():
    rows = [
        _row("p_capped", 1, counted=3),
        _row("p_tired", 2, budget_days=MAX_BUDGET_DAYS),
        _row("p_ready", 3, budget_days=MAX_BUDGET_DAYS - 1),
    ]
    plan = plan_budget_requeue(rows, remaining=100.0, each=1.0, max_counted=3)
    assert plan.requeue == ("p_ready",)
    assert plan.give_up == ("p_tired",)
    assert plan.out_of_tries == ("p_capped",)


def test_budget_requeue_waits_when_nothing_fits():
    plan = plan_budget_requeue([_row("p_old", 2)], remaining=0.4, each=0.5, max_counted=3)
    assert plan.requeue == ()


def test_budget_requeue_counts_an_exact_fit():
    rows = [_row("p_a", 2), _row("p_b", 3), _row("p_c", 4)]
    plan = plan_budget_requeue(rows, remaining=0.3, each=0.1, max_counted=3)
    assert plan.requeue == ("p_a", "p_b", "p_c")
