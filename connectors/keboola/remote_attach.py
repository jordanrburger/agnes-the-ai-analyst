"""Per-connection `_remote_attach` alias + credential resolution for Keboola
`query_mode='remote'` rows (#2624).

Pre-fix, every `remote` Keboola row shared ONE `_remote_attach` alias
(``kbc``) and ONE `token_env` (the instance-wide ``KEBOOLA_STORAGE_TOKEN``),
first-writer-wins — a row registered against a NAMED ``source_connections``
project either silently repointed the shared alias at the wrong project's
Storage URL, or (the actual runtime path once a second credential group
exists: ``merge=True``, see ``connectors.keboola.extractor._ensure_remote_
attach_row``) was dropped outright, because the generic re-ATTACH resolver
(``src.orchestrator_security.resolve_remote_attach_token``) only ever reads
the process environment and the instance-wide named-secret vault — never a
connection's own vault slot (``connection_secrets_repo``, keyed by
``connection_id``).

This module gives every distinct connection its own alias (so its
``_remote_attach`` row and ``kbc*.<bucket>.<table>`` view never collide with
another connection's), and resolves ITS credential the same way
``app.api.sync._resolve_keboola_credentials`` does for the extractor
subprocess dispatch: the connection's vault slot first, its own
``token_env`` second — never the global env pair, which belongs to a
different project.

Deliberately narrow, mirroring ``connectors.snowflake.settings.resolve_
snowflake_token_for_token_env``'s documented scope: a `_remote_attach` row
carries `alias`/`extension`/`url`/`token_env` and no `connection_id` column
(an extract-contract change out of scope for this fix — see
``docs/superpowers/plans/2026-08-26-derived-connection-model.md``), so the
connection is recovered by reversing the alias against the registry's
current connections rather than being carried on the row itself.
"""

from __future__ import annotations

import hashlib
import logging
import re

logger = logging.getLogger(__name__)

#: The historical alias for a `remote` row on the instance's global/default
#: Keboola project (`connection_id IS NULL`). Frozen for backward
#: compatibility: an already-deployed instance's `agnes query` snippets and
#: any admin-authored SQL reference `kbc.<bucket>.<table>` literally.
GLOBAL_ALIAS = "kbc"

_UNSAFE_ALIAS_CHARS = re.compile(r"[^a-zA-Z0-9_]")
# Same strict DuckDB-identifier shape `src.identifier_validation` enforces —
# a derived alias must pass it too, it is interpolated bare (no quoting) into
# `kbc*.<bucket>.<table>` view SQL.
_SAFE_IDENTIFIER = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")


def alias_for_connection(connection_id: str | None) -> str:
    """The `_remote_attach.alias` a `remote` Keboola row's connection gets.

    `None` (the global/default project) keeps the historical `kbc` alias. A
    named connection gets a deterministic, sanitized `kbc_<id>` alias so each
    connection's remote rows resolve against ITS OWN attach instead of
    first-writer-wins on one shared row.

    Never raises — a `connection_id` whose sanitized form is not a safe
    DuckDB identifier (non-ASCII, too long, empty after sanitizing) still
    gets a stable, safe alias via a short hash, rather than losing the row's
    remote view outright.

    Collision note (Devin review on #2624/#2711): sanitizing collapses every
    disallowed character to `_`, so `conn-a` and `conn_a` would derive the
    SAME alias if both were ever real `connection_id` values. They cannot be
    today — every writer of a `source_connections` row (`app/api/admin_
    source_connections.py`, `app/auth/keboola_provisioning.py`,
    `app/connections_seed.py`) mints `id=str(uuid4())`, and a UUID4 string
    never contains `_`. This function does not itself enforce that
    invariant; a future caller that hands it a non-UUID `connection_id`
    (an import/migration path, say) must pick IDs that stay distinct after
    this sanitizing, or this function needs revisiting first.
    """
    if not connection_id:
        return GLOBAL_ALIAS
    sanitized = _UNSAFE_ALIAS_CHARS.sub("_", connection_id)
    alias = f"{GLOBAL_ALIAS}_{sanitized}"
    if _SAFE_IDENTIFIER.match(alias):
        return alias
    digest = hashlib.sha256(connection_id.encode("utf-8", "surrogatepass")).hexdigest()[:32]
    return f"{GLOBAL_ALIAS}_{digest}"


