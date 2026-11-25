from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException

from src.directory.sources.hr import SCIM_KIND, hr_settings, validate_source_settings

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


def create_source(name: str, values: dict[str, Any]) -> None:
    from src.repositories import directory_hr_repo

    clean = {k: v for k, v in values.items() if v is not None}
    problem = validate_source_settings(name, clean)
    if problem is not None:
        raise invalid("directory_source_invalid", problem[1], problem[0])
    repo = directory_hr_repo()
    if repo.name_taken(name):
        raise invalid("directory_source_exists", f"A source named {name!r} already exists.", "name", status=409)
    write_config(name, clean)
    repo.ensure_source(name)


def update_source(name: str, rank: int) -> None:
    from src.repositories import directory_repo

    if hr_settings(name) is None or not directory_repo().set_source_rank(name, rank):
        raise invalid("directory_source_not_found", f"No SCIM source named {name!r}.", status=404)


def remove_source(name: str) -> dict[str, Any]:
    from src.repositories import directory_hr_repo

    repo = directory_hr_repo()
    removed = repo.remove_source(name)
    if removed is None:
        raise invalid("directory_source_not_found", f"No SCIM source named {name!r}.", status=404)
    revoke_scim_tokens(name)
    clear_config(name)
    return removed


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


@contextmanager
def _rotation_lock(name: str) -> Iterator[None]:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    key = f"directory_scim_token:{name}"
    with get_engine().connect() as conn:
        conn.execute(sa.text("SELECT pg_advisory_lock(hashtext(:k))"), {"k": key})
        conn.commit()
        try:
            yield
        finally:
            conn.execute(sa.text("SELECT pg_advisory_unlock(hashtext(:k))"), {"k": key})
            conn.commit()


def issue_scim_token(name: str, expires_in_days: int) -> dict[str, Any]:
    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    settings = hr_settings(name)
    if settings is None or settings.kind != SCIM_KIND:
        raise invalid("directory_source_not_found", f"No SCIM source named {name!r}.", status=404)
    account = _scim_account(name)
    with _rotation_lock(name):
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


def kind_of(name: str) -> str | None:
    from src.repositories import directory_hr_repo

    header = directory_hr_repo().header(name)
    return header["kind"] if header and header["kind"] == SCIM_KIND else None
