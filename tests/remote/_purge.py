from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import httpx

from tests.remote._client import RemoteClient, brief, json_or_none
from tests.remote._config import ENV_RUN_ID, MISSING_ENV_REASON, load_config
from tests.remote._seed import CLEANUP_OK_STATUSES

EXIT_CLEAN = 0
EXIT_LEFTOVERS = 1
EXIT_UNUSABLE = 2
ARTIFACTS_PATH = "/api/artifacts"
PACKAGES_PATH = "/api/admin/data-packages"
COLLECTIONS_PATH = "/api/collections"
ADMIN_TOKENS_PATH = "/auth/admin/tokens"
USERS_PATH = "/api/users"
GROUPS_PATH = "/api/admin/groups"
PACKAGES_LIMIT = 5000
USERS_LIMIT = 10000
TOKENS_PAGE = 1000
ARTIFACTS_PAGE = 200
ARTIFACTS_UNAVAILABLE = (
    (404, "artifacts_disabled"),
    (503, "storage_unavailable"),
    (501, "requires_postgres_backend"),
)
ROUTE_NOT_FOUND = 404
RUN_PREFIX_RE = re.compile(r"^rcqa-[A-Za-z0-9]+-$")


class PurgeError(RuntimeError):
    pass


@dataclass(frozen=True)
class Resource:
    label: str
    delete_path: str
    trash_path: str | None = None


@dataclass
class PurgeResult:
    removed: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    leftovers: list[str] = field(default_factory=list)


def _rows(admin: RemoteClient, path: str, params: dict[str, object] | None = None, key: str | None = None) -> list:
    response = admin.get(path, params=params)
    if response.status_code != 200:
        raise PurgeError(f"cannot list {path}: {brief(response)}")
    body = json_or_none(response)
    if key is not None:
        body = body.get(key) if isinstance(body, dict) else None
    if not isinstance(body, list):
        raise PurgeError(f"cannot list {path}: unexpected response shape")
    return [row for row in body if isinstance(row, dict)]


def _capped(rows: list, limit: int, path: str) -> list:
    if len(rows) >= limit:
        raise PurgeError(f"cannot list {path}: {len(rows)} rows reach the page limit, the inventory may be incomplete")
    return rows


def _starts(value: object, prefix: str) -> bool:
    return isinstance(value, str) and value.lower().startswith(prefix.lower())


def _artifacts_unavailable(response: httpx.Response) -> bool:
    body = json_or_none(response)
    if not isinstance(body, dict):
        return False
    detail = body.get("detail")
    if response.status_code == ROUTE_NOT_FOUND and isinstance(detail, str):
        return True
    code = detail.get("error") if isinstance(detail, dict) else body.get("error")
    return (response.status_code, code) in ARTIFACTS_UNAVAILABLE


def _all_artifacts(admin: RemoteClient) -> list[dict]:
    rows: list[dict] = []
    while True:
        params = {"view": "instance", "include_trashed": "true", "limit": ARTIFACTS_PAGE, "offset": len(rows)}
        response = admin.get(ARTIFACTS_PATH, params=params)
        if _artifacts_unavailable(response):
            return []
        if response.status_code != 200:
            raise PurgeError(f"cannot list {ARTIFACTS_PATH}: {brief(response)}")
        body = json_or_none(response)
        page = body.get("data") if isinstance(body, dict) else None
        if not isinstance(page, list):
            raise PurgeError(f"cannot list {ARTIFACTS_PATH}: unexpected response shape")
        rows += [row for row in page if isinstance(row, dict)]
        if len(page) < ARTIFACTS_PAGE:
            return rows


def _artifacts(admin: RemoteClient, prefix: str) -> list[Resource]:
    return [
        Resource(
            f"artifact {row.get('title')} ({row['id']})",
            f"{ARTIFACTS_PATH}/{row['id']}/purge",
            None if row.get("status") == "trashed" else f"{ARTIFACTS_PATH}/{row['id']}",
        )
        for row in _all_artifacts(admin)
        if _starts(row.get("title"), prefix) or _starts(row.get("owner_email"), prefix)
    ]


def _packages(admin: RemoteClient, prefix: str) -> list[Resource]:
    return [
        Resource(f"data package {row['name']} ({row['id']})", f"{PACKAGES_PATH}/{row['id']}")
        for row in _capped(
            _rows(admin, PACKAGES_PATH, {"search": prefix, "limit": PACKAGES_LIMIT}), PACKAGES_LIMIT, PACKAGES_PATH
        )
        if _starts(row.get("name"), prefix)
    ]


def _collections(admin: RemoteClient, prefix: str) -> list[Resource]:
    return [
        Resource(f"collection {row['name']} ({row['id']})", f"{COLLECTIONS_PATH}/{row['id']}")
        for row in _rows(admin, COLLECTIONS_PATH, key="items")
        if _starts(row.get("name"), prefix)
    ]


