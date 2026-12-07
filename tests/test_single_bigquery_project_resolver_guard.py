import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCAN_ROOTS = ("app", "src", "connectors", "services", "cli")
PROJECT_KEYS = {"project", "billing_project"}

ALLOWLIST: dict[str, str] = {
    "connectors/bigquery/access.py": "the resolver itself, and the startup lint over the instance.yaml keys",
    "app/connections_seed.py": "seeds the default connection the resolver reads, from the same env and yaml values",
    "src/db.py": "frozen DuckDB v23->v24 migration, runs before the connection registry exists",
}


def _string_args(call: ast.Call) -> list[str]:
    return [a.value for a in call.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]


def _independent_reads(tree: ast.AST) -> list[int]:
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            args = _string_args(node)
            if (
                args[:2] == ["data_source", "bigquery"]
                and len(args) > 2
                and args[2] in PROJECT_KEYS
                or "BIGQUERY_PROJECT" in args
            ):
                lines.append(node.lineno)
        elif isinstance(node, ast.Subscript):
            key = node.slice
            if isinstance(key, ast.Constant) and key.value == "BIGQUERY_PROJECT":
                lines.append(node.lineno)
    return lines


def _offenders() -> list[str]:
    found = []
    for root in SCAN_ROOTS:
        for path in sorted((REPO_ROOT / root).rglob("*.py")):
            rel = path.relative_to(REPO_ROOT).as_posix()
            if rel in ALLOWLIST or "/tests/" in rel or path.name.startswith("test_"):
                continue
            text = path.read_text(encoding="utf-8")
            if "BIGQUERY_PROJECT" not in text and not ("data_source" in text and "bigquery" in text):
                continue
            tree = ast.parse(text, filename=rel)
            found.extend(f"{rel}:{line}" for line in _independent_reads(tree))
    return found


def test_every_bigquery_project_read_goes_through_the_one_resolver():
    assert _offenders() == [], (
        "These lines derive the BigQuery data or billing project on their own. Call "
        "connectors.bigquery.access.bigquery_data_project() (or get_bq_access().projects) so the "
        "enforcement gate, the query guardrail and the extractor always agree on one project."
    )


def test_the_guard_detects_an_independent_read():
    tree = ast.parse(
        'get_value("data_source", "bigquery", "project", default="")\n'
        'os.environ.get("BIGQUERY_PROJECT")\n'
        'os.environ["BIGQUERY_PROJECT"]\n'
        '_yaml_value("data_source", "bigquery", "billing_project")\n'
    )
    assert _independent_reads(tree) == [1, 2, 3, 4]


def test_every_allowlisted_file_still_exists():
    assert [p for p in ALLOWLIST if not (REPO_ROOT / p).exists()] == []
