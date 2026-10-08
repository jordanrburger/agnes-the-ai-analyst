from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from src.db import LOCAL_VIEWS_SNAPSHOT


class _Rows:
    def __init__(self, rows: Iterable[tuple]) -> None:
        self._rows = list(rows)

    def fetchall(self) -> list[tuple]:
        return list(self._rows)

    def fetchone(self) -> tuple | None:
        return self._rows[0] if self._rows else None


class GateCatalog:
    def __init__(
        self,
        inner: Any,
        *,
        default_catalog: str = "memory",
        views: Iterable[str] = (),
        tables: Iterable[str] = (),
        catalogs: Iterable[tuple[str, str]] = (),
    ) -> None:
        self._inner = inner
        self._default = default_catalog
        self._relations = [(default_catalog, "main", name, "VIEW") for name in views]
        self._relations += [(default_catalog, "main", name, "BASE TABLE") for name in tables]
        self._catalogs = [(default_catalog, "duckdb", False), *((name, kind, False) for name, kind in catalogs)]

    def execute(self, sql: Any, *args: Any, **kwargs: Any) -> Any:
        text = sql if isinstance(sql, str) else ""
        lowered = text.strip().lower()
        if LOCAL_VIEWS_SNAPSHOT in text and lowered.startswith("select"):
            return _Rows(self._relations)
        if lowered == "select current_database()":
            return _Rows([(self._default,)])
        if "from duckdb_databases()" in lowered:
            if "internal" in lowered:
                return _Rows(self._catalogs)
            return _Rows([(name, kind) for name, kind, _internal in self._catalogs])
        return self._inner.execute(sql, *args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)
