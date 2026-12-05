from datetime import UTC, datetime

from app.artifacts import pages
from src.artifacts import page_tree


def _row(page_id, parent=None, position=0):
    return {
        "id": page_id,
        "parent_page_id": parent,
        "position": position,
        "tree_position": None,
        "created_at": datetime(2026, 1, 1, tzinfo=UTC),
        "title": page_id.upper(),
        "head_version": 1,
        "trashed_at": None,
    }


ROWS = [_row("a"), _row("b", "a"), _row("c", "b"), _row("d", "a", 1), _row("e", None, 1)]


def test_a_window_inside_the_tree_carries_its_ancestors():
    ordered = page_tree.depth_first(ROWS)
    assert [r["id"] for r in ordered] == ["a", "b", "c", "d", "e"]
    context, chunk = page_tree.window(ordered, 2, 2)
    assert [r["id"] for r in chunk] == ["c", "d"]
    assert [r["id"] for r in context] == ["a", "b"]
    assert page_tree.depths(ordered) == {"a": 0, "b": 1, "c": 2, "d": 1, "e": 0}


def test_a_window_from_the_start_needs_no_context():
    context, chunk = page_tree.window(page_tree.depth_first(ROWS), 0, 2)
    assert context == []
    assert [r["id"] for r in chunk] == ["a", "b"]


def test_a_cycle_in_stored_links_does_not_loop():
    looped = [_row("x", "y"), _row("y", "x")]
    assert [r["id"] for r in page_tree.ancestor_rows(looped, "x")] == ["y"]


def test_the_reader_list_indents_nested_pages_and_the_breadcrumb_shows_the_trail():
    html = pages.reader_document_list(
        "Doc · Pages",
        [{"title": "Doc", "url": "/p/s"}, {"title": "B", "url": "/p/s/pages/b", "depth": 1}],
    )
    assert '<li class="d1"><a href="/p/s/pages/b">B</a></li>' in html
    tag = pages.space_reader_script_tag(
        "s",
        parent=None,
        authored_home=False,
        current_title="Doc",
        page_title="C",
        page_trail=[{"title": "A", "url": "/p/s/pages/a"}, {"title": "B", "url": "/p/s/pages/b"}],
    )
    assert tag.index(">Doc</a>") < tag.index(">A</a>") < tag.index(">B</a>") < tag.index('aria-current="page">C')


def _nodes():
    return [
        {"id": "home", "title": "Home", "url": "/p/s", "parent": None},
        {"id": "a", "title": "A", "url": "/p/s/pages/a", "parent": "home"},
        {"id": "b", "title": "B", "url": "/p/s/pages/b", "parent": "a"},
        {"id": "c", "title": "C", "url": "/p/s/pages/c", "parent": "b"},
        {"id": "d", "title": "D", "url": "/p/s/pages/d", "parent": "home"},
        {"id": "e", "title": "E", "url": "/p/s/pages/e", "parent": "d"},
    ]


def test_the_sidebar_marks_the_current_page_and_opens_its_ancestors():
    html = pages.page_tree_sidebar(_nodes(), "b")
    assert '<a href="/p/s/pages/b" aria-current="page">B</a>' in html
    assert '<details open><summary><a href="/p/s/pages/a">' in html
    assert '<details><summary><a href="/p/s/pages/d">' in html
    assert ">C</a>" in html and ">E</a>" in html


def test_a_large_tree_renders_only_the_open_path_and_links_to_the_list():
    html = pages.page_tree_sidebar(_nodes(), "a", more_url="/p/s/pages")
    assert ">B</a>" in html
    assert ">C</a>" not in html and ">E</a>" not in html
    assert 'href="/p/s/pages">More pages</a>' in html
