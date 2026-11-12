from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from src.ops_export import runner, settings
from src.ops_export.schemas import OpsExportState, OpsExportStatus, OpsExportTableStatus


def _label(cfg: dict[str, Any], state: dict[str, Any], token_set: bool) -> OpsExportState:
    if not cfg["enabled"]:
        return "disabled"
    if not token_set or not cfg["endpoint"] or not cfg["bucket"] or not cfg["instance_slug"]:
        return "not_configured"
    if state.get("paused"):
        return "paused"
    if int(state.get("consecutive_failures") or 0) > 0:
        return "failing"
    return "ok" if state.get("last_success_at") else "pending"


def build() -> OpsExportStatus:
    from src.repositories import ops_export_repo, system_secrets_repo

    cfg = settings.settings()
    state = ops_export_repo().state()
    token_set = system_secrets_repo().has(settings.VAULT_TOKEN)
    due = runner.due_at(state, cfg) if cfg["instance_slug"] else None
    return OpsExportStatus(
        enabled=cfg["enabled"],
        state=_label(cfg, state, token_set),
        provisioned_at=state.get("provisioned_at"),
        endpoint_host=urlsplit(cfg["endpoint"]).hostname if cfg["endpoint"] else None,
        bucket=cfg["bucket"] or None,
        project_id=cfg["project_id"] or None,
        instance=cfg["instance_slug"] or None,
        token_set=token_set,
        include_recent=cfg["include_recent"],
        interval_hours=cfg["interval_hours"],
        window_days=cfg["window_days"],
        last_attempt_at=state.get("last_attempt_at"),
        last_success_at=state.get("last_success_at"),
        last_error_class=state.get("last_error_class"),
        consecutive_failures=int(state.get("consecutive_failures") or 0),
        paused=bool(state.get("paused")),
        next_due_at=due,
        tables={
            name: OpsExportTableStatus.model_validate(outcome)
            for name, outcome in sorted((state.get("tables") or {}).items())
        },
    )
