from __future__ import annotations

import hashlib
import logging
import re
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from app.instance_config import get_value
from src.data_apps import alerts, autoscaling, sizes
from src.data_apps.runner_client import RunnerClient, RunnerError, RunnerUnavailable

logger = logging.getLogger(__name__)

MODE_DRY_RUN = "dry_run"
MODE_NOTIFY_ONLY = "notify_only"
MODE_AUTO = "auto"
MODES = (MODE_DRY_RUN, MODE_NOTIFY_ONLY, MODE_AUTO)

_ERROR_LOG_RE = re.compile(r"Traceback \(most recent call last\)|MemoryError|Out of memory|\bKilled\b")
_PROCESS_KILLED_RE = re.compile(r"terminated by SIGKILL|killed by signal 9", re.IGNORECASE)
_LOG_TAIL = 300
_LOG_HITS_THRESHOLD = 3
_PASS_LOCK = "__autoscaling__"
_REASON_UNVERIFIED = "resize_unverified_runner_unreachable"
_REASON_VERIFIED = "resize_verified"
_REASON_SUPERSEDED = "resize_superseded"
_AUDIT_APPLIED = "data_app.autoscaled"
_NOTIFICATION_KIND = "data_app_autoscaling"


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("data_app_autoscaling"))


def mode() -> str:
    from app.switches import switch_value

    value = switch_value("data_app_autoscaling_mode")
    return value if value in MODES else MODE_DRY_RUN


def interval_minutes() -> int:
    return _int_setting("data_app_autoscaling_interval_minutes", 1440, 5, 1440)


def policy() -> autoscaling.Policy:
    return autoscaling.Policy(
        cooldown_seconds=_int_setting("data_app_autoscaling_cooldown_minutes", 60, 0, 1440) * 60,
        daily_cap=_int_setting("data_app_autoscaling_daily_cap", 2, 1, 10),
        allow_scale_down=True,
    )


def _int_setting(name: str, default: int, low: int, high: int) -> int:
    raw = get_value("features", name, default=default)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, value))


def _views_7d(app_id: str) -> int | None:
    from app.switches import switch_value
    from src.repositories import data_app_usage_repo

    if not switch_value("open_counts"):
        return None
    try:
        summary = data_app_usage_repo().summary(app_id, since=datetime.now(UTC).date() - timedelta(days=7))
    except Exception:
        logger.warning("autoscaling: usage lookup failed for app %s", app_id, exc_info=True)
        return None
    return int(summary.get("opens", 0))


def _memory_bytes(value: str) -> int | None:
    match = re.match(r"^([0-9]+)([mg])$", str(value).lower())
    if not match:
        return None
    return int(match.group(1)) * (1024**3 if match.group(2) == "g" else 1024**2)


def _size_pending(row: dict, stats: dict[str, Any]) -> bool:
    _, size = sizes.resolve(row)
    wanted = _memory_bytes(size.mem_limit)
    actual = stats.get("mem_limit_bytes")
    if wanted is not None and actual and int(actual) != wanted:
        return True
    cpus = stats.get("cpus")
    return bool(cpus) and abs(float(cpus) - size.cpus) > 0.01


def _collect(row: dict, runner: RunnerClient, history: dict[str, Any]) -> autoscaling.Signals | None:
    slug = row["slug"]
    try:
        stats = runner.stats(slug)
        tail = runner.logs(slug, tail=_LOG_TAIL)
    except RunnerError as exc:
        if exc.status_code == 404:
            return autoscaling.Signals(running=False, **_history_fields(history))
        logger.warning("autoscaling: runner error for %s: %s", slug, exc)
        return None
    except RunnerUnavailable:
        logger.warning("autoscaling: runner unavailable while reading %s", slug)
        return None
    restart_count = int(stats.get("restart_count") or 0)
    previous = history.get("last_signals") or {}
    previous_restarts = previous.get("restart_count")
    restart_delta = max(0, restart_count - previous_restarts) if previous_restarts is not None else 0
    started_again = previous.get("started_at") != stats.get("started_at")
    oom_new = bool(stats.get("oom_killed")) and (not previous or restart_delta > 0 or started_again)
    log_hits = len(_ERROR_LOG_RE.findall(tail or ""))
    fingerprint = hashlib.sha1((tail or "").encode("utf-8", "replace")).hexdigest()
    tail_unchanged = previous.get("log_fingerprint") == fingerprint
    kill_hits = len(_PROCESS_KILLED_RE.findall(tail or ""))
    previous_kill_hits = previous.get("sigkill_hits")
    process_killed = kill_hits > 0 and (previous_kill_hits is None or kill_hits > previous_kill_hits)
    return autoscaling.Signals(
        running=bool(stats.get("running")),
        oom_kills=1 if oom_new or process_killed else 0,
        restarts=restart_delta,
        mem_used_pct=stats.get("mem_used_pct"),
        cpu_used_pct=stats.get("cpu_used_pct"),
        error_log_hits=log_hits if log_hits >= _LOG_HITS_THRESHOLD and not tail_unchanged else 0,
        log_fingerprint=fingerprint,
        sigkill_hits=kill_hits,
        restart_count=restart_count,
        started_at=stats.get("started_at"),
        views_7d=_views_7d(row["id"]),
        deploying=row.get("state") in ("deploying", "building"),
        size_pending=_size_pending(row, stats),
        **_history_fields(history),
    )


