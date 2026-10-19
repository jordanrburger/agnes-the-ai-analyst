from __future__ import annotations

from src.corporate_memory.open_questions import ParaphraseCandidate, group_questions, suggest_merges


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


def test_lexical_suggestions_pair_paraphrases_directly_and_never_across_a_negation():
    asked = {
        "u1": ["Should shadow rows be included in the utilization metric?"],
        "u2": ["Does official utilization exclude shadow and trainee rows?"],
        "u3": ["Are trainee hours excluded from utilization?"],
        "u4": ["Do trainee hours count toward utilization?"],
        "u5": ["Is shadow time part of the utilization figure?"],
        "r1": ["Which revenue measure is the official definition?"],
        "r2": ["Is recognised revenue the official revenue measure?"],
        "r3": ["Should the revenue definition use booked or recognised revenue?"],
        "w1": ["Do verbal wins count as contracted value?"],
        "w2": ["Is a verbal win part of contracted value before signature?"],
        "x1": ["What does At risk mean on the pipeline report?"],
        "x2": ["Who approves travel above the policy limit?"],
        "n1": ["Should trainee bonuses be paid quarterly?"],
        "n2": ["Should trainee bonuses not be paid quarterly?"],
        "m": ["Is the bonus paid on booked revenue?", "Is the bonus not paid on booked revenue?"],
        "p": ["Was the bonus paid on booked revenue?"],
        "q": ["Was the bonus not paid on booked revenue?"],
    }
    suggested = suggest_merges(asked)
    assert (suggested["u1"], suggested["u3"]) == (["u2"], ["u4"])
    assert sorted(suggested["u4"]) == ["u2", "u3"]
    assert suggested["r1"] == ["r2", "r3"]
    assert suggested["w1"] == ["w2"]
    assert (suggested["p"], suggested["q"]) == (["m"], ["m"])
    assert {"u5", "x1", "x2", "n1", "n2"}.isdisjoint(suggested)
