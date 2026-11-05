import pytest

from src.artifacts import editor_assistant as core
from src.artifacts.editor_assistant_message import is_drawing_request


@pytest.mark.parametrize(
    "message",
    [
        "popiš mi postup počítání fourierových transformací a maxwellových rovnic",
        "napiš vysvětlení jak se řeší kvadratická rovnice",
        "explain how a diagram of the pipeline is read",
        "o čem je tento dokument?",
    ],
)
def test_explaining_requests_and_questions_are_never_drawing_requests(message):
    assert is_drawing_request(message) is False


def test_a_drawing_request_is_still_recognised():
    assert is_drawing_request("nakresli schema toku dat") is True


def test_short_reply_is_unchanged():
    assert core.clip_reply("  Hotovo.  ") == "Hotovo."


@pytest.mark.parametrize(
    ("text", "ending"),
    [("První věta je tady. " * 60, "tady.…"), ("neexistující " * 80, "neexistující…")],
    ids=["sentence-end", "word-boundary"],
)
def test_long_reply_is_cut_at_a_sentence_end_or_a_word(text, ending):
    clipped = core.clip_reply(text)
    assert len(clipped) <= core.MAX_REPLY_CHARS
    assert clipped.endswith(ending)


def test_reply_without_any_boundary_is_hard_cut_to_the_limit():
    clipped = core.clip_reply("x" * 2000)
    assert len(clipped) == core.MAX_REPLY_CHARS
    assert clipped.endswith("…")


def test_cut_never_splits_a_zwj_emoji_sequence():
    family = "\U0001f468\u200d\U0001f469\u200d\U0001f467"
    text = "x" * (core.MAX_REPLY_CHARS - 3) + family + "y" * 50
    clipped = core.clip_reply(text)
    assert clipped == "x" * (core.MAX_REPLY_CHARS - 3) + "…"


def test_cut_never_separates_a_letter_from_its_combining_accent():
    text = "x" * (core.MAX_REPLY_CHARS - 2) + "e\u0301" + "y" * 50
    clipped = core.clip_reply(text)
    assert clipped == "x" * (core.MAX_REPLY_CHARS - 2) + "…"


def test_a_sentence_end_far_before_the_limit_loses_to_a_word_boundary():
    text = "Krátká věta. " + "slovo " * 200
    clipped = core.clip_reply(text)
    assert len(clipped) > core.MAX_REPLY_CHARS * 3 // 4
    assert clipped.endswith("slovo…")