def _history_fields(history: dict[str, Any]) -> dict[str, Any]:
    return {
        "resizes_today": history["resizes_today"],
        "seconds_since_last_resize": history["seconds_since_last_resize"],
        "consecutive_pressure_runs": history["consecutive_pressure_runs"],
        "consecutive_oversized_runs": history.get("consecutive_oversized_runs", 0),
    }


def _restore(repo: Any, row: dict, previous: str | None) -> bool:
    from app.api.data_apps import _await_container_ready, _deploy_wait_seconds, redeploy_current

    try:
        repo.set_size(row["slug"], previous)
        redeploy_current(repo.get_by_slug(row["slug"]))
        repo.set_state(row["id"], "deploying", "starting")
        readiness = _await_container_ready(row["slug"], _deploy_wait_seconds())
        if readiness == "failed":
            alerts.mark_error(repo, row["id"], "container exited after the autoscaling rollback")
            return False
        if readiness == "ready":
            repo.set_state(row["id"], "running")
        return True
    except Exception:
        logger.exception("autoscaling: rollback of %s to %s failed", row["slug"], previous)
        current = repo.get(row["id"])
        if current is None or current.get("state") != "error":
            alerts.mark_error(repo, row["id"], "autoscaling rollback failed")
        return False


def _stored_size(slug: str) -> str | None:
    from src.repositories import data_apps_repo

    try:
        return (data_apps_repo().get_by_slug(slug) or {}).get("size")
    except Exception:
        logger.exception("autoscaling: could not re-read the size of %s", slug)
        return None


_SERVING_SETTLE_S = 90.0
_SERVING_POLL_S = 3.0


def _is_serving(status: dict[str, Any]) -> bool:
    if status.get("container") in ("stopped", "absent", "paused"):
        return False
    return bool(status.get("serving", True))


def _serving_after_resize(slug: str) -> bool | None:
    from app.api.data_apps import _runner

    deadline = time.monotonic() + _SERVING_SETTLE_S
    verdict: bool | None = None
    while True:
        try:
            if _is_serving(_runner().status(slug, serving=True)):
                return True
            verdict = False
        except (RunnerUnavailable, RunnerError):
            logger.warning("autoscaling: could not probe %s after the resize", slug)
        if time.monotonic() >= deadline:
            return verdict
        time.sleep(_SERVING_POLL_S)


