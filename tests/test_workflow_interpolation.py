from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from src.workflows.dsl import INTERPOLATION_NOTE
from src.workflows.engine.evaluate import EvaluationError, Expansion, Scope, resolve, resolve_untrusted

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


def test_references_that_expand_past_the_limit_are_refused():
    scope = Scope(run={"input": {"blob": "x" * 100_000}})
    repeated = "$run.input.blob " * 200
    assert len(resolve("$run.input.blob " * 3, scope)) == 3 * 100_001
    with pytest.raises(EvaluationError, match="expand"):
        resolve({"text": repeated}, scope)
    with pytest.raises(EvaluationError, match="expand"):
        resolve({str(number): "$run.input.blob" for number in range(200)}, scope)
    with pytest.raises(EvaluationError, match="expand"):
        resolve_untrusted(repeated, scope)
    shared = Expansion(scope)
    resolve("$run.input.blob " * 50, scope, shared)
    with pytest.raises(EvaluationError, match="expand"):
        resolve_untrusted("$run.input.blob " * 50, scope, shared)
