from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import threading
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from app.render import browser_turn, grants, runner_client
from app.render.policy import RenderRefused, plan_for_reader
from app.render.settings import DEFAULT_WAIT_MS, GRANT_SLACK_S, preview_settings, previews_enabled, settings

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
RETRY_DELAYS_S = (30, 120)
RUNNER_SLACK_S = 30
LEASE_SLACK_S = 60
RUNNER_BACKOFF_S = 60
RECENT_VERSION_S = 3600
SWEEP_LIMIT = 500
_MAX_PNG_BYTES = 12 * 1024 * 1024
_UNAVAILABLE = frozenset({"runner_unavailable", "preview_busy", "bad_runner_token", "render_image_unknown"})
_AUTH_STATUSES = frozenset({401, 403})
_SCHEDULED_RECYCLES = frozenset({"age", "renders", "config"})

_drain_lock = threading.Lock()
_again = threading.Event()
_runner_down_until = 0.0


def _repo() -> Any:
    from src.repositories import artifact_previews_repo

    return artifact_previews_repo()


def _available() -> bool:
    from src.artifacts.previews import available

    return available() and previews_enabled()


def kick() -> None:
    _again.set()
    if _drain_lock.acquire(blocking=False):
        threading.Thread(target=_drain_then_release, name="artifact-preview", daemon=True).start()


def _drain_then_release() -> None:
    from app.render import app_screenshots

    while True:
        progressed = 0
        failed = False
        try:
            while _again.is_set():
                _again.clear()
                progressed += drain()
        except Exception:  # noqa: BLE001
            failed = True
            logger.warning("artifact previews: the worker stopped on an error", exc_info=True)
        finally:
            released = browser_turn.take_back(browser_turn.APP_SCREENSHOTS)
            if (progressed or failed or released) and _app_screenshots_waiting():
                app_screenshots.kick()
            _drain_lock.release()
        if not _again.is_set() or not _drain_lock.acquire(blocking=False):
            break


def has_due_work() -> bool:
    return _available() and not _runner_down() and _repo().has_due(max_attempts=MAX_ATTEMPTS)


def _app_screenshots_waiting() -> bool:
    from app.render import app_screenshots

    try:
        return app_screenshots.has_due_work()
    except Exception:  # noqa: BLE001
        logger.warning("artifact previews: could not read the app screenshot queue", exc_info=True)
        return False


def _hand_over() -> bool:
    from app.render import app_screenshots

    if not _app_screenshots_waiting():
        return False
    browser_turn.hand_over(browser_turn.ARTIFACT_PREVIEWS, browser_turn.APP_SCREENSHOTS)
    app_screenshots.kick()
    return True


def _runner_down() -> bool:
    return time.monotonic() < _runner_down_until


def _mark_runner_down() -> None:
    global _runner_down_until
    _runner_down_until = time.monotonic() + RUNNER_BACKOFF_S


def drain() -> int:
    processed = 0
    while _available() and not _runner_down() and browser_turn.may_claim(browser_turn.ARTIFACT_PREVIEWS):
        cfg = preview_settings()
        row = _repo().claim(lease_s=cfg.timeout_seconds + RUNNER_SLACK_S + LEASE_SLACK_S, max_attempts=MAX_ATTEMPTS)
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


def _age_s(stamp: Any) -> float | None:
    if not stamp:
        return None
    try:
        return round((datetime.now(UTC) - datetime.fromisoformat(str(stamp))).total_seconds(), 1)
    except ValueError:
        return None


def _skip_reason(artifact: dict | None, number: int) -> str | None:
    from src.artifacts.secrets import password_active
    from src.repositories import artifacts_repo

    if artifact is None:
        return "skipped_missing"
    if artifact.get("status") == "trashed":
        return "skipped_trashed"
    if artifact.get("head_version") != number:
        return "skipped_not_head"
    if artifact.get("cover_key"):
        return "skipped_author_cover"
    if (artifact.get("data_mode") or "none") not in ("none", "shared"):
        return "skipped_viewer_data"
    if password_active(artifact):
        return "skipped_password"
    version = artifacts_repo().get_version(str(artifact["id"]), number)
    if version is None or version.get("state") != "live":
        return "skipped_missing"
    if version.get("cover_key"):
        return "skipped_version_cover"
    if _has_fetches(version):
        return "skipped_mcp_data"
    return None