def _apply(row: dict, target: str, expected_size: str, expected_criticality: int) -> tuple[bool, str]:
    from app.api.data_apps import (
        _await_container_ready,
        _deploy_wait_seconds,
        redeploy_current,
        release_op_lease,
        try_acquire_op_lease,
    )
    from src.repositories import data_apps_repo

    acquired, holder = try_acquire_op_lease(row["slug"])
    if not acquired:
        return False, "operation_in_progress"
    try:
        repo = data_apps_repo()
        fresh = repo.get_by_slug(row["slug"])
        if not fresh or fresh.get("state") != "running":
            return False, "not_running"
        if (
            sizes.resolve(fresh)[0] != expected_size
            or (fresh.get("criticality") or autoscaling.DEFAULT_CRITICALITY) != expected_criticality
        ):
            return False, "settings_changed"
        previous = fresh.get("size")
        repo.set_size(row["slug"], target)
        try:
            redeploy_current(repo.get_by_slug(row["slug"]))
        except Exception:
            logger.exception("autoscaling: redeploy of %s at %s failed", row["slug"], target)
            return False, "redeploy_failed" if _restore(repo, fresh, previous) else "rollback_failed"
        repo.set_state(fresh["id"], "deploying", "starting")
        readiness = _await_container_ready(row["slug"], _deploy_wait_seconds())
        if readiness == "failed":
            logger.warning("autoscaling: %s did not start at %s", row["slug"], target)
            return False, "app_failed_to_start" if _restore(repo, fresh, previous) else "rollback_failed"
        if readiness == "ready":
            serving = _serving_after_resize(row["slug"])
            if serving is False:
                logger.warning("autoscaling: %s is not serving at %s", row["slug"], target)
                return False, "app_not_serving" if _restore(repo, fresh, previous) else "rollback_failed"
            repo.set_state(fresh["id"], "running")
            if serving is None:
                logger.warning(
                    "autoscaling: %s at %s could not be verified, the runner was unreachable", row["slug"], target
                )
                return True, _REASON_UNVERIFIED
            return True, "applied"
        logger.warning(
            "autoscaling: %s at %s did not report ready in time, the check is left to a later pass", row["slug"], target
        )
        return True, _REASON_UNVERIFIED
    finally:
        release_op_lease(row["slug"], holder)


def _rollback_unverified(row: dict, previous: str, expected_size: str) -> bool | None:
    from app.api.data_apps import release_op_lease, try_acquire_op_lease
    from src.repositories import data_apps_repo

    acquired, holder = try_acquire_op_lease(row["slug"])
    if not acquired:
        return None
    try:
        repo = data_apps_repo()
        fresh = repo.get_by_slug(row["slug"]) or row
        if sizes.resolve(fresh)[0] != expected_size or fresh.get("state") not in ("running", "error"):
            return None
        return _restore(repo, fresh, previous)
    finally:
        release_op_lease(row["slug"], holder)


def _recover_errored(row: dict, expected_size: str) -> bool | None:
    from app.api.data_apps import release_op_lease, try_acquire_op_lease
    from src.repositories import data_apps_repo

    acquired, holder = try_acquire_op_lease(row["slug"])
    if not acquired:
        return None
    try:
        repo = data_apps_repo()
        fresh = repo.get_by_slug(row["slug"]) or row
        if sizes.resolve(fresh)[0] != expected_size or fresh.get("state") != "error":
            return False
        repo.set_state(fresh["id"], "running")
        return True
    finally:
        release_op_lease(row["slug"], holder)


def _verify_unverified_resize(
    row: dict, runner: RunnerClient, decisions: Any, run_id: str, current_mode: str, history: dict[str, Any]
) -> tuple[bool, dict[str, Any] | None]:
    try:
        status = runner.status(row["slug"], serving=True)
    except (RunnerUnavailable, RunnerError):
        logger.warning("autoscaling: runner still unreachable while verifying %s", row["slug"])
        return False, None
    size_name, _ = sizes.resolve(row)
    from_size = history.get("last_from_size")
    to_size = history.get("last_to_size")
    record = dict(
        app_id=row["id"],
        run_id=run_id,
        mode=current_mode,
        criticality=row.get("criticality") or autoscaling.DEFAULT_CRITICALITY,
        classification=autoscaling.CLASS_UNKNOWN,
        action=autoscaling.ACTION_NONE,
        from_size=size_name,
        to_size=None,
        signals={},
        applied=False,
    )
    if size_name != to_size or not from_size:
        decisions.add(**record, reason=_REASON_SUPERSEDED)
        return True, None
    if _is_serving(status):
        if row.get("state") == "error" and _recover_errored(row, to_size) is None:
            return False, None
        decisions.add(**record, reason=_REASON_VERIFIED)
        return True, None
    reverted = _rollback_unverified(row, from_size, to_size)
    if reverted is None:
        return False, None
    reason = "app_not_serving" if reverted else "rollback_failed"
    decisions.add(
        **{**record, "action": history.get("last_action"), "from_size": from_size, "to_size": to_size}, reason=reason
    )
    return True, {
        "name": row.get("name") or row["slug"],
        "action": history.get("last_action"),
        "applied": False,
        "attempted": True,
        "reason": reason,
        "from_size": from_size,
        "to_size": to_size,
    }


