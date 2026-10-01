from __future__ import annotations

from collections.abc import Callable, Iterable

from tests.remote._client import RemoteClient, brief, json_or_none
from tests.remote._seed import CLEANUP_OK_STATUSES, Seeder, SeedError

REGISTRY_PATH = "/api/admin/registry"
DERIVED_TABLE_PREFIX = "collection_"


def registry_rows(admin: RemoteClient) -> list[dict]:
    response = admin.get(REGISTRY_PATH)
    if response.status_code != 200:
        raise SeedError(f"admin registry listing; {brief(response)}")
    body = json_or_none(response) or {}
    tables = body.get("tables") if isinstance(body, dict) else body
    return [t for t in tables or [] if isinstance(t, dict)]


def collection_table_ids(rows: Iterable[dict], collection_ids: Iterable[str]) -> list[str]:
    owners = {c for c in collection_ids if c}
    if not owners:
        return []
    prefixes = tuple(f"{DERIVED_TABLE_PREFIX}{c}_" for c in owners)
    return sorted(
        {
            str(t.get("id"))
            for t in rows
            if t.get("id") and (t.get("bucket") in owners or str(t.get("id")).startswith(prefixes))
        }
    )


def _unregister_action(admin: RemoteClient, collection_ids: tuple[str, ...]) -> Callable[[], None]:
    def run() -> None:
        failures = []
        for table_id in collection_table_ids(registry_rows(admin), collection_ids):
            response = admin.delete(f"{REGISTRY_PATH}/{table_id}")
            if response.status_code not in CLEANUP_OK_STATUSES:
                failures.append(f"{table_id}: {brief(response)}")
        if failures:
            raise SeedError("; ".join(failures))

    return run


def track_tables(admin: RemoteClient, seeder: Seeder, *collection_ids: str) -> None:
    owners = tuple(c for c in collection_ids if c)
    seeder.register_cleanup(f"registry tables of collections {list(owners)}", _unregister_action(admin, owners))
