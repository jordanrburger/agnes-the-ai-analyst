from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException

from src.directory.sources.hr import (
    HR_KINDS,
    REQUIRED_KEYS,
    SCIM_KIND,
    HrError,
    hr_settings,
    secret_name,
    validate_source_settings,
    webhook_secret_name,
)

SCIM_TOKEN_DAYS_DEFAULT = 365
SCIM_TOKEN_DAYS_MAX = 730


def invalid(code: str, message: str, field: str | None = None, status: int = 422) -> HTTPException:
    detail: dict[str, Any] = {"error": code, "message": message}
    if field:
        detail["field"] = field
    return HTTPException(status_code=status, detail=detail)


def write_config(name: str, values: dict[str, Any]) -> None:
    from app.api.admin import _overlay_write_lock, _write_overlay_sections
    from app.instance_config import reset_cache
    from app.secrets import _state_dir

    config_path = _state_dir() / "instance.yaml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    with _overlay_write_lock:
        reset_cache()
        _write_overlay_sections(config_path, {"directory": {"sources": {name: values}}})
        reset_cache()


def clear_config(name: str) -> None:
    import yaml

    from app.api.admin import _overlay_write_lock
    from app.instance_config import reset_cache
    from app.secrets import _state_dir

    config_path = _state_dir() / "instance.yaml"
    with _overlay_write_lock:
        reset_cache()
        if config_path.exists():
            data = yaml.safe_load(config_path.read_text()) or {}
            sources = (data.get("directory") or {}).get("sources") or {}
            if name in sources:
                del sources[name]
                config_path.write_text(yaml.dump(data, default_flow_style=False, sort_keys=False))
        reset_cache()


def config_of(name: str) -> dict[str, Any] | None:
    settings = hr_settings(name)
    if settings is None:
        return None
    return {
        "name": name,
        "kind": settings.kind,
        "base_url": settings.base_url,
        "tenant": settings.tenant,
        "username": settings.username,
        "client_id": settings.client_id,
        "company_id": settings.company_id,
        "interval_minutes": settings.interval_minutes,
        "delivery": settings.delivery,
        "daily_check_at": settings.daily_check_at,
        "show_future_hires": settings.show_future_hires,
        "request_budget": settings.request_budget,
    }


def secret_state(name: str) -> dict[str, bool]:
    from src.repositories import system_secrets_repo

    vault = system_secrets_repo()
    return {"secret_set": vault.has(secret_name(name)), "webhook_secret_set": vault.has(webhook_secret_name(name))}


def store_secret(name: str, value: str, *, webhook: bool = False) -> None:
    from app.secrets_vault import can_store_secrets
    from src.repositories import system_secrets_repo

    if not can_store_secrets():
        raise invalid("vault_not_ready", "The secret vault has no key, so a secret cannot be stored.", status=409)
    system_secrets_repo().upsert(webhook_secret_name(name) if webhook else secret_name(name), value)


def create_source(name: str, values: dict[str, Any], secret: str | None) -> None:
    from src.repositories import directory_hr_repo

    clean = {k: v for k, v in values.items() if v is not None}
    problem = validate_source_settings(name, clean)
    if problem is not None:
        raise invalid("directory_source_invalid", problem[1], problem[0])
    missing = [key for key in REQUIRED_KEYS[clean["kind"]] if key not in clean]
    if missing:
        raise invalid("directory_source_invalid", f"A {clean['kind']} source needs {', '.join(missing)}.", missing[0])
    repo = directory_hr_repo()
    if repo.name_taken(name):
        raise invalid("directory_source_exists", f"A source named {name!r} already exists.", "name", status=409)
    if secret:
        store_secret(name, secret)
    write_config(name, clean)
    repo.ensure_source(name, clean["kind"])


