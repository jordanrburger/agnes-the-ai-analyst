from __future__ import annotations

from scripts.eval.question_choice import ChoiceAnswer, asked_questions, question_choices, scripted_answers
from src.tool_call_capture import ToolCall

GOOD = {
    "question": "What do you want to know about the store?",
    "options": [
        {"label": "Latest review rating (recommended)", "description": "How the review scored it"},
        {"label": "Operations lead", "description": "Who runs it"},
    ],
}
WIDE = {
    "question": "Which period?",
    "options": [{"label": f"Q{n}", "description": ""} for n in range(1, 5)],
}


def test_responder_picks_the_expected_option_and_dismisses_when_it_is_not_offered():
    assert scripted_answers([GOOD, WIDE], "rating") == {GOOD["question"]: "Latest review rating (recommended)"}
    assert scripted_answers([GOOD], "Operations Lead") == {GOOD["question"]: "Operations lead"}
    assert scripted_answers([WIDE], "rating") is None
    assert scripted_answers([GOOD], None) is None


def test_ask_rate_per_tag_and_option_format_of_the_runs_that_asked():
    calls = (ToolCall("mcp__host__graph_search", 1, {}), ToolCall("AskUserQuestion", 2, {"questions": [GOOD]}))
    asked = asked_questions(calls)
    candidate = [
        ChoiceAnswer("ambiguous", "rating", asked, True),
        ChoiceAnswer(
            "ambiguous", "stock", asked_questions([ToolCall("AskUserQuestion", 1, {"questions": [WIDE]})]), False
        ),
        ChoiceAnswer("ambiguous", "rating", (), True),
        ChoiceAnswer("clear", None, (), True),
        ChoiceAnswer("clear", None, asked, True),
        ChoiceAnswer("clear", None, (), None, failed=True),
    ]

    block = question_choices([], candidate)["candidate"]

    assert block["runs"] == {"ambiguous": 3, "clear": 2}
    assert block["ask_rate"] == {"ambiguous": 0.6667, "clear": 0.5}
    assert block["asked"] == 3
    assert block["max_three"] == 0.6667
    assert block["described"] == 0.6667
    assert block["expected_offered"] == 0.3333
    assert block["failed"] == 1
    assert block["pass_rate"] is None
