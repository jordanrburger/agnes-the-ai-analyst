from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from scripts.bench_memory import locomo, scoring
from scripts.bench_memory.items import Item, Turn
from scripts.bench_memory.run import CaptureRelayRefused, capture_turns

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
def item(tmp_path: Path) -> Item:
    path = tmp_path / "locomo.json"
    path.write_text(json.dumps(SAMPLE))
    return locomo.load(path)[0]


def test_sessions_are_ordered_by_date_and_today_is_the_last_session(item: Item) -> None:
    assert [s.index for s in item.sessions] == [1, 2]
    assert item.questions[0].today == "02 June 2023"


def test_image_turns_keep_the_caption_and_drop_the_annotator_query(item: Item) -> None:
    rendered = item.history()
    assert "[shares an image: a grey cat]" in rendered
    assert "grey cat photo" not in rendered


def test_relay_names_the_owner_the_partner_and_the_date(item: Item) -> None:
    relay = item.relay(item.sessions[0], instructed=False)
    assert relay.startswith("This is my conversation with Ben from 1:56 pm on 8 May, 2023. I am Ana.")
    assert not relay.endswith("Keep anything worth remembering about me.")


def test_instructed_relay_appends_the_instruction(item: Item) -> None:
    assert item.relay(item.sessions[0], instructed=True).endswith("Keep anything worth remembering about me.")


def test_adversarial_questions_are_abstentions_with_their_adversarial_answer(item: Item) -> None:
    adversarial = [q for q in item.questions if q.category_code == 5]
    assert adversarial[0].answer == "a dog"
    assert adversarial[0].abstention
    assert adversarial[0].kind == "adversarial"


def test_select_refuses_unknown_conversations(item: Item) -> None:
    assert locomo.select([item], ["conv-x"]) == [item]
    with pytest.raises(ValueError, match="conv-y"):
        locomo.select([item], ["conv-y"])


def test_f1_matches_the_official_normalisation() -> None:
    pytest.importorskip("nltk")
    assert scoring.f1_score("The cats!", "cat") == 1.0
    assert scoring.f1_score("dog", "cat") == 0.0
    assert scoring.locomo_f1("7 May 2023", "7 May 2023", 2) == 1.0


def test_multi_hop_f1_averages_over_gold_sub_answers() -> None:
    pytest.importorskip("nltk")
    assert scoring.locomo_f1("painting", "painting, swimming", 1) == pytest.approx(0.5)


def test_open_domain_gold_is_cut_at_the_first_semicolon() -> None:
    pytest.importorskip("nltk")
    assert scoring.locomo_f1("counseling", "counseling; mental health", 3) == 1.0


def test_adversarial_f1_is_the_official_string_rule() -> None:
    assert scoring.locomo_f1("That was not mentioned.", "x", 5) == 1.0
    assert scoring.locomo_f1("A dog.", "x", 5) == 0.0


def test_capture_relay_hides_the_partner_from_the_personal_pass_and_refuses_what_it_would_drop(item: Item) -> None:
    from src.corporate_memory.personal_signal_pass import typed_text

    first, later = item.sessions
    turns = capture_turns(item, first)
    assert len(turns) == 1
    assert turns[0].split("\n\n")[0] == item.relay(first, instructed=False).split("\n\n")[0]
    assert first.turns[0].text in typed_text(turns[0])
    assert capture_turns(item, later) == []
    reply = dataclasses.replace(later, turns=(*later.turns, Turn("Ana", "Mine too")))
    partner_line = later.turns[0].text
    relayed = capture_turns(item, reply)[0]
    assert partner_line in relayed and partner_line not in typed_text(relayed)
    long = dataclasses.replace(first, turns=(Turn("Ana", "word " * 200),))
    with pytest.raises(CaptureRelayRefused):
        capture_turns(item, long)
