"""Table-access checks — thin wrappers over ``app.auth.access.can_access``.

Module exists for legacy import paths (``app/api/data.py``, ``app/api/sync.py``,
``app/api/catalog.py``, ``app/api/v2_*``, ``app/api/query.py``) that already
import ``can_access_table`` / ``get_accessible_tables`` from here. The
authorization itself flows through ``app.auth.access`` — this file is a
shim mapping the table-grain helpers onto the generic resource_grants check.
"""

import logging
import uuid
from dataclasses import dataclass, replace
from typing import Optional

import duckdb
from fastapi import HTTPException

from src.db import get_system_db

logger = logging.getLogger(__name__)


NEXT_STEPS = {
    "retired": "use_successor",
    "retired_no_successor": "check_name",
    "retired_successor_unreadable": "ask_admin",
    "outside_scope": "widen_scope",
    "internal_unavailable": "none",
    "internal_not_granted": "ask_admin",
    "package_addable": "add_package",
    "in_no_package": "ask_admin",
    "package_not_granted": "ask_admin",
    "not_in_stack": "ask_admin",
    "unregistered": "check_name",
}


SCOPE_REASONS = frozenset({"internal_not_granted", "package_not_granted"})


@dataclass(frozen=True)
class TableDenial:
    reason: str
    message: str
    table_id: str | None = None
    addable_packages: int = 0


def _credential_surface(user) -> str:
    """The credential's data-read surface: ``'all'`` or ``'stack'`` (v106).

    Stashed onto the user dict by ``resolve_token_to_user`` from the PAT
    row's ``surface`` column. Every non-PAT credential (session JWT,
    scheduler shared-secret, local-dev bypass) and every internal caller
    that builds a bare user dict simply lacks the key — and MUST read as
    ``'all'`` so their behavior is unchanged; only a PAT explicitly minted
    with ``surface='stack'`` narrows an admin to the stack branch. Any
    unrecognized value fails closed to ``'stack'`` (never widens).
    """
    if not isinstance(user, dict):
        return "all"
    value = user.get("credential_surface", "all") or "all"
    return "all" if value == "all" else "stack"


def channel_refusal_hint(user) -> str | None:
    from src.source_access.channel_reach import CHANNEL_DATA_HINT, is_channel_principal

    return CHANNEL_DATA_HINT if is_channel_principal(user) else None


def table_denial(
    table_id: str, user=None, conn: duckdb.DuckDBPyConnection | None = None, lookup: str | None = None
) -> TableDenial:
    from app.auth.session_principal import PRINCIPAL_TYPES

    denial = _stack_denial(table_id, user, conn, lookup)
    if isinstance(user, PRINCIPAL_TYPES) and denial.reason in SCOPE_REASONS:
        return replace(denial, reason="outside_scope")
    return denial


