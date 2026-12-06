from __future__ import annotations

import logging
import re
from collections.abc import Iterable

logger = logging.getLogger(__name__)

REASONS: frozenset[str] = frozenset(
    {
        "credential_missing",
        "credential_expired",
        "principal_unresolvable",
        "identity_mismatch",
        "cross_source_passthrough_unsupported",
        "local_copy_forbidden",
        "passthrough_path_unsupported",
        "protected_in_source",
        "source_unavailable",
        "mixed_enforcement_unsupported",
        "enforcement_unresolvable",
        "session_not_private",
        "session_private",
    }
)

_DEFAULT_STATUS: dict[str, int] = {
    "cross_source_passthrough_unsupported": 400,
    "mixed_enforcement_unsupported": 400,
    "source_unavailable": 502,
    "enforcement_unresolvable": 503,
}

_DEFAULT_HINT: dict[str, str] = {
    "credential_missing": "Connect your own account with `agnes sources connect <connection>` or open the connect link, then retry.",
    "credential_expired": "Your connection has expired or was revoked. Reconnect with `agnes sources connect <connection>` or open the connect link, then retry.",
    "principal_unresolvable": "This request has no single person identity (for example an agent session). Make it as a signed-in user.",
    "identity_mismatch": "Connect the Google account that matches your Agnes sign-in.",
    "cross_source_passthrough_unsupported": "A statement cannot combine this source with other sources. Query the BigQuery tables on their own.",
    "local_copy_forbidden": "Results from this source are not stored on your machine. Use `agnes query` to read them live.",
    "passthrough_path_unsupported": "This access path is not available for this source. Use /api/query or the MCP query tool.",
    "protected_in_source": "Some requested columns are protected in the source. Remove the named columns from your query, or ask the data owner for access.",
    "source_unavailable": "The source could not be reached. Retry later.",
    "enforcement_unresolvable": (
        "Agnes could not work out whose identity reads this BigQuery data right now, so nothing was read. "
        "Retry in a moment; if it keeps failing, an admin checks the BigQuery connections and table settings."
    ),
    "session_not_private": (
        "Shared conversations, and conversations someone else can read, cannot read data as you. "
        "Start your own conversation and ask there."
    ),
    "session_private": (
        "This conversation read data as the person who started it, so only they can read, share or join it."
    ),
    "mixed_enforcement_unsupported": (
        "This statement reads BigQuery tables that run under different identities: some as each person "
        "(passthrough), some as the service account. Split the query so each part reads tables of one mode, "
        "or ask an admin to give these tables the same enforcement mode."
    ),
}
assert set(_DEFAULT_HINT) == REASONS

SHARED_IDENTITY_HINT = (
    "Shared live data answers every reader with one identity; with BigQuery under each "
    "person's own identity that needs a service account, which a later release adds. "
    "Switch the artifact to per-viewer live data, where each reader's own access applies."
)

MATERIALIZED_BIGQUERY_HINT = (
    "This table is a stored copy of BigQuery data read as the service account; with BigQuery "
    "reading as each person it is not served. An admin re-registers it with query_mode='remote'."
)

_FORBIDDEN_EXTRA = re.compile(r"token|secret|password|authorization|credential", re.IGNORECASE)

_CONNECT_REASONS = frozenset({"credential_missing", "credential_expired"})
_SERVICE_PATH_REASONS = frozenset(
    {
        "passthrough_path_unsupported",
        "mixed_enforcement_unsupported",
        "enforcement_unresolvable",
        "local_copy_forbidden",
    }
)


def refused_connection(exc: BaseException) -> str | None:
    if isinstance(exc, SourceAccessRefusal) and exc.reason in _CONNECT_REASONS:
        return exc.connection
    return None


def connect_url(connection: str) -> str:
    from app.instance_config import get_public_url

    return f"{get_public_url()}/api/source-credentials/{connection}/connect"


