from __future__ import annotations

from scripts.eval.length import answer_length

TRAILERS = "\n\n```next_actions\n- Compare with plan\n- Split by region\n```\n\n```sources\n- crm.opportunities\n```"


def test_answer_length_counts_prose_only_and_reports_the_median_change():
    long_answer = " ".join(["word"] * 200)
    baseline = ["one two three four" + TRAILERS, long_answer, "a b c d e f g h" + TRAILERS]
    candidate = ["one two" + TRAILERS.upper(), "a b c d", "x y y z" + "\n\n```next_actions\n- unterminated trailer"]

    block = answer_length(baseline, candidate)

    assert block["baseline"] == {"answers": 3, "median_words": 8, "p90_words": 200, "share_long": 0.3333}
    assert block["candidate"] == {"answers": 3, "median_words": 4, "p90_words": 4, "share_long": 0.0}
    assert block["median_change"] == -0.5
