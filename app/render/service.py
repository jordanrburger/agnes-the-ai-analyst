from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import threading
import uuid
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from app.render import grants, live_data, runner_client
from app.render import principal as render_principal
from app.render import trace as render_trace
from app.render.policy import RenderRefused, parse_viewports, plan_for_reader, plan_for_url, validate_url
from app.render.settings import (
    DEFAULT_WAIT_MS,
    GRANT_SLACK_S,
    MAX_VIEWPORTS,
    MAX_WAIT_MS,
    RUNNER_SLACK_S,
    enabled,
    settings,
)

logger = logging.getLogger(__name__)

TERMINAL = ("done", "failed", "cancelled")
_CALLER_KEYS = frozenset({"surface", "origin", "reader_session_id"})
RETRYABLE_RUNNER_ERRORS = frozenset({"render_runner_busy"})
REQUEUE_DELAY_S = 3.0
_MAX_PNG_BYTES = 12 * 1024 * 1024


def _repo() -> Any:
    from src.repositories import render_jobs_repo

    return render_jobs_repo()


def _require_available() -> None:
    if not enabled():
        raise RenderRefused(404, "render_disabled", "rendering is off on this instance")
    _repo()


def _readable_artifact(user: Any, ref: str) -> tuple[dict, str]:
    from app.artifacts import access as pub_access

    if not pub_access.artifacts_enabled():
        raise RenderRefused(404, "artifact_not_found")
    artifact = pub_access.resolve_agent_artifact(ref)
    level = pub_access.agent_read_level(user, artifact, ref) if artifact else None
    if artifact is None or level is None or not pub_access.at_least(level, "read"):
        raise RenderRefused(404, "artifact_not_found")
    if artifact.get("status") == "trashed":
        raise RenderRefused(404, "artifact_not_found")
    return artifact, level


def _newest_live(artifact_id: str) -> int:
    from src.repositories import artifacts_repo

    numbers = [int(row["number"]) for row in artifacts_repo().list_versions(artifact_id, states=("live",))]
    return max(numbers) if numbers else 0


def _reader_host() -> str:
    from app.instance_config import artifacts_config

    config = artifacts_config()
    host = str(config.get("host") or "").strip().lower().rstrip(".")
    if not config.get("enabled") or not host:
        raise RenderRefused(409, "render_reader_unavailable", "artifacts have no reader host on this instance")
    return host


def submit(
    user: Any,
    *,
    url: str | None,
    artifact_id: str | None,
    version: int | None,
    viewports: list[str] | None,
    wait_ms: int | None,
    color_scheme: str | None,
    full_page: bool,
    origin: dict[str, Any] | None = None,
    trace: bool = False,
    selector: str | None = None,
) -> dict[str, Any]:
    from app.artifacts.access import human_id
    from src.artifacts.audience import READER_SESSION_KEY
    from src.rbac import _credential_surface

    _require_available()
    if not render_principal.supported(user):
        raise RenderRefused(403, "render_principal_not_supported", "this kind of credential cannot request renders")
    cfg = settings()
    if bool(url) == bool(artifact_id):
        raise RenderRefused(422, "invalid_render_target", "give exactly one of url or artifact_id")
    if url and version is not None:
        raise RenderRefused(422, "invalid_render_target", "version applies to an artifact, not to a url")
    shapes = parse_viewports(viewports, limit=MAX_VIEWPORTS)
    scheme = (color_scheme or "light").strip().lower()
    if scheme not in ("light", "dark"):
        raise RenderRefused(422, "invalid_color_scheme", "light or dark")
    if trace and url:
        raise RenderRefused(422, "invalid_render_target", "a trace reads an artifact's live data, not a url")
    if selector is not None and (not trace or not render_trace.valid_selector(selector)):
        raise RenderRefused(422, "invalid_trace_selector", "selector needs trace and at most 300 characters")
    wait = DEFAULT_WAIT_MS if wait_ms is None else int(wait_ms)
    if not 0 <= wait <= MAX_WAIT_MS:
        raise RenderRefused(422, "invalid_wait", f"wait_ms between 0 and {MAX_WAIT_MS}")
    caller: dict[str, Any] = {"origin": origin} if isinstance(origin, dict) else {}
    if isinstance(user, dict):
        caller = {"surface": _credential_surface(user), "origin": origin if isinstance(origin, dict) else None}
        if user.get(READER_SESSION_KEY):
            caller["reader_session_id"] = str(user[READER_SESSION_KEY])
    job: dict[str, Any] = {
        "id": uuid.uuid4().hex,
        "caller_key": render_principal.caller_key(user),
        "user_id": human_id(user),
        "principal": render_principal.snapshot(user),
        "config": {
            "viewports": shapes,
            "wait_ms": wait,
            "color_scheme": scheme,
            "full_page": bool(full_page),
            **({"trace": True} if trace else {}),
            **({"trace_selector": selector} if selector else {}),
            **({"ref": str(artifact_id)} if artifact_id else {}),
            **caller,
        },
        "retention_s": cfg.retention_minutes * 60,
    }
    if url:
        raw, _host, _port = validate_url(url)
        plan_for_url(raw)
        job.update({"target_kind": "url", "target_url": raw})
    else:
        from src.repositories import artifacts_repo

        _reader_host()
        artifact, _level = _readable_artifact(user, str(artifact_id))
        number = int(version) if version is not None else _newest_live(str(artifact["id"]))
        row = artifacts_repo().get_version(str(artifact["id"]), number) if number > 0 else None
        if row is None or row.get("state") != "live":
            raise RenderRefused(404, "version_not_found")
        job.update(
            {
                "target_kind": "artifact",
                "artifact_id": str(artifact["id"]),
                "version_number": number,
                "version_sha256": row.get("html_sha256"),
            }
        )
    created = _repo().enqueue(job, max_queued=cfg.max_queued, max_active_per_caller=cfg.max_per_caller)
    if isinstance(created, str):
        raise RenderRefused(
            429,
            "render_queue_full" if created == "queue_full" else "render_caller_busy",
            "too many renders waiting; try again shortly" if created == "queue_full" else "finish your other renders",
        )
    kick()
    return created


