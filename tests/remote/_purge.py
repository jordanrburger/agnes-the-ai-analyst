from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import httpx

from tests.remote._client import RemoteClient, brief, error_code, json_or_none
from tests.remote._config import ENV_RUN_ID, ENV_TOKEN, MISSING_ENV_REASON, RUN_PREFIX_RE, load_config
from tests.remote._seed import CLEANUP_OK_STATUSES

EXIT_CLEAN = 0
EXIT_LEFTOVERS = 1
EXIT_UNUSABLE = 2
ARTIFACTS_PATH = "/api/artifacts"
AGENTS_PATH = "/api/admin/agents"
DESIGN_SYSTEMS_PATH = "/api/design-systems"
DIGESTS_PATH = "/api/admin/knowledge-digests"
STORE_ENTITIES_PATH = "/api/store/entities"
CONTRIBUTED_SKILLS_PATH = "/api/admin/contributed-skills"
SEMANTIC_SOURCES_PATH = "/api/admin/semantic-sources"
SEMANTIC_MODELS_PATH = "/api/admin/semantic-models"
METRICS_PATH = "/api/metrics"
ADMIN_METRICS_PATH = "/api/admin/metrics"
MEMORY_DOMAINS_PATH = "/api/admin/memory-domains"
PACKAGES_PATH = "/api/admin/data-packages"
COLLECTIONS_PATH = "/api/collections"
MCP_SOURCES_PATH = "/api/admin/mcp-sources"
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
ADMIN_REQUIRED = "admin_required"
KIND_UNAVAILABLE = ((503, "storage_unavailable"), (501, "requires_postgres_backend"))
ROUTE_NOT_FOUND = 404
DESIGN_SYSTEMS_LIMIT = 200
MEMORY_DOMAINS_LIMIT = 200
STORE_PAGE = 100
MANUAL_SOURCE = "manual"
DETACHED = "detached"
ALREADY_DETACHED = "already_detached"
DETACH_BODY = {"confirm_detach": True}
DETACH_UNAVAILABLE = ((501, "requires_postgres_backend"),)
UPLOAD_KIND = "upload"
UPLOAD_PROVENANCE = "ossie_upload"


class PurgeError(RuntimeError):
    pass


@dataclass(frozen=True)
class Resource:
    label: str
    delete_path: str
    trash_path: str | None = None
    detach_path: str | None = None
    owner_path: str | None = None


@dataclass
class PurgeResult:
    removed: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    leftovers: list[str] = field(default_factory=list)