def _admin_ids() -> list[str]:
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    if not group:
        return []
    members = user_group_members_repo().list_members_for_group(group["id"])
    return [m["id"] for m in members if m.get("active", True) and m.get("kind") in (None, "person", "human")]


_REVERTED_REASONS = frozenset({"app_failed_to_start", "app_not_serving"})


def _wording(item: dict[str, Any], current_mode: str) -> str:
    action = item["action"]
    if item.get("attempted") and not item["applied"] and action != autoscaling.ACTION_NEEDS_HUMAN:
        direction = "up" if action == autoscaling.ACTION_SCALE_UP else "down"
        sizes_text = f" ({item['from_size']} to {item['to_size']})" if item["to_size"] else ""
        reason = item["reason"].replace("_", " ")
        if item["reason"] == "rollback_failed":
            return f"{item['name']} tried to scale {direction}{sizes_text} and could not be put back to {item['from_size']}, it needs a person to look at it"
        if item["reason"] in _REVERTED_REASONS:
            return f"{item['name']} was scaled {direction}{sizes_text} and put back to {item['from_size']}: {reason}"
        return f"{item['name']} could not be scaled {direction}{sizes_text}: {reason}"
    if item["applied"] and item["reason"] == _REASON_UNVERIFIED:
        direction = "up" if action == autoscaling.ACTION_SCALE_UP else "down"
        return (
            f"{item['name']} scaled {direction} ({item['from_size']} to {item['to_size']}) but it could not be "
            "confirmed that the app answers, it will be checked on the next pass"
        )
    verb = {
        autoscaling.ACTION_SCALE_UP: "scaled up" if item["applied"] else "would scale up",
        autoscaling.ACTION_SCALE_DOWN: "scaled down" if item["applied"] else "would scale down",
        autoscaling.ACTION_NEEDS_HUMAN: "needs a person to look at",
    }[action]
    line = f"{item['name']} {verb}"
    if item["to_size"]:
        line += f" ({item['from_size']} to {item['to_size']})"
    return f"{line}: {item['reason'].replace('_', ' ')}"


def _notify(run_id: str, current_mode: str, items: list[dict[str, Any]]) -> int:
    from src.repositories import notifications_inbox_repo

    if not items:
        return 0
    lines = [_wording(item, current_mode) for item in items]
    title = f"Autoscaling {'changed' if any(i['applied'] for i in items) else 'reviewed'} {len(items)} app(s)"
    sent = 0
    for admin_id in _admin_ids():
        if notifications_inbox_repo().add(
            user_id=admin_id,
            kind=_NOTIFICATION_KIND,
            title=title,
            body="\n".join(lines),
            event_key=f"{_NOTIFICATION_KIND}:{run_id}",
            url="/data-apps",
        ):
            sent += 1
    return sent


def run_once(runner: RunnerClient | None = None) -> dict[str, Any]:
    if not enabled():
        return {"ran": False, "reason": "disabled"}

    from app.api.data_apps import release_op_lease, try_acquire_op_lease
    from src.repositories import RequiresPostgresBackend, use_pg

    if not use_pg():
        raise RequiresPostgresBackend("data_app.autoscaling")
    acquired, holder = try_acquire_op_lease(_PASS_LOCK)
    if not acquired:
        return {"ran": False, "reason": "already_running"}
    try:
        return _run_pass(runner or RunnerClient())
    finally:
        release_op_lease(_PASS_LOCK, holder)


def _awaits_verification(row: dict, decisions: Any, current_mode: str) -> bool:
    if row.get("state") != "error" or current_mode != MODE_AUTO:
        return False
    return decisions.history_for_app(row["id"]).get("last_reason") == _REASON_UNVERIFIED


