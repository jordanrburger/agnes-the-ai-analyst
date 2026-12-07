"""Per-type validation for source_connections.config (spec 2026-06-12 §3.1).

Mirrors the ResourceTypeSpec pattern in app/resource_types.py: adding a
source type registers a spec here — no DB migration. Validation runs at
registration time (admin API / seeding), so consumers downstream never
see a denormalized config (e.g. a trailing-slash stack URL).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Mapping, Tuple
from uuid import UUID

from src.ingest.document_source_config import ConfluenceConfig, DOCUMENT_SOURCE_CONFIGS

DOCUMENT_SYNC_DEFAULT_SCHEDULE = "every 6h"
GOOGLE_DRIVE_DEFAULT_SCHEDULE = DOCUMENT_SYNC_DEFAULT_SCHEDULE
DOCUMENT_SYNC_MIN_INTERVAL_MINUTES = 15
GOOGLE_DRIVE_CONFIG_KEYS = frozenset({"folder_id", "collection_id", "recursive", "schedule", "folder_name"})
_DRIVE_ID = re.compile(r"[A-Za-z0-9_-]+")


@dataclass(frozen=True)
class ConnectionSpec:
    """One source type's ``config`` contract.

    ``validate`` is the authority — it is what the admin API runs, and it
    returns the normalized config. The three descriptive fields beside it
    exist so a client can say what a type needs WITHOUT re-deriving it from
    the validator body: ``agnes admin connection add --source-type X
    --config '<json>'`` pre-validates locally and, on a miss, prints these
    (see ``agnes admin connection specs``). They are kept honest rather than
    decorative by ``tests/test_connection_specs_fields.py``, which drops each
    declared ``required`` key from an otherwise-complete config and asserts
    ``validate`` actually rejects it — so a required key added to a validator
    without being declared here fails CI.
    """

    source_type: str
    validate: Callable[[Dict[str, Any]], Dict[str, Any]]  # returns normalized config
    #: Keys ``validate`` refuses to run without.
    required: Tuple[str, ...] = ()
    #: Keys ``validate`` accepts and defaults; not exhaustive for
    #: server-written shapes (e.g. sharepoint ``scopes``) or secret-ref NAME
    #: fields, which the admin API's own allowlist guard owns.
    optional: Tuple[str, ...] = ()
    #: Per-key one-liner for ``--help``-style output. Sparse by design: a key
    #: whose name says it all needs no entry.
    hints: Mapping[str, str] = field(default_factory=dict)
    #: What to store with ``agnes admin connection secret`` afterwards — the
    #: "not done yet" half of creating a connection.
    secret_help: str = ""
    uses_connection_secret: bool = True
    #: Whether this type's settings resolver only ever consults the DEFAULT
    #: row. True for exactly the three that resolve with a bare
    #: ``resolve_source_connection(type)`` — i.e. ``repo.get_default(type)``
    #: — so a non-default row of those types is registered, listed, and never
    #: consulted, and the command that created it reported success for a
    #: connection that cannot serve a query (Devin Review on #2438's PR).
    #:
    #: Defaults to FALSE, and each of those three opts IN. The first cut had
    #: it the other way round, which made the flag an assumption about every
    #: type rather than a fact about three: SharePoint resolves an explicit
    #: row (``resolve_sharepoint_settings(connection)``) and was warned about
    #: anyway (Devin Review, next round). A wrong False is a missing warning;
    #: a wrong True tells an operator their working connection is broken, so
    #: the default belongs on the quieter side. Kept honest by
    #: ``tests/test_connection_specs_fields.py``, which derives the true set
    #: from the source tree rather than restating it.
    resolver_uses_default_only: bool = False


def _validate_keboola(config: Dict[str, Any]) -> Dict[str, Any]:
    url = str(config.get("stack_url") or "").strip().rstrip("/")
    if not url:
        raise ValueError("keboola connection requires config.stack_url")
    if not url.startswith("https://"):
        raise ValueError(f"stack_url must be https://, got: {url!r}")
    return {**config, "stack_url": url}


def _validate_bigquery(config: Dict[str, Any]) -> Dict[str, Any]:
    project = str(config.get("project") or "").strip()
    if not project:
        raise ValueError("bigquery connection requires config.project")
    out = {**config, "project": project}
    out.setdefault("location", "us")
    return out


def _validate_databricks(config: Dict[str, Any]) -> Dict[str, Any]:
    host = str(config.get("host") or "").strip().rstrip("/")
    if not host:
        raise ValueError("databricks connection requires config.host")
    if not host.startswith("https://"):
        raise ValueError(f"host must be https://, got: {host!r}")
    warehouse_id = str(config.get("warehouse_id") or "").strip()
    if not warehouse_id:
        raise ValueError("databricks connection requires config.warehouse_id")
    return {**config, "host": host, "warehouse_id": warehouse_id}


def _validate_snowflake(config: Dict[str, Any]) -> Dict[str, Any]:
    """Mirrors ``connectors.snowflake.settings.resolve_snowflake_settings``'s
    read set exactly: ``account``, ``user``, ``database``, ``warehouse`` are
    the coordinates required to open a session; ``role``/``auth_type`` get
    the resolver's own defaults when omitted. The secret refs
    (``token_env``/``private_key_env``/``private_key_passphrase_env``) are
    already optional there (each falls back to a well-known default env var
    name), so they pass through unvalidated here too.
    """
    account = str(config.get("account") or "").strip()
    if not account:
        raise ValueError("snowflake connection requires config.account")
    user = str(config.get("user") or "").strip()
    if not user:
        raise ValueError("snowflake connection requires config.user")
    database = str(config.get("database") or "").strip()
    if not database:
        raise ValueError("snowflake connection requires config.database")
    warehouse = str(config.get("warehouse") or "").strip()
    if not warehouse:
        raise ValueError("snowflake connection requires config.warehouse")
    auth_type = str(config.get("auth_type") or "password").strip() or "password"
    if auth_type not in ("password", "key_pair"):
        raise ValueError(f"auth_type must be 'password' or 'key_pair', got: {auth_type!r}")
    out = {**config, "account": account, "user": user, "database": database, "warehouse": warehouse}
    out.setdefault("role", "")
    out["auth_type"] = auth_type
    return out


def _validate_sharepoint(config: Dict[str, Any]) -> Dict[str, Any]:
    """Mirrors ``connectors.sharepoint.settings.resolve_sharepoint_settings``'s
    read set: ``tenant_id``/``client_id`` are plain identity fields typed in
    the connect wizard's step 1 (never travel through a conversation). The
    certificate itself is never here — it lives in the connection's vault
    slot (``PUT .../secret``) or the deployment's ``cert_private_key_env``
    (an admin-writable secret-ref NAME, not a value, so it passes through
    unvalidated here — the shared allowlist guard runs at the admin-API layer,
    same as Snowflake/Databricks's token-env fields).

    ``scopes`` (the wizard's step-2/3 output — selected site/library rows,
    each ``{source_scope_id, display_path, anonymize, collection_id}``) is
    admin/server-written via the dedicated sharepoint scopes endpoints, not
    typed by hand, so it also passes through unvalidated here rather than
    duplicating that shape's ownership.
    """
    tenant_id = str(config.get("tenant_id") or "").strip()
    if not tenant_id:
        raise ValueError("sharepoint connection requires config.tenant_id")
    client_id = str(config.get("client_id") or "").strip()
    if not client_id:
        raise ValueError("sharepoint connection requires config.client_id")
    # Mirrors Snowflake's auth_type normalization: default the method, reject
    # the unknown, so a typo fails at save time rather than at first resolve.
    auth_method = str(config.get("auth_method") or "certificate").strip() or "certificate"
    if auth_method not in ("certificate", "client_secret"):
        raise ValueError(f"auth_method must be 'certificate' or 'client_secret', got: {auth_method!r}")
    return {**config, "tenant_id": tenant_id, "client_id": client_id, "auth_method": auth_method}


def _whole_days(config: Dict[str, Any], key: str, default: int, upper: int) -> int:
    value = config.get(key)
    if value is None or value == "":
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"{key} must be a whole number of days between 1 and {upper}")
    try:
        number = float(value)
    except ValueError as exc:
        raise ValueError(f"{key} must be a whole number of days between 1 and {upper}") from exc
    if not number.is_integer() or not 1 <= number <= upper:
        raise ValueError(f"{key} must be a whole number of days between 1 and {upper}")
    return int(number)


def _validate_claude_enterprise(config: Dict[str, Any]) -> Dict[str, Any]:
    if "base_url" in config:
        raise ValueError(
            "claude_enterprise connections always use https://api.anthropic.com; config.base_url is not accepted"
        )
    backfill_days = _whole_days(config, "backfill_days", 30, 365)
    refresh_days = _whole_days(config, "refresh_days", 2, 31)
    return {**config, "backfill_days": backfill_days, "refresh_days": refresh_days}


def _document_sync_schedule(value: Any) -> str:
    from src.scheduler import is_valid_schedule, shortest_gap_minutes

    schedule = str(value or "").strip()
    if schedule and schedule.lower() != "manual":
        gap = shortest_gap_minutes(schedule)
        too_frequent = gap is not None and gap < DOCUMENT_SYNC_MIN_INTERVAL_MINUTES
        if not is_valid_schedule(schedule) or schedule.lower() == "on_change" or too_frequent:
            raise ValueError(
                "config.schedule must be 'manual' or a schedule like 'every 6h', 'daily 03:00' or a cron line, "
                f"at least {DOCUMENT_SYNC_MIN_INTERVAL_MINUTES} minutes apart"
            )
    return schedule


def _validate_google_drive(config: Dict[str, Any]) -> Dict[str, Any]:
    unknown = sorted(set(config) - GOOGLE_DRIVE_CONFIG_KEYS - {"sync"})
    if unknown:
        raise ValueError(f"google_drive connection does not accept config.{', config.'.join(unknown)}")
    folder_id = str(config.get("folder_id") or "").strip()
    if not folder_id:
        raise ValueError("google_drive connection requires config.folder_id")
    if not _DRIVE_ID.fullmatch(folder_id):
        raise ValueError("config.folder_id may hold only letters, digits, '-' and '_' (the id from the folder's URL)")
    collection_id = str(config.get("collection_id") or "").strip()
    if not collection_id:
        raise ValueError("google_drive connection requires config.collection_id")
    recursive = config.get("recursive", False)
    if not isinstance(recursive, bool):
        raise ValueError("config.recursive must be true or false")
    out: Dict[str, Any] = {"folder_id": folder_id, "collection_id": collection_id, "recursive": recursive}
    folder_name = str(config.get("folder_name") or "").strip()
    if folder_name:
        out["folder_name"] = folder_name[:200]
    schedule = _document_sync_schedule(config.get("schedule"))
    if schedule:
        out["schedule"] = schedule
    return out


_CONFLUENCE_SERVICE_REQUIRED = ("site_url", "cloud_id", "space_id", "service_account_email", "collection_id")


def _validate_confluence_service(config: Dict[str, Any]) -> Dict[str, Any]:
    if set(config) - {*_CONFLUENCE_SERVICE_REQUIRED, "schedule"}:
        raise ValueError("unexpected Confluence service connection configuration field")
    area = ConfluenceConfig.validate_config(
        {
            "site_url": config.get("site_url"),
            "space_ids": [config.get("space_id")],
            "collection_id": config.get("collection_id"),
        }
    )
    try:
        cloud_id = str(UUID(str(config.get("cloud_id") or "").strip()))
    except ValueError:
        raise ValueError("config.cloud_id must be the Atlassian Cloud ID UUID") from None
    email = str(config.get("service_account_email") or "").strip()
    if len(email) > 254 or not re.fullmatch(r"[^@\s\x00-\x1f\x7f]+@[^@\s\x00-\x1f\x7f]+\.[^@\s\x00-\x1f\x7f]+", email):
        raise ValueError("config.service_account_email must be an email address")
    return {
        "site_url": area["site_url"],
        "cloud_id": cloud_id,
        "space_id": area["space_ids"][0],
        "service_account_email": email,
        "collection_id": area["collection_id"],
        "schedule": _document_sync_schedule(config.get("schedule")) or DOCUMENT_SYNC_DEFAULT_SCHEDULE,
    }


_SPECS: Dict[str, ConnectionSpec] = {
    **{
        name: ConnectionSpec(
            name,
            config_class.validate_config,
            required=tuple(key for key, field_info in config_class.model_fields.items() if field_info.is_required()),
            optional=tuple(
                key for key, field_info in config_class.model_fields.items() if not field_info.is_required()
            ),
            hints={"root_id": "Set root_id or drive_id to select the sync scope"}
            if name == "google_drive_documents"
            else {},
            secret_help="Provision each reader's delegated credential in the document source vault.",
            uses_connection_secret=False,
        )
        for name, config_class in DOCUMENT_SOURCE_CONFIGS.items()
    },
    "keboola": ConnectionSpec(
        "keboola",
        _validate_keboola,
        required=("stack_url",),
        hints={"stack_url": "https:// URL of the Keboola stack"},
        secret_help="agnes admin connection secret <id>  (the Storage API token; "
        "--kind master for the semantic-layer owner token)",
    ),
    "bigquery": ConnectionSpec(
        "bigquery",
        _validate_bigquery,
        required=("project",),
        optional=("location",),
        hints={"location": "BigQuery location, defaults to 'us'"},
        secret_help="instance-wide, not per connection: set BIGQUERY_SERVICE_ACCOUNT_JSON under "
        "/admin/datasource-credentials (or give the server ADC)",
        uses_connection_secret=False,
        resolver_uses_default_only=True,
    ),
    "databricks": ConnectionSpec(
        "databricks",
        _validate_databricks,
        required=("host", "warehouse_id"),
        optional=("catalog",),
        hints={"host": "https:// workspace URL", "warehouse_id": "SQL warehouse id"},
        secret_help="agnes admin connection secret <id>  (the workspace PAT)",
        resolver_uses_default_only=True,
    ),
    "snowflake": ConnectionSpec(
        "snowflake",
        _validate_snowflake,
        required=("account", "user", "database", "warehouse"),
        optional=("role", "auth_type"),
        hints={
            "account": "account identifier, no .snowflakecomputing.com suffix",
            "user": "service user name",
            "auth_type": "password | key_pair (default password; prefer key_pair "
            "— Snowflake is removing single-factor password auth for service users)",
        },
        secret_help="agnes admin connection secret <id> --from-file key.pem  (the private key, "
        "or the password for auth_type=password); --kind passphrase for an encrypted key's passphrase",
        resolver_uses_default_only=True,
    ),
    "sharepoint": ConnectionSpec(
        "sharepoint",
        _validate_sharepoint,
        required=("tenant_id", "client_id"),
        optional=("auth_method",),
        hints={
            "tenant_id": "needed to crawl; to generate the certificate first, add the connection with no config",
            "client_id": "needed to crawl, together with tenant_id",
            "auth_method": "certificate | client_secret (default certificate)",
        },
        secret_help="agnes admin sharepoint certificate generate <id>  (the server makes the key "
        "pair and writes only the public .cer for IT; works before tenant_id/client_id), or "
        "agnes admin connection secret <id> --from-file cert.pem for your own certificate AND its "
        "private key in one PEM, or the Entra client secret for auth_method=client_secret",
    ),
    "google_drive": ConnectionSpec(
        "google_drive",
        _validate_google_drive,
        required=("folder_id", "collection_id"),
        optional=("recursive", "schedule", "folder_name"),
        hints={
            "folder_id": "the id in the folder's Drive URL; its Google Docs are synced as text",
            "collection_id": "the Collection that receives the documents",
            "recursive": "also read sub-folders, defaults to false",
            "schedule": "'manual' or e.g. 'every 6h' (the default), at least 15 minutes apart",
        },
        secret_help="agnes admin connection secret <id> --from-file key.json  (a service account's JSON key; "
        "share the folder with its client_email)",
    ),
    "confluence_service": ConnectionSpec(
        "confluence_service",
        _validate_confluence_service,
        required=_CONFLUENCE_SERVICE_REQUIRED,
        optional=("schedule",),
        hints={
            "site_url": "the Confluence Cloud site URL, without /wiki",
            "cloud_id": "the Atlassian Cloud ID of the site",
            "space_id": "the numeric ID of one Confluence space",
            "service_account_email": "the email address of the Atlassian service account",
            "collection_id": "the dedicated empty Collection that receives the documents",
            "schedule": "'manual' or e.g. 'every 6h' (the default), at least 15 minutes apart",
        },
        secret_help="agnes admin connection secret <id>  (the Atlassian service account's scoped API token)",
    ),
    "claude_enterprise": ConnectionSpec(
        "claude_enterprise",
        _validate_claude_enterprise,
        optional=("backfill_days", "refresh_days"),
        hints={
            "backfill_days": "how many days back the first run pulls, 1-365, defaults to 30",
            "refresh_days": "trailing days re-pulled on every run because figures are revised, 1-31, defaults to 2",
        },
        secret_help="agnes admin connection secret <id>  (the Analytics API key with scope read:analytics, "
        "created by the Claude Enterprise primary owner)",
    ),
}


def connection_source_types() -> Tuple[str, ...]:
    """Every source type that has a spec, i.e. every type the admin API will
    create a connection for. Sorted, so a client's ``--help`` text is stable.
    """
    return tuple(sorted(_SPECS))


def connection_spec(source_type: str) -> ConnectionSpec:
    """The spec for ``source_type``. Raises ``ValueError`` with the same
    message :func:`validate_connection_config` uses for an unknown type, so
    a client can surface one sentence for both.
    """
    spec = _SPECS.get(source_type)
    if spec is None:
        raise ValueError(f"unknown source_type: {source_type!r}")
    return spec


#: Field names that would hold a secret VALUE rather than a coordinate or a
#: secret-ref NAME. `config` is stored as-is on the row and is readable by
#: every admin surface that lists connections, so a credential put here is
#: persisted in the clear and — via `agnes admin connection add --config` —
#: also lands on argv, which is the exposure `--token` was removed to close
#: (Copilot on #2438's PR). The vault slots are the only place a credential
#: belongs: `PUT /api/admin/source-connections/{id}/secret`.
#:
#: Names ending `_env` are deliberately NOT here: those are secret-ref NAMES
#: (`token_env`, `private_key_env`, `private_key_passphrase_env`), which are
#: the supported way to point at a credential and are separately gated by
#: `app.api.admin_source_connections._reject_disallowed_config_token_envs`.
_SECRET_VALUE_FIELDS: frozenset[str] = frozenset(
    {
        "password",
        "token",
        "secret",
        "api_key",
        "apikey",
        "private_key",
        "passphrase",
        "private_key_passphrase",
        "client_secret",
        "storage_token",
        "access_token",
        "refresh_token",
        "service_account_json",
        "cert_private_key",
    }
)


def reject_secret_values(config: Dict[str, Any], *, per_reader: bool = False) -> None:
    """Raise ``ValueError`` if ``config`` carries a credential VALUE.

    Applies to every source type, before that type's own validator, because
    the rule is about where secrets live rather than about any one shape.
    Runs inside :func:`validate_connection_config`, so the admin API and the
    CLI's local pre-validation enforce it from one definition rather than
    two that can drift.
    """
    offenders = sorted(k for k in config if k.lower() in _SECRET_VALUE_FIELDS)
    if offenders:
        if per_reader:
            raise ValueError("config must not contain credential values; provision delegated credentials per reader")
        raise ValueError(
            f"config must not contain credential values ({', '.join(offenders)}) — "
            "config is stored in the clear and travels on argv; store the credential with "
            "`agnes admin connection secret <id>` (or PUT .../{id}/secret) instead"
        )


def validate_connection_config(source_type: str, config: Dict[str, Any]) -> Dict[str, Any]:
    spec = connection_spec(source_type)
    reject_secret_values(config, per_reader=source_type in DOCUMENT_SOURCE_CONFIGS)
    validated = spec.validate(config)
    _reject_pinned_endpoint_override(source_type, validated)
    return validated


def _reject_pinned_endpoint_override(source_type: str, config: dict[str, Any]) -> None:
    """Refuse a connection row whose endpoint contradicts a deployment pin
    (``AGNES_CONFIG_ENDPOINT_LOCKS``, #2515).

    A connection row's ``config.stack_url`` / ``config.host`` is where that
    connection's stored credential is SENT, and the row is admin-editable
    through ``/api/admin/source-connections`` — the same redirection the pin
    closes on the ``instance.yaml`` leaf, through the newer door. Pinning only
    the leaf would have left this open on every instance that has registered a
    connection, because the settings resolvers are row-first (Devin Review on
    PR #2636).

    Enforced here rather than at each endpoint because every create and update
    reaches :func:`validate_connection_config` — the same chokepoint that
    already refuses a secret value pasted into ``config``.

    ``ValueError`` is the contract this module's validators already raise, and
    what the admin API turns into a 4xx.
    """
    from src.orchestrator_security import normalize_endpoint, pinned_connection_endpoint

    pin = pinned_connection_endpoint(source_type)
    if pin is None:
        return
    field, pinned = pin
    raw = str(config.get(field) or "").strip()
    # Compared canonically, so a row that a connector's own normalization
    # would accept is not refused here for case or a default port — the two
    # ends disagreeing is what let a valid pin store a row the client then
    # rejected (Devin Review on PR #2647).
    given = normalize_endpoint(raw)
    if not given or given == normalize_endpoint(pinned):
        return
    raise ValueError(
        f"{source_type} connection config.{field} is pinned to {pinned} by the deployment "
        f"(AGNES_CONFIG_ENDPOINT_LOCKS) and cannot be set to {raw!r} — it is where this "
        "connection's credential is sent. Remove the lock on the deployment side first."
    )