def kick() -> None:
    threading.Thread(target=_drain, name="render-dispatch", daemon=True).start()


def _drain() -> None:
    try:
        repo = _repo()
        while True:
            if not enabled():
                repo.cancel_queued("cancelled_switch_off")
                return
            cfg = settings()
            job = repo.claim_next(max_running=cfg.max_concurrent, timeout_s=cfg.timeout_seconds)
            if job is None:
                return
            threading.Thread(target=_execute_then_kick, args=(job,), name="render-job", daemon=True).start()
    except Exception:  # noqa: BLE001
        logger.warning("render: dispatch failed", exc_info=True)


def _execute_then_kick(job: dict[str, Any]) -> None:
    requeued = False
    try:
        requeued = execute(job) == "requeued"
    finally:
        if requeued:
            threading.Timer(REQUEUE_DELAY_S, kick).start()
        else:
            kick()


def _targets(job: dict[str, Any], cfg: Any) -> tuple[list[dict[str, Any]], Any]:
    from app.instance_config import artifacts_origin
    from src.repositories import artifacts_repo

    shapes = list((job.get("config") or {}).get("viewports") or [])
    if job["target_kind"] == "url":
        plan = plan_for_url(str(job["target_url"]))
        return [{**shape, "url": str(job["target_url"])} for shape in shapes], plan
    host = _reader_host()
    artifact = artifacts_repo().get(str(job["artifact_id"]))
    if artifact is None:
        raise RenderRefused(404, "artifact_not_found")
    origin = artifacts_origin(host)
    plan = plan_for_reader(origin)
    share = quote(str(artifact["share_id"]), safe="")
    number = int(job["version_number"])
    targets = []
    for shape in shapes:
        token = grants.mint(
            job, share_id=str(artifact["share_id"]), host=host, ttl_s=cfg.timeout_seconds + GRANT_SLACK_S
        )
        targets.append({**shape, "url": f"{origin}/p/{share}/v/{number}/embed?{grants.GRANT_PARAM}={token}"})
    return targets, plan


def _has_findings(item: dict[str, Any]) -> bool:
    status = item.get("http_status")
    return bool(
        item.get("console_errors")
        or item.get("page_errors")
        or item.get("failed_requests")
        or item.get("timed_out")
        or item.get("horizontal_overflow")
        or not item.get("ready")
        or item.get("skipped")
        or (isinstance(status, int) and status >= 400)
        or live_data.is_finding(item)
    )


