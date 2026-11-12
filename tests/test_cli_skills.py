"""Tests for `agnes skills list` description extraction.

A skill file that opens with YAML frontmatter (``---`` / ``key: value`` /
``---``) used to report ``---`` as its description, because the extractor
just read the file's first line. It must instead prefer the frontmatter's
``description:`` field, falling back to the first heading/text line for
files with no frontmatter at all.
"""

from __future__ import annotations

import pytest

from cli.commands.skills import _extract_description


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            "---\n"
            "name: agnes-data-querying\n"
            "description: Use when querying any data in Agnes\n"
            "---\n"
            "\n"
            "# Querying Agnes data\n",
            "Use when querying any data in Agnes",
            id="uses_frontmatter_description_when_present",
        ),
        pytest.param(
            "# Connectors — How to add a new data source\n\n## Existing Connectors\n",
            "Connectors — How to add a new data source",
            id="falls_back_to_first_heading_without_frontmatter",
        ),
        pytest.param(
            "---\nname: some-skill\n---\n\n# Some Skill\n",
            "Some Skill",
            id="falls_back_to_body_when_frontmatter_has_no_description",
        ),
        pytest.param(
            '---\ndescription: "Quoted description"\n---\nbody\n',
            "Quoted description",
            id="handles_quoted_frontmatter_description",
        ),
        pytest.param("", "", id="empty_text_returns_empty_string"),
    ],
)
def test_extract_description(text: str, expected: str):
    assert _extract_description(text) == expected
