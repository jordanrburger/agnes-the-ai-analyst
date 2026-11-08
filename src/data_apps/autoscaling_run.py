from __future__ import annotations

import logging
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from app.instance_config import get_value
from src.data_apps import autoscaling, sizes
from src.data_apps.runner_client import RunnerClient, RunnerError, RunnerUnavailable

logger = logging.getLogger(__name__)

MODE_DRY_RUN = "dry_run"
MODE_NOTIFY_ONLY = "notify_only"
MODE_AUTO = "auto"
MODES = (MODE_DRY_RUN, MODE_NOTIFY_ONLY, MODE_AUTO)

_ERROR_LOG_RE = re.compile(r"Traceback \(most recent call last\)|MemoryError|Out of memory|\bKilled\b")
_LOG_TAIL = 300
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
    from src.repositories import data_app_usage_repo

    try:
        summary = data_app_usage_repo().summary(app_id, since=datetime.now(UTC).date() - timedelta(days=7))
    except Exception:
        logger.warning("autoscaling: usage lookup failed for app %s", app_id, exc_info=True)
        return None
    return int(summary.get("opens", 0))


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
    return autoscaling.Signals(
        running=bool(stats.get("running")),
        oom_kills=1 if stats.get("oom_killed") else 0,
        restarts=int(stats.get("restart_count") or 0),
        mem_used_pct=stats.get("mem_used_pct"),
        cpu_used_pct=stats.get("cpu_used_pct"),
        error_log_hits=len(_ERROR_LOG_RE.findall(tail or "")),
        views_7d=_views_7d(row["id"]),
        deploying=row.get("state") in ("deploying", "building"),
        **_history_fields(history),
    )


def _history_fields(history: dict[str, Any]) -> dict[str, Any]:
    return {
        "resizes_today": history["resizes_today"],
        "seconds_since_last_resize": history["seconds_since_last_resize"],
        "consecutive_pressure_runs": history["consecutive_pressure_runs"],
    }


def _apply(row: dict, target: str) -> tuple[bool, str]:
    from app.api.data_apps import redeploy_current
    from src.repositories import data_apps_repo

    repo = data_apps_repo()
    previous = row.get("size")
    repo.set_size(row["slug"], target)
    try:
        redeploy_current(repo.get_by_slug(row["slug"]))
    except Exception:
        logger.exception("autoscaling: redeploy of %s at %s failed; restoring the previous size", row["slug"], target)
        repo.set_size(row["slug"], previous)
        return False, "redeploy_failed"
    return True, "applied"


def _admin_ids() -> list[str]:
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    if not group:
        return []
    members = user_group_members_repo().list_members_for_group(group["id"])
    return [m["id"] for m in members if m.get("active", True) and m.get("kind") in (None, "person", "human")]


def _wording(item: dict[str, Any], current_mode: str) -> str:
    verb = {
        autoscaling.ACTION_SCALE_UP: "scaled up" if item["applied"] else "would scale up",
        autoscaling.ACTION_SCALE_DOWN: "scaled down" if item["applied"] else "would scale down",
        autoscaling.ACTION_NEEDS_HUMAN: "needs a person to look at",
    }[item["action"]]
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

    from src.audit_helpers import log_safe
    from src.repositories import data_app_scaling_decisions_repo, data_apps_repo

    current_mode = mode()
    current_policy = policy()
    runner = runner or RunnerClient()
    decisions = data_app_scaling_decisions_repo()
    run_id = uuid.uuid4().hex
    changed: list[dict[str, Any]] = []
    evaluated = 0

    for row in data_apps_repo().list(include_drafts=False):
        if row.get("kind") == "linked" or row.get("repo_mode") == "linked" or row.get("state") != "running":
            continue
        history = decisions.history_for_app(row["id"])
        signals = _collect(row, runner, history)
        if signals is None:
            continue
        evaluated += 1
        size_name, _ = sizes.resolve(row)
        criticality = row.get("criticality") or autoscaling.DEFAULT_CRITICALITY
        decision = autoscaling.decide(size_name, criticality, signals, current_policy)

        applied = False
        reason = decision.reason
        if (
            decision.action in (autoscaling.ACTION_SCALE_UP, autoscaling.ACTION_SCALE_DOWN)
            and current_mode == MODE_AUTO
        ):
            applied, outcome = _apply(row, decision.target_size)
            if not applied:
                reason = outcome

        decisions.add(
            app_id=row["id"],
            run_id=run_id,
            mode=current_mode,
            criticality=criticality,
            classification=decision.classification,
            action=decision.action,
            reason=reason,
            from_size=decision.current_size,
            to_size=decision.target_size,
            applied=applied,
            signals=_signals_dict(signals),
        )
        if applied:
            log_safe(
                user_id=None,
                action=_AUDIT_APPLIED,
                resource=f"data_app:{row['slug']}",
                params={"from": decision.current_size, "to": decision.target_size, "run_id": run_id},
            )
        if decision.action != autoscaling.ACTION_NONE:
            changed.append(
                {
                    "name": row.get("name") or row["slug"],
                    "action": decision.action,
                    "applied": applied,
                    "reason": reason,
                    "from_size": decision.current_size,
                    "to_size": decision.target_size,
                }
            )

    notified = _notify(run_id, current_mode, changed)
    return {
        "ran": True,
        "run_id": run_id,
        "mode": current_mode,
        "evaluated": evaluated,
        "actions": len(changed),
        "applied": sum(1 for item in changed if item["applied"]),
        "notified": notified,
    }


def _signals_dict(signals: autoscaling.Signals) -> dict[str, Any]:
    return {
        "running": signals.running,
        "oom_kills": signals.oom_kills,
        "restarts": signals.restarts,
        "mem_used_pct": signals.mem_used_pct,
        "cpu_used_pct": signals.cpu_used_pct,
        "error_log_hits": signals.error_log_hits,
        "views_7d": signals.views_7d,
    }