def _stack_denial(
    table_id: str, user=None, conn: duckdb.DuckDBPyConnection | None = None, lookup: str | None = None
) -> TableDenial:
    """Standardized 403 decision for table-access denial: why, what to do next, and the message.

    All CLI surfaces (`agnes query`, `agnes snapshot create`,
    `agnes data <id>/download`, `/api/v2/schema`, `/api/v2/sample`)
    funnel through ``can_access_table`` and return the same message so
    the analyst's mental model stays consistent: "the table I asked
    about isn't in my stack — admin needs to add it to a Data Package".

    Internal tables (``agnes_sessions`` & co.) get their own wording: they
    are stack-gated like any other table since the ``agnes-usage`` package
    (see ``connectors/internal/registry.py``), but they are never
    distributed to the laptop — `agnes pull` skips them — so the generic
    "then run `agnes pull` to refresh" tail would name a next step that
    cannot work. Same convention as ``cli/query_hints.py``: a denial says
    what to do next, and only things that actually help.

    An internal table whose source exists only on Postgres (``agnes_turns``)
    gets a third wording on a DuckDB-backed instance: it is not registered
    there at all, so the package sentence would send the analyst to an admin
    for a grant they may already hold and that could never surface the table.
    """
    from connectors.internal.access import is_internal_table, is_switch_gated
    from src.table_retirement import retired_denial

    retired = retired_denial(table_id, user, conn, lookup)
    if retired is not None:
        message, has_successor, readable = retired
        reason = (
            "retired" if readable else "retired_successor_unreadable" if has_successor else "retired_no_successor"
        )
        return TableDenial(reason, message, _registered_id(lookup or table_id))

    if is_internal_table(table_id):
        from connectors.internal.registry import (
            PEOPLE_PACKAGE_SLUG,
            PEOPLE_TABLE_IDS,
            USAGE_PACKAGE_SLUG,
            internal_table_available,
        )

        if not internal_table_available(table_id) and is_switch_gated(table_id):
            return TableDenial(
                "internal_unavailable",
                f"Table '{table_id}' is not available on this instance: it lists everyone's sessions and "
                f"needs the `usage_visible_to_everyone` switch turned on. Your own sessions are in "
                f"'agnes_sessions'.",
                table_id,
            )

        if not internal_table_available(table_id):
            return TableDenial(
                "internal_unavailable",
                f"Table '{table_id}' is not available on this instance: it "
                f"projects app state that exists only on the Postgres backend, "
                f"and this server runs the DuckDB backend. Run `agnes catalog` "
                f"for the tables this instance does serve.",
                table_id,
            )

        channel_hint = channel_refusal_hint(user)
        if channel_hint:
            return TableDenial("internal_not_granted", channel_hint, table_id)
        if table_id in PEOPLE_TABLE_IDS:
            return TableDenial(
                "internal_not_granted",
                f"Table '{table_id}' is not in your stack. Ask an admin to grant you the "
                f"'{PEOPLE_PACKAGE_SLUG}' Data Package that carries it. It is queryable "
                f"server-side only (`agnes query`), never synced to your laptop.",
                table_id,
            )
        return TableDenial(
            "internal_not_granted",
            f"Table '{table_id}' is not in your stack. It carries your own "
            f"Agnes usage data — ask an admin to grant you the "
            f"'{USAGE_PACKAGE_SLUG}' Data Package that carries this table. "
            f"It is queryable server-side only (`agnes query`), never synced "
            f"to your laptop.",
            table_id,
        )
    row = _safe_registry_row(lookup or table_id)
    registered_id = str(row["id"]) if row else None
    channel_hint = channel_refusal_hint(user)
    if row is not None and channel_hint:
        return TableDenial(_unreachable_reason(registered_id), channel_hint, registered_id)
    addable = _addable_packages_of_row(user, row, conn)
    if addable:
        names = ", ".join(f"'{p['name']}'" for p in addable)
        return TableDenial(
            "package_addable",
            f"Table '{table_id}' is not in your stack, but it is in a Data Package you can add: {names}. "
            f"Run `agnes stack add data_package {addable[0]['id']}`, then `agnes catalog --refresh`.",
            registered_id,
            len(addable),
        )
    message = (
        f"Table '{table_id}' is not in your stack, or does not exist. Run `agnes catalog` "
        f"to see the tables you can query. If you need this one, ask an admin to add it "
        f"to a Data Package you have access to (Required or in your stack), "
        f"then run `agnes pull` to refresh."
    )
    if registered_id is None:
        return TableDenial("unregistered", message)
    return TableDenial(_unreachable_reason(registered_id), message, registered_id)


def table_not_in_stack_message(
    table_id: str, user=None, conn: Optional[duckdb.DuckDBPyConnection] = None, lookup: Optional[str] = None
) -> str:
    return table_denial(table_id, user, conn, lookup).message


def refuse_table(
    user,
    table_id: str,
    *,
    surface: str,
    conn: duckdb.DuckDBPyConnection | None = None,
    lookup: str | None = None,
) -> TableDenial:
    denial = table_denial(table_id, user, conn, lookup)
    _record_denial(user, denial, surface)
    return denial


def deny_table(
    user,
    table_id: str,
    *,
    surface: str,
    conn: duckdb.DuckDBPyConnection | None = None,
    lookup: str | None = None,
) -> HTTPException:
    denial = refuse_table(user, table_id, surface=surface, conn=conn, lookup=lookup)
    return HTTPException(status_code=403, detail=denial.message)