def resolve_token_for_alias(alias: str) -> str:
    """The Storage API token for a connection-scoped `_remote_attach` alias,
    at ATTACH/replay time.

    Only meaningful for a NAMED-connection alias (never :data:`GLOBAL_ALIAS`
    — that one keeps resolving through the generic env/vault resolver via
    `token_env='KEBOOLA_STORAGE_TOKEN'`, unchanged). Scans the instance's
    registered Keboola connections for the one whose own
    :func:`alias_for_connection` matches, then resolves the credential the
    same way `app.api.sync._resolve_keboola_credentials` does for a
    connection-attributed sync row: the connection's own vault slot first,
    its `token_env` second (allowlist-checked — the name is admin-writable
    connection config, same trust boundary
    `src.orchestrator_security.is_config_secret_env_allowed` already gates
    for the extractor-subprocess dispatch path).

    Returns `""` (never raises) when no connection matches the alias, or
    none of its credential sources resolve — the caller already logs and
    skips the ATTACH on an empty token.
    """
    from src.repositories import connection_secrets_repo, source_connections_repo

    try:
        connections = source_connections_repo().list("keboola")
    except Exception:
        logger.debug("keboola remote_attach: could not list connections", exc_info=True)
        return ""

    match = next((c for c in connections if alias_for_connection(c.get("id")) == alias), None)
    if match is None:
        return ""

    connection_id = match["id"]
    try:
        token = connection_secrets_repo().get(connection_id)
    except Exception:
        logger.debug("keboola remote_attach: vault lookup failed for %s", connection_id, exc_info=True)
        token = None
    if token:
        return token

    token_env = match.get("token_env") or ""
    if not token_env:
        return ""
    from src.orchestrator_security import is_config_secret_env_allowed

    if not is_config_secret_env_allowed(token_env):
        logger.warning(
            "keboola remote_attach: connection %s token_env %r is not on the "
            "config-secret allowlist; refusing to read it (add it to "
            "AGNES_CONFIG_SECRET_ENVS or use a vault secret)",
            connection_id,
            token_env,
        )
        return ""

    import os

    return os.environ.get(token_env, "")


def resolve_keboola_attach_token(alias: str, token_env: str, *, fallback) -> str:
    """The one credential-resolution decision for a Keboola `_remote_attach`
    row's re-ATTACH, shared verbatim by both replay sites —
    `src.orchestrator.SyncOrchestrator._attach_remote_extensions` (the
    rebuild/scheduler path) and `src.db._reattach_remote_extensions` (the
    read-only query path, including the long-lived DuckLake reader).

    Devin review on #2624/#2711 (BUG + SEC findings): before this helper
    existed, only the orchestrator's rebuild path knew to resolve a named
    alias through its connection's own vault slot — `src.db`'s query path
    still called the generic env/named-secret resolver, which cannot see a
    connection-scoped vault slot at all. Worse, on BOTH paths a named alias
    that failed to resolve fell through to that same generic resolver as a
    second attempt — and since every Keboola `_remote_attach` row carries
    the SAME literal `token_env` (`'KEBOOLA_STORAGE_TOKEN'`) regardless of
    alias, that "fallback" always found the GLOBAL project's token and
    silently ATTACHed a NAMED project's URL with it (CWE-668: a named
    connection's data queried under the wrong, unrelated credential).

    `alias == GLOBAL_ALIAS`: `token_env` genuinely names the global,
    instance-wide credential here, so `fallback` (the generic resolver) is
    correct and unchanged from before this fix.

    Any other (connection-scoped) alias: :func:`resolve_token_for_alias` is
    the ONLY correct source, and there is deliberately no fallback — an
    empty return means "skip this ATTACH", never "try the global one".
    """
    if alias == GLOBAL_ALIAS:
        return fallback(token_env)
    return resolve_token_for_alias(alias)