def _run_pass(runner: RunnerClient) -> dict[str, Any]:
    from src.repositories import data_app_scaling_decisions_repo, data_apps_repo

    current_mode = mode()
    current_policy = policy()
    decisions = data_app_scaling_decisions_repo()
    run_id = uuid.uuid4().hex
    changed: list[dict[str, Any]] = []
    evaluated = 0

    for row in data_apps_repo().list(include_drafts=False):
        if row.get("kind") == "linked" or row.get("repo_mode") == "linked":
            continue
        if row.get("state") != "running" and not _awaits_verification(row, decisions, current_mode):
            continue
        try:
            outcome = _review_app(row, runner, decisions, run_id, current_mode, current_policy)
        except Exception:
            logger.exception("autoscaling: reviewing %s failed", row.get("slug"))
            continue
        if outcome is None:
            continue
        evaluated += 1
        if outcome:
            changed.append(outcome)

    notified = _notify(run_id, current_mode, changed) if current_mode != MODE_DRY_RUN else 0
    return {
        "ran": True,
        "run_id": run_id,
        "mode": current_mode,
        "evaluated": evaluated,
        "actions": len(changed),
        "applied": sum(1 for item in changed if item["applied"]),
        "notified": notified,
    }


def _review_app(
    row: dict,
    runner: RunnerClient,
    decisions: Any,
    run_id: str,
    current_mode: str,
    current_policy: autoscaling.Policy,
) -> dict[str, Any] | None:
    from src.audit_helpers import log_safe

    history = decisions.history_for_app(row["id"])
    if history.get("last_reason") == _REASON_UNVERIFIED:
        if current_mode != MODE_AUTO:
            return None
        verified, pending_item = _verify_unverified_resize(row, runner, decisions, run_id, current_mode, history)
        if not verified:
            return None
        if pending_item is not None or row.get("state") != "running":
            return pending_item
        history = decisions.history_for_app(row["id"])
    signals = _collect(row, runner, history)
    if signals is None:
        return None
    size_name, _ = sizes.resolve(row)
    criticality = row.get("criticality") or autoscaling.DEFAULT_CRITICALITY
    decision = autoscaling.decide(size_name, criticality, signals, current_policy)

    applied = False
    attempted = False
    reason = decision.reason
    record = dict(
        app_id=row["id"],
        run_id=run_id,
        mode=current_mode,
        criticality=criticality,
        classification=decision.classification,
        action=decision.action,
        from_size=decision.current_size,
        to_size=decision.target_size,
        signals=_signals_dict(signals),
    )
    if decision.action in (autoscaling.ACTION_SCALE_UP, autoscaling.ACTION_SCALE_DOWN) and current_mode == MODE_AUTO:
        decision_id = decisions.add(**record, reason=reason, applied=True)
        attempted = True
        try:
            applied, outcome = _apply(row, decision.target_size, size_name, criticality)
        except Exception:
            logger.exception("autoscaling: applying %s to %s raised", decision.target_size, row["slug"])
            applied, outcome = _stored_size(row["slug"]) == decision.target_size, "apply_error"
        if not applied or outcome == _REASON_UNVERIFIED:
            reason = outcome
            try:
                decisions.update_outcome(decision_id, applied=applied, reason=reason)
            except Exception:
                logger.exception("autoscaling: could not record the outcome of %s for %s", outcome, row["slug"])
    else:
        decisions.add(**record, reason=reason, applied=False)
    if applied:
        log_safe(
            user_id=None,
            action=_AUDIT_APPLIED,
            resource=f"data_app:{row['slug']}",
            params={"from": decision.current_size, "to": decision.target_size, "run_id": run_id},
        )
    if decision.action == autoscaling.ACTION_NONE:
        return {}
    repeated = (
        decision.action == autoscaling.ACTION_NEEDS_HUMAN
        and history.get("last_action") == autoscaling.ACTION_NEEDS_HUMAN
        and history.get("last_reason") == reason
    )
    if repeated:
        return {}
    return {
        "name": row.get("name") or row["slug"],
        "action": decision.action,
        "applied": applied,
        "attempted": attempted,
        "reason": reason,
        "from_size": decision.current_size,
        "to_size": decision.target_size,
    }


def _signals_dict(signals: autoscaling.Signals) -> dict[str, Any]:
    return {
        "running": signals.running,
        "oom_kills": signals.oom_kills,
        "restarts": signals.restarts,
        "restart_count": signals.restart_count,
        "started_at": signals.started_at,
        "mem_used_pct": signals.mem_used_pct,
        "cpu_used_pct": signals.cpu_used_pct,
        "error_log_hits": signals.error_log_hits,
        "views_7d": signals.views_7d,
        "log_fingerprint": signals.log_fingerprint,
        "sigkill_hits": signals.sigkill_hits,
    }