def _record_denial(user, denial: TableDenial, surface: str) -> None:
    try:
        from src.product_events import emit as product_events

        if not product_events.enabled():
            return
        product_events.record(
            "data.access_denied",
            actor=user,
            object_id=denial.table_id,
            ok=False,
            error_type="access_denied",
            tool_name=surface,
            attrs={
                "denial_reason": denial.reason,
                "next_step": NEXT_STEPS[denial.reason],
                "addable_packages": denial.addable_packages,
            },
            source_ref=("table_denial", uuid.uuid4().hex),
        )
    except Exception:
        logger.warning("product events: could not record data.access_denied", exc_info=True)


def _safe_registry_row(table_ref: str) -> dict | None:
    try:
        return _registry_row_of(table_ref)
    except Exception:  # noqa: BLE001
        return None


def _registered_id(table_ref: str) -> str | None:
    row = _safe_registry_row(table_ref)
    return str(row["id"]) if row else None


def _unreachable_reason(registered_id: str) -> str:
    from src.repositories import data_packages_repo

    try:
        return "package_not_granted" if data_packages_repo().list_packages_of_table(registered_id) else "in_no_package"
    except Exception:  # noqa: BLE001
        return "not_in_stack"


def _registry_row_of(table_ref: str) -> dict | None:
    from src.repositories import table_registry_repo

    repo = table_registry_repo()
    return repo.get(table_ref) or next(
        (r for r in repo.list_all() if str(r.get("name") or "").lower() == table_ref.lower()), None
    )


def addable_packages_of_table(user, table_ref: str, conn: Optional[duckdb.DuckDBPyConnection] = None) -> list[dict]:
    if not isinstance(user, dict) or not user.get("id"):
        return []
    return _addable_packages_of_row(user, _safe_registry_row(table_ref), conn)


def _addable_packages_of_row(user, row: dict | None, conn: duckdb.DuckDBPyConnection | None = None) -> list[dict]:
    if not isinstance(user, dict) or not user.get("id"):
        return []
    from app.resource_types import ResourceType
    from app.services.stack_resolver import UNDELIVERABLE_STATUSES, StackResolver
    from src.repositories import data_packages_repo

    from src.table_retirement import retirement_of

    try:
        if not row or retirement_of(str(row["id"])) is not None:
            return []
        entries = StackResolver(conn).browse(str(user["id"]), ResourceType.DATA_PACKAGE)
        addable = {e.id: e for e in entries if not e.in_stack and e.status not in UNDELIVERABLE_STATUSES}
        if not addable:
            return []
        packages = data_packages_repo().list_packages_of_table(str(row["id"]))
    except Exception:  # noqa: BLE001
        return []
    return [{"id": p["id"], "name": addable[p["id"]].name} for p in packages if p["id"] in addable]


def unsubscribed_package_hint(user, table_ref: str, conn: duckdb.DuckDBPyConnection | None = None) -> dict | None:
    if not isinstance(user, dict) or not user.get("id"):
        return None
    try:
        row = _registry_row_of(table_ref)
        if not row:
            return None
        packages = addable_packages_of_table(user, str(row["id"]), conn)
        if not packages or can_access_table(user, str(row["id"]), conn):
            return None
    except Exception:  # noqa: BLE001
        return None
    return {"table_id": str(row["id"]), "available_in": packages}


def require_table_access(
    user: dict,
    table_id: str,
    conn: Optional[duckdb.DuckDBPyConnection] = None,
    surface: str | None = None,
) -> None:
    """Convenience: ``can_access_table`` or raise 403 with the standard
    message. Centralizes the deny path so every CLI surface returns the
    same actionable error.
    """
    if not can_access_table(user, table_id, conn):
        if surface is None:
            raise HTTPException(status_code=403, detail=table_not_in_stack_message(table_id, user, conn))
        raise deny_table(user, table_id, surface=surface, conn=conn)


