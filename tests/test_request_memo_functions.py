from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from src.request_memo import REPOSITORY_FUNCTIONS, written_tables

ROOT = Path(__file__).resolve().parents[1]
_CREATE = re.compile(
    r"CREATE\s+(?:OR\s+REPLACE\s+)?(?:FUNCTION|PROCEDURE)\s+(?:IF\s+NOT\s+EXISTS\s+)?([^\s(]+)", re.IGNORECASE
)
_SCHEMA_TEMPLATE = re.compile(r"^\{[^}]*\}\.([A-Za-z_][A-Za-z0-9_]*)$")
_NAME = re.compile(r'^(?:"?[A-Za-z_][A-Za-z0-9_]*"?\.)?"?([A-Za-z_][A-Za-z0-9_]*)"?$')


def _template_names(source: str) -> set[str]:
    names: set[str] = set()
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "_FUNCTIONS" for t in node.targets):
            if isinstance(node.value, ast.Dict):
                names |= {k.value for k in node.value.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
    return names


def _defined_functions() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for base in ("migrations", "src", "app"):
        for path in sorted((ROOT / base).rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            code = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith("#"))
            for match in _CREATE.finditer(code):
                raw = match.group(1)
                schema_template = _SCHEMA_TEMPLATE.match(raw)
                plain = _NAME.match(raw)
                if schema_template:
                    names = {schema_template.group(1)}
                elif plain:
                    names = {plain.group(1)}
                elif re.fullmatch(r"\{[^}]*\}", raw):
                    names = _template_names(source)
                    assert names, f"{path}: name {raw} comes from no module-level _FUNCTIONS dict"
                else:
                    raise AssertionError(f"{path}: cannot read the function name {raw!r}")
                found.setdefault(str(path.relative_to(ROOT)), set()).update(n.lower() for n in names)
    return found


def test_every_function_the_repository_defines_closes_the_read_memo():
    defined = _defined_functions()
    assert defined
    missing = {
        path: sorted(names - REPOSITORY_FUNCTIONS) for path, names in defined.items() if names - REPOSITORY_FUNCTIONS
    }
    assert not missing, f"add these to src/request_memo.py REPOSITORY_FUNCTIONS: {missing}"


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT ncam_rebuild(%(cid)s)",
        "SELECT public.issue_connector_event_write(%(i)s, %(k)s, %(d)s::jsonb)",
        "SELECT public . issue_connector_event_write(%(i)s, %(k)s, %(d)s)",
        'SELECT "ncam_apply"(%(a)s, %(b)s, %(c)s, %(d)s)',
        "select NCAM_LOCK(%(ids)s, true)",
        "UPDATE users SET name = ncam_read_key(%(a)s, %(b)s, %(c)s) WHERE id = %(id)s",
    ],
)
def test_a_call_to_a_repository_function_closes_the_whole_memo(statement):
    assert written_tables(statement) is None


def test_builtin_functions_keep_a_read_a_read():
    assert written_tables("SELECT count(*), coalesce(max(id), 0) FROM users WHERE lower(email) = %(e)s") == frozenset()


def test_update_with_a_skip_locked_read_invalidates_only_its_target():
    statement = (
        "UPDATE tokens SET used_at = now() WHERE id = "
        "(SELECT id FROM tokens WHERE id = %(id)s FOR NO KEY UPDATE SKIP LOCKED)"
    )
    assert written_tables(statement) == frozenset({"tokens"})
    assert written_tables(statement + "; UPDATE users SET active = false") is None