def update_source(name: str, values: dict[str, Any], rank: int | None) -> None:
    from app.instance_config import get_value
    from src.repositories import directory_repo

    stored = get_value("directory", "sources", name, default=None)
    if hr_settings(name) is None or not isinstance(stored, dict):
        raise invalid("directory_source_not_found", f"No HR or SCIM source named {name!r}.", status=404)
    changes = {k: v for k, v in values.items() if v is not None}
    problem = validate_source_settings(name, {**stored, **changes})
    if problem is not None:
        raise invalid("directory_source_invalid", problem[1], problem[0])
    if changes:
        write_config(name, changes)
    if rank is not None and not directory_repo().set_source_rank(name, rank):
        raise invalid("directory_source_not_found", f"No HR or SCIM source named {name!r}.", status=404)


def remove_source(name: str) -> dict[str, Any]:
    from src.repositories import directory_hr_repo, system_secrets_repo

    repo = directory_hr_repo()
    header = repo.header(name)
    if header is None:
        raise invalid("directory_source_not_found", f"No HR or SCIM source named {name!r}.", status=404)
    settings = hr_settings(name)
    if header.get("webhook_id") and settings is not None and settings.kind == "hris:personio":
        try:
            remove_webhook(name)
        except HrError:
            pass
    removed = repo.remove_source(name)
    vault = system_secrets_repo()
    vault.delete(secret_name(name))
    vault.delete(webhook_secret_name(name))
    revoke_scim_tokens(name)
    clear_config(name)
    return removed or {"source": name, "removed_emails": []}


def _scim_account(name: str) -> dict[str, Any]:
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import user_groups_repo, users_repo
    from src.service_accounts import SERVICE_ACCOUNT_EMAIL_DOMAIN

    email = f"directory-scim-{name}@{SERVICE_ACCOUNT_EMAIL_DOMAIN}"
    repo = users_repo()
    found = repo.get_by_email(email)
    if found:
        return found
    admin_group = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    account_id = str(uuid.uuid4())
    repo.create_service_account(
        id=account_id,
        email=email,
        name=f"SCIM {name}",
        owner_group_id=admin_group["id"] if admin_group else None,
        purpose=f"Pushes people to the directory source {name} over SCIM.",
    )
    return repo.get_by_id(account_id)


def revoke_scim_tokens(name: str) -> int:
    from src.repositories import access_token_repo, users_repo
    from src.service_accounts import SERVICE_ACCOUNT_EMAIL_DOMAIN

    account = users_repo().get_by_email(f"directory-scim-{name}@{SERVICE_ACCOUNT_EMAIL_DOMAIN}")
    if not account:
        return 0
    tokens = access_token_repo()
    revoked = 0
    for token in tokens.list_for_user(account["id"], include_revoked=False):
        tokens.revoke(token["id"])
        revoked += 1
    return revoked


def issue_scim_token(name: str, expires_in_days: int) -> dict[str, Any]:
    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    settings = hr_settings(name)
    if settings is None or settings.kind != SCIM_KIND:
        raise invalid("directory_source_not_found", f"No SCIM source named {name!r}.", status=404)
    account = _scim_account(name)
    revoke_scim_tokens(name)
    token_id = str(uuid.uuid4())
    lifetime = timedelta(days=expires_in_days)
    token = create_access_token(
        user_id=account["id"],
        email=account["email"],
        token_id=token_id,
        typ="pat",
        expires_delta=lifetime,
        extra_claims={"scope": f"directory-scim:{name}"},
    )
    access_token_repo().create(
        id=token_id,
        user_id=account["id"],
        name=f"directory-scim:{name}",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        expires_at=datetime.now(UTC) + lifetime,
    )
    return {
        "token": token,
        "token_id": token_id,
        "scope": f"directory-scim:{name}",
        "expires_at": datetime.now(UTC) + lifetime,
        "account_id": account["id"],
    }


def scim_endpoint() -> str:
    from app.instance_config import get_public_url

    return f"{get_public_url()}/scim/v2"


def webhook_url(name: str) -> str:
    from app.instance_config import get_public_url

    base = get_public_url()
    if not base:
        raise invalid(
            "public_url_missing",
            "Set server.public_url first: Personio needs the address it will deliver to.",
            status=409,
        )
    return f"{base}/api/directory/sources/{name}/webhook"


