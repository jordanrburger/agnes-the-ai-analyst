import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEARCH_ROOTS = ("app", "connectors", "src", "services", "cli")
_LIMIT_INTERPOLATION = re.compile(r"\b(LIMIT|OFFSET)\s+$")
_CONSTANT_NAME = re.compile(r"^_?[A-Z][A-Z0-9_]*$")


def _is_integer_literal(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and type(node.value) is int


def _is_int_call(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "int"
        and len(node.args) == 1
        and not node.keywords
    )


def _is_integer_offset(node: ast.AST, base_check) -> bool:
    return (
        isinstance(node, ast.BinOp)
        and isinstance(node.op, (ast.Add, ast.Sub))
        and base_check(node.left)
        and _is_integer_literal(node.right)
    )


def _is_safe_limit_expression(node: ast.AST) -> bool:
    return (
        _is_int_call(node)
        or _is_integer_offset(node, _is_int_call)
        or (isinstance(node, ast.Name) and _CONSTANT_NAME.fullmatch(node.id) is not None)
        or _is_integer_offset(
            node,
            lambda base: isinstance(base, ast.Name) and _CONSTANT_NAME.fullmatch(base.id) is not None,
        )
    )


def _find_unsafe_interpolations(tree: ast.AST) -> list[int]:
    unsafe_lines = []
    for joined_string in ast.walk(tree):
        if not isinstance(joined_string, ast.JoinedStr):
            continue
        for index, value in enumerate(joined_string.values):
            if not isinstance(value, ast.FormattedValue) or index == 0:
                continue
            preceding = joined_string.values[index - 1]
            if not isinstance(preceding, ast.Constant) or not isinstance(preceding.value, str):
                continue
            if _LIMIT_INTERPOLATION.search(preceding.value) and not _is_safe_limit_expression(value.value):
                unsafe_lines.append(value.lineno)
    return unsafe_lines


def _find_repository_violations() -> list[str]:
    violations = []
    for root_name in SEARCH_ROOTS:
        for path in (ROOT / root_name).rglob("*.py"):
            if (
                "tests" in path.relative_to(ROOT).parts
                or path.name.startswith("test_")
                or path.name.endswith("_test.py")
            ):
                continue
            text = path.read_text(encoding="utf-8")
            if "LIMIT" not in text and "OFFSET" not in text:
                continue
            tree = ast.parse(text, filename=str(path))
            for line in _find_unsafe_interpolations(tree):
                violations.append(f"{path.relative_to(ROOT)}:{line}: wrap it in int(...)")
    return violations


def test_limit_interpolations_are_cast_or_module_constants():
    violations = _find_repository_violations()
    assert not violations, "Unsafe SQL limit interpolations:\n" + "\n".join(violations)


def test_guard_accepts_casts_and_constants_and_rejects_raw_values():
    tree = ast.parse(
        """
def queries(limit, page, _MAX_ROWS):
    raw_limit = f\"SELECT 1 LIMIT {limit}\"
    raw_offset = f\"SELECT 1 OFFSET {page}\"
    cast_limit = f\"SELECT 1 LIMIT {int(limit)}\"
    cast_limit_plus_one = f\"SELECT 1 LIMIT {int(limit) + 1}\"
    constant_limit_plus_one = f\"SELECT 1 LIMIT {_MAX_ROWS + 1}\"
    lowercase_message = f\"limit {limit}\"
    prose_message = f\"The LIMIT is {limit}\"
"""
    )
    unsafe_lines = _find_unsafe_interpolations(tree)
    assert unsafe_lines == [3, 4]
