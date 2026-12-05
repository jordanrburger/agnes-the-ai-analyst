"""The access-policy surface ratchet (table access policies design doc §8,
§23.2; plan Task 13; issue #2147 backlog item 5) -- the one acceptance gate
for the whole feature.

Tasks 7-9 wired specific, hand-picked surfaces (``/api/query``, the
``table_id``-shaped surfaces, ``/api/v2/schema``) against the resolver in
``src/access_policy.py``. A hand-written list of "the surfaces that read
table data" is exactly the shape that produced #513/#518 (the DuckDB/PG
backend-split bug class ``tests/test_backend_split_guard.py`` ratchets) and
the spec's own §8 opening: a first draft that called six surfaces exhaustive
was not, "and the proposed test derived from the same hand-written list
would have inherited the blind spot by construction."

So this is a RATCHET, not a list, same shape as ``test_backend_split_guard.py``:

1. Statically scan every ``.py`` file under ``app/api/`` (recursively),
   ``app/web/router.py``, ``services/``, ``app/worker/``, ``app/chat/``,
   ``cli/``, and ``src/`` (excluding ``src/access_policy*.py`` itself --
   the resolver's own modules, which obviously reference their own target
   primitives throughout -- and anything under ``tests/``) for a call to
   one of the functions that read a *registered table's* rows/columns or
   the RBAC gate in front of them --
   ``can_access_table`` / ``get_accessible_tables`` / ``get_analytics_db_readonly``
   / ``profile_repo`` (table_profiles -- §11's "sharper leak": min/max/
   sample_values/top_values) -- or a raw local-parquet read
   (``read_parquet(...)`` / the shared ``LOCAL_PARQUET_READ_EXPR`` constant).
   Each hit is keyed ``"{relpath}::{enclosing_function}"`` -- the function
   TEXTUALLY containing the call, mirroring ``test_backend_split_guard.py``'s
   own ``scan_raw_state_sql`` detector, not a full call-graph resolution
   (which this codebase's helper-delegation style -- route handler calls a
   shared builder calls a private helper -- makes far too fragile to trust
   mechanically; a human still has to read each surface once to classify it,
   exactly as the backend-split guard's own module docstring says).
2. Every discovered node must be in exactly one of ``COVERED`` (its own body
   also calls one of the resolver's four functions -- ``policied_relation``,
   ``rewrite_sql``, ``policied_from_sql``, ``effective_schema``, from
   ``src/access_policy.py``) or ``EXEMPT`` (a one-line justification comment
   sits next to every entry below). An unclassified node fails the test,
   naming it -- so a brand new read surface is a blocking failure until
   someone classifies it, not a silent gap.
3. Both lists are checked for STALE entries too (mirroring
   ``test_backend_split_guard.py``'s own "allow-list has no stale entries"
   tests): once a node is removed or renamed, its entry must be deleted, so
   the two sets stay an honest description of the current codebase rather
   than accreting dead references.

Three proxy surfaces spec §8 names by hand are deliberately NOT scanned nodes
here, and this is not an oversight -- see the comment block at the bottom of
this file ("Manual audit of the three proxy surfaces...") for why each is
out of this file's scope and what was actually checked instead.
"""

from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

# `app/api/**` recursively (per the task's own file-scope instruction) plus
# the single `app/web/router.py` file -- web pages elsewhere in `app/web/`
# render admin/catalog/library chrome, not table row/column data, and are
# out of this ratchet's stated scope.
#
# Issue #2147 backlog item 5 widened the scan to every other place a caller
# principal could plausibly reach a registered table's rows/columns: the
# standalone services (`services/`), the worker/job-kind surface
# (`app/worker/`), the chat/agent runtime (`app/chat/`), the analyst CLI
# (`cli/`), and the rest of the core engine (`src/`) -- the same reasoning
# that first flagged this file's own blind spot: a hand-picked surface list
# is exactly the shape that misses a class of surface entirely, not just one
# member of an already-known class. `src/access_policy*.py` (the resolver's
# own modules) are excluded from the `src/` scan -- they reference their own
# target primitives throughout by construction, which would flood this
# ratchet with matches on the very code THAT IS the enforcement point, not a
# read surface it protects.
_SCAN_ROOTS = (
    REPO_ROOT / "app" / "api",
    REPO_ROOT / "app" / "web" / "router.py",
    REPO_ROOT / "app" / "web" / "server_routes.py",
    # `app/web/` is NOT scanned wholesale, but a module that holds a policy
    # enforcement point has to be — otherwise extracting a filter out of
    # `router.py` into a helper silently moves it outside this ratchet's
    # view, which is the blind spot this file's own docstring is about.
    # `catalog_view.table_columns` is where the column list's
    # `effective_schema` filter lives now (#2258).
    REPO_ROOT / "app" / "web" / "catalog_view.py",
    REPO_ROOT / "app" / "web" / "route_helpers.py",
    # `library_page`'s row-gathering body (incl. its `get_accessible_tables`
    # call, see the EXEMPT entry below) moved here wholesale -- the same
    # "extraction must not silently leave this ratchet's view" reasoning as
    # `catalog_view.py` above (desktop-web IA parity, task 1).
    REPO_ROOT / "app" / "library_model.py",
    # `app/services/` holds the query-reach rule the chat landing and the
    # memory follow-up chip share (`chat_reach.queryable_tables`, spec
    # 2026-09-16 §2.3) — extracted out of `router.py`, so it is scanned for
    # the same reason `catalog_view.py` above is.
    REPO_ROOT / "app" / "services",
    REPO_ROOT / "services",
    REPO_ROOT / "app" / "worker",
    REPO_ROOT / "app" / "chat",
    REPO_ROOT / "cli",
    REPO_ROOT / "src",
)

# Excluded from the `src/` scan root above -- see the comment there. `tests/`
# is not itself a scan root (never listed in `_SCAN_ROOTS`) so it needs no
# runtime filter; `src/access_policy*.py` DOES need one, since it lives
# inside the `src/` root being scanned.
_EXCLUDED_SRC_MODULE_PREFIX = "access_policy"

# The four RBAC/data-read primitives a route touches on the way to a
# registered table's rows or columns (src/rbac.py + src/repositories, plus
# the raw-parquet-read constant every `table_id`-shaped surface's local
# branch uses). Deliberately does NOT include `get_accessible_ids` (the
# GENERIC resource_grants gate used for non-TABLE resource types --
# DATA_PACKAGE, RECIPE, COLLECTION, ...) or `can_access`/`can_access_session`
# -- those answer "can this caller see this ENTITY exists", not "does this
# response carry a registered table's row/column content", and including
# them would flood this ratchet with routes that have nothing to do with
# table data (recipe detail pages, collection sharing, ...).
_TARGET_CALL_NAMES = frozenset(
    {
        "can_access_table",
        "get_accessible_tables",
        "get_analytics_db_readonly",
        "profile_repo",
    }
)

