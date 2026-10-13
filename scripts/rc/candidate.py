#!/usr/bin/env python3

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from clock_gate import NIGHT_OFFSET_HOURS, NIGHT_TZ
from gh_api import GitHub, GitHubError, Opener
from nights import night_at

EXIT_OK = 0
EXIT_INVALID = 1
EXIT_ERROR = 2

NIGHT_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
TAG_RE = re.compile(r"^stable-[0-9]{4}\.[0-9]{2}\.[0-9]{1,4}$")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
IMAGE_RE = re.compile(r"^[a-z0-9.-]+(?::[0-9]+)?/[a-z0-9._/-]+$")
CHANNEL_RE = re.compile(r"^[a-z][a-z0-9-]*$")
STAMP_RE = re.compile(r"^[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}\+[0-9]{4}\.[0-9]{1,2}\.([0-9]{1,20})$")
RELEASE_WORKFLOW = ".github/workflows/release.yml"
SMOKE_JOB = "smoke-test"
JOBS_PAGE_SIZE = 100
MANIFEST_TYPES = (
    "application/vnd.oci.image.index.v1+json, application/vnd.oci.image.manifest.v1+json, "
    "application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.docker.distribution.manifest.v2+json"
)
MAX_TAG_DEPTH = 5


class CandidateError(Exception):
    pass


@dataclass(frozen=True)
class Candidate:
    night: str
    candidate_tag: str
    candidate_digest: str
    candidate_commit: str
    frozen_at: str


def problems(*, night: str, tag: str | None = None, digest: str | None = None, commit: str | None = None) -> list[str]:
    found: list[str] = []
    if not NIGHT_RE.match(night):
        found.append(f"night {night!r} must be a YYYY-MM-DD date")
    else:
        try:
            date.fromisoformat(night)
        except ValueError:
            found.append(f"night {night!r} is not a calendar date")
    if tag is not None and not TAG_RE.match(tag):
        found.append(f"candidate_tag {tag!r} must be a stable-YYYY.MM.N build tag")
    if digest is not None and not DIGEST_RE.match(digest):
        found.append(f"candidate_digest {digest!r} must be sha256: followed by 64 lowercase hex characters")
    if commit is not None and not COMMIT_RE.match(commit):
        found.append(f"candidate_commit {commit!r} must be a full 40-character lowercase commit SHA")
    return found


def _env_value(image: Mapping[str, Any], name: str) -> str | None:
    config = image.get("config")
    entries = config.get("Env") if isinstance(config, dict) else None
    if not isinstance(entries, list):
        return None
    value: str | None = None
    for entry in entries:
        if isinstance(entry, str) and entry.startswith(f"{name}="):
            value = entry[len(name) + 1 :]
    return value


def _configs(image: Any) -> list[dict[str, Any]]:
    if not isinstance(image, dict):
        raise CandidateError("the image config is not a JSON object")
    configs = [image] if "config" in image else [item for item in image.values() if isinstance(item, dict)]
    if not configs:
        raise CandidateError("the image has no config to read the build from")
    return configs


def build_identity(image: Any) -> tuple[str, str]:
    configs = _configs(image)
    identities = {(_env_value(config, "AGNES_BUILD_TAG"), _env_value(config, "AGNES_COMMIT_SHA")) for config in configs}
    if len(identities) != 1:
        raise CandidateError("the image's platforms name different builds")
    tag, commit = identities.pop()
    if tag is None or not TAG_RE.match(tag):
        raise CandidateError(f"the image carries AGNES_BUILD_TAG {tag!r}, which is not a stable-YYYY.MM.N build")
    if commit is None or not COMMIT_RE.match(commit):
        raise CandidateError(f"the image carries AGNES_COMMIT_SHA {commit!r}, which is not a commit")
    return tag, commit


def build_run(image: Any) -> str:
    stamps = {_env_value(config, "AGNES_VERSION") for config in _configs(image)}
    if len(stamps) != 1:
        raise CandidateError("the image's platforms name different builds")
    stamp = stamps.pop()
    match = STAMP_RE.match(stamp or "")
    if match is None:
        raise CandidateError(
            f"the image carries AGNES_VERSION {stamp!r}, which is not <version>+<year>.<month>.<run id>"
        )
    return match.group(1)


def release_run_finished(github: GitHub, repo: str, run_id: str, tag: str, commit: str) -> bool:
    run = github.get(f"/repos/{repo}/actions/runs/{run_id}")
    if run.get("path") != RELEASE_WORKFLOW or run.get("head_sha") != commit:
        raise CandidateError(f"run {run_id} named by {tag} is not a {RELEASE_WORKFLOW} run of {commit}; not freezing")
    if run.get("status") != "completed":
        return False
    jobs = github.get(f"/repos/{repo}/actions/runs/{run_id}/jobs", {"per_page": JOBS_PAGE_SIZE}).get("jobs")
    passed = isinstance(jobs, list) and any(
        isinstance(job, dict) and job.get("name") == SMOKE_JOB and job.get("conclusion") == "success" for job in jobs
    )
    if not passed:
        raise CandidateError(f"run {run_id} of {tag} has no {SMOKE_JOB} job that passed; not freezing")
    return True


