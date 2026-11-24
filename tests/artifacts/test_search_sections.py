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


def _map(markdown: str) -> list[dict]:
    from src.artifacts.sections import build_rows, outline_of

    outline = outline_of(markdown.encode(), "markdown", {"math": False})
    return build_rows(outline, [], None, "ap_x", 1, True)


def test_map_windows_index_own_text_under_the_plain_heading_path_and_skip_heading_only_sections():
    from src.artifacts.search_sections import map_windows

    markdown = (
        "Intro.\n"
        "# **Plan**\n"
        "## Budget\n"
        "Budget text.\n"
        "#### Detail\n"
        "Detail text.\n"
        "###### Deep `code`\n"
        "Deepest.\n"
        "## Decisions\n"
        "Authored decisions.\n"
    )
    entries = _map(markdown)
    windows = map_windows("Launch", markdown, entries, parser_version=2, start=3)

    assert [w.heading_path for w in windows] == [
        "",
        "Plan > Budget",
        "Plan > Budget > Detail",
        "Plan > Budget > Detail > Deep code",
        "Plan > Decisions",
    ]
    assert [w.ordinal for w in windows] == [3, 4, 5, 6, 7]
    assert all(w.origin == "section" and w.parser_version == 2 for w in windows)
    by_heading = {e["plain"]: e for e in entries}
    budget = windows[1]
    assert budget.text == "Launch > Plan > Budget\n\nBudget text."
    assert (budget.section_id, budget.section_sha256) == (by_heading["Budget"]["id"], by_heading["Budget"]["sha256"])
    assert "Detail text." not in budget.text
    assert windows[0].text == "Launch\n\nIntro." and windows[0].section_id == entries[0]["id"]


def test_map_windows_window_long_sections_and_stop_at_the_limit():
    from src.artifacts.search_sections import map_windows

    body = "".join(f"{i:05d} " for i in range(1000))
    markdown = f"# Part\n{body}\n# Next\nMore.\n"
    windows = map_windows("Big", markdown, _map(markdown), parser_version=2)

    assert [w.heading_path for w in windows] == ["Part", "Part", "Part", "Next"]
    first, second = (w.text.split("\n\n", 1)[1] for w in windows[:2])
    assert len(first) == 3200 and first[-400:] == second[:400]
    assert len({w.section_id for w in windows[:3]}) == 1
    assert len(map_windows("Big", markdown, _map(markdown), parser_version=2, limit=2)) == 2


def test_fallback_and_decision_windows_name_their_origin():
    sections = split_sections("Doc", markdown="# A\nx\n", decisions="We ship.")

    assert [(s.heading_path, s.origin, s.section_id) for s in sections] == [
        ("A", "fallback", None),
        ("Decisions", "decisions", None),
    ]


def test_map_windows_leave_out_empty_headings_from_the_path():
    from src.artifacts.search_sections import map_windows

    markdown = "# T\n##\n### Child\nkid\n## ![logo](x.png)\n### Under\nunder\n"
    windows = map_windows("Doc", markdown, _map(markdown), parser_version=2)

    assert [w.heading_path for w in windows] == ["T > Child", "T > Under"]