# The resolver's own four functions (src/access_policy.py) -- documented
# here only (never re-derived by a second AST pass): whether a COVERED
# node's body calls one of these, possibly through one same-file private
# helper (`v2_schema.py::build_schema` -> `_apply_effective_schema` ->
# `effective_schema`), is verified by reading the source once, the same way
# every `COVERED` classification below was reached, not mechanically
# reconstructed from a call graph this codebase's helper-delegation style
# would make fragile to trust.
RESOLVER_FUNCTIONS = ("policied_relation", "rewrite_sql", "policied_from_sql", "effective_schema")


def _rel(p: Path) -> str:
    p = p.resolve()
    try:
        return p.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        # Outside the repo (a tmp_path fixture in the meta-tests below) --
        # key by its absolute path; it will never match a real classification
        # entry, matching test_backend_split_guard.py's own fallback.
        return p.as_posix()


def _files_to_scan() -> list[Path]:
    out: list[Path] = []
    src_root = REPO_ROOT / "src"
    for root in _SCAN_ROOTS:
        if root.is_dir():
            for path in sorted(root.rglob("*.py")):
                # The resolver's own modules (src/access_policy.py,
                # src/access_policy_validate.py, ...) reference their own
                # target primitives throughout -- see _SCAN_ROOTS's comment.
                if root == src_root and path.parent == src_root and path.stem.startswith(_EXCLUDED_SRC_MODULE_PREFIX):
                    continue
                out.append(path)
        else:
            out.append(root)
    return out


def _enclosing_function_map(tree: ast.AST) -> dict[ast.AST, str]:
    """``{node: enclosing_function_name}`` for every node in ``tree``,
    ``"<module>"`` for anything at module scope. Mirrors
    ``test_backend_split_guard.py``'s ``scan_raw_state_sql`` walker exactly
    -- the innermost ``def``/``async def`` TEXTUALLY containing the node,
    not a call-graph resolution.
    """
    parents: dict[ast.AST, str] = {}

    def walk(node: ast.AST, fname: str) -> None:
        for child in ast.iter_child_nodes(node):
            cf = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else fname
            parents[child] = cf
            walk(child, cf)

    parents[tree] = "<module>"
    walk(tree, "<module>")
    return parents


def _call_name(node: ast.Call) -> str | None:
    """Bare-name call target (``foo(...)``), or ``None`` for a method/
    attribute call (``x.foo(...)``) -- every target symbol here is imported
    and called by its bare name throughout this codebase (``can_access_table
    (user, table_id, conn)``, ``profile_repo().get(...)`` -- the CALL this
    matches is ``profile_repo()`` itself, a bare name; ``.get(...)`` is a
    separate, uninteresting attribute call on its result)."""
    if isinstance(node.func, ast.Name):
        return node.func.id
    return None


def _string_literal_text(node: ast.AST) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str))
    return ""


