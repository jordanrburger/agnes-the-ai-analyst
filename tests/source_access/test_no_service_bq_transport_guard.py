import ast
import functools
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCAN_ROOTS = ("app", "src", "connectors", "services")
CALL_SYMBOLS = {"get_metadata_token", "get_bq_access", "duckdb_session"}
SQL_FUNCTION_PATTERN = re.compile(r"bigquery_(query|scan)\b")

ALLOWLIST: dict[tuple[str, str, str], str] = {
    ("app/api/admin.py", "_discover_bigquery", "get_bq_access"): "admin discovery, service identity",
    ("app/api/admin.py", "register_table_precheck", "bigquery.Client"): "admin registration precheck, service identity",
    ("app/api/admin_bigquery_test.py", "test_connection", "get_bq_access"): "admin connection test, service identity",
    ("app/api/cache_warmup.py", "_warm_schema_sync", "get_bq_access"): "startup cache warmup, service identity",
    ("app/api/health.py", "_check_bq_billing_project", "get_bq_access"): "health check, service identity",
    ("app/api/query.py", "<module>", "bigquery_query("): "deny-list token, not a transport",
    ("app/api/query.py", "_assert_select_only", "bigquery_query("): "deny-list message, not a transport",
    (
        "app/api/query.py",
        "_bq_guardrail_projects",
        "get_bq_access",
    ): "runs in passthrough too; resolves project id / rewrites SQL text only, executes nothing",
    ("app/api/query.py", "_bq_quota_and_cap_guard", "get_bq_access"): (
        "dry run only (cost estimate); its referenced tables are reused by the service-statement gate"
    ),
    ("app/api/query.py", "_assert_service_bigquery_statement", "get_bq_access"): (
        "dry run only, the service-statement gate itself (src/source_access/bq_references.py)"
    ),
    ("app/api/query.py", "_assert_service_bigquery_rows", "get_bq_access"): (
        "dry run only, the service-row admission check itself (src/source_access/bq_references.py)"
    ),
    ("src/source_access/bq_references.py", "_service_access", "get_bq_access"): (
        "dry run only: the service-row admission check asks BigQuery which tables a service row reads"
    ),
    (
        "app/api/query.py",
        "_bq_remote_execution_plan",
        "bigquery_query(",
    ): "runs in passthrough too; resolves project id / rewrites SQL text only, executes nothing",
    (
        "app/api/query.py",
        "_bq_remote_execution_plan",
        "get_bq_access",
    ): "runs in passthrough too; resolves project id / rewrites SQL text only, executes nothing",
    ("app/api/query.py", "_run_service_pushdown", "get_bq_access"): (
        "service push-down through the jobs API, gated by _assert_service_bigquery_statement in run_catalog_query before the call, gated by the two-layer service-statement classifier: no passthrough object named in the parsed text, no passthrough base table in BigQuery's dry run (src/source_access/bq_references.py); the ATTACH branch is gated by _assert_service_bigquery_rows, which refuses a service row BigQuery reports reading a passthrough table"
    ),
    ("app/api/query.py", "run_catalog_query", "get_bq_access"): (
        "policied jobs-API path gated inside _execute_policied_remote_bq, gated by the two-layer service-statement classifier: no passthrough object named in the parsed text, no passthrough base table in BigQuery's dry run (src/source_access/bq_references.py)"
    ),
    ("app/api/sync.py", "_run_sync", "get_bq_access"): "orchestrator rebuild, service identity",
    ("app/api/query.py", "_visible_columns_for.columns_of", "get_bq_access"): (
        "missing-column hint; _schema_is_read_locally skips every remote row before the call, so build_schema only "
        "reads local parquet or the system DB and no BigQuery transport runs"
    ),
    ("app/chat/data_overview_source.py", "_columns_for", "get_bq_access"): (
        "chat data overview schema, gated in _detailed: a passthrough, withheld-materialized or unresolvable "
        "BigQuery row never reaches it"
    ),
    ("app/api/v2_sample.py", "_fetch_bq_sample", "bigquery_query("): (
        "server-built SELECT over one row's own physical target; build_sample runs the two-layer service-statement "
        "classifier on that exact text first (src/source_access/bq_references.py)"
    ),
    ("app/api/v2_sample.py", "_fetch_bq_sample", "duckdb_session"): (
        "server-built SELECT over one row's own physical target; build_sample runs the two-layer service-statement "
        "classifier on that exact text first (src/source_access/bq_references.py)"
    ),
    ("app/web/catalog_view.py", "table_columns", "get_bq_access"): "catalog schema view, service identity metadata",
    (
        "connectors/bigquery/access.py",
        "_build_fresh_bq_session",
        "get_metadata_token",
    ): "metadata token for the session pool",
    ("connectors/bigquery/access.py", "_default_client_factory", "bigquery.Client"): "service client factory",
    ("connectors/bigquery/access.py", "_fetch_bq_columns_full_impl", "bigquery_query("): "metadata, service identity",
    ("connectors/bigquery/access.py", "_fetch_bq_columns_full_impl", "duckdb_session"): "metadata, service identity",
    (
        "connectors/bigquery/access.py",
        "_refresh_bq_secret",
        "get_metadata_token",
    ): "metadata token refresh for the session pool",
    ("connectors/bigquery/extractor.py", "_detect_table_type", "bigquery_query("): "connector extractor",
    ("connectors/bigquery/extractor.py", "_init_extract_locked", "bigquery_query("): "connector extractor",
    ("connectors/bigquery/extractor.py", "_init_extract_locked", "get_metadata_token"): "connector extractor",
    (
        "connectors/bigquery/extractor.py",
        "_wrap_admin_sql_for_jobs_api",
        "bigquery_query(",
    ): "connector extractor, materialization",
    (
        "connectors/bigquery/extractor.py",
        "materialize_query",
        "bigquery_query(",
    ): "admin SQL of a materialized row; materialize_query is gated by the two-layer service-statement classifier: no passthrough object named in the parsed text, no passthrough base table in BigQuery's dry run, no INFORMATION_SCHEMA (src/source_access/bq_references.py)",
    (
        "connectors/bigquery/extractor.py",
        "materialize_query._copy_attempt",
        "duckdb_session",
    ): "admin SQL of a materialized row; materialize_query is gated by the two-layer service-statement classifier: no passthrough object named in the parsed text, no passthrough base table in BigQuery's dry run, no INFORMATION_SCHEMA (src/source_access/bq_references.py)",
    ("connectors/bigquery/metadata.py", "fetch", "get_bq_access"): "metadata refresh, service identity",
    (
        "src/access_policy_validate.py",
        "_reject_sql_string_table_functions",
        "bigquery_query(",
    ): "deny-list message, not a transport",
    ("src/db.py", "_reattach_remote_extensions", "get_metadata_token"): (
        "orchestrator rebuild, and read connections while a service-mode BigQuery table exists; the read guard "
        "refuses a statement naming a passthrough table by catalog name or BigQuery path (read with DuckDB's own "
        "tokenizer, and refused when a reading cannot be produced and it names a protected part), and "
        "every query path refuses a service row whose BigQuery view reads a passthrough table before execution"
    ),
    ("src/orchestrator.py", "SyncOrchestrator._attach_remote_extensions", "get_metadata_token"): "orchestrator rebuild",
    ("src/remote_query.py", "<module>", "bigquery_query("): "deny-list pattern, not a transport",
    ("src/remote_query.py", "<module>", "bigquery_scan("): "deny-list pattern, not a transport",
    (
        "src/remote_query.py",
        "RemoteQueryEngine._get_bq_client",
        "get_bq_access",
    ): (
        "hybrid sub-queries; register_bq runs the two-layer service-statement classifier first: no passthrough "
        "object named in the parsed text, no passthrough base table in BigQuery's dry run, no INFORMATION_SCHEMA "
        "(src/source_access/bq_references.py)"
    ),
    (
        "src/repositories/usage.py",
        "_configured_bq_data_project",
        "get_bq_access",
    ): "config lookup of the data project, no query",
    ("connectors/bigquery/delegated.py", "user_bq_access", "get_bq_access"): "person's delegated credential",
    (
        "connectors/bigquery/delegated.py",
        "user_bq_access._client_factory",
        "bigquery.Client",
    ): "person's delegated credential",
}

