"""How an artifact's live data actually executes: the server query path.

Spec: ``docs/superpowers/specs/2026-09-22-artifacts-wave2-design.md`` §2.4.
:class:`CatalogRunner` is a thin adapter over
``app.api.query.run_catalog_query`` — the same function ``POST /api/query``
runs — and that thinness is the security argument: catalog RBAC, access
policies, the BigQuery scan cap and the Databricks byte cap apply to artifact
data because artifact data goes through the code that applies them, not
because a second implementation remembered to.

It is a class with one method so tests can inject a fake (they must: a real
run wants an analytics DuckDB, a registry and a bucket) and so a future
runner — a warehouse-native one, say — is a constructor argument rather than
an ``if`` inside the live-data service.
"""

from __future__ import annotations

from typing import Any, Protocol


class QueryRunner(Protocol):
    """What :class:`src.artifacts.live_data.LiveDataService` needs from a runner."""

    def run(
        self,
        sql: str,
        *,
        user: dict,
        max_rows: int,
        timeout_s: int,
        shared_identity: bool = False,
        http_request: Any = None,
        inputs: Any = None,
    ) -> Any:  # pragma: no cover - protocol
        ...


class CatalogRunner:
    """Run one statement under ``user``'s authority, server-side.

    ``user`` is a real user dict (the artifact's data identity, or the
    viewer) — never a widened one. The access-policy layer binds
    ``$user_email`` / ``$user_id`` / ``$user_groups`` from exactly this dict,
    so passing the owner's identity where the viewer's belongs would silently
    show one reader another's rows. The live-data service is the only caller
    and resolves the dict per mode.
    """

    def run(
        self,
        sql: str,
        *,
        user: dict,
        max_rows: int,
        timeout_s: int,
        shared_identity: bool = False,
        http_request: Any = None,
        inputs: Any = None,
    ):
        from app.api.query import run_catalog_query
        from src.request_memo import isolated_request_memo

        with isolated_request_memo():
            return run_catalog_query(
                sql,
                user=user,
                max_rows=max_rows,
                timeout_s=timeout_s,
                shared_identity=shared_identity,
                http_request=http_request,
                inputs=inputs,
                semantic_advisory=False,
            )
