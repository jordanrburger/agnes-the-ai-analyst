"""Canonical inventory for the `/admin` dashboard's signal rows.

`/admin` used to be a grid of links — a second copy of the sidebar
(`admin_nav.py`) rendered next to the first, answering "where do I go" for a
question the sidebar already answers better. This module is what replaced it:
the dashboard now answers **"what needs me?"**, and every row on it is
declared here.

Single source of truth, in the same idiom as `admin_nav.py` and
`app/resource_types.py`'s `ResourceTypeSpec`, so `tests/test_admin_signals.py`
can import it directly and assert the invariants below hold for every entry.

Two zones, in strict priority order:

    ZONE_NEEDS_YOU     decisions only — a human must approve, reject, or
                       verify something. Cheap COUNT-shaped resolvers;
                       resolved inline during the `/admin` render.
    ZONE_NEEDS_FIXING  breakage, not decisions — something is failing and
                       wants an operator, not a verdict. Resolved
                       out-of-band by `GET /api/admin/dashboard/signals`
                       after first paint (see `app/services/admin_dashboard.py`),
                       because these read audit/history tables that are the
                       largest in the instance.

Three rules hold for every spec here. They are what keep the dashboard worth
reading six months from now, and each is enforced by a guard test:

1. **Zero renders nothing.** A resolver returns ``None`` — not ``Signal(0)``
   — when there is nothing to do, or when the feature backing it is disabled
   on this instance. A dashboard showing twelve zeros trains admins to stop
   looking at it; the empty state is a one-line "nothing needs your
   attention", which is the state you *want* to be in.

2. **The count and its destination come from one constant.** Where a row
   links into a filtered queue, the filter in the href is built from the same
   module-level tuple the count queried (see `_SUBMISSION_REVIEW_STATUSES`).
   Hand-typing the status list twice is how a dashboard starts disagreeing
   with the page it links to, and nobody notices for a quarter.

3. **A row must land somewhere the work can actually be done.** Every `href`
   points at the page that owns the action — the dashboard routes, it never
   rebuilds a queue. This rule is why memory-domain suggestions are NOT here
   despite having a complete admin API
   (`/api/admin/memory-domain-suggestions`, incl. `count-pending`, `approve`,
   `reject`): no admin page renders that queue, so a row for it would show a
   number and then strand the caller. It belongs here the day the review UI
   ships.

Resolvers are also individually isolated at call time (see
`app/services/admin_dashboard.py`): one raising resolver degrades to a single
"unavailable" row, it never 500s the admin's home page.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional
from urllib.parse import quote

from app.instance_config import get_instance_brand_short

ZONE_NEEDS_YOU = "needs_you"
ZONE_NEEDS_FIXING = "needs_fixing"

ZONES: tuple[str, ...] = (ZONE_NEEDS_YOU, ZONE_NEEDS_FIXING)

# No ZONE_LABELS map here on purpose: the two headings are written into
# `admin_hub.html` next to the copy that explains them, and a constant read by
# exactly one template is indirection without a payer.

# Rendering tone. 'action' = a decision is waiting (neutral — an approval
# queue with items in it is normal operation, not a problem); 'warn' /
# 'error' = something is degraded or broken.
SEVERITIES: tuple[str, ...] = ("action", "warn", "error")

# --- shared thresholds ------------------------------------------------------
# Windows the operator agreed to: failed syncs in the last 24h, marketplaces
# with an error or no successful sync in 48h, error rate over the last 7d.
SYNC_WINDOW_HOURS = 24
STALE_MARKETPLACE_SYNC_HOURS = 48  # matches app/api/admin_reports.py
ERROR_RATE_WINDOW_DAYS = 7
# A tool is "erroring" past this share of its invocations. Below it, a couple
# of failures in a busy tool is noise, not a signal worth an admin's morning.
ERROR_RATE_THRESHOLD = 0.10
# Ignore tools with almost no traffic — 1 error out of 2 calls is 50% and
# means nothing.
ERROR_RATE_MIN_INVOCATIONS = 20

# The verdict set that the /admin/store/submissions "Needs review" chip uses.
# Rule 2: the count below and the `?status=` in its href are both built from
# this tuple, so the number on the dashboard always equals the row count on
# the page it opens. `blocked_inline` (the Rescan-flow state) MUST stay in —
# dropping it silently undercounts.
CONFLICT_ACTION = "resolve_conflict"
COULDNT_CHECK_HREF = "/admin/improvement?f=" + quote(json.dumps({"check": ["Couldn't check"]}, separators=(",", ":")))

_SUBMISSION_REVIEW_STATUSES: tuple[str, ...] = (
    "blocked_inline",
    "blocked_llm",
    "review_error",
)


@dataclass(frozen=True)
class Signal:
    """A resolved row. ``count`` is always > 0 — see rule 1."""

    count: int
    href: str
    blurb: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "blurb", self.blurb[:1].upper() + self.blurb[1:])


@dataclass(frozen=True)
class SignalSpec:
    key: str
    title: str
    zone: str
    severity: str
    resolve: Callable[[], Optional[Signal]]


def _plural(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Zone 1 — Needs you (decisions)
# ---------------------------------------------------------------------------


def _resolve_store_verification() -> Optional[Signal]:
    from app.instance_config import get_store_moderation_enabled, get_store_verification_enabled
    from src.repositories import store_entities_repo

    if not get_store_verification_enabled():
        # Feature off on this instance — not "zero waiting", but "not a thing
        # here". Either way the row must not render (rule 1).
        return None
    # The hub this card links to is hidden by default, and it is where the
    # Verify / Request changes actions are reached from. A count pointing at
    # a redirect is worse than no card — same posture as
    # `_resolve_studio_suggestions`.
    if not get_store_moderation_enabled():
        return None
    # limit=1: we want the repo's real total, not the rows.
    _, total = store_entities_repo().list(verification_state=["requested"], limit=1)
    if not total:
        return None
    return Signal(
        count=total,
        href="/admin/store",
        blurb=f"{_plural(total, 'author has', 'authors have')} requested store verification.",
    )


def _resolve_store_submissions() -> Optional[Signal]:
    from src.repositories import store_submissions_repo

    _, total = store_submissions_repo().list_for_admin(
        status=list(_SUBMISSION_REVIEW_STATUSES),
        limit=1,
    )
    if not total:
        return None
    # Rule 2 — same tuple drives the count and the destination's filter.
    href = "/admin/store/submissions?status=" + ",".join(_SUBMISSION_REVIEW_STATUSES)
    return Signal(
        count=total,
        href=href,
        blurb=f"{_plural(total, 'submission needs', 'submissions need')} review before publishing.",
    )


def _resolve_agent_share_requests() -> Optional[Signal]:
    """Track C6 — agent-sharing approval queue. PG-only (A3 ratchet): on a
    DuckDB-backed instance the feature simply doesn't exist here (not
    "broken"), so this returns `None` BEFORE calling the repo rather than
    letting `RequiresPostgresBackend` degrade the row to "could not be
    checked" forever — same posture as `_resolve_studio_suggestions`'s
    feature-flag early-return."""
    from src.repositories import share_requests_repo, use_pg

    if not use_pg():
        return None
    repo = share_requests_repo()
    total = sum(repo.count_pending_for_live_resources(kind) for kind in ("agent", "store_entity"))
    if not total:
        return None
    stamps = [at for at in (repo.oldest_pending_at(kind) for kind in ("agent", "store_entity")) if at is not None]
    oldest = min(stamps) if stamps else None
    # The card title already says "Agent shares to approve"; the blurb adds the
    # one fact the title can't — how long the oldest request has been waiting.
    blurb = f"Oldest waiting since {oldest.day} {oldest.strftime('%b')}." if oldest is not None else ""
    return Signal(count=total, href="/admin/agents/requests", blurb=blurb)


def _resolve_studio_suggestions() -> Optional[Signal]:
    from app.instance_config import get_studio_enabled
    from src.repositories import authoring_suggestions_repo

    # The queue page reads this same flag and redirects home when it is off
    # (Studio is off by DEFAULT since the admin cleanup), so a card here would
    # be a count nobody can act on pointing at a redirect. Checked before the
    # count, not after: on a disabled instance there is nothing to ask.
    if not get_studio_enabled():
        return None

    total = authoring_suggestions_repo().count_pending()
    if not total:
        return None
    return Signal(
        count=total,
        href="/admin/studio/suggestions",
        blurb=f"Studio {_plural(total, 'suggestion needs', 'suggestions need')} approval.",
    )


def _resolve_issue_reports() -> Optional[Signal]:
    from app.switches import switch_value
    from src.repositories import use_pg

    if not use_pg() or not switch_value("issue_reports"):
        return None
    total = _waiting_count("issue_reports")
    if not total:
        return None
    return Signal(
        count=total,
        href="/admin/issues",
        blurb=f"issue {_plural(total, 'report waits', 'reports wait')} for an admin.",
    )


def _waiting_count(queue_key: str) -> int:
    from src.repositories import admin_queue_items_repo

    return admin_queue_items_repo().waiting_count(queue_key)


def _resolve_semantic_reports() -> Optional[Signal]:
    from src.repositories import use_pg

    if not use_pg():
        return None
    total = _waiting_count("semantic_reports")
    if not total:
        return None
    return Signal(
        count=total,
        href="/admin/semantic-layer?tab=feedback",
        blurb=f"{_plural(total, 'answer was', 'answers were')} reported as wrong.",
    )


def _resolve_certification_requests() -> Optional[Signal]:
    from app.instance_config import get_metric_governance_enabled
    from src.repositories import use_pg

    if not use_pg() or not get_metric_governance_enabled():
        return None
    total = _waiting_count("certification_requests")
    if not total:
        return None
    return Signal(
        count=total,
        href="/metric-catalog/requests",
        blurb=f"{_plural(total, 'person wants', 'people want')} a certified number.",
    )


def _resolve_data_requests() -> Optional[Signal]:
    from src.repositories import use_pg

    if not use_pg():
        return None
    total = _waiting_count("data_requests")
    if not total:
        return None
    return Signal(
        count=total,
        href="/admin/improvement/data-requests",
        blurb=f"{_plural(total, 'kind of data people asked for is', 'kinds of data people asked for are')} not in {get_instance_brand_short()}.",
    )


def _resolve_directory_corrections() -> Optional[Signal]:
    from src.people.switch import people_enabled
    from src.repositories import use_pg

    if not use_pg() or not people_enabled():
        return None
    total = _waiting_count("directory_corrections")
    if not total:
        return None
    return Signal(
        count=total,
        href="/admin/directory?tab=review",
        blurb=f"{_plural(total, 'person reported', 'people reported')} a wrong manager, unit or title.",
    )


def _resolve_orphaned_agents() -> Optional[Signal]:
    from src.people.switch import people_enabled
    from src.repositories import use_pg

    if not use_pg() or not people_enabled():
        return None
    total = _waiting_count("orphaned_agents")
    if not total:
        return None
    return Signal(
        count=total,
        href="/admin/directory?tab=review",
        blurb=f"{_plural(total, 'agent has', 'agents have')} an owner who was deactivated.",
    )


def _memory_queue(queue_key: str) -> Optional[int]:
    from app.services.admin_queue_notify import ROLLED_UP_QUEUES
    from app.services.memory_queue_counts import cached_count

    return cached_count(queue_key, ROLLED_UP_QUEUES[queue_key].count) or None


def _memory_conflict_count() -> Optional[int]:
    from app.services.admin_queue_notify import memory_enabled
    from app.services.memory_queue_counts import cached_count

    def count() -> Optional[int]:
        if not memory_enabled():
            return None
        from src.corporate_memory.scope import MemoryReader
        from src.repositories import improvement_proposals_repo

        return improvement_proposals_repo().count_open(
            "memory", reader=MemoryReader.organisation(), action=CONFLICT_ACTION
        )

    return cached_count("memory_conflicts", count) or None


def _memory_couldnt_check_count() -> Optional[int]:
    from app.services.admin_queue_notify import memory_enabled
    from app.services.memory_queue_counts import cached_count

    def count() -> Optional[int]:
        if not memory_enabled():
            return None
        from src.corporate_memory.scope import MemoryReader
        from src.repositories import improvement_proposals_repo

        return improvement_proposals_repo().count_couldnt_check(reader=MemoryReader.organisation())

    return cached_count("memory_checks_failed", count) or None


def _memory_review_waiting() -> tuple[Optional[int], str]:
    from app.services.improvement_waiting import review_waiting

    waiting = review_waiting()
    if waiting is None:
        return None, ""
    return waiting.total, waiting.decision_blurb()


def _resolve_memory_review() -> Optional[Signal]:
    total, blurb = _memory_review_waiting()
    if not total:
        return None
    return Signal(count=total, href="/admin/improvement", blurb=blurb)


def _resolve_memory_conflicts() -> Optional[Signal]:
    total = _memory_conflict_count()
    if not total:
        return None
    return Signal(
        count=total,
        href="/admin/improvement/conflicts",
        blurb="Memory items that contradict each other. Also counted under proposals to review.",
    )


def _resolve_open_questions() -> Optional[Signal]:
    total = _memory_queue("open_questions")
    if not total:
        return None
    return Signal(
        count=total,
        href="/admin/improvement/questions",
        blurb="Questions people asked that nobody has answered yet.",
    )


def _resolve_source_gaps() -> Optional[Signal]:
    total = _memory_queue("source_gaps")
    if not total:
        return None
    return Signal(
        count=total,
        href="/admin/improvement/source-gaps",
        blurb="Places where a source was wrong or silent in a conversation.",
    )


def _resolve_ungranted_plugins() -> Optional[Signal]:
    """Plugins ingested but granted to no group — "indexed but invisible".

    Ingesting content and granting it to nobody has no legitimate steady
    state: every non-admin sees an absence, and nothing anywhere says why
    (TCRD-221 — this exact silence ate ~50 minutes of a live walkthrough).
    Admin-disabled plugins don't count (deliberately hidden, not a mistake).
    System plugins used to be excluded too, because the flag reached every
    group without a grant row and every one of them would have read as an
    orphan. 0098 gave them a real grant, so they are simply not orphans."""
    from src.repositories import marketplace_plugins_repo, resource_grants_repo

    granted = {g["resource_id"] for g in resource_grants_repo().list_all(resource_type="marketplace_plugin")}
    orphans = [
        p
        for p in marketplace_plugins_repo().list_all()
        if not p.get("admin_disabled") and f"{p['marketplace_id']}/{p['name']}" not in granted
    ]
    if not orphans:
        return None
    return Signal(
        count=len(orphans),
        href="/admin/access",
        blurb=f"{_plural(len(orphans), 'plugin is', 'plugins are')} granted to no group — nobody can see "
        + (f"{orphans[0]['name']}." if len(orphans) == 1 else "them."),
    )


def _resolve_store_lint() -> Optional[Signal]:
    from src.repositories import store_lint_repo

    # Dismissed findings are excluded by default — an admin who waved one off
    # should not be shown it again every morning.
    findings = store_lint_repo().all_latest_findings(include_dismissed=False)
    total = len(findings)
    if not total:
        return None
    entities = len({f.get("entity_id") for f in findings})
    return Signal(
        count=total,
        href="/admin/store/lint",
        blurb=f"open lint {_plural(total, 'finding', 'findings')} across "
        f"{entities} {_plural(entities, 'entity', 'entities')}.",
    )


# ---------------------------------------------------------------------------
# Zone 2 — Needs fixing (breakage)
# ---------------------------------------------------------------------------


def _resolve_vault_key_missing() -> Optional[Signal]:
    """No vault key — this instance cannot connect any data source at all.

    `#ds-add-btn` on /admin/data-sources is `disabled` without
    `AGNES_VAULT_KEY`, so the whole data path is shut, and nothing on /admin
    said so: step 1 of the setup chain linked straight to the page that
    refuses. Docker and GCP deploys mint the key on boot, so this fires on
    the manual install path — the one QUICKSTART addresses.

    Uses `can_store_secrets()`, the same predicate the write path guards on,
    rather than `vault_key_configured()` — the narrower question answers
    False in LOCAL_DEV_MODE where the write would in fact succeed, and a
    dashboard error on a working dev instance is noise.
    """
    from app.secrets_vault import can_store_secrets

    if can_store_secrets():
        return None
    return Signal(
        count=1,
        href="/admin/data-sources",
        blurb="no vault key is set, so no data source can be connected. Set AGNES_VAULT_KEY and restart.",
    )


def _resolve_sources_without_credential() -> Optional[Signal]:
    """Connections that exist but hold no credential.

    A connection whose token failed validation is still a row, and every
    other surface counted rows: the setup chain called it "connected" and the
    wizard offered to go straight to its tables. Derived exactly as the
    source card derives `has_secret`, so the two cannot disagree.
    """
    from src.repositories import connection_secrets_repo, source_connections_repo

    secrets = connection_secrets_repo()
    broken = 0
    for row in source_connections_repo().list():
        if (row.get("token_env") or "").strip():
            continue
        try:
            if not secrets.has(row["id"]):
                broken += 1
        except Exception:  # noqa: BLE001
            # Cannot prove it works — say so rather than claim health.
            broken += 1
    if not broken:
        return None
    return Signal(
        count=broken,
        href="/admin/data-sources",
        blurb=(
            f"{_plural(broken, 'source has', 'sources have')} no credential stored — "
            f"{_plural(broken, 'it', 'they')} cannot read any table."
        ),
    )


def _resolve_sync_failures() -> Optional[Signal]:
    from src.repositories import sync_state_repo

    counts = sync_state_repo().status_counts_since(_now() - timedelta(hours=SYNC_WINDOW_HOURS))
    # Anything that isn't 'ok' is a failure — same fold the Activity Center's
    # health pulse uses (app/api/activity.py::_compute_health), so the two
    # surfaces can never disagree about what "failing" means.
    fail = sum(c for s, c in counts.items() if s and s != "ok")
    if not fail:
        return None
    return Signal(
        count=fail,
        href="/admin/sync",
        blurb=f"sync {_plural(fail, 'run', 'runs')} failed in the last {SYNC_WINDOW_HOURS}h.",
    )


def _resolve_semantic_drafter_unreadable() -> Optional[Signal]:
    from app.switches import switch_value

    if not switch_value("semantic_drafter_access"):
        return None
    from src.semantic_drafter_access import unreadable_uncovered_tables

    tables = unreadable_uncovered_tables()
    if not tables:
        return None
    return Signal(
        count=len(tables),
        href="/admin/semantic-layer?tab=health",
        blurb=(
            f"{_plural(len(tables), 'table is', 'tables are')} skipped by the semantic auto-draft sweep — "
            "its drafter cannot read them."
        ),
    )


def _resolve_marketplace_sync() -> Optional[Signal]:
    from src.repositories import marketplace_registry_repo

    cutoff = _now() - timedelta(hours=STALE_MARKETPLACE_SYNC_HOURS)
    broken = 0
    # list_non_builtin: a bundled row never syncs (no git remote), so its
    # NULL last_synced_at would read as "broken" forever on every instance
    # — the same permanent-red wound TCRD-219 closes in the admin table.
    for row in marketplace_registry_repo().list_non_builtin():
        if row.get("last_error"):
            broken += 1
            continue
        synced_at = row.get("last_synced_at")
        if synced_at is None:
            # Registered but never synced once.
            broken += 1
            continue
        if synced_at.tzinfo is None:
            synced_at = synced_at.replace(tzinfo=timezone.utc)
        if synced_at < cutoff:
            broken += 1
    if not broken:
        return None
    return Signal(
        count=broken,
        href="/admin/marketplaces",
        blurb=f"curated {_plural(broken, 'marketplace has', 'marketplaces have')} an error or "
        f"no sync in {STALE_MARKETPLACE_SYNC_HOURS}h.",
    )


# NOT a signal: dead-letter jobs (`jobs_repo().list(status="failed")`).
#
# Rule 3 rules them out for now, the same way it rules out memory-domain
# suggestions. There is no admin page over the `jobs` table. The nearest
# candidate — /admin/activity filtered to `resource_prefix=job:` — looks right
# and is not: those audit rows are admin-TRIGGERED scheduler runs written by
# `app/api/admin.py` (`job:session-collector`, `job:knowledge-digests`, …),
# a different thing from the durable work-queue rows that exhaust their
# retries. A row counting one and linking to the other would send an admin to
# a page where the items it named do not appear, which is worse than not
# mentioning them: it spends the trust the dashboard needs to be worth
# opening. Add this the day the queue has a surface.


def _resolve_memory_checks_failed() -> Optional[Signal]:
    total = _memory_couldnt_check_count()
    if not total:
        return None
    return Signal(
        count=total,
        href=COULDNT_CHECK_HREF,
        blurb="Proposals whose memory checks errored. Run them again, or decide without them.",
    )


def _resolve_dangling_grants() -> Optional[Signal]:
    """Grants whose data package no longer exists.

    Deleting a data package is a SOFT delete (``app/api/data_packages.py``):
    the row keeps a ``deleted_at`` and its ``resource_grants`` rows are left
    in place on purpose, so the undo restores the package AND its audience in
    one act. The cost of that choice is a grant nobody can see. Both lenses
    on /admin/access build their rows by walking the LIVE projection and
    looking the grant up, so a grant whose target is gone is never drawn and
    the group's access list reads as a complete account of what it holds.
    Until this row, the only surface that noticed was the by-person lens —
    one person at a time, and only for a person who happened to be looked at.

    Instance-wide is the right grain for it: nobody opens a person's page to
    discover that a package was deleted last month, and restoring that package
    re-arms every one of these grants without anyone having reviewed them.

    Only ``data_package`` grants are counted, for the same reason the group
    lens's own band restricts itself to them: every other kind's absence from
    a projection has an innocent reading (a bounded ``corpus_file`` preview,
    an item private to its owner), while a package is admin-curated and fully
    projected, so absence there means deleted.
    """
    from src.repositories import data_packages_repo, resource_grants_repo

    repo = data_packages_repo()
    # The same bound `app/resource_types.py` uses for its own projection of
    # this table -- "all live rows" spelled as a number, since the repo's
    # `list` requires a limit.
    live = {p["id"] for p in repo.list(limit=100_000)}
    orphans = [g for g in resource_grants_repo().list_all(resource_type="data_package") if g["resource_id"] not in live]
    if not orphans:
        return None

    # An orphan splits two ways, and the copy has to say which: a SOFT
    # deleted package (`get(..., include_deleted=True)` still finds it) is
    # re-armed the moment somebody restores it; an id that was never a real
    # package (a typo, a grant written against a package that got hard-wiped
    # some other way) has no restore that will ever touch it. Resolved once
    # per distinct dangling id, not per grant.
    dangling_ids = {g["resource_id"] for g in orphans}
    deleted_ids = {pid for pid in dangling_ids if repo.get(pid, include_deleted=True) is not None}
    deleted = [g for g in orphans if g["resource_id"] in deleted_ids]
    missing = [g for g in orphans if g["resource_id"] not in deleted_ids]

    parts = []
    if deleted:
        parts.append(
            f"{_plural(len(deleted), 'grant points', 'grants point')} at a deleted data package "
            f"(restoring it re-arms {_plural(len(deleted), 'it', 'them')})"
        )
    if missing:
        parts.append(
            f"{_plural(len(missing), 'grant points', 'grants point')} at a data package that no "
            f"longer exists (no restore will re-arm {_plural(len(missing), 'it', 'them')})"
        )
    groups = len({g["group_id"] for g in orphans})
    return Signal(
        count=len(orphans),
        href="/admin/access",
        blurb=f"{'; '.join(parts)}, across {groups} {_plural(groups, 'group', 'groups')}.",
    )


def _resolve_error_rate() -> Optional[Signal]:
    from src.repositories import usage_repo

    cutoff = _now() - timedelta(days=ERROR_RATE_WINDOW_DAYS)
    hot = [
        r
        for r in usage_repo().summary_error_rate(cutoff, limit=25)
        if r["invocations"] >= ERROR_RATE_MIN_INVOCATIONS and r["rate"] >= ERROR_RATE_THRESHOLD
    ]
    if not hot:
        return None
    worst = max(hot, key=lambda r: r["rate"])
    pct = round(worst["rate"] * 100)
    return Signal(
        count=len(hot),
        href="/admin/telemetry",
        blurb=f"{_plural(len(hot), 'tool is', 'tools are')} erroring above "
        f"{round(ERROR_RATE_THRESHOLD * 100)}% — worst is {worst['tool_name']} at {pct}%.",
    )


def _resolve_memory_check_budget() -> Optional[Signal]:
    from app.instance_config import get_memory_config
    from src.repositories import use_pg

    config = get_memory_config()
    if config is None or not use_pg():
        return None
    from src.corporate_memory.check_budget import STATE_OVER, STATE_SPENT, STATE_TOO_SMALL, budget_status
    from src.corporate_memory.checks import check_queue

    status = budget_status(config, _now())
    if status["state"] not in (STATE_OVER, STATE_SPENT, STATE_TOO_SMALL):
        return None
    waiting = len(check_queue())
    if not waiting:
        return None
    proposals = _plural(waiting, "proposal waits", "proposals wait")
    if status["too_small"]:
        blurb = (
            f"memory {proposals} for checks that cannot run: one check costs about "
            f"${status['check_estimate_usd']:.2f}, more than the ${status['budget_usd']:.2f} daily budget. "
            "Raise the budget."
        )
    else:
        blurb = (
            f"memory {proposals} for checks: today's check budget is spent "
            f"(${status['spent_usd']:.2f} of ${status['budget_usd']:.2f}). Checks resume at "
            f"{status['resets_at']:%H:%M} UTC, or raise the budget."
        )
    return Signal(count=waiting, href="/admin/improvement/health", blurb=blurb)


def _resolve_data_disk_low() -> Optional[Signal]:
    from app.services.server_resources import collect_disk
    from app.switches import switch_value

    if not switch_value("admin_server_resources"):
        return None
    disk = collect_disk()
    data = disk["data"]
    if disk["status"] not in ("warning", "error") or data is None:
        return None
    gib = 2**30
    return Signal(
        count=1,
        href="/admin/tables",
        blurb=f"only {data['free_bytes'] / gib:.1f} GiB of the data disk is free.",
    )


def _artifact_condition(condition: str) -> Optional[int]:
    from app.services.artifacts_overview import cached_section
    from app.web.nav_availability import app_state_is_pg, artifacts_enabled

    if not artifacts_enabled() or not app_state_is_pg():
        return None
    for row in cached_section("attention", 30)["conditions"]:
        if row["id"] == condition:
            if row["status"] != "ok":
                raise RuntimeError(f"artifact condition {condition} could not be checked")
            return int(row["count"] or 0) or None
    return None


def _artifact_signal(condition: str, href: str, one: str, many: str) -> Optional[Signal]:
    count = _artifact_condition(condition)
    if not count:
        return None
    return Signal(count=count, href=href, blurb=f"{count} {_plural(count, one, many)}.")


def _resolve_artifact_preview_queue() -> Optional[Signal]:
    return _artifact_signal(
        "preview_queue_stalled",
        "/admin/artifacts?section=services",
        "preview has waited more than 15 minutes",
        "previews have waited more than 15 minutes",
    )


def _resolve_artifact_store() -> Optional[Signal]:
    if not _artifact_condition("store_probe_failing"):
        return None
    return Signal(
        count=1, href="/admin/artifacts?section=services", blurb="The last check of the artifact store failed."
    )


def _resolve_artifact_deactivated_owners() -> Optional[Signal]:
    return _artifact_signal(
        "deactivated_owner_artifacts",
        "/admin/artifact-handover",
        "artifact belongs to a deactivated account",
        "artifacts belong to deactivated accounts",
    )


def _resolve_artifact_public_without_password() -> Optional[Signal]:
    return _artifact_signal(
        "public_links_without_password",
        "/admin/artifacts?section=exposure",
        "public link has no password",
        "public links have no password",
    )


def _resolve_artifact_public_live_data() -> Optional[Signal]:
    return _artifact_signal(
        "public_links_with_live_data",
        "/admin/artifacts?section=exposure",
        "public link carries live data",
        "public links carry live data",
    )


def _resolve_artifact_refresh_failing() -> Optional[Signal]:
    return _artifact_signal(
        "shared_refresh_failing",
        "/admin/artifacts?section=live_data",
        "shared-data artifact failed its latest refresh",
        "shared-data artifacts failed their latest refresh",
    )


def _resolve_artifact_viewer_held() -> Optional[Signal]:
    return _artifact_signal(
        "viewer_versions_held",
        "/admin/artifacts?section=live_data",
        "version's viewer data waits for an admin",
        "versions' viewer data wait for an admin",
    )


def _resolve_artifact_failed_previews() -> Optional[Signal]:
    return _artifact_signal(
        "failed_previews",
        "/admin/artifacts?section=services",
        "current version has a failed preview",
        "current versions have a failed preview",
    )


ADMIN_SIGNALS: list[SignalSpec] = [
    # --- Needs you ---------------------------------------------------------
    SignalSpec(
        key="memory_review",
        title="Proposals to review",
        zone=ZONE_NEEDS_YOU,
        severity="action",
        resolve=_resolve_memory_review,
    ),
    SignalSpec(
        key="memory_conflicts",
        title="Conflicts to settle",
        zone=ZONE_NEEDS_YOU,
        severity="warn",
        resolve=_resolve_memory_conflicts,
    ),
    SignalSpec(
        key="open_questions",
        title="Open questions",
        zone=ZONE_NEEDS_YOU,
        severity="action",
        resolve=_resolve_open_questions,
    ),
    SignalSpec(
        key="source_gaps",
        title="Source gaps",
        zone=ZONE_NEEDS_YOU,
        severity="action",
        resolve=_resolve_source_gaps,
    ),
    SignalSpec(
        key="store_verification",
        title="Verification requests",
        zone=ZONE_NEEDS_YOU,
        severity="action",
        resolve=_resolve_store_verification,
    ),
    SignalSpec(
        key="store_submissions",
        title="Submissions to review",
        zone=ZONE_NEEDS_YOU,
        severity="action",
        resolve=_resolve_store_submissions,
    ),
    SignalSpec(
        key="agent_share_requests",
        title="Agent shares to approve",
        zone=ZONE_NEEDS_YOU,
        severity="action",
        resolve=_resolve_agent_share_requests,
    ),
    SignalSpec(
        key="studio_suggestions",
        title="Studio suggestions",
        zone=ZONE_NEEDS_YOU,
        severity="action",
        resolve=_resolve_studio_suggestions,
    ),
    SignalSpec(
        key="issue_reports",
        title="Issue reports",
        zone=ZONE_NEEDS_YOU,
        severity="action",
        resolve=_resolve_issue_reports,
    ),
    SignalSpec(
        key="semantic_reports",
        title="Wrong-answer reports",
        zone=ZONE_NEEDS_YOU,
        severity="action",
        resolve=_resolve_semantic_reports,
    ),
    SignalSpec(
        key="certification_requests",
        title="Certification requests",
        zone=ZONE_NEEDS_YOU,
        severity="action",
        resolve=_resolve_certification_requests,
    ),
    SignalSpec(
        key="data_requests",
        title="Data requests",
        zone=ZONE_NEEDS_YOU,
        severity="action",
        resolve=_resolve_data_requests,
    ),
    SignalSpec(
        key="directory_corrections",
        title="Directory corrections",
        zone=ZONE_NEEDS_YOU,
        severity="action",
        resolve=_resolve_directory_corrections,
    ),
    SignalSpec(
        key="orphaned_agents",
        title="Agents without an active owner",
        zone=ZONE_NEEDS_YOU,
        severity="action",
        resolve=_resolve_orphaned_agents,
    ),
    SignalSpec(
        key="ungranted_plugins",
        title="Plugins nobody can see",
        zone=ZONE_NEEDS_YOU,
        severity="warn",
        resolve=_resolve_ungranted_plugins,
    ),
    SignalSpec(
        key="store_lint",
        title="Open lint findings",
        zone=ZONE_NEEDS_YOU,
        severity="warn",
        resolve=_resolve_store_lint,
    ),
    # --- Needs fixing ------------------------------------------------------
    # Configuration health comes FIRST in this zone. The dashboard had eight
    # signals — five content-moderation, three operational — and none about
    # broken configuration, so "Nothing needs your attention" sat above a
    # credential-less connection and a source that had never synced.
    # `_resolve_sync_failures` cannot cover it: it counts sync RUNS with a
    # non-ok status, and a source that never ran produces none.
    SignalSpec(
        key="vault_key_missing",
        title="Vault key not set",
        zone=ZONE_NEEDS_FIXING,
        severity="error",
        resolve=_resolve_vault_key_missing,
    ),
    SignalSpec(
        key="data_disk_low",
        title="Data disk almost full",
        zone=ZONE_NEEDS_FIXING,
        severity="error",
        resolve=_resolve_data_disk_low,
    ),
    SignalSpec(
        key="sources_without_credential",
        title="Sources without a credential",
        zone=ZONE_NEEDS_FIXING,
        severity="error",
        resolve=_resolve_sources_without_credential,
    ),
    SignalSpec(
        key="sync_failures",
        title="Failed syncs",
        zone=ZONE_NEEDS_FIXING,
        severity="error",
        resolve=_resolve_sync_failures,
    ),
    SignalSpec(
        key="semantic_drafter_unreadable",
        title="Tables the auto-draft sweep cannot read",
        zone=ZONE_NEEDS_FIXING,
        severity="warn",
        resolve=_resolve_semantic_drafter_unreadable,
    ),
    SignalSpec(
        key="marketplace_sync",
        title="Marketplace sync",
        zone=ZONE_NEEDS_FIXING,
        severity="error",
        resolve=_resolve_marketplace_sync,
    ),
    SignalSpec(
        key="memory_check_budget",
        title="Memory checks waiting on the budget",
        zone=ZONE_NEEDS_FIXING,
        severity="warn",
        resolve=_resolve_memory_check_budget,
    ),
    SignalSpec(
        key="memory_checks_failed",
        title="Checks that couldn't run",
        zone=ZONE_NEEDS_FIXING,
        severity="warn",
        resolve=_resolve_memory_checks_failed,
    ),
    SignalSpec(
        key="error_rate",
        title="Tool error rate",
        zone=ZONE_NEEDS_FIXING,
        severity="warn",
        resolve=_resolve_error_rate,
    ),
    # Rule 3 holds for this one only because /admin/access now DRAWS a
    # dangling grant: the group lens grew a "Points at nothing" section in
    # the same change. A row counting grants and landing on a page that
    # cannot show them would be the strand this file exists to prevent.
    SignalSpec(
        key="dangling_grants",
        title="Grants pointing at nothing",
        zone=ZONE_NEEDS_FIXING,
        severity="warn",
        resolve=_resolve_dangling_grants,
    ),
    SignalSpec(
        key="artifact_preview_queue",
        title="Artifact previews: queue stalled",
        zone=ZONE_NEEDS_FIXING,
        severity="warn",
        resolve=_resolve_artifact_preview_queue,
    ),
    SignalSpec(
        key="artifact_store",
        title="Artifact store not reachable",
        zone=ZONE_NEEDS_FIXING,
        severity="error",
        resolve=_resolve_artifact_store,
    ),
    SignalSpec(
        key="artifact_deactivated_owners",
        title="Artifacts of deactivated owners",
        zone=ZONE_NEEDS_FIXING,
        severity="warn",
        resolve=_resolve_artifact_deactivated_owners,
    ),
    SignalSpec(
        key="artifact_public_without_password",
        title="Public links without a password",
        zone=ZONE_NEEDS_FIXING,
        severity="warn",
        resolve=_resolve_artifact_public_without_password,
    ),
    SignalSpec(
        key="artifact_public_live_data",
        title="Public links carrying live data",
        zone=ZONE_NEEDS_FIXING,
        severity="warn",
        resolve=_resolve_artifact_public_live_data,
    ),
    SignalSpec(
        key="artifact_refresh_failing",
        title="Shared-data refresh failing",
        zone=ZONE_NEEDS_FIXING,
        severity="error",
        resolve=_resolve_artifact_refresh_failing,
    ),
    SignalSpec(
        key="artifact_viewer_held",
        title="Viewer data held by code review",
        zone=ZONE_NEEDS_FIXING,
        severity="warn",
        resolve=_resolve_artifact_viewer_held,
    ),
    SignalSpec(
        key="artifact_failed_previews",
        title="Failed artifact previews",
        zone=ZONE_NEEDS_FIXING,
        severity="warn",
        resolve=_resolve_artifact_failed_previews,
    ),
]


def signals_for_zone(zone: str) -> list[SignalSpec]:
    """Specs in *zone*, in declaration order (which is display order)."""
    return [s for s in ADMIN_SIGNALS if s.zone == zone]
