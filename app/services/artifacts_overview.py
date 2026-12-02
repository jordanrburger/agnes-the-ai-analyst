from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import logging
import re
import threading
import time
import unicodedata
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

SECTIONS: tuple[str, ...] = ("attention", "usage", "exposure", "live_data", "reading", "services")
WINDOWS: tuple[int, ...] = (7, 30, 90)
DEFAULT_CACHE_SECONDS = 60
DEFAULT_RETRY_CAP = 500
FAILURE_TTL_S = 5.0
OUTSIDE_PAGE_SIZE = 20
STALLED_AFTER_S = 15 * 60
CONCENTRATION_SHARE = 0.5
HIDDEN_TITLE = "Hidden artifact"
WEEKS_SHOWN = 12

_lock = threading.Lock()
FLIGHT_WAIT_S = 60.0
MAX_CACHED_SECTIONS = 256

SectionKey = tuple[str, int, int, str, bool]


class _Flight:
    __slots__ = ("done", "error", "generation", "value")

    def __init__(self, generation: int) -> None:
        self.done = threading.Event()
        self.generation = generation
        self.value: dict[str, Any] | None = None
        self.error: BaseException | None = None


class _Outcome:
    __slots__ = ("at", "error", "generation", "value")

    def __init__(self, generation: int, value: dict[str, Any] | None, error: BaseException | None) -> None:
        self.at = time.monotonic()
        self.generation = generation
        self.value = value
        self.error = error


INVENTORY_SECTION = "inventory"
INVENTORY_SNAPSHOT_CAP = 100_000
INVENTORY_CSV_CAP = 50_000
INVENTORY_PAGE_SIZE = 50
INVENTORY_PAGE_MAX = 200
SHARING_LEVELS: tuple[str, ...] = ("private", "people", "groups", "everyone", "public_link")
INVENTORY_STATUSES: tuple[str, ...] = ("draft", "final", "trashed")
INVENTORY_KINDS: tuple[str, ...] = ("document", "sheet", "space")
OWNER_STATES: tuple[str, ...] = ("active", "deactivated", "unknown")
INVENTORY_SORTS: tuple[str, ...] = (
    "title",
    "owner",
    "sharing",
    "status",
    "created",
    "last_version",
    "opens",
    "last_opened",
    "last_activity",
)
INVENTORY_CSV_COLUMNS: tuple[str, ...] = (
    "artifact_id",
    "title",
    "title_hidden",
    "kind",
    "status",
    "import_state",
    "origin",
    "owner_user_id",
    "owner_name",
    "owner_email",
    "owner_kind",
    "owner_state",
    "sharing",
    "public_link",
    "public_link_password",
    "everyone",
    "groups",
    "people",
    "guests",
    "live_data",
    "data_mode",
    "created_at",
    "original_created_at",
    "last_version_number",
    "last_version_at",
    "last_changed_at",
    "last_opened_at",
    "last_activity_at",
    "opens",
    "readers",
    "opens_recorded",
    "window_days",
    "as_of",
)
_CURSOR_TEXT = re.compile(r"[A-Za-z0-9_-]+={0,2}")
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

_generation = 0
_latest: dict[SectionKey, _Outcome] = {}
_flights: dict[SectionKey, _Flight] = {}

CONDITIONS: tuple[tuple[str, str, str, str], ...] = (
    (
        "preview_queue_stalled",
        "Preview queue stalled",
        "Previews waiting more than 15 minutes, not counting backfill, which is throttled on purpose.",
        "/admin/artifacts?section=services",
    ),
    (
        "store_probe_failing",
        "Artifact store not reachable",
        "1 when the last check of the artifact object store failed, else 0.",
        "/admin/artifacts?section=services",
    ),
    (
        "deactivated_owner_artifacts",
        "Artifacts of deactivated owners",
        "Artifacts, not trashed, whose owner's account is deactivated. Hand them over in People.",
        "/admin/artifact-handover",
    ),
    (
        "public_links_without_password",
        "Public links without a password",
        "Artifacts whose public link works now (not expired) and has no password.",
        "/admin/artifacts?section=exposure",
    ),
    (
        "public_links_with_live_data",
        "Public links carrying live data",
        "Artifacts whose public link works now and that show live data.",
        "/admin/artifacts?section=exposure",
    ),
    (
        "shared_refresh_failing",
        "Shared-data refresh failing",
        "Shared-data artifacts where the latest refresh attempt of at least one query ended with an error.",
        "/admin/artifacts?section=live_data",
    ),
    (
        "viewer_versions_held",
        "Viewer-data versions held by code review",
        "Versions whose per-reader live data waits for an admin after the security check.",
        "/admin/artifacts?section=live_data",
    ),
    (
        "failed_previews",
        "Failed previews",
        "Current versions whose preview image failed after every retry.",
        "/admin/artifacts?section=services",
    ),
)

