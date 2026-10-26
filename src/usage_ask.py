"""Text-to-SQL for telemetry — schema-aware prompt + SELECT-only validator.

The LLM is asked to translate a natural-language question into a single
SELECT statement against the v41 usage_* tables, in the dialect of the
active state backend (DuckDB or PostgreSQL — see ``system_prompt``). The
server then validates the result is SELECT-only and executes it on that
backend via the repository factory.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import ErrorLevel, SqlglotError
from sqlglot.optimizer.normalize_identifiers import normalize_identifiers
from sqlglot.optimizer.scope import Scope, traverse_scope

from src.sql_safe import SQL_INTROSPECTION_RE

logger = logging.getLogger(__name__)


# Schema digest — embedded in the system prompt so the LLM knows the columns.
# Keep aligned with src/db.py v41 DDL.
SCHEMA_DIGEST = """
TABLE usage_events
    id VARCHAR PRIMARY KEY
    session_id VARCHAR NOT NULL
    session_file VARCHAR NOT NULL
    username VARCHAR NOT NULL
    event_uuid VARCHAR
    parent_uuid VARCHAR
    event_type VARCHAR NOT NULL    -- 'tool_use' | 'slash_command' | 'subagent' | 'mcp_call'
    tool_name VARCHAR              -- 'Bash', 'Read', 'Skill', 'Task', 'mcp__github__create_issue', etc.
    skill_name VARCHAR             -- canonical skill name when tool_name='Skill'
    subagent_type VARCHAR
    command_name VARCHAR           -- when event_type='slash_command'
    is_error BOOLEAN
    source VARCHAR NOT NULL        -- 'curated' | 'flea' | 'builtin'
    ref_id VARCHAR                 -- '<marketplace_id>/<plugin_name>' | store_entities.id | NULL
    model VARCHAR
    cwd VARCHAR
    occurred_at TIMESTAMP NOT NULL
    processor_version INTEGER NOT NULL

TABLE usage_session_summary
    session_file VARCHAR PRIMARY KEY
    session_id VARCHAR NOT NULL
    username VARCHAR NOT NULL
    started_at TIMESTAMP
    ended_at TIMESTAMP
    active_seconds INTEGER
    wall_seconds INTEGER
    user_messages INTEGER
    assistant_messages INTEGER
    tool_calls INTEGER
    tool_errors INTEGER
    skill_invocations INTEGER
    subagent_dispatches INTEGER
    mcp_calls INTEGER
    slash_commands INTEGER
    distinct_tools INTEGER
    distinct_skills INTEGER
    primary_model VARCHAR

TABLE usage_tool_daily
    day DATE NOT NULL
    tool_name VARCHAR NOT NULL
    source VARCHAR NOT NULL
    invocations INTEGER
    error_count INTEGER
    distinct_users INTEGER
    distinct_sessions INTEGER
    PRIMARY KEY (day, tool_name, source)

TABLE usage_marketplace_item_daily
    day DATE NOT NULL
    source VARCHAR NOT NULL              -- 'curated' | 'flea' | 'builtin'
    type VARCHAR NOT NULL                -- 'plugin' | 'skill' | 'agent' | 'command'
    parent_plugin VARCHAR NOT NULL       -- '' for top-level plugins; '<plugin>' for inner items
    name VARCHAR NOT NULL
    count INTEGER
    distinct_users INTEGER
    error_count INTEGER
    PRIMARY KEY (day, source, type, parent_plugin, name)

TABLE usage_marketplace_item_window
    period_label VARCHAR NOT NULL        -- 'last_7d' | 'last_30d'
    source VARCHAR NOT NULL
    type VARCHAR NOT NULL
    parent_plugin VARCHAR NOT NULL
    name VARCHAR NOT NULL
    invocations INTEGER
    distinct_users INTEGER               -- TRUE distinct across the window (not summed from daily)
    refreshed_at TIMESTAMP
    PRIMARY KEY (period_label, source, type, parent_plugin, name)
