from __future__ import annotations

from src.artifacts.search_sections import split_sections


def test_markdown_splits_at_headings_with_the_title_and_heading_path_in_front():
    markdown = (
        "Intro before any heading.\n"
        "# Plan\n"
        "Top of the plan.\n"
        "## Budget\n"
        "Budget text.\n"
        "```\n"
        "# not a heading inside code\n"
        "```\n"
        "#### Detail\n"
        "Still the budget.\n"
        "### Risks\n"
        "Risk text.\n"
        "## Timeline\n"
        "Timeline text.\n"
    )
    sections = split_sections("Launch", markdown=markdown, decisions="We ship in May.")

    assert [s.heading_path for s in sections] == [
        "",
        "Plan",
        "Plan > Budget",
        "Plan > Budget > Risks",
        "Plan > Timeline",
        "Decisions",
    ]
    assert [s.ordinal for s in sections] == list(range(6))
    budget = sections[2]
    assert budget.text.startswith("Launch > Plan > Budget\n\n")
    assert "# not a heading inside code" in budget.text and "Still the budget." in budget.text
    assert sections[0].text == "Launch\n\nIntro before any heading."
    assert all(s.page_id == "" for s in sections)


def test_long_sections_are_windowed_with_overlap_and_html_text_is_one_section():
    body = "".join(f"{i:05d} " for i in range(1000))
    sections = split_sections("Big", markdown=f"# Part\n{body}")

    assert len(sections) == 3
    assert all(s.heading_path == "Part" and s.text.startswith("Big > Part\n\n") for s in sections)
    first, second = (s.text.split("\n\n", 1)[1] for s in sections[:2])
    assert len(first) == 3200
    assert first[-400:] == second[:400]

    plain = split_sections("Html only", text="Just the page text.")
    assert [(s.heading_path, s.text) for s in plain] == [("", "Html only\n\nJust the page text.")]
    assert split_sections("Empty", markdown="  ", text="") == []


def test_a_shorter_fence_inside_a_longer_one_does_not_close_it():
    markdown = "# Guide\n````md\n```\n# example\n```\n````\n## After\nTail.\n"
    sections = split_sections("Doc", markdown=markdown)

    assert [s.heading_path for s in sections] == ["Guide", "Guide > After"]
    assert "# example" in sections[0].text