DEFINITIONS: dict[str, dict[str, str]] = {
    "usage": {
        "artifacts": "Every artifact on the instance, trashed ones included; the same count as artifacts usage.",
        "trashed": "Artifacts in the bin, not yet purged.",
        "versions": "Stored versions of artifacts and of their pages; the same count as artifacts usage.",
        "recorded_version_bytes": "Recorded version storage: bytes of all stored artifact and page versions. "
        "Assets, data snapshots and previews are not included, so this is not the whole bucket.",
        "owners": "People and service accounts that own at least one artifact.",
        "created_in_window": "Artifacts created in the window.",
        "versions_in_window": "Artifact versions published in the window (page versions not included).",
        "agent_version_share": "Share of the owner's published versions made through an agent.",
        "surface_coverage_pct": "Share of the versions published in the window whose publish surface is known.",
        "surfaces": "Versions published in the window by credential channel (from the audit log) and author. "
        "Unknown: no audit row with a channel matches the version.",
        "personal_agent": "People with the personal artifact agent on, and people with at least one run in the window.",
        "by_kind": "Artifacts that are not trashed, by kind.",
    },
    "exposure": {
        "public_link": "Artifacts whose public link works now: visibility is public and the link has not expired.",
        "instance": "Artifacts everyone on the instance can read.",
        "groups_or_people": "Artifacts shared with groups or named people only.",
        "private": "Artifacts only the owner can read.",
        "with_guests": "Artifacts with at least one guest whose access has not ended.",
        "active_guests": "Guests whose access has not ended.",
        "read_events_in_window": "Reads in the window; one reader is counted once per 15-minute window.",
        "anonymous_read_events": "Reads without a signed-in reader or guest; these are events, not people.",
        "last_requested_change": "The latest visibility change requested, from the audit log within its retention.",
        "outside_search": "Search finds owner names, emails and artifact ids, and titles only when you can read every "
        "artifact; every word must match.",
    },
    "live_data": {
        "none": "Artifacts without live data.",
        "shared": "Artifacts whose data comes from one account for every reader.",
        "viewer": "Artifacts that read data as each reader.",
        "latest_attempt_failed": "Shared-data artifacts where the latest refresh of a current query failed, under the "
        "current data identity and query set.",
        "identities": "Data identities: the accounts whose access shared-data artifacts use.",
        "code_review": "Versions by security check state; held means waiting for an admin.",
    },
    "reading": {
        "read_events": "Reads; one reader is counted once per 15-minute window.",
        "named_readers": "Distinct signed-in readers, only where the artifact reports readers by name.",
        "guest_readers": "Distinct guests who read.",
        "anonymous_read_events": "Reads without a signed-in reader or guest; events, not people.",
        "visits": "Visits started in the window; visits are pruned after their retention.",
        "engaged_visits": "Visits where the reader interacted with the page.",
        "published_never_read": "Artifacts created in the window that nobody has read yet.",
        "top_read": "The 20 artifacts with the most reads in the window.",
    },
    "services": {
        "queued": "Preview jobs waiting now.",
        "running": "Preview jobs rendering now.",
        "failed_now": "Current versions whose preview failed after every retry.",
        "heads_without_preview": "Current versions that could have a preview but have none, including failed ones and "
        "ones the backfill never retries (queries that read MCP or time-bound data).",
        "backfill_remaining": "Current versions the backfill will still give a preview on its own.",
        "backfill_eta_s": "Time to give the remaining current versions a preview at the backfill rate.",
        "render_times": "Render times are not measured in Agnes yet.",
        "render_jobs": "Render jobs for people and agents kept for the retention period, by status.",
        "blobs_pending_delete": "Stored files queued for deletion.",
    },
}


DEFINITIONS["inventory"] = {
    "sharing": "The widest way the artifact is shared now: Public link, then Everyone in the instance, then "
    "Groups, then Named people, else Private. Ended links, grants and guests do not count. The flags beside it "
    "overlap on purpose; among artifacts that are not trashed or importing, the sharing counts match Exposure.",
    "guests": "At least one guest whose access has not ended or been revoked.",
    "opens": "Reads in the window. One reader is counted once per 15 minutes; everyone without a sign-in "
    "who opens a public link counts as one reader, so public reads are undercounted.",
    "readers": "Distinct signed-in readers the artifact reports by name, plus distinct guests, in the window.",
    "opens_recorded": "Whether opens of this artifact are recorded now: readership is on for it, or open "
    "counts are on for the instance. Without it, 0 opens means no recorded opens, not that nobody read it.",
    "opens_recorded_from": "The oldest read still kept. It is not proof that opens were recorded all the time "
    "since then.",
    "last_opened": "The latest recorded read, at any time.",
    "last_changed": "The latest change to the content: an edit, a new current version or a page edit; for an "
    "imported artifact, the date it was last edited in its source until it is edited here.",
    "last_version": "The newest published version of the artifact itself; pages are not counted.",
    "last_activity": "The latest of last changed, last version and last opened.",
    "created": "When the artifact was created in this instance. An imported artifact also has the date it was "
    "created in its source.",
    "titles": "Every admin sees every title here, through the web, the CLI or an agent, with one exception: a "
    "Brain page you cannot read stays Hidden artifact. Content is never shown.",
    "search": "Search matches titles you can see, owner names and emails and artifact ids, never content; "
    "every word must match.",
}


def _setting(key: str, default: int, low: int, high: int) -> int:
    from app.instance_config import get_value

    raw = get_value("artifacts", "admin_overview", key, default=None)
    if isinstance(raw, bool) or not isinstance(raw, int) or not low <= raw <= high:
        return default
    return raw