def can_access_table(
    user,  # dict | Principal
    table_id: str,
    conn: Optional[duckdb.DuckDBPyConnection] = None,
) -> bool:
    """True iff the user can read ``table_id``.

    Three sources of access (in precedence order):
      1. Principal callers (agent-session) — see the branch
         below, including the deliberate internal-table carve-out.
      2. Admin god-mode — members of the Admin system group see every
         registered table (dict users only; a Principal is never admin).
         v106: gated on the credential's data-read surface — a PAT minted
         with ``surface='stack'`` (the `agnes init` default) drops an admin
         into the stack branch below like any analyst. Non-PAT credentials
         (session JWT, scheduler, local-dev) never carry the key and read
         as ``'all'`` — see ``_credential_surface``.
      3. **Stack-gated**: the table must belong to at least one data
         package in the user's stack (``StackResolver.stack``, whose
         formula forks on ``features.stack_auto_membership`` — default ON
         since Wave 0, 2026-08: auto-membership, required ∪ available, no
         subscription needed; explicit classic opt-out: required ∪
         subscribed-available).
         Per-table resource_grants alone NO LONGER grant analyst visibility — the
         unified-stack design routes all analyst access through data
         packages. Admins manage access by adding tables to a package +
         granting the package; ad-hoc per-table grants in
         ``resource_grants`` are a no-op for analysts (still consulted
         for backwards-compat fallback inside admin-only flows).

    Internal data-source tables (``agnes_sessions`` / ``agnes_telemetry`` /
    ``agnes_audit``) used to short-circuit to ``True`` here for EVERY
    caller. They no longer do for dict users: they are members of the
    seeded ``agnes-usage`` data package and resolve through the stack check
    like any other table, so an admin can decide who may query usage data
    at all (design ``docs/superpowers/specs/2026-08-31-usage-package-and-
    per-turn-tokens-design.md`` §2, **BREAKING**). The row-level filter is
    unchanged and independent: package membership decides visibility of the
    TABLE, never row scope.
    """
    from app.auth.session_principal import PRINCIPAL_TYPES
    from src.table_retirement import retirement_of

    if isinstance(user, PRINCIPAL_TYPES):
        from connectors.internal.access import is_internal_table, withheld_from_principal

        if withheld_from_principal(table_id, user):
            return False

        # Deliberate carve-out (spec §2) for the CHAT principals (co-session
        # / agent-session): they have no personal stack, so "is the package
        # in the caller's stack" has no answer for them. Internal tables stay
        # reachable — the principal's authority is already bounded by owner
        # grants ∩ scope, the row filter yields only rows it is entitled to,
        # and removing them would break delegation for no governance gain.
        # Pinned by tests/test_agent_scope_seams.py,
        # tests/test_copresence_datapath.py and
        # tests/test_query_internal_session_principal.py.
        #
        # Each principal kind opts in via `internal_tables_reachable`; the
        # default is False, so a kind that says nothing gets NO carve-out. A
        # `DataAppViewerPrincipal` (a hosted app querying as its viewer) is
        # the one that must not: it runs inside owner-authored code, and a
        # usage table absent from both the owner's and the viewer's grants
        # would otherwise be readable through the app (Devin Review on
        # #2383). Its intersection is the whole authority.
        if is_internal_table(table_id) and getattr(user, "internal_tables_reachable", False):
            return retirement_of(table_id) is None

        from app.auth.access import can_access_session
        from app.resource_types import ResourceType

        # Restricted principal (co-session / agent-session): intersection
        # membership, no admin short-circuit, no personal stack. The
        # intersection is the sole authority.
        return can_access_session(user, ResourceType.TABLE.value, table_id) and retirement_of(table_id) is None

    user_id = user.get("id")
    if not user_id:
        return False

    from connectors.internal.access import is_switch_gated

    if is_switch_gated(table_id):
        from connectors.internal.registry import internal_table_available

        if not internal_table_available(table_id):
            return False

    # On Postgres never open the system DuckDB — the RBAC helpers below
    # (is_user_admin / StackResolver / data_packages_repo) route through the
    # repository factory when ``conn`` is None (see their use_pg() guards), so
    # a raw system-DB handle is both unnecessary and forbidden on PG.
    from src.repositories import use_pg

    should_close = False
    if conn is None and not use_pg():
        conn = get_system_db()
        should_close = True
    try:
        from app.auth.elevation import admin_reach

        if admin_reach(user, conn) and not hidden_from_admin(user_id, [table_id]):
            return True

        if retirement_of(table_id) is not None:
            return False

        # Collection-derived tables (uploaded files → SQL-queryable tables, #4)
        # inherit their owning collection's access — owner OR group share.
        #
        # This is an ADDITIONAL path, not a replacement: it used to `return`
        # here, which made data-package membership a no-op for anything that
        # arrived via a file upload. An admin who followed this module's own
        # denial message — "ask an admin to add it to a Data Package you have
        # access to" — changed nothing, while `/catalog` (package-based)
        # cheerfully showed the table as in-stack and LOCAL. Falling through
        # to the stack check below makes the documented path work and leaves
        # collection sharing untouched.
        from src.repositories import table_registry_repo as _tr_repo

        _row = _tr_repo().get(table_id)
        if _row and (_row.get("source_type") or "") == "collection":
            from app.auth.access import can_access_collection

            if can_access_collection(user_id, _row.get("bucket") or "", conn, admin_sees_all=False):
                return True

        # App-owned tables (hosted data apps declaring/appending rows, #E):
        # readable by the owning app's OWNER only — NOT by anyone holding a
        # `resource_grants` row on (data_app, <slug>), which means "may open
        # the app", not "may read every respondent's answers". Also an
        # ADDITIONAL path: falls through to the data-package stack check
        # below, so an admin can still widen access by adding the table to a
        # granted package.
        if _row and (_row.get("source_type") or "") == "data_app":
            from app.auth.access import is_data_app_owner

            if is_data_app_owner(user_id, _row.get("bucket") or "", conn):
                return True

        from app.resource_types import ResourceType
        from app.services.stack_resolver import StackResolver

        resolver = StackResolver(conn)
        pkg_entries = resolver.stack(user_id, ResourceType.DATA_PACKAGE)
        if not pkg_entries:
            return False
        pkg_ids_set = {e.id for e in pkg_entries}
        from src.repositories import data_packages_repo as _dp_repo

        table_pkg_ids = {p["id"] for p in _dp_repo().list_packages_of_table(table_id)}
        return bool(pkg_ids_set & table_pkg_ids)
    finally:
        if should_close:
            conn.close()