Runner = Callable[[Sequence[str]], str]


def _run(command: Sequence[str]) -> str:
    try:
        done = subprocess.run(list(command), capture_output=True, text=True, check=False)
    except OSError as exc:
        raise CandidateError(f"{command[0]} could not be started ({type(exc).__name__})") from None
    if done.returncode != 0:
        last = (done.stderr.strip().splitlines() or ["no error output"])[-1]
        raise CandidateError(f"{' '.join(command[:4])} failed with exit {done.returncode}: {last}")
    return done.stdout


class Registry:
    def __init__(self, runner: Runner = _run) -> None:
        self._run = runner

    def _inspect(self, reference: str, field: str) -> Any:
        out = self._run(["docker", "buildx", "imagetools", "inspect", reference, "--format", f"{{{{json .{field}}}}}"])
        try:
            return json.loads(out)
        except ValueError:
            raise CandidateError(f"imagetools answered no JSON {field} for {reference}") from None

    def digest(self, reference: str) -> str:
        manifest = self._inspect(reference, "Manifest")
        digest = manifest.get("digest") if isinstance(manifest, dict) else None
        if not isinstance(digest, str) or not DIGEST_RE.match(digest):
            raise CandidateError(f"{reference} resolved to no sha256 digest")
        return digest

    def image(self, reference: str) -> Any:
        return self._inspect(reference, "Image")


def _open(request: urllib.request.Request, timeout_s: float) -> Any:
    return urllib.request.urlopen(request, timeout=timeout_s)


class RegistryTags:
    def __init__(self, image: str, actor: str, token: str, timeout_s: float, opener: Opener = _open) -> None:
        self._host, self._repository = image.split("/", 1)
        self._basic = base64.b64encode(f"{actor}:{token}".encode()).decode("ascii")
        self._timeout_s = timeout_s
        self._open = opener

    def _bearer(self) -> str:
        scope = urllib.parse.urlencode({"scope": f"repository:{self._repository}:pull", "service": self._host})
        request = urllib.request.Request(
            f"https://{self._host}/token?{scope}", headers={"Authorization": f"Basic {self._basic}"}
        )
        try:
            with self._open(request, self._timeout_s) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise CandidateError(f"{self._host} answered {exc.code} for a pull token") from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise CandidateError(f"{self._host} gave no pull token ({type(exc).__name__})") from None
        token = data.get("token") if isinstance(data, dict) else None
        if not isinstance(token, str) or not token:
            raise CandidateError(f"{self._host} gave no pull token")
        return token

    def exists(self, tag: str) -> bool:
        request = urllib.request.Request(
            f"https://{self._host}/v2/{self._repository}/manifests/{urllib.parse.quote(tag)}",
            headers={"Authorization": f"Bearer {self._bearer()}", "Accept": MANIFEST_TYPES},
            method="HEAD",
        )
        try:
            with self._open(request, self._timeout_s):
                return True
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return False
            raise CandidateError(
                f"could not confirm whether :{tag} exists ({self._host} answered {exc.code})"
            ) from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise CandidateError(f"could not confirm whether :{tag} exists ({type(exc).__name__})") from None


def deprecated_tag(tag: str) -> str:
    return f"deprecated-{tag.removeprefix('stable-')}"


def tag_commit(github: GitHub, repo: str, tag: str) -> str:
    ref = github.get(f"/repos/{repo}/git/ref/tags/{urllib.parse.quote(tag)}")
    target = ref.get("object")
    for _ in range(MAX_TAG_DEPTH):
        if not isinstance(target, dict) or not isinstance(target.get("sha"), str):
            raise CandidateError(f"GitHub answered no object for the git tag {tag}")
        if target.get("type") == "commit":
            return target["sha"]
        if target.get("type") != "tag":
            raise CandidateError(f"the git tag {tag} points at a {target.get('type')}, not a commit")
        target = github.get(f"/repos/{repo}/git/tags/{target['sha']}").get("object")
    raise CandidateError(f"the git tag {tag} is nested deeper than {MAX_TAG_DEPTH} tag objects")