def cache_seconds() -> int:
    return _setting("cache_seconds", DEFAULT_CACHE_SECONDS, 0, 3600)


def retry_cap() -> int:
    return _setting("retry_cap", DEFAULT_RETRY_CAP, 1, 5000)


def _now() -> datetime:
    return datetime.now(UTC)


def _repo() -> Any:
    from src.repositories import artifacts_overview_repo

    return artifacts_overview_repo()


def _attention(window: int, page: int, q: str, titles: bool) -> dict[str, Any]:
    counts: dict[str, int | None] = {}
    try:
        counts.update(_repo().attention(STALLED_AFTER_S))
    except Exception:
        logger.warning("artifacts overview: attention counts could not be checked", exc_info=True)
    try:
        from src.artifacts.store_probe import cached_probe_store

        counts["store_probe_failing"] = 0 if cached_probe_store().get("ok") else 1
    except Exception:
        logger.warning("artifacts overview: store probe could not be checked", exc_info=True)
    try:
        from src.repositories import artifacts_repo

        counts["deactivated_owner_artifacts"] = int(artifacts_repo().inactive_owner_totals()["artifacts"])
    except Exception:
        logger.warning("artifacts overview: deactivated owners could not be checked", exc_info=True)
    return {
        "conditions": [
            {
                "id": cid,
                "label": label,
                "definition": definition,
                "link": link,
                "count": counts.get(cid),
                "status": "ok" if counts.get(cid) is not None else "could_not_check",
            }
            for cid, label, definition, link in CONDITIONS
        ]
    }


def _usage(window: int, page: int, q: str, titles: bool) -> dict[str, Any]:
    now = _now()
    since = now - timedelta(days=window)
    raw = _repo().usage(since, now - timedelta(weeks=WEEKS_SHOWN - 1))
    totals = raw["totals"]
    total_bytes = totals["bytes"] or 0
    owners = []
    for row in raw["owners"]:
        share = (row["bytes"] / total_bytes) if total_bytes else None
        owners.append(
            {
                "user_id": row["user_id"],
                "name": row["name"],
                "email": row["email"],
                "kind": "service_account" if row["kind"] == "service_account" else "person",
                "state": "active" if row["active"] is not False else "deactivated",
                "agent_version_share": (row["agent_versions"] / row["published"]) if row["published"] else None,
                "artifacts": row["artifacts"],
                "versions": row["versions"],
                "bytes": row["bytes"],
                "share": share,
                "last_publish": row["last_publish"],
                "concentrated": bool(share is not None and share > CONCENTRATION_SHARE),
            }
        )
    in_window = sum(s["versions"] for s in raw["surfaces"])
    known = sum(s["versions"] for s in raw["surfaces"] if s["channel"] != "unknown")
    return {
        "tiles": {
            "artifacts": totals["artifacts"],
            "trashed": totals["trashed"],
            "versions": totals["versions"],
            "recorded_version_bytes": total_bytes,
            "owners": totals["owners"],
            "created_in_window": totals["created_in_window"],
            "versions_in_window": totals["versions_in_window"],
        },
        "weekly": raw["weekly"],
        "owners": owners,
        "owners_total": raw["owners_total"],
        "surface_coverage_pct": round(100.0 * known / in_window, 1) if in_window else None,
        "surfaces": raw["surfaces"],
        "personal_agent": raw["personal_agent"],
        "by_kind": raw["by_kind"],
    }


def _exposure(window: int, page: int, q: str, titles: bool) -> dict[str, Any]:
    raw = _repo().exposure(
        _now() - timedelta(days=window), (page - 1) * OUTSIDE_PAGE_SIZE, OUTSIDE_PAGE_SIZE, q or None, titles
    )
    tiles = raw["tiles"]
    return {
        "tiles": {
            "private": tiles["private"],
            "groups_or_people": tiles["groups_or_people"],
            "instance": tiles["instance"],
            "public_link_active": {
                "total": tiles["public_link"],
                "with_password": tiles["with_password"],
                "without_password": tiles["without_password"],
                "with_live_data": tiles["with_live_data"],
            },
            "with_guests": tiles["with_guests"],
            "active_guests": tiles["active_guests"],
        },
        "outside": raw["outside"],
        "outside_total": raw["outside_total"],
        "outside_page": page,
        "outside_page_size": OUTSIDE_PAGE_SIZE,
    }


def _live_data(window: int, page: int, q: str, titles: bool) -> dict[str, Any]:
    return _repo().live_data()


def _reading(window: int, page: int, q: str, titles: bool) -> dict[str, Any]:
    from app.instance_config import get_artifact_visits_retention_days

    raw = _repo().reading(_now() - timedelta(days=window))
    return {**raw, "visits_retention_days": get_artifact_visits_retention_days()}


