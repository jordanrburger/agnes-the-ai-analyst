from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Literal

from src.data_apps import alerts as app_alerts
from src.repositories import data_apps_repo

logger = logging.getLogger(__name__)

_MAX_ROUNDS = 3
_RETRY_S = 1.0
_WAIT_S = 0.5


def _pending_key(slug: str) -> str:
    return f"dataapp:reload-pending:{slug}"


def _running_key(slug: str) -> str:
    return f"dataapp:reload-running:{slug}"


def _ttl() -> int:
    from app.api.data_apps import op_lease_ttl_s

    return max(1, int(op_lease_ttl_s()))


def _mark(key: str) -> None:
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination

    try:
        coordination().kv_set(key, "1", ttl_s=_ttl())
    except CoordinationUnavailable:
        logger.warning("could not record %s", key, exc_info=True)


def _clear(key: str) -> bool | None:
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination

    try:
        return coordination().kv_delete(key) is not None
    except CoordinationUnavailable:
        return None


def _is_marked(key: str) -> bool | None:
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination

    try:
        return coordination().kv_get(key) is not None
    except CoordinationUnavailable:
        return None


def reload_running(slug: str) -> bool:
    return bool(_is_marked(_running_key(slug)))


def clear_pending_reload(slug: str) -> None:
    _clear(_pending_key(slug))


def pause_for_reload() -> None:
    time.sleep(_WAIT_S)


def _restart(row: dict) -> bool:
    from app.api.data_apps import (
        _await_container_ready,
        _deploy_wait_seconds,
        recorded_deployment,
        redeploy_current,
    )

    repo = data_apps_repo()
    try:
        repo.set_state(row["id"], "deploying", "reloading")
        with recorded_deployment(row, sha=row.get("deployed_sha") or "", trigger="code-save", triggered_by=""):
            redeploy_current(row)
        readiness = _await_container_ready(row["slug"], _deploy_wait_seconds())
        if readiness == "ready":
            repo.set_state(row["id"], "running")
        elif readiness == "failed":
            app_alerts.mark_error(
                repo,
                row["id"],
                "container exited during deploy",
                reason_code="container_exited_during_deploy",
            )
        return True
    except Exception as exc:
        logger.exception("draft reload failed for data app %s", row.get("slug"))
        try:
            app_alerts.mark_error(repo, row["id"], getattr(exc, "detail", None) or str(exc), reported_by_deploy=True)
        except Exception:
            logger.exception("could not record the reload failure for data app %s", row.get("slug"))
        return False


def _run_reloads(draft_id: str, slug: str, holder: str) -> None:
    from app.api.data_apps import REACHABLE_STATES, release_op_lease

    _mark(_running_key(slug))
    try:
        for round_ in range(_MAX_ROUNDS):
            taken = _clear(_pending_key(slug))
            if not (taken or (taken is None and round_ == 0)):
                return
            row = data_apps_repo().get(draft_id)
            if not row or row.get("state") not in REACHABLE_STATES or not _restart(row):
                return
    finally:
        _clear(_running_key(slug))
        release_op_lease(slug, holder)


def _reload_when_free(draft_id: str, slug: str) -> None:
    from app.api.data_apps import try_acquire_op_lease

    deadline = time.monotonic() + _ttl()
    while _is_marked(_pending_key(slug)) is not False:
        acquired, holder = try_acquire_op_lease(slug)
        if acquired:
            _run_reloads(draft_id, slug, holder)
            return
        if time.monotonic() >= deadline:
            logger.warning("draft %s: no restart after a save, the draft stayed busy", slug)
            return
        time.sleep(_RETRY_S)


def _start(target: Callable[..., None], *args: str) -> None:
    threading.Thread(target=target, args=args, name=f"draft-reload-{args[-1]}", daemon=True).start()


def reload_draft(draft_row: dict, *, actor_id: str) -> Literal["restart", "none"]:
    try:
        from app.api.data_apps import REACHABLE_STATES

        current = data_apps_repo().get(draft_row["id"]) or draft_row
        if current.get("state") not in REACHABLE_STATES:
            return "none"
        _mark(_pending_key(current["slug"]))
        _start(_reload_when_free, current["id"], current["slug"])
        return "restart"
    except Exception:
        logger.exception("could not start the reload of draft %s for %s", draft_row.get("slug"), actor_id)
        return "none"
