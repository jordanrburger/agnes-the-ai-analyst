from __future__ import annotations

import re
from types import SimpleNamespace

from src.workflows.dsl import INTERPOLATION_NOTE
from src.workflows.engine.evaluate import Scope, resolve


_ROWS = SimpleNamespace(columns=["n"], rows=[(42,)], truncated=False)


def test_the_documented_example_resolves_against_a_real_query_result():
    from src.workflows.data_sources import shape_query_result

    example = re.search(r"'(Customer count: [^']+)'", INTERPOLATION_NOTE)
    assert example is not None
    scope = Scope(steps={"count": {"output": shape_query_result(_ROWS, ["customers"])}})
    assert resolve(example.group(1), scope) == "Customer count: 42"


def test_missing_and_empty_values_follow_the_documented_rules():
    scope = Scope(steps={"s": {"output": {"rows": [], "obj": {}, "n": None}}})
    assert resolve("Count: $s.output.rows.0.0", scope) == "Count: "
    assert resolve("Rows: $s.output.rows, obj: $s.output.obj", scope) == "Rows: [], obj: {}"
    assert resolve("$s.output.rows", scope) == []
    assert resolve("$s.output.missing", scope) is None