def _has_fetches(version: dict) -> bool:
    from src.artifacts import certified_entries
    from src.artifacts.service import service

    try:
        manifest = service()._inherited_queries(version)
        return manifest is not None and (bool(manifest.fetches) or certified_entries.manifest_reads_inputs(manifest))
    except Exception:  # noqa: BLE001
        return True


def _reader_origin() -> tuple[str, str]:
    from app.instance_config import artifacts_config, artifacts_origin

    config = artifacts_config()
    host = str(config.get("host") or "").strip().lower().rstrip(".")
    if not config.get("enabled") or not host:
        raise RenderRefused(409, "render_reader_unavailable")
    return host, artifacts_origin(host)


def capture_authority(artifact: dict, number: int) -> tuple[dict[str, Any], str | None]:
    from src.artifacts.live_data import live_data_service
    from src.artifacts.previews import authority_of, table_policies, time_bound_tables
    from src.artifacts.service import service
    from src.repositories import artifacts_repo

    authority = authority_of(artifact)
    version = artifacts_repo().get_version(str(artifact["id"]), number) or {}
    authority["queries_hash"] = version.get("queries_hash")
    authority["data_tables"] = {}
    if authority["data_mode"] != "shared":
        return authority, None
    manifest = service()._inherited_queries(version)
    if manifest is None:
        return authority, None
    tables = live_data_service().manifest_tables(manifest)
    policies = table_policies(tables) if tables is not None else None
    if policies is None or time_bound_tables(policies):
        return authority, "skipped_time_bound_data"
    authority["data_tables"] = policies
    return authority, None


def _spec(artifact: dict, number: int, lease_token: str, authority: dict[str, Any]) -> dict[str, Any]:
    from src.artifacts.previews import AUTHORITY_FIELDS

    from src.repositories import artifacts_repo

    cfg = preview_settings()
    browser = settings()
    host, origin = _reader_origin()
    plan = plan_for_reader(origin)
    version = artifacts_repo().get_version(str(artifact["id"]), number) or {}
    token = grants.mint_preview(
        artifact_id=str(artifact["id"]),
        share_id=str(artifact["share_id"]),
        number=number,
        html_sha256=str(version.get("html_sha256") or ""),
        lease_token=lease_token,
        authority={field: authority[field] for field in AUTHORITY_FIELDS},
        host=host,
        ttl_s=cfg.timeout_seconds + GRANT_SLACK_S,
    )
    share = quote(str(artifact["share_id"]), safe="")
    return {
        "url": f"{origin}/p/{share}/v/{number}/embed?{grants.GRANT_PARAM}={token}",
        "allow_hosts": list(plan.allow_hosts),
        "allow_ports": list(plan.allow_ports) if plan.allow_ports is not None else None,
        "block_private": plan.block_private,
        "timeout_s": cfg.timeout_seconds,
        "wait_ms": DEFAULT_WAIT_MS,
        "recycle_after_renders": cfg.recycle_after_renders,
        "recycle_after_minutes": cfg.recycle_after_minutes,
        "limits": {
            "memory_mb": browser.browser_memory_mb,
            "cpus": browser.browser_cpus,
            "pids": browser.browser_pids,
            "tmp_mb": browser.browser_tmp_mb,
        },
    }


def _screenshot(result: dict[str, Any], *, auth_errors: bool = True) -> tuple[bytes | None, str | None]:
    from src.artifacts.covers import is_blank

    if not result.get("ok"):
        return None, str(result.get("error") or "browser_failed")[:64]
    items = result.get("results")
    item = items[0] if isinstance(items, list) and items and isinstance(items[0], dict) else None
    if item is None:
        return None, "browser_no_output"
    status = item.get("http_status")
    if item.get("timed_out") or item.get("skipped"):
        return None, "timeout"
    if not item.get("ready"):
        return None, "not_ready"
    if not isinstance(status, int) or status >= 400:
        return None, "http_status"
    failed = item.get("failed_requests") or []
    if auth_errors and any(isinstance(f, dict) and f.get("status") in _AUTH_STATUSES for f in failed):
        return None, "auth_error"
    try:
        png = base64.b64decode(str(item.get("png_b64") or ""), validate=True)
    except (binascii.Error, ValueError):
        return None, "no_screenshot"
    if not png or len(png) > _MAX_PNG_BYTES or not png.startswith(b"\x89PNG"):
        return None, "no_screenshot"
    try:
        if is_blank(png):
            return None, "blank"
    except Exception:  # noqa: BLE001
        return None, "no_screenshot"
    return png, None


