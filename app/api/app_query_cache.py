from __future__ import annotations

import hashlib
import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import sqlglot
from fastapi import Request
from sqlglot import exp

from app.instance_config import get_value
from src.access_policy_time import has_future_bound
from src.result_rows import max_result_bytes

logger = logging.getLogger(__name__)

DEFAULT_CACHE_SECONDS = 60
MAX_ENTRIES = 256
MAX_CACHED_ROWS = 5000
_APP_SCOPE_PREFIX = "data-app:"


def cache_seconds() -> int:
    raw = get_value("data_apps", "query_cache_seconds", default=DEFAULT_CACHE_SECONDS)
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw < 0:
        return DEFAULT_CACHE_SECONDS
    return int(raw)


def app_scope(user: Any, http_request: Request | None) -> str | None:
    from app.auth.session_principal import DataAppViewerPrincipal

    if isinstance(user, DataAppViewerPrincipal):
        grants = repr(sorted((table, sorted(ids)) for table, ids in user.intersection.items()))
        fingerprint = hashlib.sha256(grants.encode()).hexdigest()[:16]
        return f"viewer:{user.app_id}:{user.viewer_user_id}:{fingerprint}"
    if http_request is None or not isinstance(user, dict):
        return None
    from app.auth.dependencies import _request_credential

    _token, payload = _request_credential(http_request)
    scope = payload.get("scope")
    if isinstance(scope, str) and scope.startswith(_APP_SCOPE_PREFIX):
        return f"owner:{scope}:{user.get('id')}"
    return None


def _extracts_dir() -> Path:
    from src.db import _get_data_dir

    return _get_data_dir() / "extracts"


