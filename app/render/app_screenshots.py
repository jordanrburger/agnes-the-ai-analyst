from __future__ import annotations

import hashlib
import heapq
import logging
import threading
import time
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

from app.render import app_screenshot_grants as grants
from app.render import browser_turn, runner_client
from app.render.policy import RenderRefused, plan_for_app
from app.render.settings import DEFAULT_WAIT_MS, GRANT_SLACK_S, preview_settings, settings
from src.repositories.data_app_screenshots_pg import CAPTURE_BUDGET, WAKE_TRIGGER

logger = logging.getLogger(__name__)

DEPLOYED = "deployed"
BACKFILL = "backfill"
MAX_ATTEMPTS = CAPTURE_BUDGET
RETRY_DELAYS_S = (30, 120)
RUNNER_SLACK_S = 30
LEASE_SLACK_S = 60
RUNNER_BACKOFF_S = 60
NOT_READY_DELAY_S = 20
DEADLINE_S = 900
SWEEP_LIMIT = 200
RECHECK_MIN_S = 15
SCREENSHOTS_ROOT = "data-app-screenshots/"
RECONCILE_GRACE_S = 3600
RECONCILE_PAGE = 200
RECONCILE_CURSOR_KEY = "app-screenshots:reconcile-cursor"
RECONCILE_CURSOR_TTL_S = 7 * 24 * 3600
AUDIT_ACTION = "data_app.screenshot"
NOT_READY_STATES = frozenset({"created", "deploying", "starting", "reloading"})
_NOT_OPENED = frozenset(
    {
        "preview_busy",
        "bad_runner_token",
        "render_image_unknown",
        "bad_preview_cookies",
        "bad_preview_marker",
    }
)

_drain_lock = threading.Lock()
_again = threading.Event()
_runner_down_until = 0.0
_timer_lock = threading.Lock()
_timer: threading.Timer | None = None


def _repo() -> Any:
    from src.repositories import data_app_screenshots_repo

    return data_app_screenshots_repo()


def _apps() -> Any:
    from src.repositories import data_apps_repo

    return data_apps_repo()


def _on_pg() -> bool:
    from src.repositories import use_pg

    return use_pg()


def screenshot_key(app_id: str, deployment_id: str, lease_token: str) -> str:
    return f"{SCREENSHOTS_ROOT}{app_id}/{deployment_id}-{lease_token}.jpg"


def screenshot_prefix(app_id: str) -> str:
    return f"{SCREENSHOTS_ROOT}{app_id}/"


def _store() -> Any:
    from src.artifacts.store import ArtifactsStoreUnavailable, artifacts_object_store

    try:
        return artifacts_object_store()
    except ArtifactsStoreUnavailable:
        raise
    except Exception as exc:
        raise ArtifactsStoreUnavailable(f"artifacts object store could not be built: {type(exc).__name__}") from exc


def _legacy_store() -> Any | None:
    from src.data_apps.files_store import FilesStoreUnavailable, files_object_store

    try:
        return files_object_store()
    except FilesStoreUnavailable:
        return None


def _store_blocked(*, probe: bool = False) -> str | None:
    from src.artifacts.store import ArtifactsStoreUnavailable

    try:
        store = _store()
    except ArtifactsStoreUnavailable as exc:
        return "object_store_not_configured" if "is not configured" in str(exc) else "object_store_invalid"
    if probe:
        try:
            next(iter(store.list_keys(SCREENSHOTS_ROOT)), None)
        except Exception:  # noqa: BLE001
            logger.warning("app screenshots: the artifacts object store did not answer", exc_info=True)
            return "object_store_unreachable"
    return None


def kick() -> None:
    _again.set()
    if _drain_lock.acquire(blocking=False):
        threading.Thread(target=_drain_then_release, name="app-screenshot", daemon=True).start()


def _kick_at(delay_s: float) -> None:
    global _timer
    with _timer_lock:
        if _timer is not None:
            _timer.cancel()
        _timer = threading.Timer(delay_s, kick)
        _timer.daemon = True
        _timer.start()