class SourceAccessRefusal(Exception):
    def __init__(
        self,
        reason: str,
        *,
        connection: str = "bigquery",
        hint: str | None = None,
        status_code: int | None = None,
        user_id: str | None = None,
        **extra: object,
    ) -> None:
        if reason not in REASONS:
            raise ValueError(f"unknown source-access refusal reason: {reason!r}")
        for key in extra:
            if _FORBIDDEN_EXTRA.search(key):
                raise ValueError(f"refusal detail key {key!r} may carry a secret")
        super().__init__(reason)
        self.user_id = user_id
        self.reason = reason
        self.connection = connection
        self.hint = hint
        self.status_code = status_code if status_code is not None else _DEFAULT_STATUS.get(reason, 403)
        self.extra = dict(extra)

    def audit_fields(self, *, bound: bool) -> dict[str, str]:
        fields: dict[str, str] = {}
        variant = self.extra.get("variant")
        if variant:
            fields["variant"] = str(variant)
        if bound or self.reason not in _SERVICE_PATH_REASONS or variant == "shared_identity":
            fields["credential"] = "delegated"
        return fields

    def to_detail(self) -> dict:
        detail: dict = {
            "reason": self.reason,
            "connection": self.connection,
            "hint": self.hint or _DEFAULT_HINT[self.reason],
        }
        detail.update(self.extra)
        if self.reason in _CONNECT_REASONS and "connect_url" not in detail:
            detail["connect_url"] = connect_url(self.connection)
        return detail


UNRESOLVABLE_CAUSES: frozenset[str] = frozenset(
    {
        "registry_unreadable",
        "connections_unreadable",
        "invalid_stored_mode",
        "connection_not_bigquery",
        "project_unresolvable",
    }
)


class EnforcementUnresolvable(SourceAccessRefusal):
    def __init__(self, cause: str, *, user_id: str | None = None) -> None:
        if cause not in UNRESOLVABLE_CAUSES:
            raise ValueError(f"unknown enforcement resolution failure: {cause!r}")
        super().__init__("enforcement_unresolvable", user_id=user_id)
        self.cause = cause


def refuse_unsupported_bigquery_path(
    user: object, *, hint: str, row: dict | None, resolver: object = None, variant: str | None = None
) -> None:
    from src.source_access import modes

    if not modes.is_bigquery_row(row):
        return
    if not (resolver or modes.ModeResolver()).is_passthrough(row):
        from src.source_access.bq_references import assert_service_rows_admissible

        assert_service_rows_admissible(user, [row])
        return
    from app.auth.session_binding import acting_user_id

    refusal = SourceAccessRefusal("passthrough_path_unsupported", hint=hint, user_id=acting_user_id(user))
    if variant:
        refusal.extra["variant"] = variant
    raise refusal


def refuse_passthrough_bigquery_sql(
    user: object, *, hint: str, statements: Iterable[str], variant: str | None = None
) -> None:
    from src.source_access import modes

    posture = modes.bigquery_read_posture()
    if not posture.any_passthrough:
        return
    statements = list(statements)
    if posture.protection.paths and not any(posture.protection.touches_bigquery_sql(sql) for sql in statements):
        return
    from app.auth.session_binding import acting_user_id

    refusal = SourceAccessRefusal("passthrough_path_unsupported", hint=hint, user_id=acting_user_id(user))
    if variant:
        refusal.extra["variant"] = variant
    raise refusal


def refuse_passthrough_statement(user: object, sql: str) -> None:
    from src.source_access import modes

    protection = modes.bigquery_read_posture().protection
    if protection.touches(sql):
        from app.auth.session_binding import acting_user_id

        refusal = protection.refusal(sql)
        refusal.user_id = acting_user_id(user)
        raise refusal
    if not protection:
        return
    from src.source_access.bq_references import assert_service_rows_admissible
    from src.source_access.read_guard import rows_named_by

    snapshot = modes.current_snapshot()
    service = [r for r in snapshot.rows if (r.get("query_mode") or "") == "remote" and not snapshot.is_protected(r)]
    assert_service_rows_admissible(user, rows_named_by(sql, service))