_REFS = "tests/source_access/test_service_bq_references.py"
_VIEWS = "tests/source_access/test_service_view_over_passthrough.py"
_PUSH_DOWN = f"{_REFS}::test_query_service_path_refuses_a_passthrough_table_bigquery_reports"
_EVERY_BRANCH = f"{_VIEWS}::test_query_refuses_a_service_view_over_a_passthrough_table_on_every_branch"

BEHAVIOUR: dict[tuple[str, str, str], tuple[str, ...]] = {
    ("app/api/query.py", "_bq_quota_and_cap_guard", "get_bq_access"): (_PUSH_DOWN,),
    ("app/api/query.py", "_assert_service_bigquery_statement", "get_bq_access"): (_PUSH_DOWN,),
    ("app/api/query.py", "_assert_service_bigquery_rows", "get_bq_access"): (_EVERY_BRANCH,),
    ("src/source_access/bq_references.py", "_service_access", "get_bq_access"): (
        f"{_VIEWS}::test_mcp_per_table_refuses_a_service_view_over_a_passthrough_table",
        f"{_VIEWS}::test_hybrid_main_sql_refuses_a_service_view_over_a_passthrough_table",
    ),
    ("app/api/query.py", "_run_service_pushdown", "get_bq_access"): (_PUSH_DOWN, _EVERY_BRANCH),
    ("app/api/query.py", "run_catalog_query", "get_bq_access"): (
        f"{_REFS}::test_policied_service_path_refuses_a_passthrough_table",
    ),
    ("app/api/v2_sample.py", "_fetch_bq_sample", "bigquery_query("): (
        f"{_REFS}::test_v2_sample_of_a_service_row_over_a_passthrough_table_is_not_read_as_service",
        f"{_VIEWS}::test_a_catalog_sample_of_a_service_view_over_a_passthrough_table_is_refused",
    ),
    ("app/api/v2_sample.py", "_fetch_bq_sample", "duckdb_session"): (
        f"{_VIEWS}::test_a_catalog_sample_of_a_service_view_over_a_passthrough_table_is_refused",
    ),
    ("connectors/bigquery/extractor.py", "materialize_query", "bigquery_query("): (
        f"{_REFS}::test_materialize_refuses_admin_sql_over_a_passthrough_table",
    ),
    ("connectors/bigquery/extractor.py", "materialize_query._copy_attempt", "duckdb_session"): (
        f"{_REFS}::test_materialize_refuses_admin_sql_over_a_passthrough_table",
    ),
    ("src/remote_query.py", "RemoteQueryEngine._get_bq_client", "get_bq_access"): (
        f"{_REFS}::test_hybrid_registration_refuses_a_passthrough_table_behind_a_comment",
    ),
    ("app/chat/data_overview_source.py", "_columns_for", "get_bq_access"): (
        "tests/test_chat_data_overview_source.py::test_passthrough_withholds_bigquery_columns_without_a_service_schema_read",
        "tests/test_chat_data_overview_source.py::test_an_unresolvable_enforcement_mode_withholds_bigquery_columns",
    ),
    ("src/db.py", "_reattach_remote_extensions", "get_metadata_token"): (
        "tests/source_access/test_read_guard.py::test_the_guard_never_returns_a_passthrough_row_through_a_comment_split_path",
        "tests/source_access/test_read_guard.py::test_a_statement_that_desyncs_the_text_maskers_is_refused",
        (
            "tests/source_access/test_hybrid_main_sql_guard.py::"
            "test_hybrid_main_sql_never_returns_a_passthrough_row_through_a_comment_split_path"
        ),
        _EVERY_BRANCH,
    ),
}