"""

_DIALECT_RULES = {
    "duckdb": (
        "You translate natural-language questions into DuckDB SELECT statements over a telemetry schema.",
        "Use DuckDB-flavor SQL: `CURRENT_DATE`, `INTERVAL 7 DAY`, `DATE_TRUNC('week', ...)`, `EPOCH`, etc.",
    ),
    "postgresql": (
        "You translate natural-language questions into PostgreSQL SELECT statements over a telemetry schema.",
        "Use PostgreSQL-flavor SQL: `CURRENT_DATE`, `INTERVAL '7 days'`, `DATE_TRUNC('week', ...)`, `EXTRACT(EPOCH FROM ...)`, etc.",
    ),
}


def system_prompt(dialect: str = "duckdb") -> str:
    """System prompt for the given SQL dialect (``duckdb`` | ``postgresql``).

    The active state backend decides the dialect — a Postgres-backed
    instance executes the generated SQL on Postgres, so the LLM must be
    told to write PostgreSQL, not DuckDB (#513/#518 bug class).
    """
    intro, flavor_rule = _DIALECT_RULES.get(dialect, _DIALECT_RULES["duckdb"])
    return f"""{intro}

Rules:
1. Output a single SQL statement only.
2. SELECT-only — never INSERT, UPDATE, DELETE, DROP, CREATE, ALTER, ATTACH, COPY, PRAGMA, or any side-effect statement.
3. No semicolons except optionally one at the end.
4. No CTE that contains a write.
5. Prefer rollup tables for date-range aggregations: `usage_tool_daily` (per-tool), `usage_marketplace_item_daily` (per marketplace item — plugin / skill / agent / command keyed by source + type + parent_plugin + name), and `usage_marketplace_item_window` (true-distinct counts across `last_7d` / `last_30d` snapshots). Use `usage_events` for forensic detail. The pre-v48 `usage_plugin_daily` and `usage_attribution_*` tables are gone — do not reference them.
6. {flavor_rule}
7. Limit large result sets — default `LIMIT 100` unless the question asks for ALL rows.

Schema:
""" + SCHEMA_DIGEST + """

Return JSON with:
- sql: the SELECT statement
- rationale: 1-2 sentences explaining the query
"""


# Backwards-compatible constant (DuckDB flavor) — prefer system_prompt(dialect).
SYSTEM_PROMPT = system_prompt("duckdb")


RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "sql": {"type": "string", "description": "SELECT statement in the requested dialect"},
        "rationale": {"type": "string", "description": "1-2 sentence explanation"},
    },
    "required": ["sql", "rationale"],
}


# Mutating keywords that disqualify a query
_FORBIDDEN = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|TRUNCATE|CREATE|ALTER|ATTACH|DETACH|COPY|PRAGMA|VACUUM|REINDEX|EXPORT|IMPORT|LOAD|INSTALL)\b",
    re.IGNORECASE,
)

# DuckDB table-valued / scalar functions that can read arbitrary files,
# make network calls, or expose internal secrets.  We match only when
# the name is immediately followed by optional whitespace + "(" so that
# benign column names like "read_count" or "shell_name" are not rejected.
_FORBIDDEN_FUNCS = re.compile(
    r"\b("
    r"read_csv|read_json|read_json_auto|read_parquet|read_text|read_file|read_blob|"
    r"parquet_scan|json_scan|"
    r"glob|"
    r"http_get|http_post|http_head|"
    r"aws_secret|azure|gcs|iceberg_scan|delta_scan|hudi_scan|"
    # `pragma_*` table-valued forms expose schema / storage metadata —
    # `\bPRAGMA\b` in `_FORBIDDEN` doesn't match `pragma_table_info` because
    # the word boundary between `A` and `_` fails (both word chars). Cover
    # the function-call variant here. Same shape for `duckdb_*` reflection
    # functions which can leak table / view inventory.
    r"pragma_table_info|pragma_storage_info|pragma_database_size|pragma_database_list|"
    r"duckdb_tables|duckdb_columns|duckdb_views|duckdb_indexes|duckdb_schemas|"
    r"duckdb_extensions|duckdb_functions|duckdb_settings|duckdb_databases|duckdb_secrets|"
    # PostgreSQL file-read / network / admin functions — the same statement is
    # executed on Postgres when the instance's state backend is PG, so the
    # denylist must cover both engines' escape hatches.
    r"pg_read_file|pg_read_binary_file|pg_ls_dir|pg_stat_file|pg_sleep|"
    r"pg_terminate_backend|pg_cancel_backend|pg_reload_conf|set_config|"
    r"lo_import|lo_export|lo_create|lo_unlink|lo_put|dblink|dblink_connect|dblink_exec|"
    # A syntactic SELECT can still mutate SESSION/database state on Postgres.
    # Advisory locks are the sharp edge: ``SELECT pg_advisory_lock(636636636636)``
    # grabs the SAME session-level lock the startup migration holds
    # (src/db_pg.py::_PG_MIGRATE_LOCK_KEY). Because execute_readonly_select runs
    # on a POOLED connection, a session-level lock is NOT released when the
    # connection returns to the pool — it leaks and blocks the next migration.
    # Also block sequence mutators (nextval/setval) and LISTEN/NOTIFY signalling.
    # ``pg_(try_)?advisory_*`` covers both the blocking and try_ families
    # (pg_advisory_lock, pg_try_advisory_lock, pg_advisory_xact_lock, …).
    r"pg_(?:try_)?advisory_[a-z_]*|pg_notify|nextval|setval|"
    r"shell|system"
    r")\s*\(",
    re.IGNORECASE,
)


ASK_TABLES = frozenset(re.findall(r"^TABLE (\w+)$", SCHEMA_DIGEST, re.MULTILINE))

_SQLGLOT_DIALECTS = {"duckdb": "duckdb", "postgresql": "postgres"}

_ALLOWED_FUNCTIONS: frozenset[type[exp.Func]] = frozenset(
    {
        exp.And,
        exp.Or,
        exp.Xor,
        exp.Exists,
        exp.Case,
        exp.If,
        exp.Coalesce,
        exp.Nullif,
        exp.Greatest,
        exp.Least,
        exp.Cast,
        exp.TryCast,
        exp.Collate,
        exp.Count,
        exp.CountIf,
        exp.Sum,
        exp.Avg,
        exp.Min,
        exp.Max,
        exp.ApproxDistinct,
        exp.ArrayAgg,
        exp.GroupConcat,
        exp.List,
        exp.Median,
        exp.Mode,
        exp.PercentileCont,
        exp.PercentileDisc,
        exp.Quantile,
        exp.Stddev,
        exp.StddevPop,
        exp.StddevSamp,
        exp.Variance,
        exp.VariancePop,
        exp.LogicalAnd,
        exp.LogicalOr,
        exp.AnyValue,
        exp.ArgMax,
        exp.ArgMin,
        exp.First,
        exp.Last,
        exp.Corr,
        exp.CovarPop,
        exp.CovarSamp,
        exp.RowNumber,
        exp.Rank,
        exp.DenseRank,
        exp.PercentRank,
        exp.CumeDist,
        exp.Ntile,
        exp.Lag,
        exp.Lead,
        exp.FirstValue,
        exp.LastValue,
        exp.NthValue,
        exp.CurrentDate,
        exp.CurrentTimestamp,
        exp.CurrentTime,
        exp.Extract,
        exp.TimestampTrunc,
        exp.DateTrunc,
        exp.Date,
        exp.DateAdd,
        exp.DateSub,
        exp.DateDiff,
        exp.TimestampAdd,
        exp.TimestampSub,
        exp.TimestampDiff,
        exp.DateFromParts,
        exp.Year,
        exp.Quarter,
        exp.Month,
        exp.Week,
        exp.WeekOfYear,
        exp.Day,
        exp.DayOfWeek,
        exp.DayOfMonth,
        exp.DayOfYear,
        exp.Hour,
        exp.Minute,
        exp.Second,
        exp.TimeToStr,
        exp.StrToTime,
        exp.StrToDate,
        exp.ToChar,
        exp.TimeToUnix,
        exp.UnixToTime,
        exp.TsOrDsToDate,
        exp.LastDay,
        exp.JustifyDays,
        exp.JustifyHours,
        exp.JustifyInterval,
        exp.Lower,
        exp.Upper,
        exp.Initcap,
        exp.Length,
        exp.Substring,
        exp.Trim,
        exp.Replace,
        exp.Concat,
        exp.ConcatWs,
        exp.Left,
        exp.Right,
        exp.Reverse,
        exp.Pad,
        exp.StrPosition,
        exp.StartsWith,
        exp.EndsWith,
        exp.Split,
        exp.SplitPart,
        exp.StringToArray,
        exp.RegexpLike,
        exp.RegexpILike,
        exp.RegexpReplace,
        exp.RegexpExtract,
        exp.Abs,
        exp.Round,
        exp.Floor,
        exp.Ceil,
        exp.Sqrt,
        exp.Pow,
        exp.Ln,
        exp.Log,
        exp.Exp,
        exp.Sign,
        exp.Array,
        exp.ArraySize,
        exp.ArrayContains,
        exp.ArrayToString,
        exp.Unnest,
        exp.Explode,
        exp.GenerateSeries,
        exp.ExplodingGenerateSeries,
    }
)

_ALLOWED_UNTYPED_FUNCTIONS = frozenset(
    {
        "age",
        "array_length",
        "btrim",
        "cardinality",
        "char_length",
        "date_bin",
        "date_part",
        "datepart",
        "dayname",
        "epoch",
        "epoch_ms",
        "isodow",
        "isoyear",
        "lpad",
        "ltrim",
        "make_date",
        "make_interval",
        "make_timestamp",
        "monthname",
        "now",
        "quantile_cont",
        "quantile_disc",
        "range",
        "regexp_matches",
        "rpad",
        "rtrim",
        "strftime",
        "strptime",
        "to_timestamp",
        "trunc",
        "width_bucket",
        "yearweek",
    }
)

_T = exp.DataType.Type
_ALLOWED_TYPES = frozenset(
    {
        _T.ARRAY,
        _T.LIST,
        _T.BOOLEAN,
        _T.TINYINT,
        _T.SMALLINT,
        _T.INT,
        _T.BIGINT,
        _T.INT128,
        _T.UTINYINT,
        _T.USMALLINT,
        _T.UINT,
        _T.UBIGINT,
        _T.DECIMAL,
        _T.FLOAT,
        _T.DOUBLE,
        _T.CHAR,
        _T.NCHAR,
        _T.BPCHAR,
        _T.VARCHAR,
        _T.NVARCHAR,
        _T.TEXT,
        _T.DATE,
        _T.TIME,
        _T.TIMETZ,
        _T.TIMESTAMP,
        _T.TIMESTAMPTZ,
        _T.TIMESTAMPNTZ,
        _T.TIMESTAMPLTZ,
        _T.TIMESTAMP_S,
        _T.TIMESTAMP_MS,
        _T.TIMESTAMP_NS,
        _T.INTERVAL,
    }
)


@dataclass(frozen=True)
class AskSelect:
    sql: str
    tables: tuple[str, ...]


def validate_select_only(sql: str, dialect: str = "duckdb") -> AskSelect:
    s = _validate_text(sql)
    read = _SQLGLOT_DIALECTS.get(dialect, "duckdb")
    try:
        return _validate_tree(s, read)
    except RecursionError:
        raise ValueError("SQL is nested too deeply") from None


def _validate_tree(s: str, read: str) -> AskSelect:
    tree = _parse_single_query(s, read)
    if any(with_.args.get("recursive") for with_ in tree.find_all(exp.With)):
        raise ValueError("recursive queries are not allowed")
    tables = _referenced_tables(normalize_identifiers(tree.copy(), dialect=read))
    _check_functions(tree)
    _check_types(tree)
    try:
        normalized = tree.sql(dialect=read, comments=False, unsupported_level=ErrorLevel.RAISE)
    except SqlglotError:
        raise ValueError("SQL uses syntax that cannot be checked") from None
    return AskSelect(sql=normalized, tables=tables)


TRANSCRIPT_DERIVED_EVENT_COLUMNS = frozenset({"cwd", "friction_tags"})
TRANSCRIPT_DERIVED_TABLE = "usage_events"


def transcript_column_refusal(sql: str, dialect: str = "duckdb") -> str | None:
    read = _SQLGLOT_DIALECTS.get(dialect, "duckdb")
    tree = _parse_single_query(sql, read)
    sources = [t for t in tree.find_all(exp.Table) if t.name.lower() == TRANSCRIPT_DERIVED_TABLE]
    if not sources:
        return None
    names = {t.alias_or_name.lower() for t in sources} | {TRANSCRIPT_DERIVED_TABLE}
    message = "cwd and friction_tags of usage_events need the transcript access right"
    for column in tree.find_all(exp.Column):
        name = column.name.lower()
        if name in TRANSCRIPT_DERIVED_EVENT_COLUMNS or isinstance(column.this, exp.Star):
            return message
        if not column.table and name in names:
            return message
    for star in tree.find_all(exp.Star):
        if not isinstance(star.parent, exp.Count):
            return message
    return None


def _parse_single_query(sql: str, read: str) -> exp.Expression:
    try:
        statements = sqlglot.parse(sql, read=read)
    except SqlglotError:
        raise ValueError("SQL could not be parsed") from None
    if len(statements) != 1 or not isinstance(statements[0], (exp.Select, exp.SetOperation)):
        raise ValueError("only a single SELECT query is allowed")
    tree = statements[0]
    if tree.find(exp.Into, exp.Lock, exp.DDL, exp.DML):
        raise ValueError("only a read-only SELECT is allowed")
    return tree


def _referenced_tables(tree: exp.Expression) -> tuple[str, ...]:
    try:
        scopes = traverse_scope(tree)
    except SqlglotError:
        raise ValueError("SQL could not be analysed") from None
    cte_references = {
        id(node)
        for scope in scopes
        for node, source in scope.selected_sources.values()
        if isinstance(node, exp.Table) and isinstance(source, Scope)
    }
    names: set[str] = set()
    for table in tree.find_all(exp.Table):
        if id(table) in cte_references:
            continue
        if table.args.get("db") or table.args.get("catalog"):
            raise ValueError(f"schema-qualified table not allowed: {table.sql()}")
        if isinstance(table.this, exp.Func):
            continue
        name = table.name.lower() if isinstance(table.this, exp.Identifier) else ""
        if name not in ASK_TABLES:
            raise ValueError(
                f"table not allowed: {name or table.sql()}; only {', '.join(sorted(ASK_TABLES))} can be queried"
            )
        names.add(name)
    return tuple(sorted(names))


def _check_functions(tree: exp.Expression) -> None:
    for func in tree.find_all(exp.Func):
        if isinstance(func.parent, exp.Dot) and func.arg_key == "expression":
            raise ValueError("schema-qualified function not allowed")
        if isinstance(func, exp.Anonymous):
            name = func.name.lower()
            if name not in _ALLOWED_UNTYPED_FUNCTIONS:
                raise ValueError(f"function not allowed: {name}")
        elif type(func) not in _ALLOWED_FUNCTIONS:
            raise ValueError(f"function not allowed: {func.sql_name().lower()}")


def _check_types(tree: exp.Expression) -> None:
    for data_type in tree.find_all(exp.DataType):
        if data_type.this not in _ALLOWED_TYPES:
            raise ValueError(f"type not allowed: {data_type.sql()}")


def _validate_text(sql: str) -> str:
    if not sql or not sql.strip():
        raise ValueError("SQL is empty")
    s = sql.strip()
    # Strip trailing semicolon for inspection
    if s.endswith(";"):
        s = s[:-1].strip()
    # Reject if there's still a semicolon inside (multiple statements)
    if ";" in s:
        raise ValueError("multiple statements are not allowed")
    # Reject mutating keywords anywhere (checked before the SELECT/WITH test so
    # that e.g. "INSERT INTO …" raises "forbidden keyword: INSERT" rather than
    # the less informative "only SELECT/WITH queries are allowed").
    m = _FORBIDDEN.search(s)
    if m:
        raise ValueError(f"forbidden keyword: {m.group(1)}")
    # Reject DuckDB file-read / network / system functions (function-call form only).
    m2 = _FORBIDDEN_FUNCS.search(s)
    if m2:
        raise ValueError(f"forbidden function: {m2.group(1).lower()}")
    from fastapi import HTTPException

    from app.api.query import _mask_sql_for_guard

    try:
        masked = _mask_sql_for_guard(s.lower(), mask_comments=False)
    except HTTPException as exc:
        raise ValueError(str(exc.detail)) from None
    introspection = SQL_INTROSPECTION_RE.search(masked)
    if introspection:
        raise ValueError(f"forbidden function: {introspection.group(0)}")
    # Must start with SELECT or WITH
    head = s.lstrip().split(None, 1)
    if not head or head[0].upper() not in ("SELECT", "WITH"):
        raise ValueError(f"only SELECT/WITH queries are allowed; got: {head[0] if head else '?'}")
    return s


def build_prompt(question: str) -> str:
    """Build the user-content prompt sent to the LLM."""
    return f"Question: {question.strip()}\n\nReturn the SQL + rationale as JSON."
