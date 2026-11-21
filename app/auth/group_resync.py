"""Keep a user's Google Workspace groups fresh without a new sign-in.

``apply_user_groups`` used to run only at Google sign-in (sessions last 30
days), on ``POST /auth/refresh-groups``, and in the on-denial self-heal in
``app/auth/access.py``. Two changes therefore never reached Agnes until the
next sign-in: an ADDITION the user only notices on a list page (Marketplace,
Data packages, Library filter silently — nothing is ever denied, so the
self-heal never fires), and a REMOVAL (nothing is ever denied either, so a
person removed from a Workspace group kept the access it granted).

This module closes both. Every authenticated request of a human user calls
:func:`schedule_if_stale` from ``get_current_user``. That call never touches
the network or the database: per source it reads the instance settings to see
whether the source is configured, an in-process dict, and, at most once per
:data:`RESYNC_INTERVAL_SECONDS` per user per process, makes one ``submit`` to
that source's small background pool. The request proceeds on the current
snapshot; the NEXT request sees the refreshed groups.

The background task does the real work in :func:`resync_user`:

- claims the user in ``google_group_sync_state`` (one conditional upsert, so
  concurrent replicas or threads cannot both call Google for the same user);
- runs ``apply_user_groups`` — the same fail-soft write path as the OAuth
  callback, which never clears memberships on an Admin SDK error;
- audits ``auth.refresh_groups`` only when the ``google_sync`` set changed.

Every attempt stamps ``attempted_at`` whatever its outcome, so a persistent
Admin SDK failure costs one Directory call per user per interval, not one per
request. Upper bound: one ``groups.list`` call per active user per 15 minutes
(the self-heal may add one more on a denial, at most once a minute).

PG-only: the clock lives in a Postgres-only table. On the DuckDB backend the
background path is a no-op and the self-heal keeps its in-process cooldown.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import Any

logger = logging.getLogger(__name__)

# How stale a user's last sync attempt may get before a request schedules a
# new one. Fixed on purpose (no config knob): it bounds how long a Workspace
# removal keeps granting access in Agnes.
RESYNC_INTERVAL_SECONDS = 15 * 60

_lock = threading.Lock()
# user_id -> monotonic time before which this process will not schedule again.
_next_due: dict[str, float] = {}
_inflight: set[str] = set()
# Past this many tracked users, expired deadlines are pruned on the next
# schedule call, so the map stays bounded by users active in one interval.
_MAX_TRACKED_USERS = 4096
# After the background task itself errors (e.g. the database was briefly
# unreachable), this process retries the user this soon, not a full interval.
_ERROR_RETRY_SECONDS = 60
_executors: dict[str, ThreadPoolExecutor] = {}


@dataclass(frozen=True)
class SourceSpec:
    name: str
    label: str
    configured: Callable[[], bool]
    state: Callable[[], Any]
    eligible: Callable[[str, dict | None], bool]
    ineligible_outcome: str
    apply: Callable[[str, str], str]
    synced_names: Callable[[str], set[str]]
    audited_outcomes: frozenset[str]
    audit_params: Callable[[str, list[str], list[str], str], dict]


GOOGLE_SOURCE = "google_sync"
_extra_sources: dict[str, SourceSpec] = {}
_extra_state: dict[str, tuple[dict[str, float], set[str]]] = {}


def register_source(spec: SourceSpec) -> None:
    with _lock:
        _extra_sources[spec.name] = spec
        _extra_state.setdefault(spec.name, ({}, set()))


def _sources() -> dict[str, SourceSpec]:
    from app.auth.group_sources import entra, okta

    with _lock:
        registered = dict(_extra_sources)
    return {
        GOOGLE_SOURCE: _google_spec(),
        okta.SOURCE: okta.spec(),
        entra.SOURCE: entra.spec(),
        **registered,
    }


def _process_state(source: str) -> tuple[dict[str, float], set[str]]:
    if source == GOOGLE_SOURCE:
        return _next_due, _inflight
    with _lock:
        return _extra_state.setdefault(source, ({}, set()))


def google_sync_configured() -> bool:
    """Same gate the on-denial self-heal has always used."""
    from app.auth.group_sources import google_config

    return google_config.load().enabled


def _get_executor(source: str = GOOGLE_SOURCE) -> ThreadPoolExecutor:
    spec = _sources().get(source)
    prefix = f"{spec.label if spec else source}-resync"
    with _lock:
        executor = _executors.get(source)
        if executor is None:
            executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix=prefix)
            _executors[source] = executor
        return executor


def schedule_if_stale(user: Any) -> bool:
    """Request-path hook. Schedules a background resync per configured source; never blocks.

    Returns whether a task was submitted. Skips non-dict principals (agent /
    session principals), non-human accounts (service and system identities),
    agent-scoped PATs, and sources that are not configured on this instance.
    """
    if not isinstance(user, dict):
        return False
    user_id = user.get("id")
    email = user.get("email")
    if not user_id or not email:
        return False
    if (user.get("kind") or "human") != "human":
        return False
    if user.get("token_type") == "agent_pat":
        return False
    submitted = False
    for spec in _sources().values():
        try:
            if spec.configured() and _schedule(spec, user_id, email):
                submitted = True
        except Exception:
            logger.debug("group resync: scheduling %s failed", spec.name, exc_info=True)
    return submitted


def _schedule(spec: SourceSpec, user_id: str, email: str) -> bool:
    next_due, inflight = _process_state(spec.name)
    now = time.monotonic()
    with _lock:
        if user_id in inflight or now < next_due.get(user_id, 0.0):
            return False
        if len(next_due) >= _MAX_TRACKED_USERS:
            _prune_expired(now, next_due, inflight)
        inflight.add(user_id)
        next_due[user_id] = now + RESYNC_INTERVAL_SECONDS
    google = spec.name == GOOGLE_SOURCE
    args = (user_id, email) if google else (user_id, email, spec.name)
    try:
        executor = _get_executor() if google else _get_executor(spec.name)
        executor.submit(_background_resync, *args)
    except Exception:  # noqa: BLE001 - executor shut down (process exiting)
        with _lock:
            inflight.discard(user_id)
            # Nothing was scheduled, so nothing should hold the next request off.
            next_due.pop(user_id, None)
        return False
    return True


def _prune_expired(now: float, next_due: dict[str, float] | None = None, inflight: set[str] | None = None) -> None:
    """Drop entries whose deadline has passed — they carry no information
    (a missing entry and an expired one both mean "due"). Caller holds _lock."""
    due = _next_due if next_due is None else next_due
    busy = _inflight if inflight is None else inflight
    for uid in [u for u, at in due.items() if at <= now and u not in busy]:
        del due[uid]


def _background_resync(user_id: str, email: str, source: str = GOOGLE_SOURCE) -> None:
    next_due, inflight = _process_state(source)
    sources = _sources()
    label = sources[source].label if source in sources else source
    try:
        resync_user(user_id, email, min_age_seconds=RESYNC_INTERVAL_SECONDS, trigger="freshness", source=source)
    except Exception:
        logger.warning("%s resync failed for user %s", label, user_id, exc_info=True)
        # A database error before the claim was stamped: nothing persisted
        # says "tried", so retry soon instead of waiting a full interval.
        with _lock:
            next_due[user_id] = time.monotonic() + _ERROR_RETRY_SECONDS
    finally:
        with _lock:
            inflight.discard(user_id)


def _is_google_user(user_id: str, state_row: dict | None) -> bool:
    """Whether ``user_id``'s groups come from Google: a Google sign-in marked
    the account (``google_sign_in``), a Google sync has applied to it at least
    once (``synced_at`` — it then holds, or held, ``google_sync`` rows, which
    must keep narrowing even after they were all cleared), or it holds a
    ``google_sync`` membership (accounts that signed in before the table
    existed). A bare state row is NOT provenance: the explicit refresh
    endpoint writes one for whoever calls it, and a refresh that soft-failed
    or was denied never sets ``synced_at``."""
    if state_row is not None and (state_row.get("google_sign_in") or state_row.get("synced_at") is not None):
        return True
    from src.repositories import user_group_members_repo

    return any(
        row.get("source") == "google_sync" for row in user_group_members_repo().list_groups_with_meta_for_user(user_id)
    )


def _google_sync_names(user_id: str) -> set[str]:
    from src.repositories import user_group_members_repo

    return {
        row["name"]
        for row in user_group_members_repo().list_groups_with_meta_for_user(user_id)
        if row.get("source") == "google_sync"
    }


def resync_user(user_id: str, email: str, *, min_age_seconds: float, trigger: str, source: str = GOOGLE_SOURCE) -> str:
    """Resync ``user_id`` if its last attempt is older than ``min_age_seconds``.

    Returns the source's own apply outcome (``"applied"`` and the others its
    ``SourceSpec.apply`` returns), or ``"fresh"`` (someone attempted within
    the window — nothing called), the source's ``ineligible_outcome`` (the
    account may not take this source's groups), ``"inactive"``, or
    ``"unsupported"`` (DuckDB backend).

    ``trigger`` is ``"freshness"`` (background, from :func:`schedule_if_stale`)
    or ``"self_heal"`` (synchronous, on an access denial). Both require an
    active human account the source's ``eligible`` check accepts: syncing a
    password account whose email happens to exist in the directory would hand
    it that person's groups (Admin included, via the Google admin mapping).
    """
    from src.repositories import RequiresPostgresBackend, users_repo

    spec = _sources()[source]
    try:
        state_repo = spec.state()
    except RequiresPostgresBackend:
        return "unsupported"

    row = users_repo().get_by_id(user_id)
    if not row or row.get("active") is False or (row.get("kind") or "human") != "human":
        return "inactive"
    # A background task may have waited in the queue: fetch for the account's
    # CURRENT email, never the one captured at request time.
    email = row.get("email") or ""
    if not email:
        return "inactive"
    if not spec.eligible(user_id, state_repo.get(user_id)):
        if spec.name != GOOGLE_SOURCE:
            _record_ineligible(spec, state_repo, user_id)
        return spec.ineligible_outcome

    # Losing the claim means someone attempted within the window. The
    # self-heal still fetches when that attempt has not SUCCEEDED (still in
    # flight, or failed): its result is not in the membership table yet, so
    # skipping would deny a request whose grant is on its way. The in-process
    # 60 s cooldown in access.py bounds that to one call a minute.
    if not state_repo.claim(user_id, min_age_seconds) and (
        trigger != "self_heal" or _last_attempt_succeeded(state_repo.get(user_id))
    ):
        _defer_until_window_ends(user_id, state_repo, spec.name)
        return "fresh"

    return _fetch_and_apply(spec, user_id, email, trigger)


def _record_ineligible(spec: SourceSpec, state_repo: Any, user_id: str) -> None:
    try:
        state_repo.record(user_id, spec.ineligible_outcome, applied=False)
    except Exception:
        logger.warning("%s: could not record that user %s is not eligible", spec.label, user_id, exc_info=True)


def _fetch_and_apply(spec: SourceSpec, user_id: str, email: str, trigger: str) -> str:
    before = spec.synced_names(user_id)
    outcome = spec.apply(user_id, email)
    if outcome in spec.audited_outcomes:
        after = spec.synced_names(user_id)
        added, removed = sorted(after - before), sorted(before - after)
        if added or removed:
            from src.audit_helpers import log_safe

            log_safe(
                user_id=user_id,
                action="auth.refresh_groups",
                resource=f"user:{user_id}",
                params=spec.audit_params(trigger, added, removed, outcome),
                result="success",
                client_kind="system",
            )
        logger.info("%s resync (%s): user=%s added=%s removed=%s", spec.label, trigger, user_id, added, removed)
    else:
        logger.info("%s resync (%s): user=%s outcome=%s", spec.label, trigger, user_id, outcome)
    return outcome


def _last_attempt_succeeded(state_row: dict | None) -> bool:
    """Whether the latest attempt applied: ``synced_at`` is stamped by the
    same write as ``attempted_at`` on success, and lags it while an attempt is
    running or after one failed."""
    if not state_row or state_row.get("synced_at") is None or state_row.get("attempted_at") is None:
        return False
    return state_row["synced_at"] >= state_row["attempted_at"]


def _defer_until_window_ends(user_id: str, state_repo: Any, source: str = GOOGLE_SOURCE) -> None:
    """Another thread or replica attempted recently: move this process's next
    check to when that attempt goes stale, instead of a full interval later
    (which would let staleness drift toward twice the interval)."""
    try:
        row = state_repo.get(user_id)
        attempted = row.get("attempted_at") if row else None
        if attempted is None:
            return
        if attempted.tzinfo is None:
            attempted = attempted.replace(tzinfo=UTC)
        age = (datetime.now(UTC) - attempted).total_seconds()
        remaining = max(0.0, RESYNC_INTERVAL_SECONDS - age)
        next_due = _process_state(source)[0]
        with _lock:
            next_due[user_id] = time.monotonic() + remaining
    except Exception:
        logger.debug("could not read google group sync state for user %s", user_id, exc_info=True)


def fetch_clock() -> datetime | None:
    """When a group fetch is starting, on the database clock every replica
    shares — or ``None`` on the DuckDB backend, which has no ordering.

    Raises when the clock cannot be read on Postgres: the caller must then
    skip the write (fail soft), never fall back to an unordered one, or an
    older snapshot could overwrite a newer one.
    """
    from src.repositories import RequiresPostgresBackend, google_group_sync_state_repo

    try:
        repo = google_group_sync_state_repo()
    except RequiresPostgresBackend:
        return None
    return repo.db_now()


def write_snapshot(user_id: str, group_ids: list[str], fetch_started_at: datetime | None) -> bool:
    """Replace ``user_id``'s ``google_sync`` memberships with ``group_ids``.

    On Postgres the write is refused (returns ``False``) when a snapshot whose
    fetch started later is already applied — last fetch wins, whichever of the
    four callers wrote it. ``fetch_started_at is None`` only on DuckDB, where
    it is the plain replace it always was. Refused as well once an admin has
    turned the managed source off, so a fetch in flight at that moment cannot
    write memberships back after the purge.
    """
    from app.auth.group_sources import google_config

    cfg = google_config.load()
    if cfg.managed and not cfg.enabled:
        return False
    if fetch_started_at is None:
        from src.repositories import user_group_members_repo

        user_group_members_repo().replace_google_sync_groups(user_id, group_ids, added_by="system:google-sync")
        return True
    from src.repositories import google_group_sync_state_repo

    return google_group_sync_state_repo().apply_snapshot(
        user_id, group_ids, fetch_started_at, added_by="system:google-sync"
    )


def record_attempt(
    user_id: str, outcome: str, *, applied: bool, google_sign_in: bool = False, touch_clock: bool = True
) -> None:
    """Stamp the sync clock after an ``apply_user_groups`` call. Best-effort:
    a no-op on DuckDB, never raises."""
    try:
        from src.repositories import RequiresPostgresBackend, google_group_sync_state_repo

        try:
            repo = google_group_sync_state_repo()
        except RequiresPostgresBackend:
            return
        if touch_clock:
            repo.record(user_id, outcome, applied=applied, google_sign_in=google_sign_in)
        elif google_sign_in:
            repo.mark_google_sign_in(user_id)
    except Exception:
        logger.warning("could not record google group sync for user %s", user_id, exc_info=True)


def _google_apply(user_id: str, email: str) -> str:
    from app.auth.group_sync import apply_user_groups

    result = apply_user_groups(user_id, email, None, clear_on_denied=True)
    if result.user_gone:
        return "user_gone"
    if result.applied:
        _hand_over_google_profile(email)
        return "applied"
    if result.superseded:
        return "superseded"
    if result.denied:
        return "denied"
    return "soft_failed"


def _hand_over_google_profile(email: str) -> None:
    from app.auth.directory_sync import person
    from app.auth.group_sources import google_people
    from src.directory.sync import people_wanted

    if people_wanted("google"):
        person.hand_over("google", partial(google_people.read_for_group_sync, email))


def _google_state() -> Any:
    from src.repositories import google_group_sync_state_repo

    return google_group_sync_state_repo()


def _google_spec() -> SourceSpec:
    return SourceSpec(
        name=GOOGLE_SOURCE,
        label="google-group",
        configured=google_sync_configured,
        state=_google_state,
        eligible=_is_google_user,
        ineligible_outcome="not_google",
        apply=_google_apply,
        synced_names=_google_sync_names,
        audited_outcomes=frozenset({"applied", "denied", "user_gone"}),
        audit_params=lambda trigger, added, removed, outcome: {
            "trigger": trigger,
            "added": added,
            "removed": removed,
            "denied": outcome == "denied",
        },
    )


def account_syncs_from_google(user_id: str) -> bool:
    from src.repositories import RequiresPostgresBackend, google_group_sync_state_repo

    try:
        state = google_group_sync_state_repo().get(user_id)
    except RequiresPostgresBackend:
        return True
    return _is_google_user(user_id, state)


def has_verified_sign_in(user_id: str) -> bool:
    from src.repositories import RequiresPostgresBackend, google_group_sync_state_repo, user_external_identities_repo

    try:
        if _is_google_user(user_id, google_group_sync_state_repo().get(user_id)):
            return True
        return user_external_identities_repo().get_by_user_id(user_id) is not None
    except RequiresPostgresBackend:
        return False


def _reset_for_tests() -> None:
    with _lock:
        _next_due.clear()
        _inflight.clear()
        _extra_sources.clear()
        _extra_state.clear()
        executors = list(_executors.values())
        _executors.clear()
    for executor in executors:
        executor.shutdown(wait=False)