_GATED = re.compile(r"\b(gated|guard|gate|admission|classifier)\b", re.IGNORECASE)

STALE_MESSAGE = (
    "Allowlist entry {entry} no longer matches any call site. Remove it from ALLOWLIST so the list cannot rot."
)
NEW_SITE_MESSAGE = (
    "New service-identity BigQuery transport {site}. Under passthrough enforcement a "
    "person's own credential must be used: route the read through src/source_access/ "
    "(see spec section 3.1, docs/superpowers/specs/2026-09-30-source-native-permissions-design.md). "
    "If this really is a service-mode-only path, add (file, function, symbol) to ALLOWLIST "
    "with an honest reason."
)


def _is_test_file(path: Path) -> bool:
    return path.name.startswith("test_") or path.name == "conftest.py" or "tests" in path.relative_to(REPO_ROOT).parts


def _docstring_nodes(tree: ast.AST) -> set[int]:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                ids.add(id(body[0].value))
    return ids


def _resolve_symbol(node: ast.AST, modules: set[str], names: dict[str, str]) -> str | None:
    if isinstance(node, ast.Name):
        return names.get(node.id)
    if isinstance(node, ast.Attribute):
        if node.attr in CALL_SYMBOLS:
            return node.attr
        chain = _attribute_chain(node.value)
        if node.attr == "Client" and chain and (chain[-1] in modules or chain[-3:] == ["google", "cloud", "bigquery"]):
            return "bigquery.Client"
    return None