def _app_table_version(row: dict) -> str | None:
    from src.data_apps import tables, tables_store

    app_id = row.get("bucket") or ""
    view = row.get("name") or row.get("id") or ""
    if not app_id or not view:
        return None
    try:
        source_dir = tables_store.source_dir_for(_extracts_dir(), tables.source_name_for(app_id))
        table_dir = source_dir / "data" / view
        parts = sorted((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in table_dir.glob("*.parquet"))
    except (OSError, ValueError, tables.SchemaError):
        return None
    if not parts:
        return None
    return hashlib.sha256(repr(parts).encode()).hexdigest()[:20]


def _synced_table_version(row: dict, states: dict[str, dict]) -> str | None:
    from src.sync_state_key import sync_state_row_for_registry_row

    state = sync_state_row_for_registry_row(row, states, accept_unknown_by_id=False)
    if not state:
        return None
    signature = (state.get("hash"), str(state.get("last_sync")), state.get("rows"), state.get("file_size_bytes"))
    if all(part in (None, "None") for part in signature):
        return None
    return hashlib.sha256(repr(signature).encode()).hexdigest()[:20]


_NONDETERMINISTIC_NAMES = frozenset(
    {
        "now",
        "random",
        "uuid",
        "gen_random_uuid",
        "uuid_generate_v4",
        "today",
        "current_date",
        "current_time",
        "current_timestamp",
        "localtime",
        "localtimestamp",
        "getdate",
        "setseed",
        "nextval",
        "currval",
    }
)
_NONDETERMINISTIC_TYPES = (
    exp.Rand,
    exp.Randn,
    exp.Uuid,
    exp.CurrentDate,
    exp.CurrentTime,
    exp.CurrentTimestamp,
    exp.CurrentDatetime,
)
_REGISTRY_TTL_SECONDS = 5.0
_registry_memo: tuple[float, dict[str, dict]] | None = None


def analyse_statement(sql: str) -> tuple[bool, frozenset[str] | None]:
    try:
        statements = sqlglot.parse(sql, read="duckdb")
    except sqlglot.errors.SqlglotError:
        return False, None
    if len(statements) != 1 or statements[0] is None:
        return False, None
    tree = statements[0]
    deterministic = True
    analysable = True
    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    tables: set[str] = set()
    for node in tree.walk():
        if isinstance(node, exp.Table):
            if not isinstance(node.this, exp.Identifier) or node.db or node.catalog:
                analysable = False
            elif node.name.lower() not in cte_names:
                tables.add(node.name.lower())
        elif isinstance(node, _NONDETERMINISTIC_TYPES):
            deterministic = False
        elif isinstance(node, exp.Func):
            name = node.sql_name().lower() if not isinstance(node, exp.Anonymous) else str(node.name).lower()
            if name in _NONDETERMINISTIC_NAMES:
                deterministic = False
    return deterministic, (frozenset(tables) if analysable else None)


def _registry_by_name() -> dict[str, dict]:
    global _registry_memo
    from src.repositories import table_registry_repo

    now = time.monotonic()
    if _registry_memo is not None and now - _registry_memo[0] < _REGISTRY_TTL_SECONDS:
        return _registry_memo[1]
    by_name: dict[str, dict] = {}
    for row in table_registry_repo().list_all():
        for name in (row.get("name"), row.get("id")):
            if name:
                by_name.setdefault(str(name).lower(), row)
    _registry_memo = (now, by_name)
    return by_name


def table_versions(tables: frozenset[str]) -> tuple[tuple[str, str], ...] | None:
    from src.repositories import sync_state_repo

    if not tables:
        return None
    try:
        registry = _registry_by_name()
        matched = []
        for name in sorted(tables):
            row = registry.get(name)
            if row is None:
                return None
            matched.append(row)
        states: dict[str, dict] | None = None
        versions: list[tuple[str, str]] = []
        for row in matched:
            source_type = row.get("source_type") or ""
            mode = row.get("query_mode") or "local"
            if source_type == "internal" or mode == "remote":
                return None
            if source_type == "data_app":
                version = _app_table_version(row)
            else:
                if states is None:
                    states = {str(s["table_id"]): s for s in sync_state_repo().get_all_states()}
                version = _synced_table_version(row, states)
            if version is None:
                return None
            versions.append((str(row["id"]), version))
        return tuple(sorted(set(versions)))
    except Exception:
        logger.warning("app query cache: could not resolve table versions; skipping the cache", exc_info=True)
        return None


def table_rules(tables: frozenset[str]) -> tuple[str, ...] | None:
    try:
        registry = _registry_by_name()
        rules = tuple((registry.get(name) or {}).get("access_policy_sql") or "" for name in sorted(tables))
    except Exception:
        logger.warning("app query cache: could not read table access rules; skipping the cache", exc_info=True)
        return None
    if any(has_future_bound(rule) for rule in rules):
        return None
    return tuple(hashlib.sha256(rule.encode()).hexdigest()[:20] if rule else "" for rule in rules)


@dataclass
class _Flight:
    event: threading.Event = field(default_factory=threading.Event)
    result: Any = None
    error: BaseException | None = None


class AppQueryCache:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: OrderedDict[tuple, tuple[float, Any]] = OrderedDict()
        self._inflight: dict[tuple, _Flight] = {}

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def run(self, key: tuple, ttl: float, store: bool, compute: Callable[[], Any]) -> Any:
        with self._lock:
            hit = self._entries.get(key) if store else None
            if hit is not None and time.monotonic() - hit[0] < ttl:
                self._entries.move_to_end(key)
                return hit[1]
            flight = self._inflight.get(key)
            leader = flight is None
            if leader:
                flight = _Flight()
                self._inflight[key] = flight
        if not leader:
            flight.event.wait()
            if flight.error is not None:
                raise flight.error
            return flight.result
        try:
            result = compute()
        except BaseException as exc:
            flight.error = exc
            raise
        else:
            flight.result = result
            if store and len(getattr(result, "rows", ())) <= MAX_CACHED_ROWS:
                with self._lock:
                    self._entries[key] = (time.monotonic(), result)
                    self._entries.move_to_end(key)
                    while len(self._entries) > MAX_ENTRIES:
                        self._entries.popitem(last=False)
            return result
        finally:
            with self._lock:
                self._inflight.pop(key, None)
            flight.event.set()


app_query_cache = AppQueryCache()


def run_for_app(
    sql: str,
    limit: int,
    scope: str,
    compute: Callable[[], Any],
    *,
    solo: Callable[[], Any] | None = None,
    row_ceiling: int | None = None,
) -> Any:
    alone = solo or compute
    ttl = cache_seconds()
    if ttl <= 0:
        return alone()
    deterministic, tables = analyse_statement(sql)
    if not deterministic:
        return alone()
    versions = table_versions(tables) if tables else None
    rules = table_rules(tables) if tables else None
    row_limit = min(limit, row_ceiling) if row_ceiling is not None else limit
    ceiling_applies = row_ceiling is not None and row_ceiling <= limit
    key = (scope, sql, row_limit, ceiling_applies, max_result_bytes(), versions, rules)
    return app_query_cache.run(key, ttl, versions is not None and rules is not None, compute)
