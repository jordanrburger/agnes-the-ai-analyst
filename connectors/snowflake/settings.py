"""Resolve Snowflake connection settings from a `source_connections` row,
falling back to instance.yaml / env / vault for un-migrated instances."""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

SF_TOKEN_ENV = "SNOWFLAKE_PASSWORD"
SF_PRIVATE_KEY_ENV = "SNOWFLAKE_PRIVATE_KEY"
SF_PRIVATE_KEY_PASSPHRASE_ENV = "SNOWFLAKE_PRIVATE_KEY_PASSPHRASE"


def _resolve_secret(name: str) -> str:
    """Resolve a named credential: env var first, then the vault.

    SECURITY (RBAC review, second round, 2026-08-26): ``name`` is a
    config-embedded secret-ref NAME — ``token_env``, ``private_key_env``, or
    ``private_key_passphrase_env`` — on a Snowflake ``source_connections``
    row's ``config``, or the legacy ``data_source.snowflake.*`` yaml
    equivalent. Both are admin-writable, so ``name`` is untrusted the same
    way a request body is: without this check an admin could point one of
    those fields at an UNRELATED secret's env var (``ANTHROPIC_API_KEY``,
    ``JWT_SECRET_KEY``, ...) and have it ship out as the Snowflake credential
    on the very next attach.

    This is the single function every Snowflake named-secret lookup in this
    module funnels through — the row path's env fallback
    (:func:`_resolve_row_secret`), the legacy yaml path
    (:func:`_resolve_from_instance_config`), and the key-pair passphrase
    lookup for both — which is itself the sole credential dependency of
    :func:`resolve_snowflake_settings`, the one entry point every Snowflake
    consumer (``connectors/snowflake/{extract_init,extractor,remote,
    discovery,semantic_ossie}.py``) calls. Gating here — instead of at each
    of those call sites — closes the gap for all of them at once, matching
    where ``connectors.databricks.semantic_layer._resolve_row_token`` places
    the identical guard for Databricks. The write-time guard
    (``app.api.admin_source_connections._reject_disallowed_config_token_envs``)
    already refuses a bad name at save; this is the resolve-time backstop —
    for a row written before that guard existed, and for the legacy yaml
    path it never covered at all. ``extract_init.py``'s own pre-existing
    ``token_env`` check (checked again right before its ATTACH) is now
    redundant defense-in-depth, not the only gate.
    """
    if not name:
        return ""

    from src.orchestrator_security import is_config_secret_env_allowed

    if not is_config_secret_env_allowed(name):
        logger.warning(
            "snowflake: secret-ref env var %r is not on the config-secret "
            "allowlist; refusing to read it (add it to "
            "AGNES_CONFIG_SECRET_ENVS — or AGNES_REMOTE_ATTACH_TOKEN_ENVS if "
            "the name must also work as a remote-attach token_env — or use a "
            "vault secret)",
            name,
        )
        return ""

    from app.datasource_secrets import datasource_secret

    value = os.environ.get(name, "")
    if not value:
        try:
            value = datasource_secret(name) or ""
        except Exception:
            value = ""
    return value


def _resolve_row_secret(connection: Dict[str, Any], env_name: str) -> str:
    """Vault-first (this connection's own vault slot), then the named env
    var / generic-name vault fallback.

    Mirrors ``src.connection_resolver.resolve_token``'s vault-first
    contract, but the env-var NAME comes from the row's own ``config``
    (or the row's top-level ``token_env`` column for a row seeded before
    this shape existed) rather than a single fixed column — Snowflake can
    carry up to three independent secret-ref names (``token_env`` OR
    ``private_key_env``, plus an optional passphrase), more than the
    generic single-column resolver supports.

    The connection's OWN vault slot (checked first, below) is unaffected by
    the allowlist :func:`_resolve_secret` applies to the env-var fallback —
    it is not selected by an admin-controlled NAME, so there is nothing for
    an attacker-controlled ``env_name`` to redirect.
    """
    try:
        from src.repositories import connection_secrets_repo

        vault_value = connection_secrets_repo().get(connection["id"])
    except Exception:
        vault_value = None
    if vault_value:
        return vault_value
    return _resolve_secret(env_name)