def _services(window: int, page: int, q: str, titles: bool) -> dict[str, Any]:
    from app.render.settings import preview_settings, settings

    retention = settings().retention_minutes
    raw = _repo().services(_now() - timedelta(minutes=retention))
    per_hour = preview_settings().backfill_per_hour
    remaining = raw["backfill_remaining"]
    try:
        from src.artifacts.store_probe import cached_probe_store

        probe: dict[str, Any] | None = cached_probe_store()
    except Exception:
        logger.warning("artifacts overview: store probe could not be checked", exc_info=True)
        probe = None
    return {
        "queue": {
            "queued": raw["queued"],
            "running": raw["running"],
            "oldest_queued_age_s": raw["oldest_queued_age_s"],
            "backfill_remaining": remaining,
            "backfill_per_hour": per_hour,
            "backfill_eta_s": (remaining * 3600.0 / per_hour) if per_hour else None,
        },
        "failed_now": raw["failed_now"],
        "retry_cap": retry_cap(),
        "heads_without_preview": raw["heads_without_preview"],
        "render_times": "not_measured",
        "render_jobs": {"retained_minutes": retention, "by_status": raw["render_jobs"]},
        "store_probe": probe,
        "blobs_pending_delete": raw["blobs_pending_delete"],
    }


def _sharing_level(row: dict[str, Any], public_link: bool) -> str:
    if public_link:
        return "public_link"
    if row["everyone"]:
        return "everyone"
    if row["groups"]:
        return "groups"
    if row["people"]:
        return "people"
    return "private"


def _owner_state(row: dict[str, Any]) -> str:
    if not row["owner_found"]:
        return "unknown"
    return "deactivated" if row["owner_active"] is False else "active"


def _brain_reach(level: str | None) -> dict[str, bool]:
    return {"everyone": level == "everyone", "groups": level == "groups", "people": False}


def _inventory_entry(raw: dict[str, Any], imported_dates: bool, brain_level: str | None = None) -> dict[str, Any]:
    from src.artifacts import original_dates

    changed = original_dates.effective_updated(raw, on=imported_dates)
    activity = max(
        (value for value in (changed, raw["last_version_at"], raw["last_opened_at"]) if value is not None),
        default=None,
    )
    return {
        "artifact_id": raw["artifact_id"],
        "title": raw["title"] or "",
        "kind": "space" if raw["space"] else ("sheet" if raw["content_kind"] == "sheet" else "document"),
        "status": raw["status"],
        "import_state": raw["import_state"],
        "origin": raw["origin"] or "person",
        "owner": {
            "user_id": raw["owner_user_id"],
            "name": raw["owner_name"],
            "email": raw["owner_email"],
            "kind": "service_account" if raw["owner_kind"] == "service_account" else "person",
            "state": _owner_state(raw),
        },
        "link_live": raw["public_link"] and raw["status"] != "trashed",
        "password": raw["password"],
        **(
            _brain_reach(brain_level)
            if raw["origin"] == "brain"
            else {"everyone": raw["everyone"], "groups": raw["groups"], "people": raw["people"]}
        ),
        "guests": raw["guests"],
        "live_data": raw["data_mode"] != "none",
        "data_mode": raw["data_mode"],
        "readership_enabled": raw["readership_enabled"],
        "created_at": raw["created_at"],
        "original_created_at": raw["original_created_at"],
        "last_version": (
            {"number": raw["last_version_number"], "at": raw["last_version_at"]}
            if raw["last_version_number"] is not None
            else None
        ),
        "opens": raw["opens"],
        "readers": raw["readers"],
        "last_opened_at": raw["last_opened_at"],
        "last_changed_at": changed,
        "last_activity_at": activity,
    }


def _inventory(window: int, page: int, q: str, titles: bool) -> dict[str, Any]:
    from src.artifacts import original_dates

    raw = _repo().inventory(_now() - timedelta(days=window), INVENTORY_SNAPSHOT_CAP)
    imported_dates = original_dates.enabled()
    brain = _brain_levels([row["artifact_id"] for row in raw["rows"] if row["origin"] == "brain"])
    return {
        "rows": tuple(_inventory_entry(row, imported_dates, brain.get(row["artifact_id"])) for row in raw["rows"]),
        "opens_recorded_from": raw["reads_from"],
    }


def _brain_levels(artifact_ids: list[str]) -> dict[str, str]:
    if not artifact_ids:
        return {}
    from src.brain_pages.access import brain_sharings

    return {artifact_id: str(sharing["level"]) for artifact_id, sharing in brain_sharings(artifact_ids).items()}


_BUILDERS = {
    "attention": _attention,
    "usage": _usage,
    "exposure": _exposure,
    "live_data": _live_data,
    "reading": _reading,
    "services": _services,
    INVENTORY_SECTION: _inventory,
}


def _compute(key: SectionKey) -> dict[str, Any]:
    section, window, page, q, titles = key
    body = _BUILDERS[section](window, page, q, titles)
    return {
        "section": section,
        "window_days": window,
        "as_of": _now().isoformat(),
        "definitions": DEFINITIONS.get(section, {}),
        **body,
    }


def _settled(key: SectionKey, ttl: float) -> _Outcome | None:
    outcome = _latest.get(key)
    if outcome is None or outcome.generation != _generation:
        return None
    age = time.monotonic() - outcome.at
    if outcome.error is None and age < ttl:
        return outcome
    if outcome.error is not None and age < FAILURE_TTL_S:
        return outcome
    return None


