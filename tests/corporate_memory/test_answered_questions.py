from __future__ import annotations

from src.corporate_memory.answered_questions import resembles


def test_a_question_reaches_the_model_only_when_its_words_match_the_fact():
    fact = "Hub CCTV retention. Hub CCTV footage is kept for 90 days and then deleted."
    assert resembles("whether hub CCTV retention is 14 or 30 days", fact)
    assert not resembles("who approves a customer refund", fact)
