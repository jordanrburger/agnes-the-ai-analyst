from scripts import css_unused


def test_defined_classes_reads_selectors_only() -> None:
    css = """
    .card, .card__title:hover { color: red; background: url(a.5x.png); }
    @media (min-width: 40.5em) { .wide > .cell[data-x=".fake"] { width: 1.5rem; } }
    @keyframes spin { from { opacity: .5; } }
    """
    assert css_unused.defined_classes(css) == {"card", "card__title", "wide", "cell"}


def test_negated_class_does_not_count_at_top_level() -> None:
    assert css_unused.classes_in_selector(".row:not(.is-off) .cell", top_level_only=True) == {"row", "cell"}


def test_runtime_built_name_counts_as_used() -> None:
    words = {"badge-", "plain"}
    prefixes = css_unused._prefixes(words)
    assert css_unused._named("badge-warn", words, prefixes)
    assert css_unused._named("plain", words, prefixes)
    assert not css_unused._named("orphan", words, prefixes)


def test_compare_reports_new_and_stale_entries() -> None:
    added, gone = css_unused.compare(["class a", "class b"], ["class b", "class c"])
    assert added == ["class a"]
    assert gone == ["class c"]


def test_comment_only_mentions_are_stripped() -> None:
    tsx = 'const a = "keep-me"; // gone-line\n/* gone-block */\nconst url = "https://x.io/live";\n'
    assert css_unused.strip_comments(tsx, ".tsx").split() == [
        "const",
        "a",
        "=",
        '"keep-me";',
        "const",
        "url",
        "=",
        '"https://x.io/live";',
    ]
    assert "gone-html" not in css_unused.strip_comments('<div class="kept"><!-- gone-html --></div>', ".html")
    py = '    # gone-py\nCSS = "#fff kept-py"\n'
    assert css_unused.strip_comments(py, ".py") == '\nCSS = "#fff kept-py"\n'
