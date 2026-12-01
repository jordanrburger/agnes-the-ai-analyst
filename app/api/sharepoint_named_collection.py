from __future__ import annotations

import re
import secrets

from fastapi import HTTPException

from src.plain_text import has_visible_character
from src.repositories import file_corpora_repo


def collection_slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:80].strip("-") or "sharepoint"


def named_collection_name(raw: str) -> str:
    name = raw.strip()
    if not has_visible_character(name):
        raise HTTPException(
            status_code=400,
            detail={
                "error": "collection_name_empty",
                "message": "a collection needs a name with at least one visible character.",
            },
        )
    return name


def create_named_collection(*, name: str, created_by: str, connection_name: str | None = None) -> str:
    repo = file_corpora_repo()
    slug = collection_slug(name)
    description = f"SharePoint · {connection_name.strip()}" if (connection_name or "").strip() else None
    try:
        return repo.create(name=name, slug=slug, description=description, created_by=created_by)
    except Exception as exc:  # noqa: BLE001
        err = str(exc).lower()
        if "unique" not in err and "duplicate" not in err and "constraint" not in err:
            raise
        return repo.create(
            name=name, slug=f"{slug}-{secrets.token_hex(4)}", description=description, created_by=created_by
        )
