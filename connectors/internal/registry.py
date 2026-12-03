"""Seed the internal-source rows into ``table_registry`` at startup.

The internal connector has no extraction step (data lives in
``system.duckdb``), so the rows can't be created via the usual admin
``POST /api/admin/register-table`` flow. Instead, we idempotently insert
them on app boot — same pattern Agnes uses for the seeded ``Admin`` /
``Everyone`` groups.

Idempotency: ``TableRegistryRepository.register`` uses
``ON CONFLICT (id) DO UPDATE`` so re-running this on every startup just
re-applies the canonical description / display name (operators can't
accidentally edit the rows away).

Backend-agnostic: the repo is resolved from the ``src.repositories``
factory, so the seed lands in whichever backend (DuckDB or Postgres) the
deployment runs on.
"""

from __future__ import annotations

import logging
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime

from connectors.internal.access import (
    INTERNAL_TABLES,
    SHARED_USAGE_TABLE_IDS,
    InternalTable,
    is_switch_gated,
)
from src.repositories import (
    data_packages_repo,
    table_registry_repo,
    use_pg,
)

logger = logging.getLogger(__name__)

#: Internal tables whose PHYSICAL source table exists only on the Postgres
#: app-state backend. ``usage_turns`` arrived after the A3 freeze (Alembic
#: revision ``0094_usage_turns``; the DuckDB ladder deliberately has no
#: matching ``_vN_to_v(N+1)`` step), so on a DuckDB-backed instance a
#: ``table_registry`` row for it would advertise a table that is not there —
#: /catalog would list it and every query against it would fail. The id is
#: therefore not registered at all there, and an existing row is pruned.
#: ``extraction_runs`` (Alembic ``0094_extraction_runs``) and
#: ``graph_ingest_runs`` (Alembic ``0078_facts_ingest_runs``) are the same
#: story — both are PG-only app-state tables added after the freeze.
#: ``agnes_issues`` / ``agnes_issue_comments`` (issue reporting, step 1;
#: Alembic ``0119_issue_reports``) and ``agnes_llm_calls`` (Alembic
#: ``0117_llm_observability``, design 2026-09-08 — the LLM observability
#: ledger) are the same story too.
PG_ONLY_INTERNAL_TABLE_IDS: frozenset[str] = frozenset(
    {
        "agnes_turns",
        "agnes_extraction_runs",
        "agnes_facts_ingest_runs",
        "agnes_llm_calls",
        "agnes_issues",
        "agnes_issue_comments",
        "agnes_absences",
    }
)

