from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.bench_memory import locomo, scoring

SAMPLE = [
    {
        "sample_id": "conv-x",
        "conversation": {
            "speaker_a": "Ana",
            "speaker_b": "Ben",
            "session_2": [{"speaker": "Ben", "dia_id": "D2:1", "text": "Later chat"}],
            "session_2_date_time": "9:00 am on 2 June, 2023",
            "session_1": [
                {"speaker": "Ana", "dia_id": "D1:1", "text": "I adopted a cat", "blip_caption": "a grey cat"},
                {"speaker": "Ben", "dia_id": "D1:2", "text": "Lovely", "query": "grey cat photo"},
            ],
            "session_1_date_time": "1:56 pm on 8 May, 2023",
        },
        "qa": [
            {"question": "What did Ana adopt?", "answer": "a cat", "evidence": ["D1:1"], "category": 4},
            {"question": "Unanswerable?", "adversarial_answer": "a dog", "evidence": [], "category": 5},
        ],
    }
]


@pytest.fixture
def conversation(tmp_path: Path) -> locomo.Conversation:
    path = tmp_path / "locomo.json"
    path.write_text(json.dumps(SAMPLE))
    return locomo.load(path)[0]


def test_sessions_are_ordered_by_date(conversation: locomo.Conversation) -> None:
    assert [s.index for s in conversation.sessions] == [1, 2]
    assert conversation.reference_date.isoformat().startswith("2023-06-02")


def test_image_turns_keep_the_caption_and_drop_the_annotator_query(conversation: locomo.Conversation) -> None:
    rendered = locomo.render_full_history(conversation)
    assert "[shares an image: a grey cat]" in rendered
    assert "grey cat photo" not in rendered


def test_relay_names_the_owner_the_partner_and_the_date(conversation: locomo.Conversation) -> None:
    relay = locomo.render_relay(conversation, conversation.sessions[0])
    assert relay.startswith("This is my conversation with Ben from 1:56 pm on 8 May, 2023. I am Ana.")


def test_adversarial_questions_carry_their_adversarial_answer(conversation: locomo.Conversation) -> None:
    adversarial = [q for q in conversation.questions if q.category == 5]
    assert adversarial[0].answer == "a dog"
    assert adversarial[0].category_name == "adversarial"


def test_f1_matches_the_official_normalisation() -> None:
    assert scoring.f1_score("The cats!", "cat") == 1.0
    assert scoring.f1_score("dog", "cat") == 0.0
    assert scoring.locomo_f1("7 May 2023", "7 May 2023", 2) == 1.0


def test_multi_hop_f1_averages_over_gold_sub_answers() -> None:
    assert scoring.locomo_f1("painting", "painting, swimming", 1) == pytest.approx(0.5)


def test_open_domain_gold_is_cut_at_the_first_semicolon() -> None:
    assert scoring.locomo_f1("counseling", "counseling; mental health", 3) == 1.0


def test_adversarial_f1_is_the_official_string_rule() -> None:
    assert scoring.locomo_f1("That was not mentioned.", "x", 5) == 1.0
    assert scoring.locomo_f1("A dog.", "x", 5) == 0.0
