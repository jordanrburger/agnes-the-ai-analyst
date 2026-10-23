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


def validate_destination(endpoint: str, bucket: str, instance_slug: str) -> None:
    try:
        settings.storage_hosts(endpoint)
    except settings.EndpointRefused as exc:
        raise Refused(422, "endpoint_refused", str(exc)) from exc
    if not settings.valid_bucket(bucket):
        raise Refused(422, "invalid_bucket", "a Storage bucket id such as in.c-<name>")
    if not settings.valid_slug(instance_slug):
        raise Refused(422, "invalid_instance_slug", "lower-case letters, digits and hyphens")


def store_token(token: str) -> None:
    from app.secrets_vault import VaultKeyNotConfiguredError
    from src.repositories import system_secrets_repo

    try:
        system_secrets_repo().upsert(settings.VAULT_TOKEN, token)
    except VaultKeyNotConfiguredError as exc:
        raise Refused(409, "vault_key_not_configured", VAULT_KEY_HINT) from exc


def write_settings(values: dict[str, Any], *, enable_if_unset: bool) -> bool:
    from app.instance_config import reset_cache
    from app.instance_overlay import overlay_write_lock, write_overlay_sections
    from app.secrets import _state_dir

    config_path = _state_dir() / "instance.yaml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    with overlay_write_lock:
        patch = dict(values)
        enabled_by_provision = enable_if_unset and settings.explicit_enabled() is None
        if enabled_by_provision:
            patch["enabled"] = True
        write_overlay_sections(config_path, {settings.SECTION: patch})
        reset_cache()
    return enabled_by_provision


def provision(
    *,
    endpoint: str,
    bucket: str,
    instance_slug: str,
    token: str,
    interval_hours: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    from src.repositories import jobs_repo, ops_export_repo

    validate_destination(endpoint, bucket, instance_slug)
    if settings.explicit_enabled() is False:
        raise Refused(409, "opted_out", "ops_export.enabled is false on this instance")
    repo = ops_export_repo()
    store_token(token)
    values: dict[str, Any] = {"endpoint": endpoint.strip(), "bucket": bucket, "instance_slug": instance_slug}
    if interval_hours is not None:
        values["interval_hours"] = interval_hours
    enabled_by_provision = write_settings(values, enable_if_unset=True)
    repo.set_state(provisioned_at=now or datetime.now(UTC))
    job = jobs_repo().enqueue(JOB_KIND, {"force": True, "trigger": "provision"}, idempotency_key=ENQUEUE_KEY_PROVISION)
    return {"enabled_by_provision": enabled_by_provision, "job_id": str(job["id"]) if job else None}
