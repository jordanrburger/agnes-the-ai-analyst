from scripts.ci.selection_recall import caught_nodes

FAILING = {"tests/test_page.py::test_a", "tests/test_page.py::test_b[pg]"}


def test_a_failing_node_next_to_a_selected_node_is_a_miss():
    outcome = {"scope": "targeted", "files": [], "tests": ["tests/test_page.py::test_a"]}
    assert caught_nodes(FAILING, outcome) == {"tests/test_page.py::test_a"}


def test_a_parametrized_failure_is_caught_by_its_selected_test_id():
    outcome = {"scope": "targeted", "files": [], "tests": ["tests/test_page.py::test_b"]}
    assert caught_nodes(FAILING, outcome) == {"tests/test_page.py::test_b[pg]"}


def test_a_whole_file_selection_catches_every_node_in_the_file():
    outcome = {"scope": "targeted", "files": ["tests/test_page.py"], "tests": []}
    assert caught_nodes(FAILING, outcome) == FAILING


def test_the_full_suite_catches_every_failing_node():
    assert caught_nodes(FAILING, {"scope": "full", "files": [], "tests": []}) == FAILING