def register_webhook(name: str) -> dict[str, Any]:
    from src.directory.sources import personio
    from src.repositories import directory_hr_repo, system_secrets_repo

    settings = hr_settings(name)
    if settings is None or settings.kind != "hris:personio":
        raise invalid("directory_source_not_found", f"No Personio source named {name!r}.", status=404)
    vault = system_secrets_repo()
    secret = vault.get(secret_name(name))
    if not secret:
        raise invalid("secret_missing", "Set the client secret of this source first.", status=409)
    url = webhook_url(name)
    repo = directory_hr_repo()
    header = repo.header(name) or {}
    if header.get("webhook_id"):
        raise invalid("webhook_exists", "A webhook is already registered; remove it first.", status=409)
    created = personio.register_webhook(settings, secret, url)
    signing = ((created.get("signing") or {}).get("active_secret") or {}).get("value")
    webhook_id = created["id"]
    try:
        if not signing:
            raise HrError("bad_response", "Personio returned no signing secret; the webhook was left as it is.")
        store_secret(name, signing, webhook=True)
        repo.set_webhook(name, webhook_id)
    except Exception:
        if not created["adopted"]:
            try:
                personio.delete_webhook(settings, secret, webhook_id)
            finally:
                raise
        raise
    return {"webhook_id": webhook_id, "url": url}


def ping_webhook(name: str) -> dict[str, Any]:
    from src.directory.sources import personio
    from src.repositories import directory_hr_repo, system_secrets_repo

    settings = hr_settings(name)
    header = directory_hr_repo().header(name) or {}
    secret = system_secrets_repo().get(secret_name(name))
    if settings is None or not header.get("webhook_id") or not secret:
        raise invalid("webhook_missing", "No webhook is registered for this source.", status=409)
    result = personio.ping_webhook(settings, secret, header["webhook_id"])
    directory_hr_repo().set_ping(name)
    return {"is_delivered": bool(result.get("is_delivered")), "status_code": result.get("status_code")}


def remove_webhook(name: str) -> bool:
    from src.directory.sources import personio
    from src.repositories import directory_hr_repo, system_secrets_repo

    settings = hr_settings(name)
    repo = directory_hr_repo()
    header = repo.header(name) or {}
    secret = system_secrets_repo().get(secret_name(name))
    if settings is None or not header.get("webhook_id"):
        return False
    if secret:
        try:
            personio.delete_webhook(settings, secret, header["webhook_id"])
        except HrError as error:
            if error.code != "not_found":
                raise
    repo.set_webhook(name, None)
    system_secrets_repo().delete(webhook_secret_name(name))
    return True


def kind_of(name: str) -> str | None:
    from src.repositories import directory_hr_repo

    header = directory_hr_repo().header(name)
    return header["kind"] if header and header["kind"] in (*HR_KINDS, SCIM_KIND) else None


REDELIVER_MAX_DAYS = 30


def _webhook_context(name: str):
    from src.repositories import directory_hr_repo, system_secrets_repo

    settings = hr_settings(name)
    header = directory_hr_repo().header(name) or {}
    secret = system_secrets_repo().get(secret_name(name))
    if settings is None or not header.get("webhook_id") or not secret:
        raise invalid("webhook_missing", "No webhook is registered for this source.", status=409)
    return settings, secret, header["webhook_id"]


def rotate_webhook(name: str) -> str:
    from src.directory.sources import personio

    settings, secret, webhook_id = _webhook_context(name)
    new_secret = personio.rotate_webhook_secret(settings, secret, webhook_id)
    store_secret(name, new_secret, webhook=True)
    return webhook_id


def redeliver_webhook(name: str, since: datetime) -> dict[str, Any]:
    from src.directory.sources import personio

    earliest = datetime.now(UTC) - timedelta(days=REDELIVER_MAX_DAYS)
    aware = since if since.tzinfo else since.replace(tzinfo=UTC)
    if aware < earliest:
        raise invalid(
            "since_too_old", f"Personio resends events from the last {REDELIVER_MAX_DAYS} days only.", "since"
        )
    settings, secret, webhook_id = _webhook_context(name)
    result = personio.redeliver_webhook(settings, secret, webhook_id, aware)
    return {"webhook_id": webhook_id, "redelivery_id": result.get("redelivery_id"), "total": result.get("total")}