def _log(row: dict[str, Any], *, outcome: str, render_s: float | None = None, **extra: Any) -> None:
    from app.observability.metrics import record_preview_outcome

    record_preview_outcome(str(row.get("reason") or ""), outcome, render_s)
    logger.info(
        "artifact preview",
        extra={
            "event": "artifact_preview",
            "artifact_id": row.get("artifact_id"),
            "version": row.get("version_number"),
            "reason": row.get("reason"),
            "attempt": row.get("attempts"),
            "queue_wait_s": _age_s(row.get("queued_at")),
            "render_s": render_s,
            "outcome": outcome,
            **extra,
        },
    )


def _recycle(reason: str) -> None:
    from app.observability.metrics import record_preview_recycle

    try:
        runner_client.preview_recycle(reason)
    except runner_client.RenderRunnerError:
        logger.warning("artifact previews: could not recycle the preview container (%s)", reason)
        return
    record_preview_recycle(reason)


def _retry(row: dict[str, Any], problem: str, render_s: float | None, generation: Any) -> None:
    attempts = int(row.get("attempts") or 1)
    delay = RETRY_DELAYS_S[min(attempts, len(RETRY_DELAYS_S)) - 1]
    status = _repo().retry(
        str(row["artifact_id"]),
        int(row["version_number"]),
        str(row["lease_token"]),
        outcome=problem,
        delay_s=delay,
        max_attempts=MAX_ATTEMPTS,
    )
    _log(
        row,
        outcome=f"failed_{problem}" if status == "failed" else f"retry_{problem}",
        render_s=render_s,
        generation=generation,
    )


def process(row: dict[str, Any]) -> str:
    from src.repositories import artifacts_repo

    artifact_id, number, lease = str(row["artifact_id"]), int(row["version_number"]), str(row["lease_token"])
    repo = _repo()
    artifact = artifacts_repo().get(artifact_id)
    skip = _skip_reason(artifact, number)
    if skip is not None:
        status = "superseded" if skip == "skipped_not_head" else "skipped"
        repo.close(artifact_id, number, lease, status=status, outcome=skip)
        _log(row, outcome=skip)
        return skip
    try:
        authority, skip = capture_authority(artifact, number)  # type: ignore[arg-type]
    except Exception:  # noqa: BLE001
        logger.warning("artifact previews: could not read the data of %s", artifact_id, exc_info=True)
        _retry(row, "data_unreadable", None, None)
        return "retry"
    if skip is not None:
        repo.close(artifact_id, number, lease, status="skipped", outcome=skip)
        _log(row, outcome=skip)
        return skip
    started = time.monotonic()
    try:
        spec = _spec(artifact, number, lease, authority)  # type: ignore[arg-type]
        result = runner_client.preview_shot(spec, timeout=spec["timeout_s"] + RUNNER_SLACK_S)
    except (RenderRefused, runner_client.RenderRunnerError) as exc:
        code = str(getattr(exc, "code", "runner_error"))
        if code in _UNAVAILABLE or isinstance(exc, RenderRefused):
            repo.release(artifact_id, number, lease, delay_s=RUNNER_BACKOFF_S)
            _mark_runner_down()
            _log(row, outcome="waiting_" + code[:48])
            return "released"
        render_s = round(time.monotonic() - started, 1)
        _recycle(code[:32])
        _retry(row, code[:48], render_s, None)
        return "retry"
    from app.observability.metrics import record_preview_recycle

    render_s = round(time.monotonic() - started, 1)
    result = result if isinstance(result, dict) else {}
    already = [str(r)[:32] for r in result.get("recycled") or [] if isinstance(r, str)]
    for reason in already:
        record_preview_recycle(reason)
    generation = result.get("generation")
    png, problem = _screenshot(result)
    if problem is not None or png is None:
        if all(reason in _SCHEDULED_RECYCLES for reason in already):
            _recycle(problem or "no_screenshot")
        _retry(row, problem or "no_screenshot", render_s, generation)
        return "retry"
    return _store(row, png, render_s, generation, authority)


