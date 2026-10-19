from __future__ import annotations

from src.corporate_memory.open_questions import ParaphraseCandidate, group_questions


def _keys(groups):
    return sorted(sorted(c.question_key for c in group) for group in groups)


def test_pinned_groups_hold_a_later_paraphrase_never_merge_and_a_split_question_stays_alone():
    candidates = [
        ParaphraseCandidate("a", "qa", "Do trainee hours count toward utilization?", "t1", group_id="g1"),
        ParaphraseCandidate("b", "qb", "Should trainee hours count toward utilization?", "t1", group_id="g2"),
        ParaphraseCandidate("c", "qc", "Does utilization count trainee hours?", "t1"),
        ParaphraseCandidate("d", "qd", "Do trainee hours count toward utilization at all?", "t1", split=True),
        ParaphraseCandidate("e", "qe", "Which revenue measure is official?", None, group_id="g1"),
        ParaphraseCandidate("f", "qf", "Do trainee hours count toward utilization?", None),
    ]
    assert _keys(group_questions(candidates)) == [["a", "c", "e"], ["b"], ["d"], ["f"]]
    assert _keys(group_questions(reversed(candidates))) == [["a", "c", "e"], ["b"], ["d"], ["f"]]