_DERIVED_SOURCE_TYPES = ("collection", "data_app")
_OWNER_SCAN_LIMIT = 100_000


def _derived_owners() -> dict[tuple[str, str], Optional[str]]:
    from src.repositories import data_apps_repo, file_corpora_repo

    owners: dict[tuple[str, str], Optional[str]] = {}
    for corpus in file_corpora_repo().list(limit=_OWNER_SCAN_LIMIT):
        owners[("collection", corpus["id"])] = corpus.get("created_by")
    for app in data_apps_repo().list(include_drafts=True, include_trashed=True, limit=_OWNER_SCAN_LIMIT):
        owners[("data_app", app["id"])] = app.get("owner_user_id")
    return owners


def _hidden_derived_ids(user_id: str, rows: list[dict]) -> frozenset[str]:
    from app.auth.access import accessible_collection_ids, owned_data_app_ids
    from app.auth.super_admin import owned_by_another_person
    from src.request_memo import memoized

    derived = [row for row in rows if row.get("id") and (row.get("source_type") or "") in _DERIVED_SOURCE_TYPES]
    if not derived:
        return frozenset()
    caller = {"id": user_id}
    reachable = memoized(
        ("derived_sources_reachable", user_id),
        lambda: {
            "collection": frozenset(accessible_collection_ids(caller, admin_sees_all=False) or ()),
            "data_app": frozenset(owned_data_app_ids(caller, admin_sees_all=False) or ()),
        },
    )
    owners = memoized(("derived_source_owners",), _derived_owners)
    hidden: set[str] = set()
    for row in derived:
        key = (row["source_type"], row.get("bucket") or "")
        if key[1] in reachable[key[0]] or not owned_by_another_person(owners.get(key), user_id):
            continue
        hidden.add(row["id"])
    return frozenset(hidden)


def _hidden_private_collection_tables(user_id: str, rows: list[dict]) -> frozenset[str]:
    from app.auth.super_admin import withheld_collection_ids

    withheld = withheld_collection_ids({"id": user_id})
    if not withheld:
        return frozenset()
    return frozenset(
        row["id"]
        for row in rows
        if row.get("id") and (row.get("source_type") or "") == "collection" and (row.get("bucket") or "") in withheld
    )