def _schedule_next() -> None:
    if not _on_pg() or not grants.screenshots_enabled():
        return
    due = _repo().next_due_s()
    if due is not None:
        _kick_at(max(due, RECHECK_MIN_S) + 1)


def has_due_work() -> bool:
    return _on_pg() and grants.screenshots_enabled() and not _runner_down() and _repo().has_due()


def _previews_waiting() -> bool:
    from app.render import previews

    try:
        return previews.has_due_work()
    except Exception:  # noqa: BLE001
        logger.warning("app screenshots: could not read the artifact preview queue", exc_info=True)
        return False


def _hand_over() -> bool:
    from app.render import previews

    if not _previews_waiting():
        return False
    browser_turn.hand_over(browser_turn.APP_SCREENSHOTS, browser_turn.ARTIFACT_PREVIEWS)
    previews.kick()
    return True


def _drain_then_release() -> None:
    from app.render import previews

    while True:
        progressed = 0
        failed = False
        try:
            while _again.is_set():
                _again.clear()
                progressed += drain()
            _schedule_next()
        except Exception:  # noqa: BLE001
            failed = True
            logger.warning("app screenshots: the worker stopped on an error", exc_info=True)
        finally:
            released = browser_turn.take_back(browser_turn.ARTIFACT_PREVIEWS)
            if (progressed or failed or released) and _previews_waiting():
                previews.kick()
            _drain_lock.release()
        if not _again.is_set() or not _drain_lock.acquire(blocking=False):
            break


def _runner_down() -> bool:
    return time.monotonic() < _runner_down_until


def _mark_runner_down() -> None:
    global _runner_down_until
    _runner_down_until = time.monotonic() + RUNNER_BACKOFF_S


def _lease_s() -> int:
    return preview_settings().timeout_seconds + RUNNER_SLACK_S + LEASE_SLACK_S


def drain() -> int:
    processed = 0
    if not _on_pg():
        return processed
    if grants.screenshots_enabled():
        _audit_closed(_repo().fail_overdue())
    while grants.screenshots_enabled() and not _runner_down() and browser_turn.may_claim(browser_turn.APP_SCREENSHOTS):
        row = _repo().claim(lease_s=_lease_s(), max_attempts=MAX_ATTEMPTS)
        if row is None:
            return processed
        yielded = False
        try:
            process(row)
        finally:
            yielded = _hand_over()
        processed += 1
        if yielded:
            return processed
    return processed


def _picture_code(app_id: str, deployment_id: str, *, wake: bool = False) -> str | None:
    from src.repositories import data_app_deployments_repo

    deployment = data_app_deployments_repo().get(app_id, deployment_id)
    if (
        deployment is None
        or deployment.get("state") != "succeeded"
        or deployment.get("mode") != "prod"
        or (not wake and deployment.get("trigger") == WAKE_TRIGGER)
    ):
        return None
    return str(deployment.get("sha") or "")


def _enqueue(app_id: str, deployment_id: str, reason: str) -> bool:
    code = _picture_code(app_id, deployment_id, wake=reason == BACKFILL)
    if code is None:
        return False
    repo = _repo()
    with repo.engine.begin() as conn:
        added, superseded = repo.enqueue_in(
            conn, app_id, deployment_id, reason, deployed_sha=code, deadline_s=DEADLINE_S
        )
    _audit_closed(superseded)
    return bool(added)


def enqueue_deployment(app_id: str, deployment_id: str) -> bool:
    try:
        if not _on_pg() or not grants.screenshots_enabled() or _store_blocked() == "object_store_not_configured":
            return False
        if grants.ineligible_reason(_apps().get(app_id)) is not None:
            return False
        added = _enqueue(app_id, deployment_id, DEPLOYED)
    except Exception:  # noqa: BLE001
        logger.warning("app screenshots: could not queue a picture for app %s", app_id, exc_info=True)
        return False
    if added:
        kick()
    return added