def _evict(ttl: float) -> None:
    now = time.monotonic()
    for key in [
        key for key, outcome in _latest.items() if now - outcome.at >= (ttl if outcome.error is None else FAILURE_TTL_S)
    ]:
        del _latest[key]
    if len(_latest) > MAX_CACHED_SECTIONS:
        for key in sorted(_latest, key=lambda k: _latest[k].at)[: len(_latest) - MAX_CACHED_SECTIONS]:
            del _latest[key]


def _result(value: dict[str, Any] | None, error: BaseException | None) -> dict[str, Any]:
    if error is not None:
        raise error
    if value is None:
        raise RuntimeError("artifacts overview section has no result")
    return value


def cached_section(section: str, window: int, page: int = 1, q: str = "", titles: bool = False) -> dict[str, Any]:
    exposure = section == "exposure"
    key: SectionKey = (
        section,
        window,
        page if exposure else 1,
        " ".join(q.split()) if exposure else "",
        titles if exposure else False,
    )
    ttl = float(cache_seconds())
    with _lock:
        settled = _settled(key, ttl)
        if settled is not None:
            return _result(settled.value, settled.error)
        flight = _flights.get(key)
        leader = flight is None
        if flight is None:
            flight = _Flight(_generation)
            _flights[key] = flight
    if not leader:
        if not flight.done.wait(FLIGHT_WAIT_S):
            raise TimeoutError("artifacts overview section is still being computed")
        return _result(flight.value, flight.error)
    try:
        flight.value = _compute(key)
    except Exception as exc:
        flight.error = exc
        raise
    finally:
        with _lock:
            if _generation == flight.generation and (flight.value is not None or flight.error is not None):
                _latest[key] = _Outcome(flight.generation, flight.value, flight.error)
                _evict(ttl)
            if _flights.get(key) is flight:
                del _flights[key]
        flight.done.set()
    return _result(flight.value, None)


def reset_cache() -> None:
    global _generation
    with _lock:
        _generation += 1
        _latest.clear()
        _flights.clear()