def hidden_from_admin(user_id: str, table_ids: list[str]) -> frozenset[str]:
    from app.auth.super_admin import user_reaches_private_content, withheld_collection_ids
    from src.repositories import table_registry_repo

    reaches = user_reaches_private_content(user_id)
    if reaches and not withheld_collection_ids({"id": user_id}):
        return frozenset()
    repo = table_registry_repo()
    rows = [row for row in (repo.get(t) for t in table_ids) if row]
    if reaches:
        return _hidden_private_collection_tables(user_id, rows)
    return _hidden_derived_ids(user_id, rows)


def _admin_table_ids(user_id: str) -> Optional[list[str]]:
    from app.auth.super_admin import user_reaches_private_content, withheld_collection_ids
    from src.request_memo import memoized

    if user_reaches_private_content(user_id) and not withheld_collection_ids({"id": user_id}):
        return None
    return memoized(("admin_table_ids", user_id), lambda: _admin_table_ids_uncached(user_id))


def _admin_table_ids_uncached(user_id: str) -> Optional[list[str]]:
    from src.repositories import table_registry_repo

    from app.auth.super_admin import user_reaches_private_content

    rows = table_registry_repo().list_all()
    if user_reaches_private_content(user_id):
        hidden = _hidden_private_collection_tables(user_id, rows)
    else:
        hidden = _hidden_derived_ids(user_id, rows)
    if not hidden:
        return None
    return [row["id"] for row in rows if row.get("id") and row["id"] not in hidden]


def switched_off_table(table_id: str) -> bool:
    from connectors.internal.registry import switched_off_table as _switched_off

    return _switched_off(table_id)


def tables_derived_from(collection_ids: frozenset[str], data_app_ids: frozenset[str]) -> frozenset[str]:
    from src.repositories import table_registry_repo

    repo = table_registry_repo()
    out: set[str] = set()
    for source_type, owners in (("collection", collection_ids), ("data_app", data_app_ids)):
        if not owners:
            continue
        out.update(r["id"] for r in repo.list_by_source(source_type) if r.get("id") and r.get("bucket") in owners)
    return frozenset(out)


def get_accessible_ids(
    user,  # dict | Principal
    resource_type: str,
    conn: Optional[duckdb.DuckDBPyConnection] = None,
) -> Optional[frozenset]:
    """Grant-based accessible id set for ``resource_type``. ``None`` means
    "all" (admin).

    Symmetric to :func:`get_accessible_tables` but generic over any
    ``resource_grants`` resource_type (RECIPE, COLLECTION, DATA_PACKAGE, …)
    and grant-model only — this is NOT the stack-gated table model, so it
    must not be used for ``table`` access (see :func:`can_access_table` /
    :func:`get_accessible_tables` for that).

    For a ``Principal`` (agent-session), returns the
    intersection id-set for ``resource_type`` — never ``None``: no admin
    god-mode for a restricted principal, not even one whose owner is an admin.
    """
    from app.auth.session_principal import PRINCIPAL_TYPES

    if isinstance(user, PRINCIPAL_TYPES):
        return frozenset(user.intersection.get(resource_type, frozenset()))

    user_id = user.get("id")
    if not user_id:
        return frozenset()

    # On Postgres never open the system DuckDB — see can_access_table above;
    # is_user_admin / _allowed_ids_for_user route through the repository factory
    # when conn is None.
    from src.repositories import use_pg

    should_close = False
    if conn is None and not use_pg():
        conn = get_system_db()
        should_close = True
    try:
        from app.auth.access import _allowed_ids_for_user
        from app.auth.elevation import admin_reach

        if admin_reach(user_id, conn):
            return None

        return _allowed_ids_for_user(user_id, resource_type, conn)
    finally:
        if should_close:
            conn.close()