def on_deployment_finished(finished: Mapping[str, Any] | None) -> bool:
    if not finished or finished.get("state") != "succeeded":
        return False
    if finished.get("mode") != "prod" or finished.get("trigger") == WAKE_TRIGGER:
        return False
    return enqueue_deployment(str(finished["app_id"]), str(finished["id"]))


def _audit(row: Mapping[str, Any], outcome: str, slug: str | None) -> None:
    from src.audit_helpers import log_safe

    log_safe(
        user_id=None,
        action=AUDIT_ACTION,
        resource=f"data_app:{slug or row['app_id']}",
        params={"app_id": str(row["app_id"]), "deployment_id": str(row["deployment_id"]), "outcome": outcome},
    )


def _slug_of(app_id: str) -> str | None:
    try:
        app = _apps().get(app_id)
    except Exception:  # noqa: BLE001
        return None
    return str(app["slug"]) if app else None


def _audit_closed(rows: Iterable[Mapping[str, Any]]) -> None:
    for row in rows:
        _audit(row, str(row["outcome"]), _slug_of(str(row["app_id"])))


def _log(row: Mapping[str, Any], *, outcome: str, render_s: float | None = None, **extra: Any) -> None:
    logger.info(
        "app screenshot",
        extra={
            "event": "app_screenshot",
            "app_id": row.get("app_id"),
            "deployment_id": row.get("deployment_id"),
            "reason": row.get("reason"),
            "attempt": row.get("opened_attempt", row.get("attempts")),
            "render_s": render_s,
            "outcome": outcome,
            **extra,
        },
    )


def _finish(row: Mapping[str, Any], *, status: str, outcome: str, slug: str | None) -> str:
    closed = _repo().close(
        str(row["app_id"]),
        str(row["deployment_id"]),
        str(row["lease_token"]),
        status=status,
        outcome=outcome,
    )
    _log(row, outcome=outcome)
    if closed:
        _audit(row, outcome, slug)
    return outcome


def _retry(row: Mapping[str, Any], problem: str, render_s: float | None, slug: str | None) -> str:
    attempts = int(row.get("attempts") or 0) + 1
    delay = RETRY_DELAYS_S[min(attempts, len(RETRY_DELAYS_S)) - 1]
    status = _repo().retry(
        str(row["app_id"]),
        str(row["deployment_id"]),
        str(row["lease_token"]),
        outcome=problem,
        delay_s=delay,
        max_attempts=MAX_ATTEMPTS,
    )
    if status == "failed":
        _log(row, outcome=f"failed_{problem}", render_s=render_s)
        _audit(row, f"failed_{problem}", slug)
        return "failed"
    _log(row, outcome=f"retry_{problem}", render_s=render_s)
    return "retry"


def _release(row: Mapping[str, Any], outcome: str, delay_s: int, *, refund: bool = False) -> str:
    _repo().release(
        str(row["app_id"]), str(row["deployment_id"]), str(row["lease_token"]), delay_s=delay_s, refund=refund
    )
    _log(row, outcome=outcome)
    return "released"


def _spec(grant: grants.AppShotGrant) -> dict[str, Any]:
    cfg = preview_settings()
    browser = settings()
    plan = plan_for_app(grant.url)
    return {
        "url": grant.url,
        "allow_hosts": list(plan.allow_hosts),
        "allow_ports": list(plan.allow_ports) if plan.allow_ports is not None else None,
        "block_private": plan.block_private,
        "timeout_s": cfg.timeout_seconds,
        "wait_ms": DEFAULT_WAIT_MS,
        "recycle_after_renders": cfg.recycle_after_renders,
        "recycle_after_minutes": cfg.recycle_after_minutes,
        "cookies": [grant.cookie],
        "ready_marker": True,
        "limits": {
            "memory_mb": browser.browser_memory_mb,
            "cpus": browser.browser_cpus,
            "pids": browser.browser_pids,
            "tmp_mb": browser.browser_tmp_mb,
        },
    }