#: Stable identity of the seeded package that carries the internal tables.
#: The slug — not the name or the generated id — is what grants, tests and
#: operator docs refer to, so it must never change.
USAGE_PACKAGE_SLUG = "agnes-usage"
USAGE_PACKAGE_NAME = "Agnes Usage"
USAGE_PACKAGE_DESCRIPTION = (
    "Your own Agnes usage data — Claude Code sessions, tool and skill "
    "telemetry, and the audit trail of actions performed against this "
    "instance — plus, for admins, the extraction and fact-ingest pipelines' "
    "own operational history. Members see only their own rows on the "
    "usage tables; with usage_visible_to_everyone on, agnes_sessions_everyone and agnes_telemetry_everyone "
    "also list everyone's sessions and events except those from sessions marked private. Admins see "
    "everything, including the two admin-only "
    "operational tables no member row ever appears on."
)
# The guidance fields below are what the catalog UI and any LLM (chat agent,
# local Claude Code) read to decide WHEN and HOW to use these tables — keep
# them accurate over decorative. Server-side only is the load-bearing fact:
# these tables never enter `agnes pull` manifests.
USAGE_PACKAGE_LONG_DESCRIPTION = (
    "Self-service usage analytics over your own Agnes activity, plus (admins "
    "only) the extraction pipelines' own operational history. Nine tables, "
    "and two more while usage_visible_to_everyone is on: "
    "`agnes_sessions` (one row per Claude Code or chat session — activity "
    "counters plus summed input/output/cache tokens; a session's tokens sit "
    "on its row whatever the date window, so on Postgres-backed instances "
    "total a date window by summing `agnes_turns` by `occurred_at`, and take "
    "a session from its row instead when its turns do not add up to its row "
    "or one of them has no `occurred_at`), "
    "`agnes_turns` (one row "
    "per assistant turn with exact token usage incl. prompt cache; "
    "Postgres-backed instances only), `agnes_telemetry` (one row per "
    "tool/skill/sub-agent/MCP event), `agnes_audit` (server-side audit "
    "trail of your actions), `agnes_llm_calls` (one row per LLM call across "
    "every workload — chat, agent API, builders, extraction, corporate "
    "memory — with token counts and the USD cost as priced at write time; "
    "Postgres-backed instances only), `agnes_issues` (one row per problem, "
    "wrong answer, missing thing or question you reported through 'Report a "
    "problem', `agnes issue report` or the report_issue tool; Postgres-"
    "backed instances only), `agnes_issue_comments` (public replies on your "
    "issue reports, from you or an admin; Postgres-backed instances only), "
    "`agnes_extraction_runs` (one row per built-in extraction/crawl run — "
    "status, progress, LLM token usage; Postgres-backed instances only) and "
    "`agnes_facts_ingest_runs` (one row per fact-graph ingest batch, "
    "including the real LLM spend ledger; Postgres-backed instances only). "
    "The first seven are filtered to YOUR rows — admins see everyone. When "
    "the instance turns on usage_visible_to_everyone, two more tables "
    "list everyone's usage, leaving out sessions their owner marked "
    "private: `agnes_sessions_everyone` (the same counters and tokens as "
    "agnes_sessions) and `agnes_telemetry_everyone` (the events of "
    "agnes_telemetry without working directories; filter on occurred_at); "
    "agnes_sessions, agnes_telemetry and the other tables stay yours. "
    "agnes_extraction_runs and agnes_facts_ingest_runs are admin/operator data, not a per-user table: they carry no "
    "row for anyone (not even an admin's own activity) unless the caller is "
    "an admin, because a run belongs to a connection or a set of "
    "collections, never to a person. All these tables are server-side only: "
    'query them with `agnes query "SELECT …"` (auto-routes to the server); '
    "they never appear in `agnes pull` and have no local parquet. New "
    "activity is visible within seconds of a session upload, chat turn or "
    "issue report."
)
USAGE_PACKAGE_WHEN_TO_USE = [
    "Analyzing your own token spend — by day, model, session, or turn",
    "Understanding prompt-cache efficiency (cache_read vs fresh input tokens)",
    "Auditing which tools, skills and MCP servers you actually use, and which fail",
    "Reviewing your own action history on this instance (agnes_audit)",
    "Tracing which LLM call produced a given answer, and what it cost (agnes_llm_calls)",
    "Admins: auditing an extraction run's or a fact-ingest batch's true LLM cost (agnes_extraction_runs.usage, agnes_facts_ingest_runs.llm_usage) instead of trusting one dashboard's arithmetic",
]
USAGE_PACKAGE_WHEN_NOT_TO_USE = [
    (
        "Team- or instance-wide reporting — you only see your own rows (with usage_visible_to_everyone on, "
        "agnes_sessions_everyone and agnes_telemetry_everyone list everyone's non-private sessions and events); "
        "admins use /admin/telemetry and /admin/adoption"
    ),
    "Local analysis of these tables via `agnes pull` — they are server-side only; use `agnes query` instead",
    "Reading conversation content — transcripts are admin-only; these tables hold metadata and token counts",
    "A non-admin looking for extraction/ingest run history — agnes_extraction_runs and agnes_facts_ingest_runs return zero rows for anyone who is not an admin, regardless of this grant",
]
USAGE_PACKAGE_EXAMPLE_QUESTIONS = [
    "How many tokens did I spend this week, split by model?",
    "Which of my sessions used the most output tokens this month?",
    "What share of my input tokens was served from the prompt cache?",
    "Which tools error most often in my sessions?",
    "Admin: what did the last SharePoint extraction run actually spend on LLM tokens?",
    "What issues have I reported that are still open?",
    "What changed on my issue #42 since yesterday?",
]
USAGE_PACKAGE_TAGS = ["usage", "tokens", "telemetry", "audit", "extraction", "facts", "issues"]

PEOPLE_PACKAGE_SLUG = "agnes-people"
PEOPLE_TABLE_IDS: frozenset[str] = frozenset({"agnes_absences"})

SYSTEM_PACKAGE_SLUGS = (USAGE_PACKAGE_SLUG, PEOPLE_PACKAGE_SLUG)