def _resolve_row_passphrase(connection: Dict[str, Any], env_name: str) -> str:
    """The key-pair passphrase for ONE connection: its own ``passphrase``
    vault slot first, then the named-secret fallback.

    The slot (vault key ``"{connection_id}:passphrase"``, written by
    ``PUT .../secret`` with ``kind="passphrase"`` — the same synthetic-key
    trick ``kind="master"`` uses) is what makes the passphrase per-connection.
    Before it existed the only store was the instance-global
    ``SNOWFLAKE_PRIVATE_KEY_PASSPHRASE`` datasource secret, so a second
    key-pair connection with a differently-encrypted private key overwrote
    the first one's passphrase and broke its next attach with a PEM error
    (#2438) — while the private key itself was already per-connection in the
    row's own ``storage`` slot.

    The slot has THREE states and this reads all three (see
    ``app.api.admin_source_connections.passphrase_secret_key``): absent falls
    back, non-empty wins, and **present-but-empty means "this key is not
    encrypted" and also does not fall back**. That last one is why the check
    below is ``is not None`` rather than truthiness: an admin who rotates to
    an unencrypted key needs a way to say so, and on an instance that still
    has the legacy global passphrase set, treating that as absence would hand
    the stale global value to the new key and fail to load it (Devin Review
    on #2438's PR).

    The fallback is not deprecated and is not a migration step: a row saved
    before the slot existed keeps resolving from the named secret, and an
    instance that sets the passphrase through the ENVIRONMENT (never through
    Agnes) keeps working unchanged. It is only ever reached when this
    connection has no slot at all, so a slot can never be silently shadowed
    by the shared name.

    Unlike :func:`_resolve_row_secret` this does NOT fall back to the row's
    ``storage`` slot — that one holds the private key, and handing it back as
    the passphrase would feed a PEM to the decrypt step.
    """
    try:
        from app.secrets_vault import passphrase_secret_key
        from src.repositories import connection_secrets_repo

        repo = connection_secrets_repo()
        slot_key = passphrase_secret_key(connection["id"])
        # `has()` and `get()`, not `get()` alone. `get()` funnels through
        # `decrypt_optional`, which returns None for an UNREADABLE ciphertext
        # (a rotated AGNES_VAULT_KEY, or a value written under the ephemeral
        # fallback before a restart) exactly as it does for a missing row —
        # so `get() is None` conflates "this connection has no passphrase"
        # with "it has one and we cannot read it". Only the first may enable
        # the shared fallback; the second is the failure this function exists
        # to refuse (Copilot on #2438's PR, sharpening the earlier round's
        # fix, which closed the raises-an-exception path and left this one).
        slot_present = repo.has(slot_key)
        slot_value = repo.get(slot_key) if slot_present else None
        if slot_present and slot_value is None:
            logger.warning(
                "snowflake: connection %s HAS a key-pair passphrase slot but its ciphertext "
                "could not be decrypted (rotated AGNES_VAULT_KEY, or written under the "
                "ephemeral fallback?); NOT falling back to %s, which may hold another key's "
                "passphrase. An encrypted key will now fail to decrypt",
                connection.get("id"),
                env_name or SF_PRIVATE_KEY_PASSPHRASE_ENV,
            )
            return ""
    except Exception:
        # A failed read is NOT a confirmed absence, and only a confirmed
        # absence may enable the shared fallback (Devin Review on #2438's
        # PR). Mapping both to None meant a transient vault/DB error on a
        # connection that has its own passphrase handed the key the
        # INSTANCE-WIDE one instead — a credential that plausibly belongs to
        # a different key. Both outcomes fail the decrypt, but only this one
        # fails it while saying nothing, so the warning is the point: it
        # names the connection whose slot could not be read.
        # This returns the same value as a confirmed "key is not encrypted",
        # so downstream cannot tell the two apart and only this log names the
        # difference (Devin Review, later round). That is a deliberate choice
        # between three imperfect options, and the least bad one:
        #
        # * fall back to the shared secret — the bug above, silently uses a
        #   credential that may belong to a different key;
        # * return "" — an ENCRYPTED key then fails its decrypt loudly (a PEM
        #   error naming this connection, alongside this warning), and an
        #   UNENCRYPTED key is unaffected because "" is the right answer for
        #   it;
        # * resolve the whole row to None — fails a connection whose key is
        #   not encrypted at all, i.e. breaks the case option 2 gets right,
        #   and cannot be narrowed to encrypted keys because knowing which is
        #   which requires the passphrase we just failed to read.
        #
        # So the observable outcome is: encrypted key → loud failure, not a
        # wrong credential; unencrypted key → correct behavior. Neither
        # silently authenticates as something else, which is the property
        # that matters here.
        logger.warning(
            "snowflake: could not read the key-pair passphrase slot for connection %s; "
            "NOT falling back to %s, because a failed read does not prove this connection "
            "has no passphrase of its own. An encrypted key will now fail to decrypt "
            "(rather than be handed a credential that may belong to another key)",
            connection.get("id"),
            env_name or SF_PRIVATE_KEY_PASSPHRASE_ENV,
            exc_info=True,
        )
        return ""
    if slot_value is not None:
        return slot_value
    return _resolve_secret(env_name)


