"""Tests for `agnes skills list` description extraction.

A skill file that opens with YAML frontmatter (``---`` / ``key: value`` /
``---``) used to report ``---`` as its description, because the extractor
just read the file's first line. It must instead prefer the frontmatter's
``description:`` field, falling back to the first heading/text line for
files with no frontmatter at all.
"""

from __future__ import annotations

from cli.commands.skills import _extract_description


def test_uses_frontmatter_description_when_present():
    text = (
        "---\n"
        "name: agnes-data-querying\n"
        "description: Use when querying any data in Agnes\n"
        "---\n"
        "\n"
        "# Querying Agnes data\n"
    )
    assert _extract_description(text) == "Use when querying any data in Agnes"


def test_falls_back_to_first_heading_without_frontmatter():
    text = "# Connectors — How to add a new data source\n\n## Existing Connectors\n"
    assert _extract_description(text) == "Connectors — How to add a new data source"


def test_falls_back_to_body_when_frontmatter_has_no_description():
    text = "---\nname: some-skill\n---\n\n# Some Skill\n"
    assert _extract_description(text) == "Some Skill"


def test_handles_quoted_frontmatter_description():
    text = '---\ndescription: "Quoted description"\n---\nbody\n'
    assert _extract_description(text) == "Quoted description"


def test_empty_text_returns_empty_string():
    assert _extract_description("") == ""
