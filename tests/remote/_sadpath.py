from __future__ import annotations

import time
from collections.abc import Callable, Iterable

from tests.remote._client import RemoteClient, brief, json_or_none
from tests.remote._config import get_config
from tests.remote._seed import Seeder, SeedError

REGISTRY_PATH = "/api/admin/registry"
DERIVED_TABLE_PREFIX = "collection_"
JOBS_PATH = "/api/jobs"
PURGE_JOB_KIND = "collections-purge"
JOB_ACCEPTED = 202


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


def _owned_rows(admin: RemoteClient, collection_ids: tuple[str, ...]) -> list[dict]:
    rows = registry_rows(admin)
    owned = set(collection_table_ids(rows, collection_ids))
    return [t for t in rows if str(t.get("id")) in owned]


def _purge_action(admin: RemoteClient, collection_ids: tuple[str, ...]) -> Callable[[], None]:
    def run() -> None:
        owned = _owned_rows(admin, collection_ids)
        if not owned:
            return
        failures = [
            f"{t['id']}: registered under {t.get('bucket')!r}, not a collection this test created"
            for t in owned
            if t.get("bucket") not in collection_ids
        ]
        for corpus_id in sorted({str(t["bucket"]) for t in owned if t.get("bucket") in collection_ids}):
            response = admin.post(JOBS_PATH, json={"kind": PURGE_JOB_KIND, "payload": {"corpus_id": corpus_id}})
            if response.status_code != JOB_ACCEPTED:
                failures.append(f"{PURGE_JOB_KIND} {corpus_id}: {brief(response)}")
        if failures:
            raise SeedError("; ".join(failures))
        cfg = get_config()
        deadline = time.monotonic() + cfg.view_wait_s
        while left := [str(t["id"]) for t in _owned_rows(admin, collection_ids)]:
            if time.monotonic() > deadline:
                raise SeedError(f"still registered {cfg.view_wait_s:.0f}s after {PURGE_JOB_KIND}: {left}")
            time.sleep(cfg.poll_interval_s)

    return run


def track_tables(admin: RemoteClient, seeder: Seeder, *collection_ids: str) -> None:
    owners = tuple(c for c in collection_ids if c)
    seeder.register_cleanup(f"registry tables of collections {list(owners)}", _purge_action(admin, owners))
