from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from src.ops_export import settings

ENQUEUE_KEY_PROVISION = "ops-export-provision"
ENQUEUE_KEY_MANUAL = "ops-export-manual"
JOB_KIND = "ops-export"
MIN_BOOTSTRAP_TOKEN_CHARS = 32
VAULT_KEY_HINT = "set AGNES_VAULT_KEY on the server before storing secrets"


class Refused(Exception):
    def __init__(self, status_code: int, error: str, hint: str | None = None) -> None:
        super().__init__(error)
        self.status_code = status_code
        self.error = error
        self.hint = hint

    def detail(self) -> dict[str, str]:
        out = {"error": self.error}
        if self.hint:
            out["hint"] = self.hint
        return out


def bootstrap_token_matches(presented: str) -> bool:
    import hmac
    import os

    expected = os.environ.get("AGNES_BOOTSTRAP_TOKEN") or ""
    if len(expected) < MIN_BOOTSTRAP_TOKEN_CHARS:
        return False
    return hmac.compare_digest(presented.encode("utf-8"), expected.encode("utf-8"))


def repo_dependency() -> Any:
    from src.repositories import ops_export_repo

    return ops_export_repo()


def validate_destination(
    endpoint: str | None = None,
    bucket: str | None = None,
    instance_slug: str | None = None,
    project_id: str | None = None,
) -> None:
    if endpoint is not None:
        try:
            settings.storage_hosts(endpoint)
        except settings.EndpointRefused as exc:
            raise Refused(422, "endpoint_refused", str(exc)) from exc
    if bucket is not None and not settings.valid_bucket(bucket):
        raise Refused(422, "invalid_bucket", "a Storage bucket id such as in.c-<name>")
    if instance_slug is not None and not settings.valid_slug(instance_slug):
        raise Refused(422, "invalid_instance_slug", "lower-case letters, digits and hyphens")
    if project_id is not None and not settings.valid_project_id(project_id):
        raise Refused(422, "invalid_project_id", "the Storage project id, digits only")


def require_project_id(token: str, project_id: str) -> None:
    if settings.is_pat(token) and not project_id:
        raise Refused(
            422,
            "project_id_required",
            "a personal access token (kbc_pat_...) needs the Storage project id; send project_id with the provisioning call",
        )


def store_token(token: str) -> None:
    from app.secrets_vault import VaultKeyNotConfiguredError
    from src.repositories import system_secrets_repo

    try:
        system_secrets_repo().upsert(settings.VAULT_TOKEN, token)
    except VaultKeyNotConfiguredError as exc:
        raise Refused(409, "vault_key_not_configured", VAULT_KEY_HINT) from exc


def _write_section(section: str, patch: dict[str, Any]) -> None:
    from app.instance_config import reset_cache
    from app.instance_overlay import overlay_path, write_overlay_sections

    path = overlay_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    write_overlay_sections(path, {section: patch})
    reset_cache()


def _write_overlay_locked(values: dict[str, Any], *, enable_if_unset: bool) -> bool:
    patch = dict(values)
    enabled_by_provision = enable_if_unset and settings.explicit_enabled() is None
    if enabled_by_provision:
        patch["enabled"] = True
    _write_section(settings.SECTION, patch)
    return enabled_by_provision


def _enable_product_events(instance_slug: str) -> bool:
    from src.product_events import sink

    if settings.explicit_enabled("product_events") is not None:
        return False
    patch: dict[str, Any] = {"enabled": True}
    if not sink.settings()["instance_slug"]:
        patch["instance_slug"] = instance_slug
    _write_section("product_events", patch)
    return True


def provision(
    *,
    endpoint: str,
    bucket: str,
    instance_slug: str,
    token: str,
    project_id: str = "",
    interval_hours: int | None = None,
    product_events: bool = False,
    require_unprovisioned: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    from app.instance_config import get_value
    from app.instance_overlay import overlay_write_lock
    from src.repositories import jobs_repo, ops_export_repo

    project_id = project_id.strip()
    validate_destination(endpoint, bucket, instance_slug, project_id)
    require_project_id(token, project_id)
    repo = ops_export_repo()
    values: dict[str, Any] = {
        "endpoint": endpoint.strip(),
        "bucket": bucket,
        "instance_slug": instance_slug,
        "project_id": project_id,
    }
    if interval_hours is not None:
        values["interval_hours"] = interval_hours
    if product_events and get_value(settings.SECTION, "include_product_events", default=None) is None:
        values["include_product_events"] = True
    with overlay_write_lock:
        if settings.explicit_enabled() is False:
            raise Refused(409, "opted_out", "ops_export.enabled is false on this instance")
        if require_unprovisioned and repo.state().get("provisioned_at") is not None:
            raise Refused(
                409,
                "already_provisioned",
                "the destination is fixed once provisioned; the operator's provisioning call re-points it",
            )
        previous = settings.settings()
        store_token(token)
        enabled_by_provision = _write_overlay_locked(values, enable_if_unset=True)
        events_enabled_by_provision = product_events and _enable_product_events(instance_slug)
        if any(previous[key] != str(values[key]) for key in ("endpoint", "bucket", "instance_slug", "project_id")):
            repo.reset_run_state()
        repo.set_state(provisioned_at=now or datetime.now(UTC), provisioned_slug=instance_slug)
    job = jobs_repo().enqueue(JOB_KIND, {"force": True, "trigger": "provision"}, idempotency_key=ENQUEUE_KEY_PROVISION)
    return {
        "enabled_by_provision": enabled_by_provision,
        "product_events_enabled_by_provision": events_enabled_by_provision,
        "job_id": str(job["id"]) if job else None,
    }


def clear_token() -> None:
    from app.instance_overlay import overlay_write_lock
    from src.repositories import system_secrets_repo

    with overlay_write_lock:
        _write_overlay_locked({"enabled": False}, enable_if_unset=False)
        system_secrets_repo().delete(settings.VAULT_TOKEN)
