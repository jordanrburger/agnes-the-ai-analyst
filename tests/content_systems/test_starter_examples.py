from __future__ import annotations

import pytest

from src.content_systems import starters
from src.content_systems.check import check
from src.content_systems.schema import content_kind

SLUGS = [s.slug for s in starters.latest_versions() if content_kind(s.payload) == "structure"]


def test_every_starter_has_an_example():
    assert SLUGS
    for slug in SLUGS:
        assert starters.example_markdown(slug), slug


@pytest.mark.parametrize("slug", SLUGS)
def test_the_example_passes_its_own_brief(slug):
    latest = starters.latest_versions()
    starter = next(s for s in latest if s.slug == slug)
    markdown = starters.example_markdown(slug)
    report = check(
        starter.payload,
        markdown,
        ref=starter.ref,
        digest=starter.digest,
        has_earlier_version=False,
    )
    assert report["status"] == "checked"
    assert report["findings"] == []
    assert f"`{starter.ref}`" in markdown
    assert "fictional" in markdown.lower()


@pytest.mark.parametrize("slug", ["no-such-system", "../manifest", ""])
def test_an_unknown_slug_has_no_example(slug):
    assert starters.example_markdown(slug) is None
