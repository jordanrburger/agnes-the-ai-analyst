from __future__ import annotations

import re

import pytest

from src.content_systems import starters
from src.content_systems.style_check import check_style
from src.content_systems.schema import canonical_json, content_kind, validate_payload

STYLES = [s for s in starters.latest_versions() if content_kind(s.payload) == "style"]
STYLE_SLUGS = sorted(s.slug for s in STYLES)
ENGLISH = [slug for slug in STYLE_SLUGS if slug != "plain-language-cs"]
HEADING = re.compile(r"^#{1,6} .+$", re.MULTILINE)


def test_one_rendition_per_style_starter():
    assert sorted(starters.showcase_renditions()) == STYLE_SLUGS
    assert len(STYLE_SLUGS) == 6


@pytest.mark.parametrize("style", STYLES, ids=lambda s: s.slug)
def test_style_payload_is_valid_and_small(style):
    assert validate_payload(style.payload) == style.payload
    assert len(canonical_json(style.payload)) <= 8 * 1024


def test_english_renditions_share_headings():
    renditions = starters.showcase_renditions()
    reference = HEADING.findall(renditions[ENGLISH[0]])
    assert len(reference) == 6
    for slug in ENGLISH:
        assert HEADING.findall(renditions[slug]) == reference, slug


def test_czech_rendition_keeps_the_section_count():
    renditions = starters.showcase_renditions()
    assert len(HEADING.findall(renditions["plain-language-cs"])) == len(HEADING.findall(renditions[ENGLISH[0]]))


@pytest.mark.parametrize("slug", STYLE_SLUGS)
def test_every_rendition_carries_the_same_facts(slug):
    text = starters.showcase_renditions()[slug]
    minutes = "30 minut" if slug == "plain-language-cs" else "30 minutes"
    seven = "sedm" if slug == "plain-language-cs" else "seven"
    for token in ("12", "09:00", "84", minutes, seven):
        assert token in text, (slug, token)
    for row in ("| 12 |", "| 84 |", "| 6 |", "| 4 |", "| 2 |"):
        assert row in text, (slug, row)


@pytest.mark.parametrize("style", STYLES, ids=lambda s: s.slug)
def test_every_rendition_has_zero_findings_against_its_style(style):
    language = "cs" if style.slug == "plain-language-cs" else "en"
    report = check_style(
        style.payload,
        starters.showcase_renditions()[style.slug],
        ref=style.ref,
        digest=style.digest,
        language=language,
    )
    assert report["findings"] == []