@dataclass(frozen=True)
class _PackageSpec:
    slug: str
    name: str
    description: str
    long_description: str
    when_to_use: list[str]
    when_not_to_use: list[str]
    example_questions: list[str]
    tags: list[str]
    grant_everyone: bool = False


USAGE_PACKAGE = _PackageSpec(
    slug=USAGE_PACKAGE_SLUG,
    name=USAGE_PACKAGE_NAME,
    description=USAGE_PACKAGE_DESCRIPTION,
    long_description=USAGE_PACKAGE_LONG_DESCRIPTION,
    when_to_use=USAGE_PACKAGE_WHEN_TO_USE,
    when_not_to_use=USAGE_PACKAGE_WHEN_NOT_TO_USE,
    example_questions=USAGE_PACKAGE_EXAMPLE_QUESTIONS,
    tags=USAGE_PACKAGE_TAGS,
)

PEOPLE_PACKAGE = _PackageSpec(
    slug=PEOPLE_PACKAGE_SLUG,
    name="Agnes People",
    description="Who is away and when: every approved absence from the directory, as the People page shows it.",
    long_description=(
        "Live, read-only tables over Agnes's own directory. `agnes_absences` lists each approved absence with "
        "the person's email and name, the first and last day and the half-day flags. Rows are read from the "
        "directory on every query, so there is nothing to refresh. People hidden from the People page or "
        "departed are left out, and the table is empty while the People section is switched off. Agnes "
        "grants this package to Everyone when it creates it; narrow it on the Access page if you need to."
    ),
    when_to_use=[
        "Listing everyone who is away in a date range, for example to fill a shared calendar.",
        "Checking who is out before planning a meeting or a release.",
    ],
    when_not_to_use=[
        "Reasons, notes or leave balances: the directory does not keep them.",
        "Org structure or reporting lines: use the directory tools.",
    ],
    example_questions=[
        "Who is away next week?",
        "List every absence in December with names and dates.",
    ],
    tags=["people", "absences", "directory"],
    grant_everyone=True,
)


def usage_visible_to_everyone() -> bool:
    from app.switches import switch_value

    return bool(switch_value("usage_visible_to_everyone"))


def _served_by_backend(table_id: str) -> bool:
    return table_id not in PG_ONLY_INTERNAL_TABLE_IDS or use_pg()


def internal_table_available(table_id: str) -> bool:
    if table_id in SHARED_USAGE_TABLE_IDS and not usage_visible_to_everyone():
        return False
    return _served_by_backend(table_id)


def switched_off_table(table_id: str) -> bool:
    return is_switch_gated(table_id) and not internal_table_available(table_id)


def registrable_internal_tables() -> tuple[InternalTable, ...]:
    """The internal tables this instance's backend can actually serve.

    Read from the module-level ``INTERNAL_TABLES`` at CALL time (never
    captured at import) so the set follows the active backend — and so a test
    that patches the tuple still sees its own value.
    """
    return tuple(t for t in INTERNAL_TABLES if _served_by_backend(t.registry_id))