def _resolve_from_connection_row(connection: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Settings from a ``source_connections`` row (``source_type='snowflake'``).

    Non-secret coordinates come from ``config``; the credential is
    vault-first via :func:`_resolve_row_secret`. The secret-ref NAME
    (``token_env``/``private_key_env``/``private_key_passphrase_env``) is
    read from ``config`` first (the shape a fresh wizard save writes),
    falling back to the row's top-level ``token_env`` column (the shape
    ``app.connections_seed`` writes when migrating an existing
    ``data_source.snowflake.*`` yaml block) and then the module default —
    so a row from either writer resolves identically.
    """
    config = connection.get("config") or {}
    account = str(config.get("account") or "").strip()
    user = str(config.get("user") or "").strip()
    database = str(config.get("database") or "").strip()
    warehouse = str(config.get("warehouse") or "").strip()
    role = str(config.get("role") or "").strip()
    auth_type = str(config.get("auth_type") or "password").strip() or "password"
    row_token_env = str(connection.get("token_env") or "").strip()

    if auth_type == "key_pair":
        private_key_env = str(config.get("private_key_env") or "").strip() or row_token_env or SF_PRIVATE_KEY_ENV
        private_key_passphrase_env = (
            str(config.get("private_key_passphrase_env") or "").strip() or SF_PRIVATE_KEY_PASSPHRASE_ENV
        )
        private_key = _resolve_row_secret(connection, private_key_env)
        private_key_passphrase = _resolve_row_passphrase(connection, private_key_passphrase_env)
        if not (account and user and private_key and database and warehouse):
            return None
        return {
            "account": account,
            "user": user,
            "database": database,
            "warehouse": warehouse,
            "role": role,
            "auth_type": auth_type,
            "private_key": private_key,
            "private_key_passphrase": private_key_passphrase,
            "private_key_env": private_key_env,
            "private_key_passphrase_env": private_key_passphrase_env,
        }

    token_env = str(config.get("token_env") or "").strip() or row_token_env or SF_TOKEN_ENV
    password = _resolve_row_secret(connection, token_env)
    if not (account and user and password and database and warehouse):
        return None

    return {
        "account": account,
        "user": user,
        "password": password,
        "database": database,
        "warehouse": warehouse,
        "role": role,
        "auth_type": auth_type,
        "token_env": token_env,
    }


def _resolve_from_instance_config() -> Optional[Dict[str, Any]]:
    """Legacy path: ``data_source.snowflake.*`` (instance.yaml / /admin/server-config).

    Kept byte-for-byte so an un-migrated instance (no snowflake row yet)
    keeps resolving exactly as before D2.2.
    """
    from app.instance_config import get_value

    account = get_value("data_source", "snowflake", "account", default="") or ""
    user = get_value("data_source", "snowflake", "user", default="") or ""
    database = get_value("data_source", "snowflake", "database", default="") or ""
    warehouse = get_value("data_source", "snowflake", "warehouse", default="") or ""
    role = get_value("data_source", "snowflake", "role", default="") or ""
    auth_type = get_value("data_source", "snowflake", "auth_type", default="password") or "password"

    if auth_type == "key_pair":
        private_key_env = (
            get_value("data_source", "snowflake", "private_key_env", default=SF_PRIVATE_KEY_ENV) or SF_PRIVATE_KEY_ENV
        )
        private_key_passphrase_env = (
            get_value("data_source", "snowflake", "private_key_passphrase_env", default=SF_PRIVATE_KEY_PASSPHRASE_ENV)
            or SF_PRIVATE_KEY_PASSPHRASE_ENV
        )
        private_key = _resolve_secret(private_key_env)
        private_key_passphrase = _resolve_secret(private_key_passphrase_env)
        if not (account and user and private_key and database and warehouse):
            return None
        return {
            "account": account,
            "user": user,
            "database": database,
            "warehouse": warehouse,
            "role": role,
            "auth_type": auth_type,
            "private_key": private_key,
            "private_key_passphrase": private_key_passphrase,
            "private_key_env": private_key_env,
            "private_key_passphrase_env": private_key_passphrase_env,
        }

    token_env = get_value("data_source", "snowflake", "token_env", default=SF_TOKEN_ENV) or SF_TOKEN_ENV
    password = _resolve_secret(token_env)
    if not (account and user and password and database and warehouse):
        return None

    return {
        "account": account,
        "user": user,
        "password": password,
        "database": database,
        "warehouse": warehouse,
        "role": role,
        "auth_type": auth_type,
        "token_env": token_env,
    }


def resolve_snowflake_settings(connection: Optional[Dict[str, Any]] = None) -> Optional[dict[str, Any]]:
    """Return Snowflake settings, or ``None`` if the instance is not configured.

    Row-first: with no explicit ``connection``, looks up the type's default
    ``source_connections`` row (``resolve_source_connection("snowflake")``)
    and resolves from it when one exists. Falls back to the legacy
    ``data_source.snowflake.*`` instance-config path — byte-compatible —
    when no row is registered yet, which is also what every existing
    zero-arg call and monkeypatch-based test exercises on an instance that
    predates the connection registry.
    """
    if connection is None:
        from src.connection_resolver import resolve_source_connection

        connection = resolve_source_connection("snowflake")
    if connection is not None:
        return _resolve_from_connection_row(connection)
    return _resolve_from_instance_config()


def resolve_snowflake_token_for_token_env(token_env: str) -> str:
    """The Snowflake credential named by a ``_remote_attach`` row's
    ``token_env``, including the one stored in a CONNECTION's own vault slot.

    ``src.orchestrator_security.resolve_remote_attach_token`` — the generic
    resolver the replay path reaches for first — reads only the process
    environment and the instance-wide named-secret vault. Neither holds a
    credential the wizard saved: that lands in the connection's own slot,
    keyed by connection id. So a wizard-created Snowflake connection resolved
    to no token at all and the replay path's ``token_env … not resolvable,
    skipping`` guard dropped the ATTACH — remote Snowflake rows returned
    nothing, for password and key-pair alike (Devin Review on #2438's PR).

    This is the same row-first resolution
    :func:`resolve_snowflake_settings` performs, expressed for a caller that
    has only the NAME to go on. Connector-side on purpose: the generic
    resolver sits in a security module that must not learn per-connector
    storage layouts, and the token_env allowlist has already been enforced by
    the time either call site gets here.

    Returns ``""`` (never None) to match the generic resolver's contract, so
    the guard's ``if token_env and not token`` reads identically for both.

    SCOPE — this and :func:`resolve_snowflake_passphrase_for_token` resolve
    the instance's DEFAULT Snowflake connection, not "the connection this
    ATTACH belongs to". A ``_remote_attach`` row carries ``alias``,
    ``extension``, ``url`` and ``token_env`` and no connection id, so by the
    time the replay path asks, the row it came from is not recoverable
    (Devin Review on #2438's PR). That is exact today — the wizard creates
    one Snowflake connection per instance and says so — but it is a real
    constraint on multi-connection-per-type: a second Snowflake connection
    with ``query_mode='remote'`` rows would have both aliases resolving the
    default row's credential. Fixing it means putting the connection id ON
    the ``_remote_attach`` row (an extract-contract change, every connector's
    ``extract_init``) so the replay can resolve per row; the credential
    plumbing here is then a one-line change from
    ``resolve_snowflake_settings()`` to
    ``resolve_snowflake_settings(connection)``. Design context:
    ``docs/superpowers/plans/2026-08-26-derived-connection-model.md``.
    """
    if not token_env:
        return ""
    settings = resolve_snowflake_settings()
    if not settings:
        return ""
    if settings.get("auth_type") == "key_pair":
        if token_env == settings.get("private_key_env", SF_PRIVATE_KEY_ENV):
            return settings.get("private_key") or ""
        return ""
    if token_env == settings.get("token_env", SF_TOKEN_ENV):
        return settings.get("password") or ""
    return ""


def resolve_snowflake_passphrase_for_token(token_env: str) -> Optional[str]:
    """Return the passphrase that unlocks the private key named by ``token_env``.

    The remote-ATTACH replay path (``src/orchestrator.py``'s ``rebuild`` and
    ``src/db.py``'s re-attach) has only a ``_remote_attach`` row's
    ``token_env`` to go on, so it asks by NAME rather than threading a
    connection through. Row-first all the same: it resolves the settings and
    takes the passphrase THOSE resolved.

    Taking it from the resolved settings is the whole point (#2438, Devin
    Review + Copilot on the PR). It used to re-resolve
    ``_resolve_secret(private_key_passphrase_env)`` here, which reads only the
    instance-global named secret — so a connection whose passphrase lives in
    its own ``kind="passphrase"`` vault slot got ``None`` on every re-attach
    and its encrypted key failed to decrypt, exactly the breakage the slot
    exists to fix, just on the ATTACH path instead of the direct one.
    :func:`_resolve_row_passphrase` already applies the slot-then-named-secret
    precedence, so there is nothing left to look up a second time.
    """
    if not token_env:
        return None
    settings = resolve_snowflake_settings()
    if settings and settings.get("auth_type") == "key_pair":
        if token_env == settings.get("private_key_env", SF_PRIVATE_KEY_ENV):
            return settings.get("private_key_passphrase") or None
    if token_env == SF_PRIVATE_KEY_ENV:
        # No key_pair settings resolved at all (an un-migrated instance whose
        # yaml path returned nothing), so there is no row and no slot to read
        # — the named secret is the only store left.
        return _resolve_secret(SF_PRIVATE_KEY_PASSPHRASE_ENV) or None
    return None
