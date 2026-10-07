from __future__ import annotations

import re
from collections.abc import Callable, Iterable

from src.source_access.bq_references import DryRun

_BACKTICK_PATH = re.compile(r"`([^`.]+)\.([^`.]+)\.([^`.]+)`")


def backtick_references(sql: str) -> tuple[tuple[str, str, str], ...]:
    return tuple(dict.fromkeys(m.groups() for m in _BACKTICK_PATH.finditer(sql)))


def fake_service_dry_run(
    monkeypatch,
    *,
    referenced: Iterable[tuple[str, str, str]] | Callable[[str], Iterable[tuple[str, str, str]]] | None = None,
    statement_type: str | None = "SELECT",
    total_bytes: int = 1024,
) -> list[str]:
    import src.source_access.bq_references as refs

    seen: list[str] = []

    def _dry_run(bq, sql, *, labels=None, query_parameters=None):
        seen.append(sql)
        if referenced is None:
            found = backtick_references(sql)
        elif callable(referenced):
            found = tuple(referenced(sql))
        else:
            found = tuple(referenced)
        result = DryRun(bytes=total_bytes, referenced=found, statement_type=statement_type)
        memo = refs._DRY_RUNS.get()
        if memo is not None and not query_parameters:
            memo[sql] = result
        refs._note_source_bases(bq, sql, result)
        return result

    monkeypatch.setattr(refs, "service_dry_run", _dry_run)
    return seen