def _finish(
    job_id: str,
    *,
    status: str,
    error: str | None = None,
    results: list[dict] | None = None,
    data_applicable: bool = False,
    data_unbound: bool = False,
    traced: bool = False,
) -> None:
    cfg = settings()
    report: list[dict[str, Any]] = []
    evidence: list[dict[str, Any]] = []
    for idx, item in enumerate(results or []):
        if not isinstance(item, dict):
            continue
        png_b64 = str(item.pop("png_b64", "") or "")
        reported = "live_data" in item
        raw_live = item.pop("live_data", None)
        trace_reported = "trace" in item
        raw_trace = item.pop("trace", None)
        entry = {k: item.get(k) for k in item}
        if not item.get("skipped"):
            entry["live_data"] = live_data.for_viewport(
                raw_live, applicable=data_applicable, unbound=data_unbound, reported=reported
            )
            if traced:
                entry["trace"] = render_trace.stored(
                    raw_trace,
                    reported=trace_reported,
                    max_elements=cfg.trace_max_elements,
                    max_bytes=cfg.trace_max_bytes,
                )
        png = b""
        if png_b64:
            try:
                png = base64.b64decode(png_b64, validate=True)
            except (binascii.Error, ValueError):
                png = b""
        if png and len(png) <= _MAX_PNG_BYTES and png.startswith(b"\x89PNG"):
            digest = hashlib.sha256(png).hexdigest()
            evidence.append(
                {
                    "idx": idx,
                    "viewport": str(item.get("label") or ""),
                    "width": int(item.get("width") or 0),
                    "height": int(item.get("height") or 0),
                    "sha256": digest,
                    "png": png,
                }
            )
            entry["screenshot_idx"] = idx
        report.append(entry)
    outcome = None
    if status == "done":
        outcome = "errors_found" if any(_has_findings(item) for item in report) or not evidence else "rendered"
    _repo().finish(job_id, status=status, outcome=outcome, error=error, report=report, evidence=evidence)


def _data_applicable(job: dict[str, Any]) -> bool:
    from src.repositories import artifacts_repo

    if job.get("target_kind") != "artifact":
        return False
    artifact = artifacts_repo().get(str(job.get("artifact_id") or ""))
    return artifact is not None and (artifact.get("data_mode") or "none") != "none"


def _data_unbound(job: dict[str, Any]) -> bool:
    return job.get("principal") is None and not isinstance((job.get("config") or {}).get("origin"), dict)


def _deadline_epoch(job: dict[str, Any]) -> float | None:
    raw = job.get("deadline_at")
    if not raw:
        return None
    try:
        return datetime.fromisoformat(str(raw)).timestamp()
    except ValueError:
        return None


def execute(job: dict[str, Any]) -> str:
    cfg = settings()
    job_id = str(job["id"])
    applicable = False
    if not enabled():
        _repo().finish(job_id, status="cancelled", outcome=None, error="cancelled_switch_off", report=[], evidence=[])
        return "cancelled"
    try:
        targets, plan = _targets(job, cfg)
        applicable = _data_applicable(job)
        config = job.get("config") or {}
        result = runner_client.run(
            {
                "job_id": job_id,
                "targets": targets,
                "allow_hosts": list(plan.allow_hosts),
                "allow_ports": list(plan.allow_ports) if plan.allow_ports is not None else None,
                "block_private": plan.block_private,
                "wait_ms": DEFAULT_WAIT_MS if config.get("wait_ms") is None else int(config["wait_ms"]),
                "timeout_s": cfg.timeout_seconds,
                "color_scheme": config.get("color_scheme") or "light",
                "full_page": bool(config.get("full_page")),
                "capture_reserve_s": cfg.capture_reserve_seconds,
                "live_data": applicable,
                **(
                    {
                        "trace": True,
                        "trace_max_elements": cfg.trace_max_elements,
                        **({"trace_selector": config["trace_selector"]} if config.get("trace_selector") else {}),
                    }
                    if config.get("trace")
                    else {}
                ),
                "deadline_at": _deadline_epoch(job),
                "capacity": cfg.max_concurrent,
                "limits": {
                    "memory_mb": cfg.browser_memory_mb,
                    "cpus": cfg.browser_cpus,
                    "pids": cfg.browser_pids,
                    "tmp_mb": cfg.browser_tmp_mb,
                },
            },
            timeout=cfg.timeout_seconds + RUNNER_SLACK_S,
        )
    except RenderRefused as exc:
        _finish(job_id, status="failed", error=exc.code)
        return "failed"
    except runner_client.RenderRunnerError as exc:
        if exc.code in RETRYABLE_RUNNER_ERRORS and _repo().requeue(job_id):
            return "requeued"
        _finish(job_id, status="failed", error=exc.code)
        return "failed"
    except Exception:  # noqa: BLE001
        logger.warning("render: job %s failed before the browser ran", job_id, exc_info=True)
        _finish(job_id, status="failed", error="render_internal_error")
        return "failed"
    results = result.get("results") if isinstance(result, dict) else None
    if not isinstance(result, dict) or not result.get("ok"):
        error = str((result or {}).get("error") or "browser_failed") if isinstance(result, dict) else "browser_failed"
        _finish(
            job_id,
            status="failed",
            error=error,
            results=results if isinstance(results, list) else None,
            data_applicable=applicable,
            data_unbound=_data_unbound(job),
            traced=bool(config.get("trace")),
        )
        return "failed"
    _finish(
        job_id,
        status="done",
        results=results if isinstance(results, list) else [],
        data_applicable=applicable,
        data_unbound=_data_unbound(job),
        traced=bool(config.get("trace")),
    )
    return "done"