def document_succeeded(result: Mapping[str, Any]) -> bool:
    items = result.get("results")
    item = items[0] if isinstance(items, list) and items and isinstance(items[0], Mapping) else None
    status = item.get("http_status") if item is not None else None
    return isinstance(status, int) and not isinstance(status, bool) and 200 <= status < 300


def app_request_failed(result: Mapping[str, Any], host: str) -> bool:
    from urllib.parse import urlsplit

    items = result.get("results")
    item = items[0] if isinstance(items, list) and items and isinstance(items[0], Mapping) else None
    if item is None or item.get("ready_marker") == "seen":
        return False
    flagged = item.get("own_host_server_error")
    if isinstance(flagged, bool):
        return flagged
    failed = item.get("failed_requests")
    for entry in failed if isinstance(failed, list) else []:
        status = entry.get("status") if isinstance(entry, Mapping) else None
        if not isinstance(status, int) or isinstance(status, bool) or status < 500:
            continue
        try:
            entry_host = (urlsplit(str(entry.get("url") or "")).hostname or "").rstrip(".").lower()
        except ValueError:
            continue
        if entry_host == host:
            return True
    return False


def runner_carried_cookie(result: Mapping[str, Any]) -> bool:
    accepted = result.get("accepted")
    if not isinstance(accepted, Mapping):
        return False
    count = accepted.get("cookies")
    return isinstance(count, int) and not isinstance(count, bool) and count >= 1


def process(row: dict[str, Any]) -> str:
    app_id, deployment_id = str(row["app_id"]), str(row["deployment_id"])
    app = _apps().get(app_id)
    slug = str(app["slug"]) if app else None
    if not grants.screenshots_enabled():
        return _finish(row, status="cancelled", outcome="cancelled_disabled", slug=slug)
    skip = grants.ineligible_reason(app)
    if skip is not None:
        return _finish(row, status="cancelled", outcome=skip, slug=slug)
    current = _repo().current_deployment(app_id)
    if current != deployment_id:
        outcome = _finish(row, status="superseded", outcome="superseded", slug=slug)
        if current:
            enqueue_deployment(app_id, current)
        return outcome
    state = str(app.get("state") or "") if app else ""
    if state in NOT_READY_STATES:
        return _release(row, "waiting_not_running", NOT_READY_DELAY_S)
    if state != "running":
        return _finish(row, status="cancelled", outcome="skipped_not_running", slug=slug)
    blocked = _store_blocked(probe=True)
    if blocked == "object_store_not_configured":
        return _finish(row, status="cancelled", outcome="skipped_no_store", slug=slug)
    if blocked is not None:
        return _release(row, "waiting_store_" + blocked[:32], RUNNER_BACKOFF_S)
    cfg = preview_settings()
    try:
        grant = grants.mint_app_screenshot(
            row=app,
            deployment_id=deployment_id,
            lease_token=str(row["lease_token"]),
            ttl_s=cfg.timeout_seconds + GRANT_SLACK_S,
        )
    except grants.AppShotRefused as exc:
        status = "cancelled" if exc.code != grants.REFUSED else "failed"
        return _finish(row, status=status, outcome=exc.code, slug=slug)
    except Exception:  # noqa: BLE001
        logger.warning("app screenshots: could not mint a grant for %s", app_id, exc_info=True)
        return _release(row, "waiting_grant_unavailable", RUNNER_BACKOFF_S)
    try:
        return _capture(row, grant, slug)
    finally:
        grants.revoke_app_screenshot(grant.token)


