from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from src.mcp_catalog import catalog_entry_by_slug, catalog_family, load_catalog, match_catalog_entry

POPULARITY_MIN_USERS = 3
POPULAR_TOP_N = 3

_CATALOG_ICON_DIR = Path(__file__).resolve().parents[1] / "web" / "static" / "icons" / "mcp"


def source_catalog_entry(source: dict[str, Any]) -> dict[str, Any] | None:
    slug = source.get("catalog_slug")
    if slug:
        entry = catalog_entry_by_slug(str(slug))
        if entry is not None:
            return entry
    entry = match_catalog_entry(source.get("url"))
    if entry is not None:
        return entry
    name = str(source.get("name") or "").strip().lower()
    return next((e for e in load_catalog() if name and e["name"].lower() == name), None)


def catalog_logo(entry: dict[str, Any] | None) -> str | None:
    slug = entry["slug"] if entry else None
    if not slug or not (_CATALOG_ICON_DIR / f"{slug}.svg").is_file():
        return None
    return f"/static/icons/mcp/{quote(str(slug), safe='')}.svg"


def source_logo(source: dict[str, Any]) -> str | None:
    return catalog_logo(source_catalog_entry(source))


def source_key(source: dict[str, Any]) -> str:
    family = catalog_family(source_catalog_entry(source))
    return f"family:{family}" if family else f"source:{source['id']}"


def credential_key(connection: str) -> str:
    return f"credential:{connection}"


def _oauth_user_ids(source_id: str) -> set[str]:
    from src.repositories import mcp_source_oauth_clients_repo, mcp_user_oauth_tokens_repo

    now = datetime.now(UTC)
    has_client: bool | None = None
    users: set[str] = set()
    for row in mcp_user_oauth_tokens_repo().list_for_source(source_id):
        expires_at = row.get("expires_at")
        if expires_at is not None and expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at is None or expires_at > now:
            users.add(row["user_id"])
            continue
        if not row.get("has_refresh_token"):
            continue
        if has_client is None:
            has_client = mcp_source_oauth_clients_repo().get(source_id) is not None
        if has_client:
            users.add(row["user_id"])
    return users


def source_user_ids(source: dict[str, Any]) -> set[str]:
    if (source.get("auth_method") or "").lower() == "oauth":
        return _oauth_user_ids(source["id"])
    from src.repositories import per_user_secrets_repo

    return set(per_user_secrets_repo().list_for_source(source["id"]))


def credential_user_ids(connection_key: str) -> set[str]:
    from src.repositories import RequiresPostgresBackend, source_user_credentials_repo

    try:
        return set(source_user_credentials_repo().list_connected_user_ids(connection_key))
    except RequiresPostgresBackend:
        return set()


def visible_count(user_ids: set[str]) -> int | None:
    count = len(user_ids)
    return count if count >= POPULARITY_MIN_USERS else None


def popular_keys(counts: dict[str, int]) -> set[str]:
    eligible = sorted(
        ((key, count) for key, count in counts.items() if count >= POPULARITY_MIN_USERS),
        key=lambda item: (-item[1], item[0]),
    )
    return {key for key, _ in eligible[:POPULAR_TOP_N]}


@dataclass(frozen=True)
class InstancePopularity:
    user_ids: dict[str, set[str]]
    popular: frozenset[str]

    def user_count(self, key: str) -> int | None:
        return visible_count(self.user_ids.get(key, set()))

    def is_popular(self, key: str) -> bool:
        return key in self.popular


def instance_popularity() -> InstancePopularity:
    from app.api.source_credentials import SUPPORTED_CONNECTIONS
    from src.repositories import mcp_sources_repo
    from src.wallet.access_classify import without_purchased

    user_ids: dict[str, set[str]] = {}
    for source in without_purchased(mcp_sources_repo().list_all(enabled_only=True)):
        if (source.get("scope") or "shared").lower() != "per_user":
            continue
        user_ids.setdefault(source_key(source), set()).update(source_user_ids(source))
    for connection in SUPPORTED_CONNECTIONS:
        user_ids[credential_key(connection)] = credential_user_ids(connection)
    counts = {key: len(users) for key, users in user_ids.items()}
    return InstancePopularity(user_ids=user_ids, popular=frozenset(popular_keys(counts)))