def _expired(job: dict[str, Any]) -> bool:
    expires = job.get("expires_at")
    if not expires:
        return False
    try:
        return datetime.fromisoformat(str(expires)) <= datetime.now(UTC)
    except ValueError:
        return False


def job_for_caller(user: Any, job_id: str) -> dict[str, Any]:
    repo = _repo()
    job = repo.get(str(job_id)) if job_id else None
    if job is None or job.get("caller_key") != render_principal.caller_key(user) or _expired(job):
        raise RenderRefused(404, "render_not_found")
    if job.get("target_kind") == "artifact":
        ref = str((job.get("config") or {}).get("ref") or job["artifact_id"])
        artifact, _level = _readable_artifact(user, ref)
        if str(artifact["id"]) != str(job["artifact_id"]):
            raise RenderRefused(404, "artifact_not_found")
    if job.get("status") == "queued" and not enabled():
        repo.cancel_one_queued(str(job["id"]), "cancelled_switch_off")
        job = repo.get(str(job["id"])) or job
    return job


def _traced_artifact(job: dict[str, Any], viewer: Any, credential: Any = None) -> tuple[dict | None, Any]:
    from app.artifacts.access import human_id

    if job.get("target_kind") != "artifact" or viewer is None:
        return None, None
    if str(human_id(viewer) or "") != str(job.get("user_id") or ""):
        return None, None
    ref = str((job.get("config") or {}).get("ref") or job.get("artifact_id") or "")
    try:
        artifact, _level = _readable_artifact(viewer, ref)
    except RenderRefused:
        return None, None
    if str(artifact["id"]) != str(job.get("artifact_id")):
        return None, None
    if not grants.same_credential((job.get("config") or {}).get("origin"), credential):
        return artifact, viewer
    return artifact, grants.trace_authority(job, artifact)


def _finished_at(job: dict[str, Any]) -> datetime | None:
    raw = job.get("finished_at")
    if not raw:
        return None
    try:
        stamp = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=UTC)


def public_view(job: dict[str, Any], viewer: Any = None, credential: Any = None) -> dict[str, Any]:
    index = {int(e["idx"]): e for e in _repo().evidence_index(str(job["id"]))}
    viewports = []
    report = [dict(item) for item in job.get("report") or []]
    if any(isinstance(item.get("trace"), dict) for item in report):
        artifact, reader = _traced_artifact(job, viewer, credential)
        version = job.get("version_number")
        report = render_trace.resolve_report(
            report,
            artifact,
            reader,
            version=int(version) if version is not None else None,
            observed_at=_finished_at(job),
        )
    for entry in report:
        idx = entry.pop("screenshot_idx", None)
        shot = index.get(int(idx)) if isinstance(idx, int) else None
        entry["screenshot"] = (
            {
                "url": f"/api/render-jobs/{job['id']}/screenshots/{shot['idx']}",
                "sha256": shot["sha256"],
                "bytes": int(shot["bytes"]),
            }
            if shot
            else None
        )
        viewports.append(entry)
    target: dict[str, Any] = {"kind": job["target_kind"]}
    if job["target_kind"] == "url":
        target["url"] = job.get("target_url")
    else:
        target.update(
            {
                "artifact_id": job.get("artifact_id"),
                "version": job.get("version_number"),
                "version_sha256": job.get("version_sha256"),
            }
        )
    return {
        "id": job["id"],
        "status": job["status"],
        "outcome": job.get("outcome"),
        "error": job.get("error"),
        "target": target,
        "config": {k: v for k, v in (job.get("config") or {}).items() if k not in _CALLER_KEYS},
        "viewports": viewports,
        "live_data": live_data.overall(viewports),
        "trace_summary": render_trace.summary(viewports),
        "created_at": job.get("created_at"),
        "started_at": job.get("started_at"),
        "finished_at": job.get("finished_at"),
        "expires_at": job.get("expires_at"),
        "notice": (
            "A render shows how the page loaded in one browser at these viewports. It helps find defects; "
            "it does not prove the page looks right."
        ),
    }


def screenshot_for_caller(user: Any, job_id: str, idx: int) -> bytes:
    job = job_for_caller(user, job_id)
    png = _repo().evidence_png(str(job["id"]), int(idx))
    if png is None:
        raise RenderRefused(404, "screenshot_not_found")
    return png


def sweep() -> dict[str, Any]:
    from src.repositories import use_pg

    if not use_pg():
        return {"skipped": "duckdb"}
    cfg = settings()
    repo = _repo()
    cancelled = 0 if enabled() else repo.cancel_queued("cancelled_switch_off")
    overdue = repo.fail_overdue(grace_s=RUNNER_SLACK_S + 30, queue_limit_s=cfg.queue_limit_seconds)
    purged = repo.purge_expired()
    if enabled():
        kick()
    return {"cancelled": cancelled, "overdue": overdue, "purged": purged}