def _capture(row: dict[str, Any], grant: grants.AppShotGrant, slug: str | None) -> str:
    from app.render.previews import _screenshot

    try:
        spec = _spec(grant)
    except RenderRefused as exc:
        return _finish(row, status="cancelled", outcome=str(exc.code)[:48], slug=slug)
    app_id, deployment_id, lease = str(row["app_id"]), str(row["deployment_id"]), str(row["lease_token"])
    if not _repo().open_attempt(app_id, deployment_id, lease, max_attempts=MAX_ATTEMPTS):
        if _repo().close(app_id, deployment_id, lease, status="failed", outcome="budget_spent"):
            _log(row, outcome="budget_spent")
            _audit(row, "budget_spent", slug)
            return "budget_spent"
        _log(row, outcome="discarded_lease_lost")
        return "discarded_lease_lost"
    row["opened_attempt"] = int(row.get("attempts") or 0) + 1
    started = time.monotonic()
    try:
        result = runner_client.preview_shot(spec, timeout=spec["timeout_s"] + RUNNER_SLACK_S)
    except runner_client.RenderRunnerError as exc:
        code = str(exc.code)
        if code in _NOT_OPENED or (code == "runner_unavailable" and not exc.sent):
            _mark_runner_down()
            return _release(row, "waiting_" + code[:48], RUNNER_BACKOFF_S, refund=True)
        if code == "runner_unavailable":
            _mark_runner_down()
            return _retry(row, "runner_lost", round(time.monotonic() - started, 1), slug)
        return _retry(row, code[:48], round(time.monotonic() - started, 1), slug)
    render_s = round(time.monotonic() - started, 1)
    result = result if isinstance(result, dict) else {}
    if not runner_carried_cookie(result):
        _mark_runner_down()
        return _release(row, "waiting_runner_upgrade", RUNNER_BACKOFF_S, refund=True)
    png, problem = _screenshot(result, auth_errors=False)
    if problem is None and not document_succeeded(result):
        problem = "http_status"
    if problem is None and app_request_failed(result, grant.host):
        problem = "app_request_failed"
    if problem is not None or png is None:
        return _retry(row, problem or "no_screenshot", render_s, slug)
    return _store_picture(row, png, render_s, grant.authority, slug)


def _store_picture(
    row: dict[str, Any], png: bytes, render_s: float, authority: dict[str, Any], slug: str | None
) -> str:
    from src.artifacts import covers

    app_id, deployment_id, lease = str(row["app_id"]), str(row["deployment_id"]), str(row["lease_token"])
    try:
        normalized = covers.normalize_screenshot(png)
    except Exception:  # noqa: BLE001
        return _retry(row, "undecodable", render_s, slug)
    key = screenshot_key(app_id, deployment_id, lease)
    try:
        store = _store()
        store.put_bytes(key, normalized.data, hashlib.md5(normalized.data, usedforsecurity=False).hexdigest())
    except Exception:  # noqa: BLE001
        logger.warning("app screenshots: could not store the picture of %s", app_id, exc_info=True)
        return _retry(row, "storage_failed", render_s, slug)
    try:
        outcome, replaced = _commit(row, key, normalized.sha256, authority)
    except Exception:  # noqa: BLE001
        logger.warning("app screenshots: could not record the picture of %s", app_id, exc_info=True)
        _discard_picture(store, key)
        return _retry(row, "record_failed", render_s, slug)
    if outcome != "rendered":
        _discard_picture(store, key)
        closed = outcome != "discarded_lease_lost" and _repo().close(
            app_id, deployment_id, lease, status="cancelled", outcome=outcome
        )
        _log(row, outcome=outcome, render_s=render_s)
        if closed:
            _audit(row, outcome, slug)
        return outcome
    for old in replaced:
        _discard_picture(store, old)
    _log(row, outcome=outcome, render_s=render_s, bytes=len(normalized.data))
    _audit(row, outcome, slug)
    return outcome