def _store(row: dict[str, Any], png: bytes, render_s: float, generation: Any, authority: dict[str, Any]) -> str:
    from src.artifacts import covers, previews
    from src.artifacts.secrets import password_active
    from src.artifacts.store import artifacts_object_store
    from src.repositories import artifacts_repo

    artifact_id, number, lease = str(row["artifact_id"]), int(row["version_number"]), str(row["lease_token"])
    try:
        normalized = covers.normalize_screenshot(png)
    except Exception:  # noqa: BLE001
        _recycle("undecodable")
        _retry(row, "undecodable", render_s, generation)
        return "retry"
    key = covers.rendered_key(artifact_id, number, lease)
    store = artifacts_object_store()
    try:
        store.put_bytes(key, normalized.data, hashlib.md5(normalized.data, usedforsecurity=False).hexdigest())
    except Exception:  # noqa: BLE001
        logger.warning("artifact previews: could not store %s", key, exc_info=True)
        _retry(row, "storage_failed", render_s, generation)
        return "retry"
    arepo = artifacts_repo()
    replaced: list[str] = []
    outcome = "rendered"
    with arepo.engine.begin() as conn:
        artifact = arepo.get_in(conn, artifact_id, for_update=True)
        version = arepo.get_version_in(conn, artifact_id, number) or {}
        if not _repo().lock_lease_in(conn, artifact_id, number, lease):
            outcome = "discarded_lease_lost"
        elif (
            artifact is None
            or artifact.get("status") == "trashed"
            or artifact.get("head_version") != number
            or artifact.get("cover_key")
            or version.get("cover_key")
            or (artifact.get("data_mode") or "none") not in ("none", "shared")
            or password_active(artifact)
            or not previews.authority_matches(authority, artifact)
            or version.get("queries_hash") != authority.get("queries_hash")
            or (authority["data_mode"] == "shared" and previews.time_bound_tables(authority.get("data_tables")))
        ):
            outcome = "discarded_changed"
        else:
            replaced = _repo().complete_in(
                conn, artifact_id, number, lease, cover_key=key, cover_sha256=normalized.sha256, authority=authority
            )
            arepo.enqueue_blob_deletions(conn, artifact_id, replaced)
    if outcome != "rendered":
        _discard(store, key)
        if outcome == "discarded_changed":
            _repo().close(artifact_id, number, lease, status="cancelled", outcome=outcome)
        _log(row, outcome=outcome, render_s=render_s, generation=generation)
        return outcome
    previews.after_change(artifact_id, replaced)
    _log(row, outcome=outcome, render_s=render_s, generation=generation, bytes=len(normalized.data))
    return outcome


def _discard(store: Any, key: str) -> None:
    try:
        store.delete_object(key)
    except Exception:  # noqa: BLE001
        logger.warning("artifact previews: could not delete the discarded %s; reconcile collects it", key)


def _runner_reachable() -> bool:
    try:
        runner_client.preview_status()
    except runner_client.RenderRunnerError:
        return False
    return True


def sweep() -> dict[str, Any]:
    from src.artifacts.previews import BACKFILL, NEW_VERSION, available

    if not available():
        return {"skipped": "duckdb"}
    repo = _repo()
    if not previews_enabled():
        return {"cancelled": repo.cancel_pending("cancelled_disabled")}
    failed = repo.fail_exhausted(max_attempts=MAX_ATTEMPTS)
    if not _runner_reachable():
        return {"failed": failed, "skipped": "runner_unavailable"}
    cfg = preview_settings()
    budget = max(0, cfg.backfill_per_hour - repo.backfill_queued_since(3600))
    added = {NEW_VERSION: 0, BACKFILL: 0}
    for candidate in repo.missing_heads(limit=SWEEP_LIMIT, recent_s=RECENT_VERSION_S):
        reason = NEW_VERSION if candidate.get("recent") else BACKFILL
        if reason == BACKFILL and added[BACKFILL] >= budget:
            continue
        if repo.enqueue(str(candidate["artifact_id"]), int(candidate["version_number"]), reason):
            added[reason] += 1
    global _runner_down_until
    _runner_down_until = 0.0
    kick()
    return {"failed": failed, "queued_new": added[NEW_VERSION], "queued_backfill": added[BACKFILL]}