def _bigquery_aliases(tree: ast.AST) -> tuple[set[str], dict[str, str]]:
    modules = {"bigquery"}
    names = {symbol: symbol for symbol in CALL_SYMBOLS}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                local = alias.asname or alias.name
                if node.module == "google.cloud" and alias.name == "bigquery":
                    modules.add(local)
                if node.module == "google.cloud.bigquery" and alias.name == "Client":
                    names[local] = "bigquery.Client"
                if alias.name in CALL_SYMBOLS:
                    names[local] = alias.name
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "google.cloud.bigquery" and alias.asname:
                    modules.add(alias.asname)
    assignments = [
        (target.id, node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name)
    ]
    changed = True
    while changed:
        changed = False
        for local, value in assignments:
            symbol = _resolve_symbol(value, modules, names)
            if symbol and names.get(local) != symbol:
                names[local] = symbol
                changed = True
    return modules, names


def _attribute_chain(node: ast.AST) -> list[str]:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return list(reversed(parts))


class _SiteCollector(ast.NodeVisitor):
    def __init__(self, relative_file: str, docstrings: set[int], modules: set[str], names: dict[str, str]):
        self.relative_file = relative_file
        self.modules = modules
        self.names = names
        self.docstrings = docstrings
        self.scope: list[str] = []
        self.sites: set[tuple[str, str, str]] = set()

    def _record(self, symbol: str) -> None:
        function = ".".join(self.scope) or "<module>"
        self.sites.add((self.relative_file, function, symbol))

    def _visit_scope(self, node: ast.AST) -> None:
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_ClassDef = _visit_scope
    visit_FunctionDef = _visit_scope
    visit_AsyncFunctionDef = _visit_scope

    def visit_Call(self, node: ast.Call) -> None:
        symbol = _resolve_symbol(node.func, self.modules, self.names)
        if symbol:
            self._record(symbol)
        if (
            isinstance(node.func, ast.Name)
            and node.func.id == "getattr"
            and len(node.args) >= 2
            and isinstance(node.args[1], ast.Constant)
            and node.args[1].value in CALL_SYMBOLS
        ):
            self._record(node.args[1].value)
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str) and id(node) not in self.docstrings:
            for function in set(SQL_FUNCTION_PATTERN.findall(node.value)):
                self._record(f"bigquery_{function}(")


def _scan_tree(tree: ast.AST, relative_file: str) -> set[tuple[str, str, str]]:
    modules, names = _bigquery_aliases(tree)
    collector = _SiteCollector(relative_file, _docstring_nodes(tree), modules, names)
    collector.visit(tree)
    return collector.sites


def _scan_source(source: str, relative_file: str) -> set[tuple[str, str, str]]:
    return _scan_tree(ast.parse(source), relative_file)


_NEEDLES = ("bigquery", *sorted(CALL_SYMBOLS))
_CARRIERS = {ast.Constant: "value", ast.Name: "id", ast.Attribute: "attr", ast.alias: "name", ast.ImportFrom: "module"}