def _all_tokens(admin: RemoteClient) -> list[dict]:
    rows: list[dict] = []
    while True:
        page = _rows(admin, ADMIN_TOKENS_PATH, {"limit": TOKENS_PAGE, "offset": len(rows)})
        rows += page
        if len(page) < TOKENS_PAGE:
            return rows


def _tokens(admin: RemoteClient, prefix: str) -> list[Resource]:
    return [
        Resource(f"PAT {row['name']} ({row['id']})", f"{ADMIN_TOKENS_PATH}/{row['id']}")
        for row in _all_tokens(admin)
        if not row.get("revoked_at") and (_starts(row.get("user_email"), prefix) or _starts(row.get("name"), prefix))
    ]


def _users(admin: RemoteClient, prefix: str) -> list[Resource]:
    return [
        Resource(f"user {row['email']} ({row['id']})", f"{USERS_PATH}/{row['id']}?hard=true")
        for row in _capped(_rows(admin, USERS_PATH, {"search": prefix, "limit": USERS_LIMIT}), USERS_LIMIT, USERS_PATH)
        if _starts(row.get("email"), prefix)
    ]


def _groups(admin: RemoteClient, prefix: str) -> list[Resource]:
    return [
        Resource(f"group {row['name']} ({row['id']})", f"{GROUPS_PATH}/{row['id']}")
        for row in _rows(admin, GROUPS_PATH)
        if _starts(row.get("name"), prefix)
    ]


KINDS: tuple[Callable[[RemoteClient, str], list[Resource]], ...] = (
    _artifacts,
    _packages,
    _collections,
    _tokens,
    _users,
    _groups,
)


def find(admin: RemoteClient, prefix: str) -> list[Resource]:
    return [resource for kind in KINDS for resource in kind(admin, prefix)]


def purge(admin: RemoteClient, prefix: str) -> PurgeResult:
    if not RUN_PREFIX_RE.match(prefix):
        raise PurgeError(
            f"refusing to purge with prefix {prefix!r}: the run id must be letters and digits only, "
            "so that no other run's prefix starts with it"
        )
    result = PurgeResult()
    for resource in find(admin, prefix):
        if resource.trash_path is not None:
            trashed = admin.delete(resource.trash_path)
            if trashed.status_code not in CLEANUP_OK_STATUSES:
                result.failures.append(f"{resource.label}: {brief(trashed)}")
                continue
        response = admin.delete(resource.delete_path)
        if response.status_code in CLEANUP_OK_STATUSES:
            result.removed.append(resource.label)
        else:
            result.failures.append(f"{resource.label}: {brief(response)}")
    result.leftovers = [resource.label for resource in find(admin, prefix)]
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Remove everything a release regression run left on an instance: artifacts, data packages, collections, "
            "PATs, users (hard delete) and groups (with their grants) whose name or email starts with "
            f"rcqa-<{ENV_RUN_ID}>-. Agents are owner-only and are not removed. Reads AGNES_RC_URL, "
            f"AGNES_RC_TOKEN and {ENV_RUN_ID} like tests/remote. Exit 0 when nothing with the prefix is left, "
            "1 when something is, 2 when the instance cannot be listed."
        )
    )
    parser.parse_args(argv)
    if not os.environ.get(ENV_RUN_ID, "").strip():
        print(f"purge: {ENV_RUN_ID} must name the run to remove", file=sys.stderr)
        return EXIT_UNUSABLE
    cfg = load_config()
    if not cfg.configured or cfg.base_url is None:
        print(f"purge: {MISSING_ENV_REASON}", file=sys.stderr)
        return EXIT_UNUSABLE
    if not RUN_PREFIX_RE.match(cfg.prefix):
        print(f"purge: {ENV_RUN_ID} must be letters and digits only, got {cfg.run_id!r}", file=sys.stderr)
        return EXIT_UNUSABLE
    with RemoteClient(cfg.base_url, cfg.admin_token, cfg.http_timeout_s, label="admin") as admin:
        try:
            result = purge(admin, cfg.prefix)
        except PurgeError as exc:
            print(f"purge: {exc}", file=sys.stderr)
            return EXIT_UNUSABLE
    for label in result.removed:
        print(f"removed {label}")
    for line in result.failures:
        print(f"NOT removed {line}")
    for label in result.leftovers:
        print(f"still present {label}")
    print(f"purge {cfg.prefix}: {len(result.removed)} removed, {len(result.leftovers)} left")
    return EXIT_LEFTOVERS if result.leftovers or result.failures else EXIT_CLEAN


if __name__ == "__main__":
    sys.exit(main())