UNREGISTERED_PATH_HINT = (
    "While some BigQuery tables read as each person, a hybrid statement reaches BigQuery under the service "
    "account only through registered tables. Register the table, or name it the way `agnes catalog` lists it."
)


def refuse_unregistered_bigquery_paths(user: object, sql: str) -> None:
    from src.source_access import modes

    if not modes.bigquery_read_posture().protection:
        return
    from src.source_access.read_guard import unregistered_bigquery_paths

    snapshot = modes.current_snapshot()
    found = unregistered_bigquery_paths(
        sql,
        snapshot.rows,
        default_project=snapshot.default_project,
        extract_views=modes.readable_extract_views(snapshot),
    )
    if not found:
        return
    from app.auth.session_binding import acting_user_id

    raise SourceAccessRefusal(
        "passthrough_path_unsupported",
        hint=UNREGISTERED_PATH_HINT,
        user_id=acting_user_id(user),
        variant="unregistered_path",
        found=", ".join(found[:5]),
    )


def tables_visible_to(user: object, names: Iterable[str]) -> bool:
    wanted = {str(n) for n in names}
    if not wanted or user is None:
        return True
    try:
        from src.rbac import get_accessible_tables

        allowed = get_accessible_tables(user)
        if allowed is None:
            return True
        from src.repositories import table_registry_repo

        allowed_ids = set(allowed)
        visible: set[str] = set()
        for row in table_registry_repo().list_by_source("bigquery"):
            if str(row.get("id")) in allowed_ids:
                visible |= {str(key) for key in (row.get("id"), row.get("name")) if key}
    except Exception:
        logger.exception("source-access refusal: the caller's tables are unreadable; naming none")
        return False
    return wanted <= visible


def mixed_enforcement_refusal(
    user: object, *, passthrough: Iterable[str], service: Iterable[str]
) -> SourceAccessRefusal:
    from app.auth.session_binding import acting_user_id

    passthrough, service = sorted(set(passthrough)), sorted(set(service))
    if not tables_visible_to(user, [*passthrough, *service]):
        return SourceAccessRefusal("mixed_enforcement_unsupported", user_id=acting_user_id(user))
    return SourceAccessRefusal(
        "mixed_enforcement_unsupported",
        user_id=acting_user_id(user),
        passthrough_tables=passthrough,
        service_tables=service,
    )


def is_materialized_bigquery(row: dict | None) -> bool:
    return (
        bool(row) and (row.get("source_type") or "") == "bigquery" and (row.get("query_mode") or "") == "materialized"
    )


def materialized_bigquery_refusal(user: object = None, *, table: str | None = None) -> SourceAccessRefusal:
    from app.auth.session_binding import acting_user_id

    extra = {"table": table} if table else {}
    return SourceAccessRefusal(
        "passthrough_path_unsupported",
        hint=MATERIALIZED_BIGQUERY_HINT,
        user_id=acting_user_id(user),
        variant="materialized_copy",
        **extra,
    )


def refuse_materialized_bigquery(user: object, row: dict | None) -> None:
    if not is_materialized_bigquery(row):
        return
    from src.source_access import modes

    if modes.effective_enforcement_mode(row or {}) == "passthrough":
        raise materialized_bigquery_refusal(user, table=str((row or {}).get("id") or "") or None)
    from src.source_access.stored_results import materialized_withheld

    if materialized_withheld(row):
        raise stored_materialized_refusal(user, table=str((row or {}).get("id") or "") or None)


def stored_materialized_refusal(user: object = None, *, table: str | None = None) -> SourceAccessRefusal:
    from app.auth.session_binding import acting_user_id
    from src.source_access.stored_results import materialized_hint

    extra = {"table": table} if table else {}
    return SourceAccessRefusal(
        "passthrough_path_unsupported",
        hint=materialized_hint(table),
        user_id=acting_user_id(user),
        variant="materialized_copy",
        **extra,
    )
