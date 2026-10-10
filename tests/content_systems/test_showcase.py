from __future__ import annotations

import pytest

from src.content_systems import starters
from src.content_systems.style_check import check_style
from src.content_systems.schema import content_kind

STYLES = [s for s in starters.latest_versions() if content_kind(s.payload) == "style"]
STYLE_SLUGS = sorted(s.slug for s in STYLES)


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