def ensure_internal_tables_registered() -> set[str]:
    """Insert / refresh the internal-source rows in ``table_registry``.

    Safe to call on every boot. Operators see these in /admin/tables
    flagged as ``source_type='internal'`` and can't accidentally delete
    them without an explicit admin action; the next boot puts them back.

    Also evicts stale internal-source rows whose id no longer matches
    ``INTERNAL_TABLES`` — used when an internal table is renamed
    (e.g. agnes_usage → agnes_telemetry). Without this the old row
    would linger in /catalog forever.

    The set is narrowed to :func:`registrable_internal_tables` — on a
    DuckDB-backed instance a Postgres-only id (``agnes_turns``) is neither
    registered nor kept: it drops out of ``canonical_ids`` too, so a row left
    behind by an instance that used to run on Postgres is pruned by the same
    eviction that handles a rename. A registered id whose source table does
    not exist is the one outcome to avoid — it would advertise the table in
    /catalog and fail on every read.

    Returns the ids this call inserted for the FIRST time (a row that did
    not exist beforehand). That set is the add-once key
    :func:`ensure_internal_package_seeded` reconciles on — see its
    docstring. An id whose registration raised is never reported.
    """
    repo = table_registry_repo()
    registrable = registrable_internal_tables()
    canonical_ids = [t.registry_id for t in registrable]
    try:
        repo.delete_internal_except(canonical_ids)
    except Exception:
        logger.exception(
            "ensure_internal_tables_registered: stale-row cleanup failed; "
            "renamed internal tables may still appear under their old ids"
        )
    newly_registered: set[str] = set()
    for table in registrable:
        # Read BEFORE the upsert: `register` is ON CONFLICT (id) DO UPDATE,
        # so afterwards a first insert is indistinguishable from the boot-th
        # refresh (it even resets `registered_at`). "Did the row exist?" is
        # the only durable first-seen signal available without new schema.
        try:
            prior = repo.get(table.registry_id)
            existed = prior is not None
        except Exception:
            # Can't tell — assume it existed. Being wrong this way skips a
            # package member; being wrong the other way would re-add one an
            # admin removed, which is the failure that actually harms.
            logger.exception(
                "ensure_internal_tables_registered: could not probe %s; treating it as already registered",
                table.registry_id,
            )
            existed = True
            prior = None
        stamp = (prior or {}).get("registered_at")
        try:
            repo.register(
                id=table.registry_id,
                name=table.display_name,
                description=table.description,
                source_type="internal",
                # `bucket` is a display-only label here, shown verbatim
                # in admin surfaces (e.g. next to source_type on
                # /admin/sync), so a more readable string than the
                # lowercase "agnes" is worth setting. It feeds no
                # analyst-facing grouping: the synthetic "Agnes
                # Internal" card on Data Packages was removed in #333;
                # since the seeded `agnes-usage` package (below) the
                # tables are packageable like any other registered row.
                bucket="Agnes Internal",
                source_table=table.source_table,
                query_mode="internal",
                profile_after_sync=False,
                registered_by="system_seed",
                registered_at=stamp if isinstance(stamp, datetime) else None,
            )
        except Exception:
            # Logged but not fatal — startup must continue even if the
            # registry insert glitches (e.g. on a half-migrated DB).
            logger.exception(
                "ensure_internal_tables_registered: failed to register %s",
                table.registry_id,
            )
        else:
            if not existed:
                newly_registered.add(table.registry_id)
    return newly_registered


def ensure_internal_package_seeded(*, newly_registered: Collection[str] | None = None) -> None:
    """Seed the ``agnes-usage`` data package that carries the internal tables.

    Call right after :func:`ensure_internal_tables_registered` — the junction
    has an FK onto ``table_registry``, so the rows must exist first.

    Internal tables are reachable through a package like any other table, so
    an admin controls who may query usage data by granting this package. The
    row-level filter is unchanged and independent: a member sees only their
    own rows, an admin sees everything.

    Four things this must never do:

    * **Duplicate.** Creation is keyed on the stable slug, not the name.
    * **Resurrect.** A soft-deleted package stays deleted — the delete was an
      admin decision and ``POST /api/admin/data-packages/{id}/restore`` is the
      way back. Detected via ``get_by_slug(..., include_deleted=True)``,
      because the slug is UNIQUE across live and deleted rows alike, so a
      missing *live* row alone cannot distinguish the two cases.
    * **Re-add a member an admin removed.** Membership is add-once per id.
    * **Offer a table this backend cannot serve.** Membership follows
      :func:`registrable_internal_tables`, so a Postgres-only id never
      reaches the FK on a DuckDB instance.

    The add-once mechanism: an id is offered to an existing package **only on
    the boot that first inserted its ``table_registry`` row** (what
    *newly_registered* carries). Every later boot passes an empty set for it,
    so a junction row an admin deleted is never written again. A brand-new
    internal table shipped by a later release is registered for the first time
    on the upgrade boot and therefore joins the package exactly once. The
    durable fact behind it is the existence of the table's registry row, which
    needs no bookkeeping table of its own.

    Default ``newly_registered=None`` means "reconcile nothing" — the safe
    direction: a caller with no information adds no members rather than
    resurrecting removed ones.

    **The package's PROSE is written once, at creation, and then drifts.**
    Membership reconciles; ``description`` / ``long_description`` / tags /
    example questions do not. An instance created before a release that adds
    an internal table gains the table as a member but keeps the older wording,
    so its description can under-count the tables it now carries (raised by
    #2402 for ``agnes_issues``/``agnes_issue_comments``).

    That is deliberate, and it is the fifth "never" of the four above: those
    fields are admin-editable (``PATCH /api/admin/data-packages/{id}``), so a
    refresh on every boot would silently overwrite whatever an admin wrote.
    Fixing it properly needs a way to tell "still the text we shipped" from
    "an admin rewrote this" — provenance this table does not record today.
    Until it does, the accurate wording ships to new instances and existing
    ones keep theirs; the table LIST an agent sees is always correct because
    it comes from membership, never from the prose.

    Never fatal: any failure is logged and startup continues without the
    package (the tables stay registered, only ungranted).
    """
    fresh = set(newly_registered or ())
    registrable = registrable_internal_tables()
    _seed_package(USAGE_PACKAGE, tuple(t for t in registrable if t.registry_id not in PEOPLE_TABLE_IDS), fresh)
    people = tuple(t for t in registrable if t.registry_id in PEOPLE_TABLE_IDS)
    if people:
        _seed_package(PEOPLE_PACKAGE, people, fresh)