def get_accessible_tables(
    user,  # dict | Principal
    conn: Optional[duckdb.DuckDBPyConnection] = None,
) -> Optional[list[str]]:
    """List of table IDs the user can read. ``None`` means "all" (admin).

    Stack-gated for analysts: the set is
      * tables belonging to data packages in the user's stack
        (``StackResolver.stack``, whose formula forks on
        ``features.stack_auto_membership`` — auto-membership, the default
        since Wave 0: every grant on the caller's groups, regardless of
        subscription; explicit classic opt-out: required ∪
        subscribed-available). This is the query-authorization
        boundary; a local parquet copy is a separate, narrower concern
        handled by the manifest's per-table ``server_only`` overlay
        (`agnes pull` skip), not by this function.
    Per-table ``resource_grants(group, 'table', …)`` rows are NO LONGER
    consulted for analyst visibility — see :func:`can_access_table`.

    Internal tables (``agnes_sessions`` & co.) are no longer appended
    unconditionally for dict users: they are members of the seeded
    ``agnes-usage`` package and therefore arrive through the same package
    membership as any other table (spec §2, **BREAKING**).

    For a ``Principal``, returns the intersection table-ids — plus internal
    tables ONLY for a kind that opts into the carve-out
    (``internal_tables_reachable``, see :func:`can_access_table`; the two
    branches must keep mirroring each other or a principal would be told a
    table is unreadable that ``can_access_table`` still waves through, or
    vice versa). NEVER ``None`` — ``None`` is the admin "all" sentinel, and a
    restricted principal must always get a concrete list, even when its
    intersection is empty.
    """
    from app.auth.session_principal import PRINCIPAL_TYPES
    from src.table_retirement import retired_table_ids

    retired = retired_table_ids()
    if isinstance(user, PRINCIPAL_TYPES):
        from app.resource_types import ResourceType
        from connectors.internal.access import INTERNAL_TABLES, withheld_from_principal

        result = [
            t
            for t in user.intersection.get(ResourceType.TABLE.value, frozenset())
            if not withheld_from_principal(t, user) and t not in retired
        ]
        if getattr(user, "internal_tables_reachable", False):
            for t in INTERNAL_TABLES:
                if not withheld_from_principal(t.registry_id, user) and t.registry_id not in result:
                    result.append(t.registry_id)
        return result

    user_id = user.get("id")
    if not user_id:
        return []

    # On Postgres never open the system DuckDB — see can_access_table above;
    # all reads below route through the repository factory when conn is None.
    from src.repositories import use_pg

    should_close = False
    if conn is None and not use_pg():
        conn = get_system_db()
        should_close = True
    try:
        from app.auth.elevation import admin_reach

        if admin_reach(user, conn):
            return _admin_table_ids(user_id)

        from app.services.stack_resolver import StackResolver
        from app.resource_types import ResourceType

        resolver = StackResolver(conn)
        pkg_entries = resolver.stack(user_id, ResourceType.DATA_PACKAGE)
        result: list[str] = []
        if pkg_entries:
            pkg_ids_set = {e.id for e in pkg_entries}
            from src.repositories import data_packages_repo as _dp_repo

            result = _dp_repo().list_member_table_ids(pkg_ids_set)
        # Collection-derived tables (#4): uploaded files that became
        # SQL-queryable tables are visible to the owner + anyone the owning
        # collection is shared with — not via the data-package stack. Access
        # tracks accessible_collection_ids (owner ∪ group grants).
        from app.auth.access import accessible_collection_ids as _acc_cols
        from app.auth.access import owned_data_app_ids as _owned_apps

        allowed_corpora = _acc_cols(user, conn, admin_sees_all=False)
        # A full-surface admin returned `None` above, so an admin who gets
        # here holds a stack-scoped PAT: ownership must still count for them
        # (`admin_sees_all=False`), or the sentinel would collapse to "no
        # owned apps" and hide their own apps' tables.
        owned_apps = _owned_apps(user, conn, admin_sees_all=False)
        derived = tables_derived_from(
            frozenset(allowed_corpora or ()),
            frozenset(owned_apps or ()),
        )
        result.extend(rid for rid in sorted(derived) if rid not in result)
        # NO internal-table append here on purpose: since the seeded
        # `agnes-usage` package they are ordinary package members, so
        # `list_member_table_ids` above already returns them to a caller who
        # holds the grant — and must NOT return them to one who does not.
        return [rid for rid in result if not switched_off_table(rid) and rid not in retired]
    finally:
        if should_close:
            conn.close()