def _commit(row: Mapping[str, Any], key: str, sha256: str, authority: dict[str, Any]) -> tuple[str, list[str]]:
    import sqlalchemy as sa

    from src.repositories.data_app_screenshots_pg import CURRENT_DEPLOYMENT_SQL

    app_id, deployment_id, lease = str(row["app_id"]), str(row["deployment_id"]), str(row["lease_token"])
    repo = _repo()
    with repo.engine.begin() as conn:
        if not repo.lock_lease_in(conn, app_id, deployment_id, lease):
            return "discarded_lease_lost", []
        app = _apps().get(app_id)
        if not grants.screenshots_enabled():
            return "discarded_disabled", []
        if grants.ineligible_reason(app) is not None:
            return "discarded_ineligible", []
        current = conn.execute(sa.text(CURRENT_DEPLOYMENT_SQL), {"a": app_id}).scalar()
        if str(current or "") != deployment_id:
            return "discarded_superseded", []
        if grants.authority_of(app, deployment_id) != authority:
            return "discarded_changed", []
        replaced = repo.complete_in(
            conn, app_id, deployment_id, lease, cover_key=key, cover_sha256=sha256, authority=authority
        )
    return "rendered", replaced


def _discard_picture(store: Any, key: str) -> None:
    _discard(store, key)
    try:
        legacy = _legacy_store()
    except Exception:  # noqa: BLE001
        logger.warning("app screenshots: the data-app files store is unavailable", exc_info=True)
        return
    if legacy is not None and legacy is not store:
        _discard(legacy, key)


def _discard(store: Any, key: str) -> bool:
    try:
        store.delete_object(key)
    except Exception:  # noqa: BLE001
        logger.warning("app screenshots: could not delete the picture %s; the render sweep collects it", key)
        return False
    return True


def _reconcile_cursor() -> str:
    from app.coordination.factory import coordination

    try:
        return coordination().kv_get(RECONCILE_CURSOR_KEY) or ""
    except Exception:  # noqa: BLE001
        return ""


def _save_reconcile_cursor(cursor: str) -> None:
    from app.coordination.factory import coordination

    try:
        coordination().kv_set(RECONCILE_CURSOR_KEY, cursor, ttl_s=RECONCILE_CURSOR_TTL_S)
    except Exception:  # noqa: BLE001
        logger.warning("app screenshots: could not save where the picture sweep stopped", exc_info=True)


def _app_of(key: str) -> str:
    return key[len(SCREENSHOTS_ROOT) :].split("/", 1)[0]


def _delete_if_unreferenced(store: Any, key: str) -> bool:
    repo = _repo()
    with repo.engine.begin() as conn:
        if not repo.lock_unreferenced_in(conn, _app_of(key), key):
            return False
        return _discard(store, key)


def reconcile_blobs() -> int:
    cursor = _reconcile_cursor()
    try:
        store = _store()
        page = heapq.nsmallest(RECONCILE_PAGE, (key for key in store.list_keys(SCREENSHOTS_ROOT) if key > cursor))
        live = _repo().referenced_keys(page)
    except Exception:  # noqa: BLE001
        logger.warning("app screenshots: could not list the stored pictures", exc_info=True)
        return 0
    _save_reconcile_cursor(page[-1] if len(page) == RECONCILE_PAGE else "")
    now = datetime.now(UTC)
    deleted = 0
    for key in page:
        if key in live or not _app_of(key):
            continue
        try:
            modified = store.last_modified(key)
        except Exception:  # noqa: BLE001
            continue
        if modified is None or (now - modified).total_seconds() < RECONCILE_GRACE_S:
            continue
        try:
            if _delete_if_unreferenced(store, key):
                deleted += 1
        except Exception:  # noqa: BLE001
            logger.warning("app screenshots: could not check the picture %s", key, exc_info=True)
    return deleted