def freeze(
    *,
    night: str,
    image: str,
    channel: str,
    repo: str,
    registry: Registry,
    tags: RegistryTags,
    github: GitHub,
    now: datetime,
    wait_s: float,
    poll_s: float,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> Candidate:
    found = problems(night=night)
    if found:
        raise CandidateError("; ".join(found))
    tonight = night_at(now, NIGHT_TZ, NIGHT_OFFSET_HOURS)
    if date.fromisoformat(night) > tonight:
        raise CandidateError(f"night {night} has not started yet (it is night {tonight}); not freezing")
    deadline = monotonic() + wait_s
    while True:
        digest = registry.digest(f"{image}:{channel}")
        built = registry.image(f"{image}@{digest}")
        tag, commit = build_identity(built)
        run_id = build_run(built)
        tag_digest = registry.digest(f"{image}:{tag}")
        if tag_digest != digest:
            raise CandidateError(
                f":{channel} is {digest} and names itself {tag}, but {image}:{tag} is {tag_digest}; not freezing"
            )
        if tags.exists(deprecated_tag(tag)):
            raise CandidateError(f"{tag} carries :{deprecated_tag(tag)} from a rollback; not freezing")
        if release_run_finished(github, repo, run_id, tag, commit):
            break
        if monotonic() + poll_s > deadline:
            raise CandidateError(f"run {run_id} of {tag} has not finished within {wait_s:g} s; not freezing")
        print(f"run {run_id} of {tag} has not finished; reading :{channel} again in {poll_s:g} s", flush=True)
        sleep(poll_s)
    git_commit = tag_commit(github, repo, tag)
    if git_commit != commit:
        raise CandidateError(
            f"{tag} was built from {commit} by its image, but the git tag {tag} points at {git_commit}; not freezing"
        )
    return Candidate(
        night=night,
        candidate_tag=tag,
        candidate_digest=digest,
        candidate_commit=commit,
        frozen_at=now.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def _required_env(env: Mapping[str, str], names: Sequence[str]) -> dict[str, str]:
    missing = [name for name in names if not env.get(name, "").strip()]
    if missing:
        raise CandidateError(f"the environment has no {', '.join(missing)}")
    return {name: env[name].strip() for name in names}


def _cmd_freeze(args: argparse.Namespace, env: Mapping[str, str]) -> int:
    if not IMAGE_RE.match(args.image):
        raise CandidateError(f"image {args.image!r} must be a registry/repository name without a tag")
    if not CHANNEL_RE.match(args.channel):
        raise CandidateError(f"channel {args.channel!r} must be a tag name such as rapid")
    if args.poll_s <= 0 or args.wait_s < 0:
        raise CandidateError("--poll-s must be positive and --wait-s must not be negative")
    values = _required_env(env, [args.token_env, "GITHUB_ACTOR", "GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY"])
    candidate = freeze(
        night=args.night,
        image=args.image,
        channel=args.channel,
        repo=args.repo,
        registry=Registry(),
        tags=RegistryTags(args.image, values["GITHUB_ACTOR"], values[args.token_env], args.timeout_s),
        github=GitHub(args.api_url, values[args.token_env], args.timeout_s),
        now=datetime.now(UTC),
        wait_s=args.wait_s,
        poll_s=args.poll_s,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(asdict(candidate), indent=2) + "\n", encoding="utf-8")
    with Path(values["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as handle:
        handle.writelines(f"{key}={value}\n" for key, value in asdict(candidate).items())
    with Path(values["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as handle:
        handle.write(
            f"### Candidate for night {candidate.night}\n"
            f"- tag: `{candidate.candidate_tag}` (behind `:{args.channel}`)\n"
            f"- digest: `{candidate.candidate_digest}`\n"
            f"- commit: `{candidate.candidate_commit}`\n"
            f"- frozen at: {candidate.frozen_at}\n"
        )
    print(json.dumps(asdict(candidate)))
    return EXIT_OK


def _cmd_check(args: argparse.Namespace) -> int:
    found = problems(night=args.night, tag=args.tag, digest=args.digest, commit=args.commit)
    for problem in found:
        print(f"::error::{problem}")
    return EXIT_INVALID if found else EXIT_OK


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Freeze and check the nightly RC candidate.")
    sub = parser.add_subparsers(dest="command", required=True)
    frozen = sub.add_parser("freeze", description="Resolve the stable build behind a channel tag into candidate.json.")
    frozen.add_argument("--night", required=True, help="YYYY-MM-DD, the night the candidate is for")
    frozen.add_argument("--image", required=True, help="the image repository, e.g. ghcr.io/owner/name")
    frozen.add_argument("--channel", required=True, help="the channel tag the candidate is taken from, e.g. rapid")
    frozen.add_argument("--repo", required=True, help="owner/name of the repository holding the git tags")
    frozen.add_argument("--api-url", required=True, help="the GitHub REST API URL ($GITHUB_API_URL)")
    frozen.add_argument("--token-env", required=True, help="the environment variable holding the token")
    frozen.add_argument("--timeout-s", required=True, type=float, help="seconds per GitHub request")
    frozen.add_argument(
        "--wait-s", required=True, type=float, help="seconds to wait for the build's release run to finish"
    )
    frozen.add_argument("--poll-s", required=True, type=float, help="seconds between two reads of the channel tag")
    frozen.add_argument("--out", required=True, type=Path, help="where to write candidate.json")
    check = sub.add_parser("check", description="Exit 1 with one ::error:: line per malformed input.")
    check.add_argument("--night", required=True)
    check.add_argument("--tag")
    check.add_argument("--digest")
    check.add_argument("--commit")
    args = parser.parse_args(argv)
    if args.command == "check":
        return _cmd_check(args)
    try:
        return _cmd_freeze(args, os.environ if env is None else env)
    except (CandidateError, GitHubError) as exc:
        print(f"::error::freeze: {exc}")
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