def _with_titles(actor: Any, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not rows:
        return rows
    from app.api.artifacts_handover import _title_view
    from src.repositories import artifacts_repo

    views = _title_view(artifacts_repo(), actor, [r["artifact_id"] for r in rows])
    out = []
    for row in rows:
        title, hidden = views.get(row["artifact_id"], (None, True))
        out.append({**row, "title": HIDDEN_TITLE if hidden else title, "title_hidden": hidden})
    return out


def overview(section: str, window: int, actor: Any, page: int = 1, q: str = "") -> dict[str, Any]:
    from app.artifacts.access import admin_sees_every_artifact

    body = dict(cached_section(section, window, page, q, bool(q.strip()) and admin_sees_every_artifact(actor)))
    if section == "exposure":
        body["outside"] = _with_titles(actor, body["outside"])
    elif section == "reading":
        body["top_read"] = _with_titles(actor, body["top_read"])
    return body


class InventoryRequestError(Exception):
    def __init__(self, status: int, error: str, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.error = error
        self.message = message
        self.hint = hint

    def detail(self) -> dict[str, Any]:
        out: dict[str, Any] = {"error": self.error, "message": self.message}
        if self.hint:
            out["hint"] = self.hint
        return out


@dataclass(frozen=True)
class InventoryFilters:
    window: int = 30
    q: str = ""
    sharing: tuple[str, ...] | None = None
    guests: bool | None = None
    owner_state: tuple[str, ...] | None = None
    owner: str | None = None
    status: tuple[str, ...] | None = None
    kind: tuple[str, ...] | None = None
    live_data: bool | None = None
    max_opens: int | None = None
    inactive_days: int | None = None
    min_age_days: int | None = None
    sort: str = "last_activity"
    direction: str = "desc"

    def used(self) -> list[str]:
        return sorted(
            name
            for name, value in asdict(self).items()
            if name not in ("window", "sort", "direction") and value is not None and value != ""
        )

    def fingerprint(self, policy: dict[str, Any]) -> str:
        body = json.dumps({**asdict(self), **policy}, sort_keys=True, default=list)
        return hashlib.sha256(body.encode()).hexdigest()[:24]


def _closed_set(name: str, values: list[str] | None, allowed: tuple[str, ...]) -> tuple[str, ...] | None:
    if values is None:
        return None
    picked = tuple(sorted({value.strip() for value in values if value.strip()}))
    unknown = [value for value in picked if value not in allowed]
    if unknown:
        raise InventoryRequestError(
            422, f"invalid_{name}", f"{name} must be one of {', '.join(allowed)}; got {', '.join(unknown)}"
        )
    return picked


def inventory_filters(
    *,
    window: int,
    q: str,
    sharing: list[str] | None,
    guests: bool | None,
    owner_state: list[str] | None,
    owner: str | None,
    status: list[str] | None,
    kind: list[str] | None,
    live_data: bool | None,
    max_opens: int | None,
    inactive_days: int | None,
    min_age_days: int | None,
    sort: str,
    direction: str,
) -> InventoryFilters:
    if window not in WINDOWS:
        raise InventoryRequestError(422, "invalid_window", "window must be 7, 30 or 90 days")
    if sort not in INVENTORY_SORTS:
        raise InventoryRequestError(422, "invalid_sort", f"sort must be one of {', '.join(INVENTORY_SORTS)}")
    if direction not in ("asc", "desc"):
        raise InventoryRequestError(422, "invalid_direction", "direction must be asc or desc")
    return InventoryFilters(
        window=window,
        q=" ".join(q.split()),
        sharing=_closed_set("sharing", sharing, SHARING_LEVELS),
        guests=guests,
        owner_state=_closed_set("owner_state", owner_state, OWNER_STATES),
        owner=_owner_key(owner),
        status=_closed_set("status", status, INVENTORY_STATUSES),
        kind=_closed_set("kind", kind, INVENTORY_KINDS),
        live_data=live_data,
        max_opens=max_opens,
        inactive_days=inactive_days,
        min_age_days=min_age_days,
        sort=sort,
        direction=direction,
    )


def _owner_key(owner: str | None) -> str | None:
    if owner is None:
        return None
    value = owner.strip()
    return value.casefold() if "@" in value else value


def titles_for_all(actor: Any) -> bool:
    from app.artifacts.access import restricted_principal_scope
    from src.source_access.channel_reach import is_channel_principal

    return (
        isinstance(actor, dict)
        and restricted_principal_scope(actor) is None
        and not is_channel_principal(actor)
        and not actor.get("admin_gate_closed")
    )


def open_counts_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value("open_counts"))


def _fold(text: str | None) -> str:
    from src.people.text import fold

    return fold(text)


def _brain_on() -> bool:
    from src.brain_pages.sync import enabled

    return bool(enabled())


def _external_denied() -> bool:
    from app.instance_config import artifacts_config

    return artifacts_config().get("external_access") == "deny"


def _hidden_brain_ids(actor: Any, rows: tuple[dict[str, Any], ...]) -> frozenset[str]:
    brain = {row["artifact_id"] for row in rows if row["origin"] == "brain"}
    if not brain:
        return frozenset()
    from src.brain_pages.access import readable_brain_ids

    return frozenset(brain - readable_brain_ids(actor))


@dataclass(frozen=True)
class _Policy:
    all_titles: bool
    hidden_brain: frozenset[str]
    external_denied: bool
    brain_on: bool

    def _blocked(self, row: dict[str, Any]) -> bool:
        return row["origin"] == "brain" and not self.brain_on

    def public_link(self, row: dict[str, Any]) -> bool:
        return bool(row["link_live"]) and not self.external_denied and not self._blocked(row)

    def flags(self, row: dict[str, Any]) -> dict[str, bool]:
        blocked = self._blocked(row)
        return {
            "public_link": self.public_link(row),
            "everyone": bool(row["everyone"]) and not blocked,
            "groups": bool(row["groups"]) and not blocked,
            "people": bool(row["people"]) and not blocked,
        }

    def sharing(self, row: dict[str, Any]) -> str:
        flags = self.flags(row)
        return _sharing_level(flags, flags["public_link"])

    def reaches(self, row: dict[str, Any], level: str) -> bool:
        if level == "private":
            return self.sharing(row) == "private"
        return self.flags(row)[level]

    def fingerprint_fields(self) -> dict[str, Any]:
        return {
            "titles_for_all": self.all_titles,
            "hidden_brain": hashlib.sha256("\n".join(sorted(self.hidden_brain)).encode()).hexdigest(),
            "external_denied": self.external_denied,
            "brain_on": self.brain_on,
        }

    def hidden(self, row: dict[str, Any]) -> bool:
        return not self.all_titles or row["artifact_id"] in self.hidden_brain

    def title(self, row: dict[str, Any]) -> str:
        return HIDDEN_TITLE if self.hidden(row) else row["title"]


def _matches(row: dict[str, Any], f: InventoryFilters, as_of: datetime, titles: _Policy) -> bool:
    if f.sharing is not None and not any(titles.reaches(row, level) for level in f.sharing):
        return False
    if f.guests is not None and row["guests"] is not f.guests:
        return False
    if f.owner_state is not None and row["owner"]["state"] not in f.owner_state:
        return False
    if f.owner is not None and f.owner not in (row["owner"]["user_id"], (row["owner"]["email"] or "").casefold()):
        return False
    if f.status is not None and row["status"] not in f.status:
        return False
    if f.kind is not None and row["kind"] not in f.kind:
        return False
    if f.live_data is not None and row["live_data"] is not f.live_data:
        return False
    if f.max_opens is not None and row["opens"] > f.max_opens:
        return False
    if f.inactive_days is not None:
        activity = row["last_activity_at"]
        if activity is not None and activity >= as_of - timedelta(days=f.inactive_days):
            return False
    if f.min_age_days is not None:
        created = row["created_at"]
        if created is None or created > as_of - timedelta(days=f.min_age_days):
            return False
    if f.q:
        owner = row["owner"]
        haystack = _fold(
            " ".join(
                part
                for part in (
                    owner["name"],
                    owner["email"],
                    row["artifact_id"],
                    None if titles.hidden(row) else row["title"],
                )
                if part
            )
        )
        if not all(term in haystack for term in _fold(f.q).split()):
            return False
    return True


def _order_text(text: str | None) -> str:
    decomposed = unicodedata.normalize("NFD", text or "")
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def _sort_key(row: dict[str, Any], sort: str, titles: _Policy) -> Any:
    if sort == "title":
        return _order_text(titles.title(row))
    if sort == "owner":
        owner = row["owner"]
        return _order_text(owner["name"] or owner["email"] or owner["user_id"])
    if sort == "sharing":
        return SHARING_LEVELS.index(titles.sharing(row))
    if sort == "status":
        return row["status"]
    if sort == "created":
        return row["created_at"]
    if sort == "last_version":
        return row["last_version"]["at"] if row["last_version"] else None
    if sort == "opens":
        return row["opens"]
    if sort == "last_opened":
        return row["last_opened_at"]
    return row["last_activity_at"]


Keyed = tuple[dict[str, Any], Any]


def _ordered(rows: list[dict[str, Any]], sort: str, direction: str, titles: _Policy) -> list[Keyed]:
    keyed = [(row, _sort_key(row, sort, titles)) for row in sorted(rows, key=lambda row: row["artifact_id"])]
    present = [(row, key) for row, key in keyed if key is not None]
    present.sort(key=lambda pair: pair[1], reverse=direction == "desc")
    return present + [(row, key) for row, key in keyed if key is None]


def _after(key: Any, artifact_id: str, cursor_key: Any, cursor_id: str, descending: bool) -> bool:
    if (key is None) != (cursor_key is None):
        return key is None
    if key is None or key == cursor_key:
        return artifact_id > cursor_id
    return bool(key < cursor_key) if descending else bool(key > cursor_key)


@dataclass(frozen=True)
class InventoryView:
    snapshot: dict[str, Any]
    keyed: list[Keyed]
    titles: _Policy
    open_counts_on: bool


def _inventory_view(actor: Any, f: InventoryFilters) -> InventoryView:
    snapshot = cached_section(INVENTORY_SECTION, f.window)
    all_titles = titles_for_all(actor)
    titles = _Policy(
        all_titles,
        _hidden_brain_ids(actor, snapshot["rows"]) if all_titles else frozenset(),
        _external_denied(),
        _brain_on(),
    )
    as_of = datetime.fromisoformat(snapshot["as_of"])
    rows = [row for row in snapshot["rows"] if _matches(row, f, as_of, titles)]
    return InventoryView(snapshot, _ordered(rows, f.sort, f.direction, titles), titles, open_counts_on())


_DATE_SORTS = frozenset({"created", "last_version", "last_opened", "last_activity"})
_INT_SORTS = frozenset({"sharing", "opens"})


def _key_text(key: Any) -> Any:
    return key.isoformat() if isinstance(key, datetime) else key


def _key_value(sort: str, raw: Any) -> Any:
    if raw is None:
        return None
    if sort in _DATE_SORTS and isinstance(raw, str):
        moment = datetime.fromisoformat(raw)
        if moment.tzinfo is None:
            raise ValueError("cursor time has no time zone")
        return moment
    if sort in _INT_SORTS and isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    if sort not in _DATE_SORTS | _INT_SORTS and isinstance(raw, str):
        return raw
    raise ValueError("cursor key does not fit the sort")


def _cursor_seal() -> Any:
    from cryptography.fernet import Fernet

    from app.secrets import get_session_secret

    material = hashlib.sha256(f"{get_session_secret()}\x00artifact-inventory-cursor".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(material))


def _encode_cursor(fingerprint: str, key: Any, artifact_id: str) -> str:
    raw = json.dumps(
        {"f": fingerprint, "k": _key_text(key), "i": artifact_id}, separators=(",", ":"), ensure_ascii=False
    )
    return str(_cursor_seal().encrypt(raw.encode()).decode())


def _invalid_cursor() -> InventoryRequestError:
    return InventoryRequestError(422, "invalid_cursor", "the cursor is not one this list issued")


def _decode_cursor(cursor: str) -> tuple[str, Any, str]:
    if not _CURSOR_TEXT.fullmatch(cursor):
        raise _invalid_cursor()
    from cryptography.fernet import InvalidToken

    try:
        raw = json.loads(_cursor_seal().decrypt(cursor.encode()).decode())
        fingerprint, key, artifact_id = raw["f"], raw["k"], raw["i"]
    except (InvalidToken, UnicodeDecodeError, ValueError, KeyError, TypeError) as exc:
        raise _invalid_cursor() from exc
    if not isinstance(fingerprint, str) or not isinstance(artifact_id, str):
        raise _invalid_cursor()
    return fingerprint, key, artifact_id


def _shown(view: InventoryView, row: dict[str, Any]) -> dict[str, Any]:
    flags = view.titles.flags(row)
    return {
        **row,
        **flags,
        "sharing": view.titles.sharing(row),
        "public_link_password": flags["public_link"] and bool(row["password"]),
        "title": view.titles.title(row),
        "title_hidden": view.titles.hidden(row),
        "opens_recorded": bool(row["readership_enabled"] or view.open_counts_on),
    }


def _iso_or_none(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


def _public_row(row: dict[str, Any]) -> dict[str, Any]:
    version = row["last_version"]
    return {
        "artifact_id": row["artifact_id"],
        "title": row["title"],
        "title_hidden": row["title_hidden"],
        "kind": row["kind"],
        "status": row["status"],
        "import_state": row["import_state"],
        "origin": row["origin"],
        "owner": row["owner"],
        "sharing": row["sharing"],
        "public_link": row["public_link"],
        "public_link_password": row["public_link_password"],
        "everyone": row["everyone"],
        "groups": row["groups"],
        "people": row["people"],
        "guests": row["guests"],
        "live_data": row["live_data"],
        "data_mode": row["data_mode"],
        "created_at": _iso_or_none(row["created_at"]),
        "original_created_at": _iso_or_none(row["original_created_at"]),
        "last_version": {"number": version["number"], "at": _iso_or_none(version["at"])} if version else None,
        "opens": row["opens"],
        "readers": row["readers"],
        "opens_recorded": row["opens_recorded"],
        "last_opened_at": _iso_or_none(row["last_opened_at"]),
        "last_changed_at": _iso_or_none(row["last_changed_at"]),
        "last_activity_at": _iso_or_none(row["last_activity_at"]),
    }


def inventory_page(actor: Any, f: InventoryFilters, limit: int, cursor: str | None) -> dict[str, Any]:
    view = _inventory_view(actor, f)
    fingerprint = f.fingerprint(view.titles.fingerprint_fields())
    keyed = view.keyed
    if cursor:
        cursor_fingerprint, raw_key, cursor_id = _decode_cursor(cursor)
        if cursor_fingerprint != fingerprint:
            raise InventoryRequestError(
                422,
                "cursor_mismatch",
                "the cursor belongs to a different search, filter, sort or window",
                "Start again from the first page.",
            )
        try:
            cursor_key = _key_value(f.sort, raw_key)
        except ValueError as exc:
            raise _invalid_cursor() from exc
        descending = f.direction == "desc"
        start = next(
            (
                index
                for index, (row, key) in enumerate(keyed)
                if _after(key, row["artifact_id"], cursor_key, cursor_id, descending)
            ),
            len(keyed),
        )
        keyed = keyed[start:]
    chunk = keyed[:limit]
    has_more = len(keyed) > limit
    page = [_shown(view, row) for row, _key in chunk]
    last_row, last_key = chunk[-1] if chunk else (None, None)
    return {
        "data": [_public_row(row) for row in page],
        "has_more": has_more,
        "next_cursor": (
            _encode_cursor(fingerprint, last_key, last_row["artifact_id"]) if has_more and last_row else None
        ),
        "total": len(view.keyed),
        "as_of": view.snapshot["as_of"],
        "window_days": f.window,
        "opens_recorded_from": _iso_or_none(view.snapshot["opens_recorded_from"]),
        "open_counts_on": view.open_counts_on,
        "titles_shown": view.titles.all_titles,
        "csv_row_cap": INVENTORY_CSV_CAP,
        "definitions": view.snapshot["definitions"],
    }


def _csv_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    text = value.isoformat() if isinstance(value, datetime) else str(value)
    return f"'{text}" if text.startswith(_FORMULA_PREFIXES) else text


def _csv_values(row: dict[str, Any], window: int, as_of: str) -> list[Any]:
    owner = row["owner"]
    version = row["last_version"]
    return [
        row["artifact_id"],
        row["title"],
        row["title_hidden"],
        row["kind"],
        row["status"],
        row["import_state"],
        row["origin"],
        owner["user_id"],
        owner["name"],
        owner["email"],
        owner["kind"],
        owner["state"],
        row["sharing"],
        row["public_link"],
        row["public_link_password"],
        row["everyone"],
        row["groups"],
        row["people"],
        row["guests"],
        row["live_data"],
        row["data_mode"],
        row["created_at"],
        row["original_created_at"],
        version["number"] if version else None,
        version["at"] if version else None,
        row["last_changed_at"],
        row["last_opened_at"],
        row["last_activity_at"],
        row["opens"],
        row["readers"],
        row["opens_recorded"],
        window,
        as_of,
    ]


@dataclass(frozen=True)
class InventoryCsv:
    rows: int
    total: int
    titles_shown: bool
    as_of: str
    lines: Iterator[str]


def _csv_lines(rows: Iterator[dict[str, Any]], window: int, as_of: str) -> Iterator[str]:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(INVENTORY_CSV_COLUMNS)
    yield "﻿" + out.getvalue()
    for row in rows:
        out.seek(0)
        out.truncate()
        writer.writerow([_csv_cell(value) for value in _csv_values(row, window, as_of)])
        yield out.getvalue()


def inventory_csv(actor: Any, f: InventoryFilters) -> InventoryCsv:
    view = _inventory_view(actor, f)
    if len(view.keyed) > INVENTORY_CSV_CAP:
        raise InventoryRequestError(
            422,
            "too_many_rows",
            f"{len(view.keyed)} artifacts match; a download holds at most {INVENTORY_CSV_CAP}",
            "Narrow the list with a search or filters and download again.",
        )
    as_of = str(view.snapshot["as_of"])
    lines = _csv_lines((_shown(view, row) for row, _key in view.keyed), f.window, as_of)
    return InventoryCsv(len(view.keyed), len(view.keyed), view.titles.all_titles, as_of, lines)
