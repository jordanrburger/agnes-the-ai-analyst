from __future__ import annotations

import logging
import threading
from typing import Literal

from src.data_apps import alerts as app_alerts
from src.repositories import data_apps_repo

logger = logging.getLogger(__name__)


def _redeploy_in_background(row: dict, slug: str, holder: str) -> None:
    from app.api.data_apps import recorded_deployment, redeploy_current, release_op_lease

    repo = data_apps_repo()
    try:
        with recorded_deployment(row, sha=row.get("deployed_sha") or "", trigger="code-save", triggered_by=""):
            redeploy_current(row)
    except Exception as exc:
        logger.exception("draft reload failed for data app %s", slug)
        try:
            app_alerts.mark_error(repo, row["id"], getattr(exc, "detail", None) or str(exc), reported_by_deploy=True)
        except Exception:
            logger.exception("could not record the reload failure for data app %s", slug)
    finally:
        release_op_lease(slug, holder)


def _runs_hot(draft_row: dict) -> bool:
    try:
        from src.data_apps.code_store import has_dev_configs
        from src.data_apps.git_repos import resolve_ref

        parent = data_apps_repo().get(draft_row["parent_app_id"]) if draft_row.get("parent_app_id") else None
        head = resolve_ref(parent["slug"], f"refs/heads/{draft_row.get('draft_branch') or ''}") if parent else None
        if not head:
            return False
        return has_dev_configs(parent["slug"], head) and has_dev_configs(parent["slug"], f"{head}^")
    except Exception:
        return False


def reload_draft(draft_row: dict, *, actor_id: str) -> Literal["hot", "restart"]:
    if _runs_hot(draft_row) and (data_apps_repo().get(draft_row["id"]) or draft_row).get("state") == "running":
        return "hot"
    try:
        from app.api.data_apps import REACHABLE_STATES, release_op_lease, try_acquire_op_lease

        slug = draft_row["slug"]
        current = data_apps_repo().get(draft_row["id"]) or draft_row
        if current.get("state") not in REACHABLE_STATES:
            return "restart"
        acquired, holder = try_acquire_op_lease(slug)
        if not acquired:
            return "restart"
        try:
            data_apps_repo().set_state(current["id"], "deploying", "reloading")
            threading.Thread(
                target=_redeploy_in_background,
                args=(current, slug, holder),
                name=f"draft-reload-{slug}",
                daemon=True,
            ).start()
        except Exception:
            release_op_lease(slug, holder)
            raise
    except Exception:
        logger.exception("could not start the reload of draft %s for %s", draft_row.get("slug"), actor_id)
    return "restart"