def sql_prefix(prefix: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", prefix.lower())


def _parsed(response: httpx.Response, path: str, key: str | None = None) -> list:
    if response.status_code != 200:
        raise PurgeError(f"cannot list {path}: {brief(response)}")
    body = json_or_none(response)
    if key is not None:
        body = body.get(key) if isinstance(body, dict) else None
    if not isinstance(body, list):
        raise PurgeError(f"cannot list {path}: unexpected response shape")
    return [row for row in body if isinstance(row, dict)]


def _rows(admin: RemoteClient, path: str, params: dict[str, object] | None = None, key: str | None = None) -> list:
    return _parsed(admin.get(path, params=params), path, key)


def _unavailable(response: httpx.Response, codes: tuple[tuple[int, str], ...]) -> bool:
    body = json_or_none(response)
    if not isinstance(body, dict):
        return False
    detail = body.get("detail")
    if response.status_code == ROUTE_NOT_FOUND and isinstance(detail, str):
        return True
    code = detail.get("error") if isinstance(detail, dict) else body.get("error")
    return (response.status_code, code) in codes


def _kind_rows(
    admin: RemoteClient,
    path: str,
    params: dict[str, object] | None = None,
    key: str | None = None,
    codes: tuple[tuple[int, str], ...] = KIND_UNAVAILABLE,
) -> list:
    response = admin.get(path, params=params)
    return [] if _unavailable(response, codes) else _parsed(response, path, key)


def _capped(rows: list, limit: int, path: str) -> list:
    if len(rows) >= limit:
        raise PurgeError(f"cannot list {path}: {len(rows)} rows reach the page limit, the inventory may be incomplete")
    return rows


def _starts(value: object, prefix: str) -> bool:
    return isinstance(value, str) and value.lower().startswith(prefix.lower())


def _prefixed(prefix: str, *values: object) -> bool:
    return any(_starts(value, form) for value in values for form in (prefix, sql_prefix(prefix)))


def _all_artifacts(admin: RemoteClient) -> list[dict]:
    rows: list[dict] = []
    while True:
        params = {"view": "instance", "include_trashed": "true", "limit": ARTIFACTS_PAGE, "offset": len(rows)}
        response = admin.get(ARTIFACTS_PATH, params=params)
        if _unavailable(response, ARTIFACTS_UNAVAILABLE):
            return []
        if response.status_code == 403 and error_code(response) == ADMIN_REQUIRED:
            raise PurgeError(
                f"cannot list {ARTIFACTS_PATH}: {ENV_TOKEN} is refused the instance-wide view (403 admin_required), "
                "so it is not a full-surface admin token; a narrowed CLI token (agnes init or agnes auth login) "
                "cannot purge other people's artifacts. Mint one with scripts/rc/mint_admin_pat.py; "
                f"{brief(response)}"
            )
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


def _agents(admin: RemoteClient, prefix: str) -> list[Resource]:
    return [
        Resource(f"agent {row.get('slug')} ({row['id']})", f"{AGENTS_PATH}/{row['id']}")
        for row in _kind_rows(admin, AGENTS_PATH, key="rows")
        if _prefixed(prefix, row.get("slug"), row.get("name"))
        or (_prefixed(prefix, row.get("owner_email")) and not row.get("is_default"))
    ]


def _design_systems(admin: RemoteClient, prefix: str) -> list[Resource]:
    rows = _capped(
        _kind_rows(admin, DESIGN_SYSTEMS_PATH, key="data", codes=ARTIFACTS_UNAVAILABLE),
        DESIGN_SYSTEMS_LIMIT,
        DESIGN_SYSTEMS_PATH,
    )
    return [
        Resource(f"design system {row.get('slug')} ({row['id']})", f"{DESIGN_SYSTEMS_PATH}/{row['id']}")
        for row in rows
        if _prefixed(prefix, row.get("slug"), row.get("name"), row.get("owner_email"))
    ]


def _digests(admin: RemoteClient, prefix: str) -> list[Resource]:
    return [
        Resource(f"knowledge digest {row.get('slug')} ({row['id']})", f"{DIGESTS_PATH}/{row['id']}")
        for row in _kind_rows(admin, DIGESTS_PATH, key="items")
        if _prefixed(prefix, row.get("slug"), row.get("title"))
    ]


def _all_store_entities(admin: RemoteClient) -> list[dict]:
    rows: list[dict] = []
    while True:
        response = admin.get(STORE_ENTITIES_PATH, params={"skip": len(rows), "limit": STORE_PAGE})
        if not rows and _unavailable(response, KIND_UNAVAILABLE):
            return []
        page = _parsed(response, STORE_ENTITIES_PATH, "items")
        rows += page
        if not page or len(rows) >= int((json_or_none(response) or {}).get("total") or 0):
            return rows


def _store_entities(admin: RemoteClient, prefix: str) -> list[Resource]:
    return [
        Resource(
            f"store {row.get('type')} {row.get('name')} ({row['id']})",
            f"{STORE_ENTITIES_PATH}/{row['id']}?hard=true",
        )
        for row in _all_store_entities(admin)
        if _prefixed(prefix, row.get("name"), row.get("title"))
    ]


def _contributed_skills(admin: RemoteClient, prefix: str) -> list[Resource]:
    return [
        Resource(f"contributed skill {row['name']}", f"{CONTRIBUTED_SKILLS_PATH}/{row['name']}")
        for row in _kind_rows(admin, CONTRIBUTED_SKILLS_PATH, key="plugins")
        if _prefixed(prefix, row.get("name"))
    ]


def _semantic_sources(admin: RemoteClient, prefix: str) -> list[Resource]:
    return [
        Resource(
            f"semantic source {row.get('name')} ({row['id']})",
            f"{SEMANTIC_SOURCES_PATH}/{row['id']}",
            owner_path=f"{SEMANTIC_SOURCES_PATH}/{row['id']}",
        )
        for row in _prefixed_sources(admin, prefix)
    ]


def _prefixed_sources(admin: RemoteClient, prefix: str) -> list[dict]:
    rows = _kind_rows(admin, SEMANTIC_SOURCES_PATH, {"enabled_only": "false"})
    return [row for row in rows if _prefixed(prefix, row.get("name"))]


def _upload_scopes(admin: RemoteClient, prefix: str) -> set[tuple[str, str]]:
    return {
        (UPLOAD_PROVENANCE, row["owned_model_source_ref"])
        for row in _prefixed_sources(admin, prefix)
        if row.get("kind") == UPLOAD_KIND and row.get("owned_model_source_ref")
    }


def _source_owned(row: dict) -> bool:
    return row.get("source") != MANUAL_SOURCE and row.get("sync_mode") != DETACHED


def _semantic_models(admin: RemoteClient, prefix: str) -> list[Resource]:
    upload_scopes = _upload_scopes(admin, prefix)
    return [
        Resource(
            f"semantic model {row['slug']} ({row.get('source')})",
            f"{SEMANTIC_MODELS_PATH}/{row['id']}",
            detach_path=f"{SEMANTIC_MODELS_PATH}/{row['id']}/detach" if _source_owned(row) else None,
        )
        for row in _kind_rows(admin, SEMANTIC_MODELS_PATH)
        if _prefixed(prefix, row.get("slug"), row.get("name"))
        or (row.get("source"), row.get("source_ref")) in upload_scopes
    ]


def _metrics(admin: RemoteClient, prefix: str) -> list[Resource]:
    return [
        Resource(f"metric {row['id']}", f"{ADMIN_METRICS_PATH}/{row['id']}")
        for row in _kind_rows(admin, METRICS_PATH, key="metrics")
        if _prefixed(prefix, row.get("name"), *str(row.get("id") or "").split("/"))
    ]


def _memory_domains(admin: RemoteClient, prefix: str) -> list[Resource]:
    rows = _capped(
        _kind_rows(admin, MEMORY_DOMAINS_PATH, {"search": prefix}), MEMORY_DOMAINS_LIMIT, MEMORY_DOMAINS_PATH
    )
    return [
        Resource(f"memory domain {row.get('slug')} ({row['id']})", f"{MEMORY_DOMAINS_PATH}/{row['id']}")
        for row in rows
        if _prefixed(prefix, row.get("slug"), row.get("name"))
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


def _mcp_sources(admin: RemoteClient, prefix: str) -> list[Resource]:
    return [
        Resource(f"MCP source {row.get('name')} ({row['id']})", f"{MCP_SOURCES_PATH}/{row['id']}")
        for row in _kind_rows(admin, MCP_SOURCES_PATH)
        if _prefixed(prefix, row.get("name"))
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
        or (_starts(row.get("name"), prefix) and str(row.get("email") or "").lower().endswith("@example.com"))
    ]


def _groups(admin: RemoteClient, prefix: str) -> list[Resource]:
    return [
        Resource(f"group {row['name']} ({row['id']})", f"{GROUPS_PATH}/{row['id']}")
        for row in _rows(admin, GROUPS_PATH)
        if _starts(row.get("name"), prefix)
    ]


KINDS: tuple[Callable[[RemoteClient, str], list[Resource]], ...] = (
    _artifacts,
    _agents,
    _design_systems,
    _digests,
    _store_entities,
    _contributed_skills,
    _semantic_models,
    _semantic_sources,
    _metrics,
    _memory_domains,
    _packages,
    _collections,
    _mcp_sources,
    _tokens,
    _users,
    _groups,
)


def find(admin: RemoteClient, prefix: str) -> list[Resource]:
    return [resource for kind in KINDS for resource in kind(admin, prefix)]


def _detach_refused(admin: RemoteClient, resource: Resource) -> httpx.Response | None:
    if resource.detach_path is None:
        return None
    response = admin.post(resource.detach_path, json=DETACH_BODY)
    if response.status_code == 200 or error_code(response) == ALREADY_DETACHED:
        return None
    return response


def _source_kept(admin: RemoteClient, resource: Resource) -> str | None:
    if resource.owner_path is None:
        return None
    current = admin.get(resource.owner_path)
    if current.status_code != 200:
        return f"{resource.label}: {brief(current)}"
    body = json_or_none(current)
    owned = body.get("owned_model_count") if isinstance(body, dict) else None
    if owned:
        return f"{resource.label}: still owns {owned} semantic model(s) that nothing else could remove"
    return None


def _remove(admin: RemoteClient, resource: Resource) -> httpx.Response:
    return admin.delete(resource.delete_path)


def purge(admin: RemoteClient, prefix: str) -> PurgeResult:
    if not RUN_PREFIX_RE.match(prefix):
        raise PurgeError(
            f"refusing to purge with prefix {prefix!r}: the run id must be letters and digits only, or a "
            "workflow's gh-<run id>-<attempt>[-baseline|-<role>-<shard>] (never gh alone), so that no other run's prefix starts with it"
        )
    result = PurgeResult()
    deferred: dict[str, str] = {}
    for resource in find(admin, prefix):
        if resource.trash_path is not None:
            trashed = admin.delete(resource.trash_path)
            if trashed.status_code not in CLEANUP_OK_STATUSES:
                result.failures.append(f"{resource.label}: {brief(trashed)}")
                continue
        refused = _detach_refused(admin, resource)
        if refused is not None:
            reason = f"{resource.label}: {brief(refused)}"
            if _unavailable(refused, DETACH_UNAVAILABLE):
                deferred[resource.label] = reason
            else:
                result.failures.append(reason)
            continue
        kept = _source_kept(admin, resource)
        if kept is not None:
            result.failures.append(kept)
            continue
        response = _remove(admin, resource)
        if response.status_code in CLEANUP_OK_STATUSES:
            result.removed.append(resource.label)
        else:
            result.failures.append(f"{resource.label}: {brief(response)}")
    result.leftovers = [resource.label for resource in find(admin, prefix)]
    result.failures += [reason for label, reason in deferred.items() if label in result.leftovers]
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Remove everything a release regression run left on an instance: artifacts, agents (their tokens "
            "are revoked with them), design systems, knowledge digests, store entities (hard delete), "
            "contributed skills, semantic models and sources (every model an upload source owns is detached and "
            "deleted first, which prunes its metrics, glossary terms and column metadata), metrics, "
            "memory domains, "
            "data packages, collections, MCP sources, PATs, users (hard delete, matched by email or display name) and "
            "groups (with their grants) whose name, "
            f"slug, title or owner starts with rcqa-<{ENV_RUN_ID}>- or, for SQL-safe names such as metrics and "
            f"semantic models, with rcqa_<{ENV_RUN_ID}>_. Every kind is listed before anything is removed. "
            "Issue reports cannot be deleted, so they are not covered. "
            f"Reads AGNES_RC_URL, AGNES_RC_TOKEN and {ENV_RUN_ID} like tests/remote. Exit 0 when nothing with "
            "the prefix is left, 1 when something is, 2 when the instance cannot be listed."
        )
    )
    parser.add_argument("--dry-run", action="store_true", help="list what would be removed and remove nothing")
    args = parser.parse_args(argv)
    if not os.environ.get(ENV_RUN_ID, "").strip():
        print(f"purge: {ENV_RUN_ID} must name the run to remove", file=sys.stderr)
        return EXIT_UNUSABLE
    cfg = load_config()
    if not cfg.configured or cfg.base_url is None:
        print(f"purge: {MISSING_ENV_REASON}", file=sys.stderr)
        return EXIT_UNUSABLE
    if not RUN_PREFIX_RE.match(cfg.prefix):
        print(
            f"purge: {ENV_RUN_ID} must be letters and digits only, or "
            f"gh-<run id>-<attempt>[-<role>-<shard>], got {cfg.run_id!r}",
            file=sys.stderr,
        )
        return EXIT_UNUSABLE
    with RemoteClient(cfg.base_url, cfg.admin_token, cfg.http_timeout_s, label="admin") as admin:
        try:
            if args.dry_run:
                found = find(admin, cfg.prefix)
                for resource in found:
                    print(f"would remove {resource.label}")
                print(f"purge {cfg.prefix}: {len(found)} would be removed (dry run)")
                return EXIT_CLEAN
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
