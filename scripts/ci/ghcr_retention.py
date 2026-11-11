from __future__ import annotations

import argparse
import base64
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime

API = "https://api.github.com"
REGISTRY = "https://ghcr.io"
MANIFEST_ACCEPT = ", ".join(
    (
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    )
)
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


class RetentionError(RuntimeError):
    pass


class BudgetExhausted(RuntimeError):
    pass


ATTEMPTS = 5
NETWORK_ERROR = 599


def retry_after_seconds(value: str) -> float:
    try:
        return max(float(value), 0.0)
    except ValueError:
        return max((parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds(), 0.0)


def backoff_seconds(status: int, headers: dict[str, str], body: bytes, attempt: int) -> float | None:
    if status not in (403, 429):
        return None
    if headers.get("retry-after"):
        return max(retry_after_seconds(headers["retry-after"]), 1.0)
    if headers.get("x-ratelimit-remaining") == "0":
        return max(float(headers.get("x-ratelimit-reset", "0")) - time.time(), 0) + 5
    if status == 429 or b"rate limit" in body.lower():
        return min(60.0 * attempt, 300.0)
    return None


@dataclass(frozen=True)
class Version:
    id: int
    digest: str
    created_at: datetime
    tags: tuple[str, ...]


@dataclass(frozen=True)
class Policy:
    cutoff: datetime
    protected_tags: frozenset[str]
    protected_prefixes: tuple[str, ...]

    def protects(self, version: Version) -> bool:
        return any(tag in self.protected_tags or tag.startswith(self.protected_prefixes) for tag in version.tags)

    def keeps(self, version: Version) -> bool:
        return bool(version.tags) and (version.created_at >= self.cutoff or self.protects(version))


@dataclass(frozen=True)
class Plan:
    kept: tuple[Version, ...]
    delete_tagged: tuple[Version, ...]
    delete_untagged: tuple[Version, ...]


def plan(
    versions: Iterable[Version], policy: Policy, children_of: Callable[[Iterable[Version]], dict[str, set[str]]]
) -> Plan:
    versions = list(versions)
    kept = {v.id: v for v in versions if policy.keeps(v)}
    referenced: set[str] = set()
    inspected: set[int] = set()
    pending = [v for v in versions if v.id in kept or v.created_at >= policy.cutoff]
    while pending:
        inspected.update(v.id for v in pending)
        for digests in children_of(pending).values():
            referenced |= digests
        pending = [v for v in versions if v.id not in inspected and v.digest in referenced]
        kept.update({v.id: v for v in pending if v.tags})
    newest_first = sorted((v for v in versions if v.id not in kept), key=lambda v: (v.created_at, v.id), reverse=True)
    delete_tagged = tuple(v for v in newest_first if v.tags)
    delete_untagged = tuple(
        v for v in newest_first if not v.tags and v.created_at < policy.cutoff and v.digest not in referenced
    )
    return Plan(tuple(kept.values()), delete_tagged, delete_untagged)


class GitHub:
    def __init__(self, token: str, actor: str, org: str, package: str, deadline: float, min_interval: float) -> None:
        self.token = token
        self.actor = actor
        self.org = org
        self.package = package
        self.deadline = deadline
        self.min_interval = min_interval
        self.registry_token: str | None = None
        self.last_delete = 0.0

    def _request(self, method: str, url: str, headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise BudgetExhausted("the deadline passed")
        request = urllib.request.Request(url, method=method, headers=headers)
        try:
            try:
                with urllib.request.urlopen(request, timeout=min(60.0, remaining)) as response:
                    return response.status, {k.lower(): v for k, v in response.headers.items()}, response.read()
            except urllib.error.HTTPError as error:
                return error.code, {k.lower(): v for k, v in error.headers.items()}, error.read()
        except (OSError, http.client.HTTPException) as error:
            if time.monotonic() >= self.deadline:
                raise BudgetExhausted("the deadline passed during a request") from error
            return NETWORK_ERROR, {}, str(error).encode()

    def _wait(self, seconds: float) -> None:
        if time.monotonic() + seconds > self.deadline:
            raise BudgetExhausted(f"the next request would wait {seconds:.0f}s past the deadline")
        time.sleep(seconds)

    def _retrying(
        self, url: str, send: Callable[[], tuple[int, dict[str, str], bytes]]
    ) -> tuple[int, dict[str, str], bytes]:
        failures = 0
        rate_limited = 0
        while True:
            status, headers, body = send()
            if status >= 500:
                failures += 1
                if failures >= ATTEMPTS:
                    raise RetentionError(f"{url} still failed after {ATTEMPTS} attempts with HTTP {status}")
                self._wait(10.0 * failures)
                continue
            rate_limited += 1
            wait = backoff_seconds(status, headers, body, rate_limited)
            if wait is None:
                return status, headers, body
            self._wait(wait)

    def _api(self, method: str, path_or_url: str) -> tuple[int, dict[str, str], bytes]:
        url = path_or_url if path_or_url.startswith("https://") else API + path_or_url
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        return self._retrying(url, lambda: self._request(method, url, headers))

    def versions(self) -> list[Version]:
        url = f"/orgs/{self.org}/packages/container/{self.package}/versions?per_page=100"
        found: list[Version] = []
        while url:
            status, headers, body = self._api("GET", url)
            if status != 200:
                raise RetentionError(f"listing versions failed with HTTP {status}")
            for item in json.loads(body):
                digest = item["name"]
                if not DIGEST.fullmatch(digest):
                    raise RetentionError(f"version {item['id']} has no manifest digest")
                found.append(
                    Version(
                        id=int(item["id"]),
                        digest=digest,
                        created_at=datetime.fromisoformat(item["created_at"].replace("Z", "+00:00")),
                        tags=tuple(item["metadata"]["container"]["tags"]),
                    )
                )
            match = re.search(r'<([^>]+)>;\s*rel="next"', headers.get("link", ""))
            url = match.group(1) if match else ""
        return found

    def _registry(self, url: str, headers: dict[str, str]) -> tuple[int, bytes]:
        status, _, body = self._retrying(url, lambda: self._request("GET", url, headers))
        return status, body

    def _registry_auth(self) -> str:
        if self.registry_token is None:
            basic = base64.b64encode(f"{self.actor}:{self.token}".encode()).decode()
            scope = f"repository:{self.org}/{self.package}:pull"
            status, body = self._registry(
                f"{REGISTRY}/token?scope={scope}&service=ghcr.io", {"Authorization": f"Basic {basic}"}
            )
            if status != 200:
                raise RetentionError(f"the registry refused a pull token with HTTP {status}")
            self.registry_token = json.loads(body)["token"]
        return self.registry_token

    def children(self, version: Version) -> set[str]:
        url = f"{REGISTRY}/v2/{self.org}/{self.package}/manifests/{version.digest}"
        for _ in range(2):
            headers = {"Authorization": f"Bearer {self._registry_auth()}", "Accept": MANIFEST_ACCEPT}
            status, body = self._registry(url, headers)
            if status == 200:
                return {entry["digest"] for entry in json.loads(body).get("manifests", [])}
            if status != 401:
                break
            self.registry_token = None
        raise RetentionError(f"could not read the manifest of version {version.id} ({version.digest}): HTTP {status}")

    def children_of(self, versions: Iterable[Version]) -> dict[str, set[str]]:
        versions = list(versions)
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(self.children, version) for version in versions]
        errors = [future.exception() for future in futures if future.exception() is not None]
        for error in errors:
            if not isinstance(error, BudgetExhausted):
                raise error
        if errors:
            raise errors[0]
        return {version.digest: future.result() for version, future in zip(versions, futures, strict=True)}

    def current_tags(self, version: Version) -> tuple[str, ...] | None:
        status, _, body = self._api("GET", f"/orgs/{self.org}/packages/container/{self.package}/versions/{version.id}")
        if status == 404:
            return None
        if status != 200:
            raise RetentionError(f"reading version {version.id} failed with HTTP {status}")
        return tuple(json.loads(body)["metadata"]["container"]["tags"])

    def delete(self, version: Version) -> bool:
        url = f"{API}/orgs/{self.org}/packages/container/{self.package}/versions/{version.id}"
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

        def checked_delete() -> tuple[int, dict[str, str], bytes]:
            pause = self.min_interval - (time.monotonic() - self.last_delete)
            if pause > 0:
                self._wait(pause)
            tags = self.current_tags(version)
            if tags is None:
                return 404, {}, b""
            gained = set(tags) - set(version.tags)
            if gained:
                raise BudgetExhausted(
                    f"version {version.id} gained {','.join(sorted(gained))} since the listing, so the plan is stale"
                )
            self.last_delete = time.monotonic()
            return self._request("DELETE", url, headers)

        status, _, body = self._retrying(url, checked_delete)
        if status in (204, 404):
            return status == 204
        raise RetentionError(f"deleting version {version.id} failed with HTTP {status}: {body[:200]!r}")


def summarize(lines: list[str]) -> None:
    print("\n".join(lines))
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("\n".join(["### GHCR retention", "", *(f"- {line}" for line in lines)]) + "\n")


def required_env(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise RetentionError(f"{name} is not set")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--org", required=True)
    parser.add_argument("--package", required=True)
    parser.add_argument("--retention-days", type=int, required=True)
    parser.add_argument("--protected-tags", required=True)
    parser.add_argument("--protected-tag-prefixes", required=True)
    parser.add_argument("--deadline-minutes", type=int, required=True)
    parser.add_argument("--min-delete-interval-seconds", type=float, required=True)
    parser.add_argument("--max-deletes", type=int, required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    started = time.monotonic()
    github = GitHub(
        token=required_env("GITHUB_TOKEN"),
        actor=required_env("GITHUB_ACTOR"),
        org=args.org,
        package=args.package,
        deadline=started + args.deadline_minutes * 60,
        min_interval=args.min_delete_interval_seconds,
    )
    policy = Policy(
        cutoff=datetime.now(UTC) - timedelta(days=args.retention_days),
        protected_tags=frozenset(args.protected_tags.split()),
        protected_prefixes=tuple(args.protected_tag_prefixes.split()),
    )
    lines = [f"package: ghcr.io/{args.org}/{args.package}, cutoff {policy.cutoff:%Y-%m-%d %H:%M} UTC"]
    deleted = 0
    try:
        versions = github.versions()
        result = plan(versions, policy, github.children_of)
        lines += [
            f"versions: {len(versions)}, kept: {len(result.kept)}",
            f"to delete: {len(result.delete_tagged)} tagged, {len(result.delete_untagged)} untagged",
        ]
        if args.dry_run:
            for version in [*result.delete_tagged, *result.delete_untagged][:50]:
                print(
                    f"would delete {version.id} {version.created_at:%Y-%m-%d} {','.join(version.tags) or '<untagged>'}"
                )
            summarize([*lines, "dry run: nothing deleted"])
            return 0
        for attempted, version in enumerate([*result.delete_tagged, *result.delete_untagged]):
            if attempted >= args.max_deletes:
                raise BudgetExhausted(f"reached the limit of {args.max_deletes} deletions per run")
            print(f"deleting {version.id} {version.digest} {','.join(version.tags) or '<untagged>'}", flush=True)
            if github.delete(version):
                deleted += 1
    except BudgetExhausted as stop:
        summarize([*lines, f"deleted: {deleted}", f"stopped early: {stop}; the next run continues"])
        return 0
    summarize([*lines, f"deleted: {deleted}"])
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RetentionError as error:
        print(f"::error::{error}", file=sys.stderr)
        sys.exit(1)