def _seed_package(spec: _PackageSpec, tables: tuple[InternalTable, ...], fresh: set[str]) -> str | None:
    try:
        repo = data_packages_repo()
        pkg = repo.get_by_slug(spec.slug)
        if pkg is None:
            if repo.get_by_slug(spec.slug, include_deleted=True) is not None:
                logger.debug("ensure_internal_package_seeded: '%s' is soft-deleted; leaving it deleted", spec.slug)
                return None
            pkg_id = _create_package(repo, spec)
            if pkg_id is None:
                return None
            member_ids = [t.registry_id for t in tables]
            created = True
        else:
            pkg_id = pkg["id"]
            member_ids = [t.registry_id for t in tables if t.registry_id in fresh]
            created = False
        for table_id in member_ids:
            try:
                repo.add_table(pkg_id, table_id, added_by="system_seed")
            except Exception:
                logger.exception(
                    "ensure_internal_package_seeded: could not add %s to '%s'; "
                    "add it from /admin/data-packages if it is still missing",
                    table_id,
                    spec.slug,
                )
        if created and spec.grant_everyone:
            _grant_everyone(pkg_id, spec.slug)
        return pkg_id
    except Exception:
        logger.exception(
            "ensure_internal_package_seeded: seeding the '%s' package failed; continuing",
            spec.slug,
        )
        return None


def _grant_everyone(pkg_id: str, slug: str) -> None:
    from app.resource_types import ResourceType
    from src.grant_scopes import EVERYONE, carrier_group_id
    from src.grant_sources import SYSTEM_PACKAGE_SEED
    from src.repositories import resource_grants_repo

    group_id = carrier_group_id()
    if group_id is None:
        logger.warning("ensure_internal_package_seeded: no Everyone group; '%s' is not granted to anyone", slug)
        return
    try:
        resource_grants_repo().ensure_grant(
            group_id=group_id,
            resource_type=ResourceType.DATA_PACKAGE.value,
            resource_id=pkg_id,
            assigned_by="system_seed",
            source=SYSTEM_PACKAGE_SEED,
            scope=EVERYONE,
        )
    except Exception:
        logger.exception(
            "ensure_internal_package_seeded: could not grant '%s' to Everyone; grant it from /admin/access",
            slug,
        )


def _create_package(repo, spec: _PackageSpec) -> str | None:
    """Create the package, tolerating a lost slug race.

    Role-split deployments boot api / gateway / worker against one database at
    the same time, so two processes can reach the create together. The UNIQUE
    constraint on ``slug`` decides; the loser re-resolves rather than logging a
    scary traceback for a state that is in fact correct. ``None`` means "give
    up quietly this boot".
    """
    try:
        return str(
            repo.create(
                name=spec.name,
                slug=spec.slug,
                description=spec.description,
                icon=None,
                color=None,
                created_by="system_seed",
                status="prod",
                publisher_kind="organization",
                long_description=spec.long_description,
                when_to_use=spec.when_to_use,
                when_not_to_use=spec.when_not_to_use,
                example_questions=spec.example_questions,
                tags=spec.tags,
            )
        )
    except Exception:
        winner = repo.get_by_slug(spec.slug)
        if winner is not None:
            logger.debug(
                "ensure_internal_package_seeded: '%s' created concurrently; using the existing row",
                spec.slug,
            )
            return None
        raise
