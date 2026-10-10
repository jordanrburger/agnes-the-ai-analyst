"""``usage_turns`` is Postgres-only (A3 PG-first ratchet) — prove it fails
CLEAN on a DuckDB-backed instance.

CLAUDE.md -> "Dual-backend discipline": a repository added after the freeze
registers ``PG``-only, and resolving it while the active backend is DuckDB
must raise the typed ``RequiresPostgresBackend`` — which ``app/main.py``
translates into a ``501 requires_postgres_backend`` — never a bare
``KeyError`` surfacing as an unhandled 500. The mechanism itself is pinned by
``tests/test_requires_postgres_backend.py``; this file pins that
``usage_turns`` actually uses it, and that no DuckDB sibling module or
registry backend crept in.

No route exercises the repo yet (the per-turn writers land in later tasks of
the same plan), so there is nothing to add to the parity sweeps'
``_PG_ONLY_ROUTE_EXEMPTIONS`` — the factory call IS the whole reachable
surface today.
"""

from __future__ import annotations

import pytest


def test_usage_turns_repo_raises_requires_postgres_backend_on_duckdb(monkeypatch):
    import src.repositories as factory

    monkeypatch.setattr(factory, "_active_backend", lambda: factory.DUCKDB)

    with pytest.raises(factory.RequiresPostgresBackend) as exc_info:
        factory.usage_turns_repo()
    assert exc_info.value.feature == "usage_turns"
    assert "Postgres" in str(exc_info.value)


def test_usage_turns_is_registered_postgres_only():
    import src.repositories as factory

    entry = factory._REGISTRY["usage_turns"]
    assert factory.DUCKDB not in entry
    assert entry[factory.PG] == ("src.repositories.usage_turns_pg", "UsageTurnsPgRepository")