def _may_name_a_transport(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        field = _CARRIERS.get(type(node))
        value = getattr(node, field) if field else None
        if isinstance(value, str) and any(needle in value for needle in _NEEDLES):
            return True
    return False


@functools.cache
def _collect_sites() -> frozenset[tuple[str, str, str]]:
    sites: set[tuple[str, str, str]] = set()
    for root in SCAN_ROOTS:
        for path in sorted((REPO_ROOT / root).rglob("*.py")):
            if _is_test_file(path):
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            if _may_name_a_transport(tree):
                sites |= _scan_tree(tree, path.relative_to(REPO_ROOT).as_posix())
    return frozenset(sites)


def test_no_new_service_identity_bigquery_transport():
    new_sites = sorted(_collect_sites() - set(ALLOWLIST))
    assert not new_sites, "\n".join(NEW_SITE_MESSAGE.format(site=site) for site in new_sites)


def test_allowlist_has_no_stale_entries():
    stale = sorted(set(ALLOWLIST) - _collect_sites())
    assert not stale, "\n".join(STALE_MESSAGE.format(entry=entry) for entry in stale)


def test_every_allowlist_entry_carries_a_reason():
    assert all(reason.strip() for reason in ALLOWLIST.values())


BYPASS_SNIPPETS = {
    "import_alias": (
        "from connectors.bigquery.access import get_bq_access as gba\ndef f():\n    return gba()\n",
        ("m.py", "f", "get_bq_access"),
    ),
    "metadata_alias": (
        "from connectors.bigquery.auth import get_metadata_token as tok\ndef f():\n    return tok()\n",
        ("m.py", "f", "get_metadata_token"),
    ),
    "local_rebinding": (
        "from connectors.bigquery.access import get_bq_access\ndef f():\n    g = get_bq_access\n    return g()\n",
        ("m.py", "f", "get_bq_access"),
    ),
    "chained_rebinding": (
        "from x import get_bq_access\na = get_bq_access\nb = a\ndef f():\n    return b()\n",
        ("m.py", "f", "get_bq_access"),
    ),
    "getattr_constant": (
        "def f(mod):\n    return getattr(mod, 'get_bq_access')()\n",
        ("m.py", "f", "get_bq_access"),
    ),
    "attribute_rebinding": (
        "def f(access):\n    s = access.duckdb_session\n    return s()\n",
        ("m.py", "f", "duckdb_session"),
    ),
    "module_alias_client": (
        "from google.cloud import bigquery as bq\ndef f():\n    return bq.Client()\n",
        ("m.py", "f", "bigquery.Client"),
    ),
    "client_import_alias": (
        "from google.cloud.bigquery import Client as C\ndef f():\n    return C()\n",
        ("m.py", "f", "bigquery.Client"),
    ),
    "sql_string_in_fstring": (
        "def f(t):\n    return f\"SELECT * FROM bigquery_scan('{t}')\"\n",
        ("m.py", "f", "bigquery_scan("),
    ),
}


@pytest.mark.parametrize("name", sorted(BYPASS_SNIPPETS))
def test_scanner_detects_bypass_form(name):
    source, expected = BYPASS_SNIPPETS[name]
    assert expected in _scan_source(source, "m.py")


def test_every_gated_transport_names_the_test_that_proves_its_refusal():
    unproven = sorted(entry for entry, reason in ALLOWLIST.items() if _GATED.search(reason) and entry not in BEHAVIOUR)
    assert not unproven, (
        "An allowlisted service transport claims a gate but names no behavioural test proving a statement over a "
        f"passthrough table is refused through it; add it to BEHAVIOUR: {unproven}"
    )


def _calls_named(tree: ast.AST, name: str) -> list[ast.Call]:
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            called = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
            if called == name:
                found.append(node)
    return found


def test_every_delegated_read_names_its_chat_session_explicitly():
    callers = []
    for root in SCAN_ROOTS:
        for path in (REPO_ROOT / root).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for call in _calls_named(tree, "user_bq_access"):
                callers.append((str(path.relative_to(REPO_ROOT)), call))
    assert callers
    for path, call in callers:
        assert any(kw.arg == "session_id" for kw in call.keywords), f"{path}:{call.lineno} omits session_id="


def test_the_session_is_claimed_private_once_the_token_is_in_hand():
    source = (REPO_ROOT / "connectors/bigquery/delegated.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "user_bq_access")
    claim = _calls_named(fn, "claim_private")
    token = _calls_named(fn, "get_valid_access_token")
    assert claim and token
    assert token[0].lineno < claim[0].lineno
    run = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "run_user_query_to_arrow")
    reclaim = _calls_named(run, "claim_private")
    fetch = _calls_named(run, "to_arrow")
    assert reclaim and fetch and reclaim[0].lineno > fetch[0].lineno
