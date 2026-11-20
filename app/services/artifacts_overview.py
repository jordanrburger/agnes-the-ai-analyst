from __future__ import annotations

import logging
import threading
import time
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


_BUILDERS = {
    "attention": _attention,
    "usage": _usage,
    "exposure": _exposure,
    "live_data": _live_data,
    "reading": _reading,
    "services": _services,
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
