from __future__ import annotations

from scripts.ci.suite_cpu_ratchet import (
    BUDGET_SECONDS,
    UNRECORDED_TEST_SECONDS,
    evaluate,
    file_cost,
    recorded_seconds,
)
from scripts.ci.suite_cpu_ratchet import defined_tests as functions_of

SOURCE = """
import pytest

@pytest.mark.parametrize("value", [1, 2, 3])
def test_widths(value):
    pass

class TestGroup:
    def test_method(self):
        pass

def helper():
    pass
"""


def test_parametrised_and_class_tests_are_counted_by_width():
    assert functions_of(SOURCE) == {"test_widths": 3, "TestGroup::test_method": 1}


def test_a_recorded_case_costs_its_timing_and_every_other_case_the_estimate():
    totals = recorded_seconds({"tests/a.py::test_widths[1]": 0.25, "tests/a.py::test_widths[2]": 0.75})
    cost = file_cost("tests/a.py", SOURCE, totals)
    assert cost == 1.0 + 2 * UNRECORDED_TEST_SECONDS


def test_growth_past_the_budget_counts_unless_the_file_names_an_exception():
    per_file = {"tests/a.py": BUDGET_SECONDS + 1, "tests/b.py": 1.0}
    assert evaluate(per_file, {})[0] == BUDGET_SECONDS + 2
    counted, excused, problems = evaluate(per_file, {"tests/a.py": "security"})
    assert (counted, excused, problems) == (1.0, BUDGET_SECONDS + 1, [])
    assert evaluate(per_file, {"tests/a.py": "because"})[2]
