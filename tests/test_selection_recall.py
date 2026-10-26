import pytest

from scripts.ci.selection_recall import caught_nodes

FAILING = {"tests/test_page.py::test_a", "tests/test_page.py::test_b[pg]"}


@pytest.mark.parametrize(
    ("selected", "caught"),
    [
        ("tests/test_page.py::test_a", {"tests/test_page.py::test_a"}),
        ("tests/test_page.py::test_b", {"tests/test_page.py::test_b[pg]"}),
    ],
    ids=["neighbour-of-a-selected-node-is-a-miss", "parametrized-failure-caught-by-its-test-id"],
)
def test_a_failing_node_is_caught_only_by_its_own_selected_test_id(selected, caught):
    outcome = {"scope": "targeted", "files": [], "tests": [selected]}
    assert caught_nodes(FAILING, outcome) == caught


def test_a_whole_file_selection_catches_every_node_in_the_file():
    outcome = {"scope": "targeted", "files": ["tests/test_page.py"], "tests": []}
    assert caught_nodes(FAILING, outcome) == FAILING


def test_the_full_suite_catches_every_failing_node():
    assert caught_nodes(FAILING, {"scope": "full", "files": [], "tests": []}) == FAILING
