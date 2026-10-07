from __future__ import annotations

import pytest

from src.content_systems.schema import validate_payload
from src.content_systems.style_check import check_style
from tests.content_systems.test_style_schema import _style


def _run(markdown, language="en", **over):
    payload = validate_payload(_style(**over))
    return check_style(payload, markdown, ref="agnes/plain@1", digest="d", language=language)


def test_a_lowercase_start_still_begins_a_new_sentence():
    result = _run("first. second. third.\n", paragraph={"max_sentences": 2})
    assert [f["code"] for f in result["findings"]] == ["paragraph_too_long"]
    assert result["findings"][0]["observed"] == 3


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("Use e.g. salt here.", "en"),
        ("We met J. Smith today.", "en"),
        ("To je např. věc.", "cs"),
        ("Add salt, i.e. a pinch, now.", "en"),
        ("Pak atd. dál.", "cs"),
    ],
)
def test_abbreviations_and_initials_stay_one_sentence(text, language):
    check_one(text, language)


@pytest.mark.parametrize(
    ("text", "sentences"),
    [
        ("The U.S. economy grew.", 1),
        ("We live in the U.S. It is big.", 2),
        ("We met at 3 p.m. Then we left.", 1),
        ("The U.K. is far. The e.g. is near.", 2),
        ("We met at 3 p.m. and left.", 1),
        ("The U.K. and the e.g. case.", 1),
        ("Wait... then go.", 1),
        ("Wait… then go.", 1),
        ("It ended... The next day came.", 2),
        ("It ended… The next day came.", 2),
    ],
)
def test_dotted_abbreviations_and_ellipses(text, sentences):
    exact = _run(text + "\n", paragraph={"max_sentences": sentences}, advisory=None)
    fewer = _run(text + "\n", paragraph={"max_sentences": max(sentences - 1, 1)}, advisory=None)
    assert exact["findings"] == []
    assert bool(fewer["findings"]) == (sentences > 1)


def check_one(text, language):
    result = _run(text + "\n", language=language, paragraph={"max_sentences": 1}, advisory=None)
    assert result["findings"] == []