def sweep() -> dict[str, Any]:
    if not _on_pg():
        return {"skipped": "duckdb"}
    repo = _repo()
    if not grants.screenshots_enabled():
        cancelled = repo.cancel_pending("cancelled_disabled")
        _audit_closed(cancelled)
        blobs = reconcile_blobs() if _store_blocked() is None else 0
        return {"cancelled": len(cancelled), "blobs_deleted": blobs}
    exhausted = repo.fail_exhausted(max_attempts=MAX_ATTEMPTS)
    _audit_closed(exhausted)
    overdue = repo.fail_overdue()
    _audit_closed(overdue)
    failed = len(exhausted) + len(overdue)
    if _store_blocked() is not None:
        return {"failed": failed, "skipped": "store_unavailable"}
    budget = max(0, preview_settings().backfill_per_hour - repo.backfill_queued_since(3600))
    added = 0
    if budget:
        for candidate in repo.backfill_candidates(limit=min(budget, SWEEP_LIMIT)):
            app_id = str(candidate["app_id"])
            if grants.ineligible_reason(_apps().get(app_id)) is not None:
                continue
            if _enqueue(app_id, str(candidate["deployment_id"]), BACKFILL):
                added += 1
    global _runner_down_until
    _runner_down_until = 0.0
    kick()
    blobs = reconcile_blobs()
    return {"failed": failed, "queued_backfill": added, "blobs_deleted": blobs}


def servable(app: Mapping[str, Any], picture: Mapping[str, Any] | None, *, author_cover: bool) -> bool:
    if picture is None or not picture.get("cover_key") or not picture.get("cover_sha256"):
        return False
    if grants.ineligible_reason(app, author_cover=author_cover) is not None:
        return False
    authority = picture.get("authority")
    deployed_sha = str(app.get("deployed_sha") or "")
    if not isinstance(authority, Mapping) or authority.get("deployed_sha") != deployed_sha:
        return False
    return grants.identity_matches(authority, app)


def pictures_for(apps: list[Mapping[str, Any]], author_covers: set[str]) -> dict[str, dict[str, Any]]:
    from src.repositories import RequiresPostgresBackend

    ids = [str(a["id"]) for a in apps if str(a["id"]) not in author_covers]
    if not ids or not _on_pg():
        return {}
    try:
        if not grants.screenshots_enabled():
            return {}
        stored = _repo().pictures(ids)
    except RequiresPostgresBackend:
        return {}
    except Exception:  # noqa: BLE001
        logger.warning("app screenshots: could not read the stored pictures", exc_info=True)
        return {}
    return {
        str(a["id"]): stored[str(a["id"])]
        for a in apps
        if str(a["id"]) in stored and servable(a, stored[str(a["id"])], author_cover=False)
    }


def picture_url(slug: str, picture: Mapping[str, Any]) -> str:
    return f"/api/data-apps/{slug}/screenshot?h={str(picture['cover_sha256'])[:16]}"


def _get_bytes(store: Any, key: str) -> bytes | None:
    try:
        return store.get_bytes(key)
    except KeyError:
        return None


def read_picture(key: str) -> bytes | None:
    try:
        data = _get_bytes(_store(), key)
    except Exception:  # noqa: BLE001
        logger.warning("app screenshots: the artifacts object store could not read %s", key, exc_info=True)
        data = None
    if data is not None:
        return data
    try:
        legacy = _legacy_store()
        return _get_bytes(legacy, key) if legacy is not None else None
    except Exception:  # noqa: BLE001
        logger.warning("app screenshots: the data-app files store could not read %s", key, exc_info=True)
        return None


def purge_app(app_id: str) -> int:
    purged = 0
    stores: list[Any] = []
    try:
        stores.append(_store())
    except Exception:  # noqa: BLE001
        logger.warning("app screenshots: the artifacts object store is unavailable for app %s", app_id, exc_info=True)
    legacy = _legacy_store()
    if legacy is not None:
        stores.append(legacy)
    for store in stores:
        try:
            keys = list(store.list_keys(screenshot_prefix(app_id)))
        except Exception:  # noqa: BLE001
            logger.warning("app screenshots: could not list the pictures of app %s", app_id, exc_info=True)
            continue
        for key in keys:
            _discard(store, key)
        purged += len(keys)
    return purged
