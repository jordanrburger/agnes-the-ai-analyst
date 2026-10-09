from __future__ import annotations

import json
from pathlib import Path

from scripts.bench_memory import longmemeval, retrieval, scoring
from scripts.bench_memory.agnes import cost_delta


def _raw(question_id: str, kind: str) -> dict:
    return {
        "question_id": question_id,
        "question_type": kind,
        "question": "Where did I park?",
        "answer": 3,
        "question_date": "2023/05/30 (Tue) 10:00",
        "haystack_dates": ["2023/05/20 (Sat) 02:21", "2023/05/10 (Wed) 09:00"],
        "haystack_session_ids": ["s2", "s1"],
        "answer_session_ids": ["s1"],
        "haystack_sessions": [
            [{"role": "user", "content": "Later", "has_answer": False}],
            [
                {"role": "user", "content": "I parked on level three", "has_answer": True},
                {"role": "assistant", "content": "Noted", "has_answer": False},
            ],
        ],
    }


def _items(tmp_path: Path, rows: list[dict]) -> list:
    path = tmp_path / "lme.json"
    path.write_text(json.dumps(rows))
    return longmemeval.load(path)


def test_sessions_are_date_ordered_and_today_is_the_question_date(tmp_path: Path) -> None:
    item = _items(tmp_path, [_raw("q1", "single-session-user")])[0]
    assert [s.date_text for s in item.sessions] == ["2023/05/10 (Wed) 09:00", "2023/05/20 (Sat) 02:21"]
    assert item.questions[0].today == "2023/05/30 (Tue) 10:00"
    assert item.questions[0].answer == "3"
    assert "has_answer" not in item.history()


def test_relay_frames_the_session_as_a_conversation_with_an_assistant(tmp_path: Path) -> None:
    item = _items(tmp_path, [_raw("q1", "single-session-user")])[0]
    relay = item.relay(item.sessions[0], instructed=False)
    assert relay.startswith("This is a conversation I had with an AI assistant on 2023/05/10 (Wed) 09:00.")
    assert "assistant: Noted" in relay


def test_stratified_takes_one_abstention_per_type_when_there_is_one(tmp_path: Path) -> None:
    rows = [_raw(f"m{i}", "multi-session") for i in range(8)] + [_raw("m_abs", "multi-session")]
    rows += [_raw(f"t{i}", "temporal-reasoning") for i in range(3)]
    chosen = longmemeval.stratified(_items(tmp_path, rows), per_type=5, seed=42)
    multi = [i for i in chosen if i.questions[0].kind == "multi-session"]
    assert len(multi) == 5
    assert sum(i.questions[0].abstention for i in multi) == 1
    assert len([i for i in chosen if i.questions[0].kind == "temporal-reasoning"]) == 3
    again = longmemeval.stratified(_items(tmp_path, rows), per_type=5, seed=42)
    assert [i.item_id for i in again] == [i.item_id for i in chosen]


def test_official_judge_prompts_follow_the_question_type() -> None:
    temporal = scoring.lme_prompt("temporal-reasoning", abstention=False, question="Q", answer="A", response="R")
    assert "do not penalize off-by-one errors" in temporal
    assert "answer no. In addition" in temporal
    update = scoring.lme_prompt("knowledge-update", abstention=False, question="Q", answer="A", response="R")
    assert "updated answer is the required answer" in update
    preference = scoring.lme_prompt(
        "single-session-preference", abstention=False, question="Q", answer="A", response="R"
    )
    assert "Rubric: A" in preference
    abstain = scoring.lme_prompt("multi-session", abstention=True, question="Q", answer="A", response="R")
    assert "unanswerable" in abstain and "Explanation: A" in abstain
    plain = scoring.lme_prompt("single-session-user", abstention=False, question="Q", answer="A", response="R")
    assert plain.endswith("Is the model response correct? Answer yes or no only.")


def test_lexical_retrieval_returns_the_matching_turn_in_date_order(tmp_path: Path) -> None:
    item = _items(tmp_path, [_raw("q1", "single-session-user")])[0]
    turns = retrieval.top_turns(item, "which level did I park on", k=1)
    assert turns[0]["text"] == "I parked on level three"
    assert retrieval.render(turns).startswith("(2023/05/10 (Wed) 09:00) user:")


def test_cost_delta_is_per_user_and_treats_a_missing_row_as_zero() -> None:
    before = {
        "u1": {
            "calls": 2,
            "cost_usd": 1.0,
            "input_tokens": 10,
            "output_tokens": 1,
            "cache_read_tokens": 0,
            "cache_creation_tokens": 0,
        }
    }
    after = {
        "u1": {
            "calls": 5,
            "cost_usd": 1.5,
            "input_tokens": 30,
            "output_tokens": 4,
            "cache_read_tokens": 0,
            "cache_creation_tokens": 0,
        },
        "u2": {
            "calls": 9,
            "cost_usd": 9.0,
            "input_tokens": 9,
            "output_tokens": 9,
            "cache_read_tokens": 9,
            "cache_creation_tokens": 9,
        },
    }
    assert cost_delta(before, after, "u1")["cost_usd"] == 0.5
    assert cost_delta(before, after, "u2")["calls"] == 9