def scan_policy_relevant_nodes(files: list[Path] | None = None) -> dict[str, set[str]]:
    """``{"relpath::function": {matched_symbol, ...}}`` for every function
    that calls a target RBAC/data-read primitive, references the shared
    ``LOCAL_PARQUET_READ_EXPR`` local-parquet-read constant, or contains a
    string literal naming ``read_parquet(`` directly (some call sites splice
    the escaped path into an f-string instead of using the shared constant --
    ``v2_sample.py``/``v2_scan.py``'s policied branches do this on purpose,
    see ``src/access_policy.py::policied_from_sql``'s own docstring)."""
    found: dict[str, set[str]] = {}
    for path in files if files is not None else _files_to_scan():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, OSError, UnicodeDecodeError):
            continue
        parents = _enclosing_function_map(tree)
        rel = _rel(path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = _call_name(node)
                if name in _TARGET_CALL_NAMES:
                    found.setdefault(f"{rel}::{parents.get(node, '<module>')}", set()).add(name)
            elif isinstance(node, ast.Name) and node.id == "LOCAL_PARQUET_READ_EXPR":
                found.setdefault(f"{rel}::{parents.get(node, '<module>')}", set()).add("LOCAL_PARQUET_READ_EXPR")
            elif isinstance(node, (ast.Constant, ast.JoinedStr)) and "read_parquet(" in _string_literal_text(node):
                found.setdefault(f"{rel}::{parents.get(node, '<module>')}", set()).add("read_parquet_literal")
    return found


# ---------------------------------------------------------------------------
# COVERED -- the node's own body calls one of the resolver's four functions
# (directly, or through exactly one same-file private helper -- noted where
# that applies). Each entry names which Task wired it and, for the two fixed
# in THIS task, what was wrong before.
# ---------------------------------------------------------------------------

COVERED: frozenset[str] = frozenset(
    {
        # Task 7 -- rewrite_sql substitutes every policied table reference
        # in the caller's own SQL text before it reaches DuckDB. The body of
        # `POST /api/query` (execute_query) lives in run_catalog_query, which
        # the route and the Artifacts live-data runner both call.
        "app/api/query.py::run_catalog_query",
        "app/api/query.py::run_remote_select_to_arrow",
        # Task 8 -- table_id-shaped surfaces: policied_relation +
        # policied_from_sql build the FROM clause (these have no caller SQL
        # tree to rewrite). The BQ live-query branch of each (`_fetch_bq_sample`
        # / `run_scan`'s `use_bq` branch) had NO enforcement at all until this
        # task -- Task 10 only wired `policied_relation(dialect="bigquery")`
        # into `/api/query`'s AST-rewrite surface, never into these two; see
        # the `# Task 13` comments at the call sites for the fail-closed fix
        # and the follow-up TODO for full BigQuery jobs-API wiring.
        "app/api/v2_sample.py::build_sample",
        "app/api/v2_sample.py::_fetch_policied_remote_view_sample",
        "app/api/v2_scan.py::run_scan",
        "app/api/mcp_per_table.py::query_table",
        # Task 9 -- build_schema calls can_access_table directly and routes
        # the policied case through `_apply_effective_schema` (a same-file,
        # single-call-site private helper) -> `effective_schema`.
        "app/api/v2_schema.py::build_schema",
        # Task 13 -- app/api/catalog.py's profile endpoints called
        # profile_repo() directly and returned the stored profile
        # (min/max/sample_values/top_values -- §11's "sharper leak")
        # completely unfiltered by any policy on the table. Both now call
        # `policied_relation` to decide admin-bypass vs. suppress.
        "app/api/catalog.py::get_table_profile",
        "app/api/catalog.py::refresh_profile",
        "app/web/catalog_view.py::table_columns",
        # Task 17 -- the effective-access self-audit (§10.2): GET
        # /api/me/effective-access and GET /api/admin/users/{id}/effective-
        # access report a per-table `policy` diagnosis (applies/rows_visible/
        # reason). `_table_access_diagnoses` calls `get_accessible_tables` to
        # get the STACK-GATED table set, then for each row calls the
        # same-file `_table_policy_diagnosis`, which calls `policied_relation`
        # directly. `_count_through_relation` doesn't call the resolver
        # itself -- it takes an ALREADY-RESOLVED `PoliciedRelation` from its
        # one caller (`_table_policy_diagnosis`) and executes ONLY that
        # relation's own SQL (never a raw, unfiltered read of the table) --
        # the same "operates on a pre-resolved relation, not a fresh read"
        # shape as `src/access_policy.py::policied_from_sql` itself.
        "app/api/access.py::_table_access_diagnoses",
        "app/api/access.py::_count_through_relation",
        # K3 (RLS review #1979) -- an attachment binary belongs to exactly
        # one row of its catalogue table, and table-level RBAC
        # (`can_access_table`) only answers "can this caller read the
        # table at all", not "is this specific row in their policied
        # slice". `download_attachment` now calls the same-file
        # `_row_visible_under_access_policy` before any catalogue/
        # filesystem work, which itself calls `policied_relation` directly
        # (and, only for a policied table, runs a bound existence check
        # through the resolved relation) -- mirroring the
        # `_count_through_relation` shape above: operates on an
        # already-resolved `PoliciedRelation`, executed against the SAME
        # analytics connection the table's master view already lives on
        # under its own registry name, no `policied_from_sql` wrap needed.
        "app/api/attachments.py::download_attachment",
        "app/api/attachments.py::_row_visible_under_access_policy",
        "src/organisation_list.py::list_rows",
    }
)

# ---------------------------------------------------------------------------
# EXEMPT -- never calls the resolver; each entry's comment is the
# justification the ratchet exists to demand. Grouped by shape, not by file,
# because the justification classes repeat across files.
# ---------------------------------------------------------------------------

EXEMPT_WITH_REASON: dict[str, str] = {
    "app/services/claude_enterprise_activity.py::_granted": (
        "asks only whether a caller may read a registered Claude Enterprise table, to pick the one to read; it reads "
        "no row, column or value, and every row is then read through policied_relation in _governed_source"
    ),
    "app/services/claude_enterprise_activity.py::read_claude_enterprise_activity": (
        "opens the read-only analytics connection and hands it to _usage and _engagement, which read rows only "
        "through _governed_source, where policied_relation applies the table's row policy"
    ),
    "app/services/claude_enterprise_activity.py::read_seat_tokens_by_email": (
        "opens the read-only analytics connection and reads rows only through _governed_source, where "
        "policied_relation applies the table's row policy"
    ),
    "app/api/library_collection_file.py::_file_tables": (
        "asks only which derived tables of a Library file a caller may read, to list their ids and query names on "
        "the file page; it reads no row, column or value"
    ),
    "cli/commands/admin_autodoc.py::autodoc_tables": (
        "operator-run CLI with no principal; it sends stored sample rows to an LLM for a description everyone sees, "
        "so _skip_reason skips every table with a policy before its profile is read"
    ),
    "app/api/knowledge_topics.py::_definitions": (
        "asks only which tables a caller may read, to decide which metric definitions Brain shows them; it reads no "
        "row, column or value, and returns definition names and synonyms only"
    ),
    "src/company_decisions/open_items.py::_readable_metrics": (
        "asks only which tables a caller may read, to decide which metric definitions a decision card may compare "
        "with memory; it reads no row, column or value, and returns metric names, synonyms and descriptions only"
    ),
    "app/services/home_metric_numbers.py::_allowed": (
        "asks only which tables a caller may read, to decide which metrics the Home dialog offers; it reads no row, "
        "column or value, and the metric's value is read through run_catalog_query, which applies the policies"
    ),
    "app/api/semantic_models.py::_table_reader": (
        "asks only whether a caller may read a table, to hide that table's id from a semantic model dataset they "
        "cannot read; it reads no row, column or value"
    ),
    "app/services/semantic_model_overview.py::dataset_table": (
        "asks only whether a caller may read the table a dataset is linked to, to hide its id on the model page; it "
        "reads no row, column or value"
    ),
    "app/api/semantic_models.py::_select_candidates": (
        "asks only whether the semantic-drafter identity may read each uncovered table, to skip the ones it cannot; "
        "it reads no row, column or value, never drafts a table with a policy (draftable), and the drafting session "
        "it starts queries through the policied paths"
    ),
    "src/semantic_drafter_access.py::drafter_access": (
        "asks only whether the semantic-drafter identity may read each uncovered table, to list the ones it cannot "
        "for admins; it returns table ids and package names and reads no row, column or value"
    ),
    "src/source_anchors.py::_table_reader": (
        "turns the caller's accessible table ids into the table anchors whose graph claims they may use; it returns "
        "table ids only and reads no row, column or value. A table anchor says only 'may read this table': table "
        "rows stay out of the graph, so a row filter or column mask has nothing to apply to"
    ),
    "src/organisation_list.py::may_read_table": (
        "answers one yes or no for the whole Entity List: whether the caller may read the list table. Its callers "
        "refuse a table that carries an access policy or is internal first, so no row filter or column mask is ever "
        "bypassed; it returns no row, column or value"
    ),
    "src/people/also_owns.py::_metrics": (
        "asks only which tables a caller may read, to decide which of a person's metrics their card lists; it reads "
        "no row, column or value and returns metric ids and display names only"
    ),
    "src/source_anchors.py::_metric_reader": (
        "mirrors the metric API's rule from the caller's accessible table ids and each metric's declared table names: "
        "it returns metric ids only and reads no row, column or value. Only a metric's display name enters the graph"
    ),
    "app/api/cant_answer.py::_readable_tables": (
        "checks that each table a Can't-Answer Report names is registered and that the calling credential may "
        "read it, and refuses the report otherwise; it returns table ids only and reads no row, column or value"
    ),
    "app/api/query.py::_allowed_tables_for_gates": (
        "computes the registry-id set the SQL gates compare references against: get_accessible_tables as is, or "
        "the explicit list of registered ids when a full-surface admin's paused elevation withdrew the admin "
        "bypass while their table visibility stayed whole; it returns ids only and reads or returns no row, "
        "column or value, and every read it feeds (execute_query, run_remote_select_to_arrow) is COVERED"
    ),
    "src/ingest/collection_lock.py::master_view_error": (
        "runs a SELECT 1 ... LIMIT 0 existence probe against the master view of a table the ingest worker has "
        "just written and returns only None or a fixed status code; no row, column or value reaches any caller, "
        "and it has no principal to filter by"
    ),
    "src/ingest/spreadsheet.py::_open_xlsx_in_worker": (
        "reads a private temporary parquet created from the caller's new workbook. It stages the result for "
        "ingestion without querying any registered table or serving stored values to a caller"
    ),
    "src/ingest/tabular.py::existing_xlsx_schemas": (
        "reads only column names and types with DESCRIBE to check an existing workbook's schema during "
        "replacement. It reads no values, and the schema it returns stays internal to ingestion"
    ),
    "src/ingest/tabular.py::ingest_tabular": (
        "counts rows in a private temporary parquet built from the incoming upload before publication. It "
        "does not read the previous registered table or return any rows to the caller"
    ),
    "src/semantic/metric_approval.py::table_column_types": (
        "reads only the parquet column names and types (DESCRIBE) of a registered table for the metric approval "
        "check; it returns no row, value or masked column content"
    ),
    "src/source_access/refusals.py::tables_visible_to": (
        "decides whether a source-access refusal may name tables by comparing registry ids and names against "
        "the caller's granted ids; it returns a bool and reads or returns no row, column or value"
    ),
    "src/source_access/catalog_names.py::readable_catalog_names": (
        "maps warehouse paths in a refused statement to the catalog names of registered tables the caller is "
        "granted, by comparing registry locations against the caller's grants; it returns names only and reads "
        "or returns no row, column or value"
    ),
    "src/source_access/catalog_names.py::addable_catalog_names": (
        "maps warehouse paths in a refused statement to registered tables the caller cannot read yet and the Data "
        "Packages they can add to reach them, by comparing registry locations against grants; it returns names "
        "only and reads or returns no row, column or value"
    ),
    "src/source_access/catalog_names.py::_rewritten_paths": (
        "replaces warehouse paths in a statement with the catalog names of registered tables the caller is "
        "granted, before any check reads it; it returns statement text only, and the rewritten statement then "
        "runs through the same policy-covered query path as one typed with catalog names"
    ),
    "app/api/metric_approvals.py::_authorize": (
        "refuses a metric approval action when the caller cannot reach the metric's registered tables; it "
        "compares registry table names against the caller's grants and reads or returns no row, column or value"
    ),
    "app/api/certified_queries.py::__init__": (
        "resolves the caller's accessible table ids to decide which certified queries are visible; it returns "
        "ids only and reads or returns no row, column or value"
    ),
    "app/api/metric_catalog.py::_allowed_tables": (
        "turns the caller's accessible table ids into the set that gates which metrics the catalog lists; it "
        "returns ids only and reads or returns no row, column or value"
    ),
    "src/semantic/metric_approval.py::table_column_names": (
        "reads a registered table's profiled column names to check that an approval contract names existing "
        "columns; it returns names only, never a row or value, to a caller already gated on the table"
    ),
    "app/services/agent_recipient_reach.py::_visibility": (
        "decides whether an attached item's name may be shown to the caller by comparing item ids against the "
        "caller's own grants; it returns a predicate and reads or returns no row, column or value"
    ),
    "src/rbac.py::unsubscribed_package_hint": (
        "names the data packages already granted to the caller that carry a table they cannot read yet, by "
        "comparing registry ids against the caller's grants and stack; it returns a table id and package ids "
        "and names only and reads or returns no row, column or value"
    ),
    "src/table_retirement.py::retired_denial": (
        "builds the refusal for a retired table and checks whether the caller may read its successor, so the "
        "message names the successor only to a caller who can read it; it returns table ids and the admin's "
        "note and reads or returns no row, column or value"
    ),
    "app/worker/kinds_memory_checks.py::_catalog": (
        "narrows the table ids memory-check drafting may name to the ones the check runner account is granted, "
        "by comparing registry ids against that account's grants; it returns ids only and reads or returns no "
        "row, column or value"
    ),
}

EXEMPT: frozenset[str] = frozenset(
    {
        # ── the chat citation panel (app/api/chat_citation.py, #2258) ──
        "app/api/catalog.py::table_parent_packages_and_access",
        # `_metric` resolves a `metric:` chip out of `metric_definitions` —
        # a DEFINITION (description, grain, expression, the SQL text as
        # authored), never a registered table's rows or columns. Its
        # `get_accessible_tables` hit is the stack gate in front of that
        # definition — `_first_inaccessible_table`, the same predicate
        # `GET /api/metrics/{id}` applies — not a data read; and the table ids
        # it resolves for the panel's "Reads from" links come from
        # `table_registry` rows, which are catalog metadata. A policy on one of
        # those tables constrains what the metric's SQL may READ when it is
        # actually run (through `/api/query`, which is policy-wired); it does
        # not make the definition itself policied content.
        "app/api/chat_citation.py::_metric",
        # `_see_also_refs` resolves a glossary term's cross-references against
        # BOTH registries so a metric reference opens the metric rather than a
        # false "not in the glossary". Its `get_accessible_tables` hit is the
        # same #953 stack gate as `_metric`'s, applied for the same reason —
        # narrowing the metric NAMES it will offer as links, so a reference to
        # a metric outside the reader's stack is stated rather than offered.
        # It reads `metric_definitions` and `glossary_terms`; no rows, no
        # columns, no parquet, no stored profile.
        "app/api/chat_citation.py::_see_also_refs",
        # ── app-owned tables write-back store (src/data_apps/tables_store.py) ──
        # A server-side PARQUET WRITER, not a read surface: it creates the
        # per-app extract.duckdb inner view (`read_parquet(<glob>)` appears
        # only as DDL TEXT written into that file — the orchestrator's master
        # view over it is what `/api/query` reads, through `rewrite_sql` like
        # any other table), merges an app's own parquet parts during
        # compaction, and recounts them for `_meta`/stats. No row content is
        # ever returned to a caller from these functions; every user-facing
        # read of an app-owned table goes through `/api/query` (policy-wired)
        # and the tables routes in app/api/data_apps_tables.py return only
        # declarations/counters (owner/Admin/the app's own service token).
        "src/data_apps/tables_store.py::<module>",
        "src/data_apps/tables_store.py::_escape",
        "src/data_apps/tables_store.py::compact_parts",
        "src/data_apps/tables_store.py::recount",
        # Row COUNT of one part the app itself published earlier (idempotent
        # replay of a keyed append) — a number, never row content.
        "src/data_apps/tables_store.py::part_row_count",
        # Additive evolve re-creates the same inner glob view (DDL text only).
        "src/data_apps/tables_store.py::write_schema_part",
        "src/data_apps/tables_store.py::_create_inner_view",
        "app/api/admin.py::apply_table_update",
        # ── admin-only (require_admin gates the whole route; §12's admin
        # bypass is not an omission for these, it is the design) ──────────
        # Task 14 -- POST /registry/{id}/policy/preview (design doc §13.1).
        # hand back real row content -- that is the feature, not an
        # accidental leak: an admin choosing a persona (as_user/as_groups)
        # to check a stored or candidate policy before trusting it, audited
        # (`access_policy.preview`) per §13.1's "who looked at whose data".
        # It never calls the resolver's four functions BY DESIGN, not by
        # omission: `policied_relation`'s admin bypass (§12) follows the
        # CALLING admin's own credential surface, which is exactly wrong
        # here -- the whole point is to run the policy as the CHOSEN
        # persona regardless of who is asking, so it binds that persona's
        # identity/groups directly and reads through `probe_policy` +
        # `get_analytics_db_readonly()` instead. What the credential surface
        # DOES still decide is who may ask at all: since the #1979 security
        # review (F2) this route is gated by `require_admin_all_surface`, so
        # a `surface='stack'` admin PAT never reaches its raw
        # `base_sample_rows`.
        "app/api/admin.py::preview_table_policy",
        # review plan P1.4 -- POST .../policy/preview-groups. Same exemption
        # reasoning as `preview_table_policy` immediately above: it exists
        # BECAUSE it deliberately bypasses the resolver's admin-bypass path,
        # sweeping every real `user_groups` row through the SAME policy via
        # `get_analytics_db_readonly()` directly, so a `CASE`-on-`$user_groups`
        # policy with a missing `ELSE` branch can be checked before anyone
        # trusts it. Audited (`access_policy.preview_groups`) and, since the
        # #1979 security review (F2), gated by `require_admin_all_surface`
        # rather than plain `require_admin`: like every other policy-CONTENT
        # route in this section, its admin gate is the only check between the
        # caller and unpolicied data, so a `surface='stack'` admin PAT is
        # refused (same reasoning as `query_hybrid.py::hybrid_query` below).
        "app/api/admin.py::preview_table_policy_all_groups",
        # issue #2147, design doc §13.1 "The preview is a matrix, not a run"
        # -- POST .../policy/preview-matrix. Same exemption reasoning as the
        # two entries directly above: it runs the SAME single-persona
        # primitive (`_policy_preview_run_persona`, shared with
        # `preview_table_policy`) once per enumerated persona, deliberately
        # bypassing the resolver's admin-bypass path the same way, gated by
        # `require_admin_all_surface` and audited
        # (`access_policy.preview_matrix`) for the same F2 reasons.
        "app/api/admin.py::preview_table_policy_matrix",
        # Same feature, its own node: `_policy_preview_group_set_personas`
        # calls `can_access_table` directly to enumerate which real users
        # can reach the table (§13.1's "list the distinct group-sets of
        # users with access to this table" primitive) -- an RBAC visibility
        # check on the ADMIN's behalf while building the persona list, not a
        # caller-facing content read of its own, so it is exempt for the
        # same reason `preview_table_policy_matrix` above is.
        "app/api/admin.py::_policy_preview_group_set_personas",
        # access-policy-builder-ux plan, Tasks 2/3 -- GET .../policy/columns
        # and its shared `_policy_builder_describe` DESCRIBE helper. Same
        # admin-authoring posture as `preview_table_policy` right above:
        # reads the table's OWN schema/profile so an admin can pick columns
        # to mask BEFORE any policy exists, never a caller-facing content
        # read -- and, like that route, gated by `require_admin_all_surface`
        # since the #1979 security review (F2), because the profiler SAMPLE
        # VALUES it returns are real cell content. `policy_builder_compile` (the
        # POST .../policy/compile handler) calls this same helper but is not
        # itself a scanned node -- it never calls a target primitive
        # directly, only through this already-classified helper.
        "app/api/admin.py::_policy_builder_describe",
        # Same builder endpoint -- its own body also calls `profile_repo()`
        # directly (sample values for the columns list). The profile shown
        # here is the table's OWN stored profile, read by the admin who is
        # about to attach a policy TO this exact table -- not the
        # caller-facing `catalog.py::get_table_profile` this ratchet's Task
        # 13 entry already covers (which suppresses profile stats for a
        # non-admin caller once a policy IS attached).
        "app/api/admin.py::policy_builder_columns",
        # `_profile_table_on_demand_bg` -- the on-demand background profile
        # `policy_builder_columns` (already EXEMPT above) fires when it finds
        # no saved profile. Same writes-only shape as `app/api/sync.py::
        # _run_sync`'s own post-sync profile loop: it WRITES the raw
        # profile via `profile_repo().save(...)` for later, RBAC-gated reads
        # to consume, and returns nothing to any HTTP caller -- it runs as a
        # FastAPI `BackgroundTask`, detached from the request/response cycle
        # by the time it executes.
        "app/api/admin.py::_profile_table_on_demand_bg",
        # POST /api/query/hybrid -- spec §8 names this one explicitly: "out
        # of scope by §12's admin bypass, not by omission". K2 (RLS review
        # #1979) sharpened what that admin bypass means here: this
        # endpoint runs the caller's raw SQL directly, with no registered-
        # table-name resolution -- so, unlike every other exempt entry in
        # this section, it never has a `table_id` or table NAME to run
        # `can_access_table`/`policied_relation` against in the first
        # place, not merely "an admin authoring/previewing a policy". Its
        # gate used to be plain `require_admin`, which (per docs/table-
        # access-policies.md's "The admin bypass") wrongly handed the
        # unrestricted bypass to a `surface='stack'` PAT (the `agnes init`
        # default, deliberately filtered like an analyst everywhere else).
        # It is now `require_admin_all_surface`
        # (`app/auth/access.py::require_admin_all_surface`) -- the same
        # `is_user_admin(...) and _credential_surface(user) == 'all'`
        # predicate `_caller_is_unrestricted_admin` applies to a direct
        # `bq.`/`sf.`/`kbc.` path reference elsewhere, applied here to the
        # endpoint's entire body since its entire body IS a direct path.
        # Still EXEMPT, not COVERED: it still never calls the resolver's
        # four functions -- but the admin bypass this exemption rests on
        # is now genuinely surface-gated instead of merely assumed.
        "app/api/query_hybrid.py::hybrid_query",
        # Live sample for a non-BQ `query_mode='remote'` row -- the exact
        # twin of `_fetch_bq_sample` (which the scanner never sees only
        # because `bq.duckdb_session()` is not a target primitive; this one
        # reads through `get_analytics_db_readonly()`, which is). Single
        # call site: `build_sample`'s remote branch (COVERED), which runs
        # the same Task-13 fail-closed guard as the BQ branch -- a policied
        # row's non-admin caller 500s before this fetch is reached, and the
        # helper reads exactly the one view `can_access_table` already
        # authorized.
        "app/api/v2_sample.py::_fetch_remote_view_sample",
        # Databricks remote routing probe: reads `information_schema.tables`
        # to answer "does a master view exist for the remote rows this SQL
        # names", i.e. whether DuckDB can resolve the statement locally at
        # all. Catalog SHAPE, never a row and never a column list, and its
        # answer only picks which execution path runs -- both of which apply
        # the policy in their own right (`execute_query` is COVERED; the
        # remote branch it guards refuses a policied table outright via
        # `_assert_no_policied_remote_engine`, since Agnes cannot enforce a
        # policy on a statement that executes on an external warehouse).
        "app/api/query.py::_databricks_attach_views_available",
        # ── catalog / listing surfaces: table-card metadata (id, name,
        # description, source_type, query_mode, row COUNT), never row
        # content or a column list. §10.1 explicitly keeps a policied
        # table's unfiltered row count on the catalog badge -- "per-caller
        # counts would mean running the policy on every catalog page load,
        # real money on a BQ-backed table" -- so a bare count here is the
        # designed behavior, not a gap. ─────────────────────────────────
        "app/api/catalog.py::list_catalog_tables",
        # Semantic-model builder conversation: grounding candidates for a
        # dataset's `source`, same table-card shape as catalog's own list
        # above (id, name, description[:160], source_type, query_mode, plus
        # the table's own metric NAMES) -- never a row and never a column
        # list. Column-level grounding is a separate, narrower read
        # (`_column_candidates` -> `app/api/v2_schema.py::build_schema`,
        # already COVERED below) triggered only for a table a draft already
        # names.
        "app/api/semantic_model_builder.py::_table_candidates",
        "app/api/sync.py::_build_manifest_for_user",
        # Was "app/web/router.py::library_page" -- the row-gathering body
        # (incl. this `get_accessible_tables` hit, part of the Definitions
        # strip's metric-visibility filter, same catalog-metadata shape as
        # the surfaces just above) moved into `build_library_model` when the
        # route was extracted (desktop-web IA parity, task 1); the route
        # itself now only calls the model and renders page chrome.
        "app/library_model.py::build_library_model",
        # knowledge_search's table hits are catalog cards built by
        # `src/search/unified.py::_table_scores` (id/name/description/
        # pivot_hint) -- `columns_json` (admin-authored doc metadata, not a
        # live schema read) is consulted only to SCORE relevance; no
        # column name it contributes is ever placed in the returned hit.
        "app/api/knowledge_search.py::knowledge_search",
        # Task 13 -- v2_catalog.py's build_catalog: `where_examples` /
        # `partition_by` / `clustered_by` are column-NAME-shaped hints
        # sourced from the UNFILTERED `bq_metadata_cache` (a scheduler read
        # of the physical table, independent of any later-attached policy)
        # -- an EXCLUDE'd column could appear in a WHERE-clause suggestion
        # or a partitioning hint even though Task 9's effective_schema
        # already hides it everywhere else. Fixed by SUPPRESSING those
        # three fields for a policied table's non-admin caller (mirrors
        # `hint.get(...)` -> `[]`/`None` at the call site) rather than
        # routing through the resolver: this endpoint's own module
        # docstring states its design goal as "never touches BQ" / stays
        # cheap per request for up to ~100+ rows, and a live
        # `policied_relation` + `effective_schema` DESCRIBE per
        # policied-remote row would break that. Row count / size_bytes /
        # entity_type stay unfiltered, same §10.1 aggregate-metadata
        # precedent as the manifest/knowledge-search entries above.
        "app/api/v2_catalog.py::build_catalog",
        # ── metric/glossary surfaces: return the metric DEFINITION (SQL
        # template text, description, dimension names) gated by whether the
        # tables it REFERENCES are in the caller's stack -- never executes
        # that SQL or returns a row. ─────────────────────────────────────
        "app/api/metrics.py::list_metrics",
        "app/api/metrics.py::get_metric",
        # TEAG-218's gate-6 health check: `EXPLAIN`s a metric's stored SQL
        # against the analytics DuckDB to catch a definition that doesn't
        # actually run (never a full execute -- no row is ever fetched, only
        # a query PLAN or a binder/syntax error). `GET /api/admin/
        # semantic-layer/health` (this function's only caller) is
        # `require_admin`-gated already, and Admin is the god-mode
        # short-circuit on every authorization check (CLAUDE.md's Access
        # control section) -- so table policies, which exist to filter a
        # NON-admin caller's rows/columns, have nothing to enforce on this
        # surface even before considering that EXPLAIN returns no row value.
        "src/semantic/coverage.py::_metrics_fail_to_execute",
        # The flat metric/glossary projection, now the model list's "All
        # metrics" / "All glossary" tabs (#1707 N5 folded /catalog/semantics
        # into /semantic-layer; that route is a 308 and reads nothing).
        # The gate resolves table IDS and filters metric DEFINITIONS by them;
        # it never reads a table's rows.
        "app/services/semantic_layer_list.py::build_semantic_layer_context",
        # #1707's metric deep link -- returns a URL STRING and nothing else
        # (`/semantic-layer?tab=all_metrics&q=<metric name>`), never a row, a
        # column list or even the metric's SQL. Its `get_accessible_tables`
        # call is the SAME stack gate `semantic_layer_list` right above
        # applies, run for the same reason and reusing its very helper
        # (`_first_inaccessible_table`):
        # to decide whether the metric this link points at would be visible on
        # that page at all, so the link is never offered into an empty filter.
        # The resolver has nothing to enforce here -- its four functions each
        # take a `table_id` and produce a relation/SQL/schema for reading that
        # table's content, and this node reads no table.
        "app/web/route_helpers.py::registry_href_for_metric",
        # The chat landing's metric FALLBACK — the suggested questions it
        # offers when no data package in reach has an authored one. Same shape
        # as `_registry_href_for_metric` above and for the same reason: it
        # calls `get_accessible_tables` only to resolve table IDS, deciding
        # whether a data package's questions or a metric DEFINITION may be
        # offered to this caller at all before either goes on the page. It
        # reads no row, no column list and not even the metric's SQL — the
        # resolver's four functions each take a `table_id` and produce a
        # relation/SQL/schema for reading that table's content, and this node
        # reads no table.
        #
        # Was `_chat_default_starters`, which made the call inline. The chat
        # landing has two gates that both owe this question (the authored
        # questions and the metric fallback), so it moved into one helper they
        # share — the exemption follows the call, and the reasoning is
        # unchanged because what the call is FOR did not change. It moved
        # once more (spec 2026-09-16 §2.3) out of `router.py` into
        # `app/services/chat_reach.py`, where the memory follow-up chip under
        # a chat answer applies the same reach gate; `router.py::
        # _chat_queryable_tables` is now a thin delegate with no call of its
        # own.
        "app/services/chat_reach.py::accessible_tables",
        # ── estimate-only: a BQ dry-run byte/row/cost NUMBER, never row
        # content or a column list. select/where/order_by are validated
        # against `build_schema`'s (COVERED) effective schema via
        # `_resolve_schema`, so an EXCLUDE'd column can't even be
        # requested through this endpoint. The dry-run itself still scans
        # the raw physical table for the byte estimate (same known gap as
        # `run_scan`'s BQ branch, `_build_bq_sql`'s own comment) -- left
        # alone here because it returns no content, only a cost number
        # (§10.1's own row-count precedent: an unfiltered AGGREGATE is
        # accepted, content is not).
        "app/api/v2_scan.py::estimate",
        # ── distribution-interlock-protected: the Task 4 interlock
        # guarantees a policied table is ALWAYS server_only=True or
        # query_mode='remote' for as long as the policy is attached, and
        # `_distribution_refusal` 403s BOTH of those shapes unconditionally
        # (server_only rows outright; 'remote' rows because it is not in
        # `_DISTRIBUTABLE_QUERY_MODES = {local, materialized}`) -- so
        # neither handler can ever stream a policied table's parquet bytes,
        # structurally, independent of RBAC. ────────────────────────────
        "app/api/data.py::check_access",
        "app/api/data.py::download_table",
        # `_lookup_stored_path` reads `local_path`/the filename column from
        # the RAW catalogue view (never a policied one) -- it is not itself
        # the row-visibility gate. By the time it runs, `download_attachment`
        # (COVERED below) has already confirmed the row is visible in the
        # caller's policied view via `_row_visible_under_access_policy`, so
        # this lookup only ever runs for a row already cleared; it stays
        # EXEMPT rather than duplicating that check.
        "app/api/attachments.py::_lookup_stored_path",
        # ── writes-only / not a registry-table read at all ──────────────
        # Scheduler/background sync job (POST /api/sync/trigger or the
        # cron tick) -- writes the RAW profile to storage (needed so the
        # admin/no-policy case in app/api/catalog.py's profile endpoints
        # has something to show); returns nothing to any HTTP caller.
        "app/api/sync.py::_run_sync",
        # ── issue #2147 backlog item 5: the expanded scan roots
        # (services/, app/worker/, app/chat/, cli/, src/) ────────────────
        # `agnes snapshot create` -- client-side CLI, runs on the ANALYST'S
        # OWN machine. Fetches through `/api/v2/scan` (COVERED,
        # `app/api/v2_scan.py::run_scan`) first; this function only writes
        # the ALREADY-POLICY-FILTERED result to a local parquet and
        # registers a LOCAL DuckDB view over it. Enforcement already
        # happened server-side by the time this code runs.
        "cli/lib/snapshot.py::create_snapshot_core",
        # `agnes pull` -- client-side CLI, same "already enforced server-side"
        # shape as the snapshot command above: these three functions rebuild
        # LOCAL DuckDB views over parquets `agnes pull` already downloaded
        # under the caller's own RBAC-filtered manifest. The distribution
        # interlock (Task 4) guarantees a CURRENTLY-policied table is never
        # `local`/`materialized` distributed, so there is nothing policied to
        # read here in the first place (the same reasoning the surface
        # ratchet's own bottom-of-file note already applies to
        # `cli/mcp/server.py`'s local execution path).
        "cli/lib/pull.py::_rebuild_duckdb_views",
        "cli/lib/pull.py::_register_snapshot_views",
        "cli/lib/pull.py::_register_stack_views",
        # `src/claude_md.py` renders the analyst-workspace CLAUDE.md prompt.
        # `_list_tables` returns only catalog-card metadata (name,
        # description, query_mode, source_type) gated by the SAME
        # `get_accessible_tables` stack gate as `app/api/catalog.py::
        # list_catalog_tables` above -- never a row or a column list, same
        # §10.1 aggregate-metadata precedent.
        "src/claude_md.py::_list_tables",
        # `_metrics_summary` returns a metric COUNT and CATEGORY list, gated
        # by the same stack check `app/api/metrics.py::list_metrics` already
        # covers as EXEMPT above -- never a metric's SQL, let alone a row.
        "src/claude_md.py::_metrics_summary",
        "app/chat/data_overview_source.py::_accessible_table_ids",
        "app/chat/data_overview_source.py::_metrics_for",
        # `get_ducklake_write`'s docstring PROSE describes the writer's
        # `CREATE OR REPLACE TABLE ... AS SELECT * FROM read_parquet(...)`
        # shape -- the `read_parquet(` substring the scanner matches lives
        # entirely inside this function's own triple-quoted docstring, not
        # in any statement its body executes (the function only opens/
        # attaches connections). A scanner false-positive, not a read
        # surface -- see the module's docstring for where the real DuckLake
        # write path lives.
        "src/ducklake_session.py::get_ducklake_write",
        # `SyncOrchestrator._attach_and_create_views` -- ATTACHes each
        # source's `extract.duckdb` and creates the RAW master views
        # themselves: the exact `SELECT * FROM <name>` base view every
        # `policied_relation` PASSTHROUGH (no policy, or admin bypass)
        # reads FROM. Runs as the service/scheduler identity with no caller
        # principal at all, and returns nothing to any HTTP caller -- the
        # same writes-only shape as `app/api/sync.py::_run_sync` above, one
        # level closer to the storage engine.
        "src/orchestrator.py::_attach_and_create_views",
        # `profile_table` -- the scheduler's profiling pass, run over the
        # raw physical parquet with no caller/principal parameter at all. It
        # WRITES min/max/sample_values/top_values stats to the profile
        # store for later, RBAC- and policy-gated reads (`app/api/
        # catalog.py::get_table_profile`/`refresh_profile`, COVERED above);
        # it returns nothing to any HTTP caller itself -- the same
        # writes-only shape as `app/api/sync.py::_run_sync`.
        "src/profiler.py::profile_table",
        "src/workflows/data_sources.py::owner_can_read_table",
        # `src/rbac.py::require_table_access` -- a thin `can_access_table`-
        # or-403 convenience wrapper. Its one call site
        # (`app/api/query.py::execute_query`'s internal-table short-circuit,
        # already COVERED above) gates access to the SEEDED system tables
        # (`agnes_sessions`/`agnes_usage`/`agnes_audit`) that live in
        # system.duckdb and are never rows in `table_registry` -- access
        # policies attach only to a REGISTERED table_id, so none of these
        # three can ever carry one. This helper itself returns no table
        # content (raises 403, or returns None) and runs before the same
        # handler's `rewrite_sql` step for the SQL that actually can be
        # policied.
        "src/rbac.py::require_table_access",
        *EXEMPT_WITH_REASON,
        # ── internal helper, not itself an HTTP route: named "uncached",
        # skips RBAC by its own docstring ("Skips RBAC and cache-hit
        # short-circuit -- call only from contexts where those are
        # unnecessary (warmup) or already enforced upstream (build_schema)").
        # Every caller either wraps it in `build_schema` (COVERED) or --
        # catalog_table_detail, fixed in this task -- applies its own
        # effective_schema post-filter after calling it. ────────────────
        "app/api/v2_schema.py::build_schema_uncached",
        # app/services/library_app_tables.py::visible_app_tables -- lists
        # app-owned tables (#3463) for the unified Library: view/table name,
        # description, column NAMES, row_count and size_bytes counters, and
        # the owning app/user. Its `get_accessible_tables` hit is the same
        # RBAC visibility gate `/api/v2/schema` applies, narrowing which
        # declared views the caller may even see -- not a data read. It
        # never returns a row, a parquet, or a stored profile's
        # min/max/sample_values/top_values; a policy on one of these tables
        # constrains what its SQL may read when actually queried through
        # `/api/query` (policy-wired), the same reasoning as `_metric`
        # above.
        "app/services/library_app_tables.py::visible_app_tables",
    }
)


def test_every_reasoned_exemption_states_its_reason():
    assert all(isinstance(reason, str) and reason.strip() for reason in EXEMPT_WITH_REASON.values())
    assert set(EXEMPT_WITH_REASON) <= EXEMPT


def test_every_data_read_surface_is_policy_covered_or_exempt():
    """The ratchet. A NEW node here -- a route that starts calling one of
    the target primitives -- is a blocking failure until it is added to
    COVERED (wired to the resolver) or EXEMPT (justified in a comment
    above), never silently left unclassified."""
    nodes = set(scan_policy_relevant_nodes())
    unclassified = nodes - COVERED - EXEMPT
    assert not unclassified, (
        "unwired/unclassified access-policy surface(s) -- add each to COVERED "
        "(wire it to src.access_policy's resolver) or EXEMPT (one-line "
        "justification comment) in tests/test_access_policy_surface_ratchet.py:\n"
        + "\n".join(f"  {n}" for n in sorted(unclassified))
    )


def test_covered_and_exempt_are_disjoint():
    overlap = COVERED & EXEMPT
    assert not overlap, f"node(s) classified as BOTH covered and exempt: {sorted(overlap)}"


def test_classification_has_no_stale_entries():
    """Every COVERED/EXEMPT entry must still be a node the scanner finds --
    once code moves (a function renamed, a call site removed, a file
    deleted) the entry must be deleted too, so the classification stays an
    honest description of the current codebase rather than accreting dead
    references that look like coverage but classify nothing real. Mirrors
    ``test_backend_split_guard.py``'s own allow-list-staleness checks."""
    nodes = set(scan_policy_relevant_nodes())
    stale = (COVERED | EXEMPT) - nodes
    assert not stale, (
        "stale classification entries -- these no longer match any scanned "
        "node (renamed/removed); delete them from COVERED/EXEMPT so the "
        "ratchet's residual stays honest:\n" + "\n".join(f"  {n}" for n in sorted(stale))
    )


def test_detector_flags_a_planted_violation(tmp_path):
    """A synthetic route that calls a target primitive with no
    classification must be flagged -- guards against the scanner silently
    matching nothing (the exact failure mode `test_backend_split_guard.py`'s
    own meta-tests guard against)."""
    planted = tmp_path / "planted_route.py"
    planted.write_text(
        "from src.rbac import can_access_table\n\n\ndef leaky_handler(user, table_id, conn):\n"
        "    if not can_access_table(user, table_id, conn):\n        raise PermissionError\n"
        "    return {'rows': []}\n"
    )
    found = scan_policy_relevant_nodes([planted])
    assert any(k.endswith("::leaky_handler") for k in found), "detector failed to flag a planted unclassified route"


def test_detector_ignores_unrelated_calls(tmp_path):
    """A function that calls something else entirely must not be flagged --
    the scanner should be specific to the four target primitives, not any
    call whatsoever."""
    clean = tmp_path / "clean_route.py"
    clean.write_text("def unrelated_handler(x):\n    return sorted(x)\n")
    found = scan_policy_relevant_nodes([clean])
    assert not found, f"unrelated call wrongly flagged: {found}"


def test_detector_finds_the_known_covered_and_exempt_nodes():
    """Sanity check the scanner actually reaches the two real files this
    task edited -- both a COVERED and an EXEMPT node from each should show
    up, so a scan-root typo (e.g. scanning the wrong directory) fails loudly
    here instead of silently passing an empty-set ratchet."""
    nodes = set(scan_policy_relevant_nodes())
    assert "app/api/catalog.py::table_parent_packages_and_access" in nodes
    assert "app/api/catalog.py::list_catalog_tables" in nodes
    assert "app/api/v2_sample.py::build_sample" in nodes
    assert "app/api/data.py::download_table" in nodes


# ---------------------------------------------------------------------------
# Manual audit of the three proxy surfaces spec §8 names by hand
# (broker replay / stdio MCP / Cowork stdio shim), plus the REST-proxying
# MCP foundation tools the spec calls out as "not a separate surface". None
# of these appear as scanned nodes above -- not an oversight, each was read
# end to end and confirmed to never touch table content directly:
#
# - ``app/api/broker.py`` (``POST /api/broker/agnes-api`` /
#   ``/agnes-mcp``) -- resolves the caller's ticket to their REAL identity,
#   mints an ordinary session JWT for it, and replays the described
#   ``{method, path, body}`` request IN-PROCESS through the same FastAPI app
#   (``httpx.ASGITransport``, per the module's own docstring: "This keeps
#   every access-control check ... exactly as live as a direct call -- the
#   broker adds no privilege of its own"). A table-data request routed
#   through the broker lands on one of the SAME endpoint functions this
#   ratchet already classifies, with the caller's real identity and every
#   Depends() gate (RBAC, and now the access-policy resolver) intact.
#
# - ``cli/mcp/server.py`` (the stdio MCP server ``agnes mcp`` starts) --
#   every tool calls the Agnes REST API over HTTP via ``cli.client`` /
#   ``cli.v2_client`` using the caller's own PAT (``GET /api/v2/schema``,
#   ``GET /api/v2/sample``, ``POST /api/query``, ...) -- the same
#   already-classified endpoints. Its LOCAL execution path only ever reads
#   parquets ``agnes pull`` synced, and the distribution interlock (Task 4)
#   guarantees a CURRENTLY-policied table is never `local`/`materialized`
#   distributed, so there is nothing local to read for one. A STALE local
#   copy left over from before a table became policied is a client-side
#   state problem, not a server read surface this file's scan root
#   (`app/api/**` + `app/web/router.py`) covers -- it is explicitly Task
#   18's (not-yet-built) snapshot-fingerprint concern (design doc §10.3).
#
# - ``app/api/cowork_bundle.py`` -- generates a downloadable setup ZIP whose
#   ``mcp_server.py`` is a pure-stdlib script that RUNS ON THE ANALYST'S OWN
#   MACHINE (not server-side) and forwards each MCP tool call to Agnes's
#   REST API over HTTPS using the caller's PAT -- same shape as
#   ``cli/mcp/server.py`` above, one level further removed (the proxy code
#   is a string template shipped in a ZIP, not code that runs on the
#   server at all).
#
# - ``app/api/mcp/foundation_tools.py`` -- spec §8 states this directly:
#   "not a separate surface -- its schema/describe/query are HTTP proxies to
#   the REST endpoints, so enforcing at REST covers it". Confirmed: every
#   tool opens an ``httpx.AsyncClient()`` and calls the same REST paths
#   (``/api/v2/schema``, ``/api/v2/sample``, ``/api/query``) already
#   classified above.
# ---------------------------------------------------------------------------
