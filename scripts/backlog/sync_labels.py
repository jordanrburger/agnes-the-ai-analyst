from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

EXIT_OK = 0
EXIT_ERROR = 2

PAGE_SIZE = 100
MAX_NAME_LENGTH = 50
MAX_DESCRIPTION_LENGTH = 100
REPO_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
COLOR_PATTERN = re.compile(r"^[0-9A-Fa-f]{6}$")
DIGEST_LENGTH = 16
DIGEST_PATTERN = re.compile(rf"[0-9a-f]{{{DIGEST_LENGTH}}}")


class SyncConfigError(Exception):
    pass


class GhError(Exception):
    pass


@dataclass(frozen=True)
class LabelSpec:
    name: str
    color: str
    description: str


@dataclass(frozen=True)
class Update:
    current_name: str
    spec: LabelSpec


@dataclass(frozen=True)
class Plan:
    create: tuple[LabelSpec, ...]
    update: tuple[Update, ...]
    unchanged: int


def load_label_specs(path: Path) -> list[LabelSpec]:
    if not path.is_file():
        raise SyncConfigError(f"labels file not found: {path}")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise SyncConfigError(f"labels file {path} cannot be read: {exc}") from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise SyncConfigError(f"labels file {path} is not valid YAML: {exc}") from exc
    entries = data.get("labels") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise SyncConfigError(f"labels file {path} must be a mapping with a 'labels' list")
    rules = _prefix_rules(path, data.get("prefixes") or [])
    specs: list[LabelSpec] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        specs.append(_parse_entry(path, index, entry))
        key = specs[-1].name.casefold()
        if key in seen:
            raise SyncConfigError(f"{path}: label {specs[-1].name!r} is listed more than once")
        seen.add(key)
        _check_prefix_rules(path, index, specs[-1], rules)
    return specs


@dataclass(frozen=True)
class PrefixRule:
    prefix: str
    name_pattern: re.Pattern[str] | None
    description_pattern: re.Pattern[str] | None
    predates: dict[str, str]


def _prefix_rules(path: Path, prefixes: Any) -> list[PrefixRule]:
    if not isinstance(prefixes, list):
        raise SyncConfigError(f"{path}: 'prefixes' must be a list")
    rules: list[PrefixRule] = []
    for index, entry in enumerate(prefixes):
        where = f"{path}: prefixes[{index}]"
        if not isinstance(entry, dict) or not isinstance(entry.get("prefix"), str):
            raise SyncConfigError(f"{where} must be a mapping with a prefix")
        predates = entry.get("predates_pattern") or {}
        if not isinstance(predates, dict) or not all(
            isinstance(name, str) and isinstance(digest, str) and DIGEST_PATTERN.fullmatch(digest)
            for name, digest in predates.items()
        ):
            raise SyncConfigError(
                f"{where} predates_pattern must map label names to {DIGEST_LENGTH} hex digits of a SHA-256"
            )
        rules.append(
            PrefixRule(
                entry["prefix"],
                _compile(where, "name_pattern", entry.get("name_pattern")),
                _compile(where, "label_description_pattern", entry.get("label_description_pattern")),
                dict(predates),
            )
        )
    return rules


def _compile(where: str, key: str, pattern: Any) -> re.Pattern[str] | None:
    if pattern is None:
        return None
    if not isinstance(pattern, str):
        raise SyncConfigError(f"{where} {key} must be a string")
    try:
        return re.compile(pattern)
    except re.error as exc:
        raise SyncConfigError(f"{where} {key} does not compile: {exc}") from exc


def _check_prefix_rules(path: Path, index: int, spec: LabelSpec, rules: Sequence[PrefixRule]) -> None:
    where = f"{path}: labels[{index}] ({spec.name})"
    for rule in rules:
        if not spec.name.startswith(rule.prefix):
            continue
        if spec.name in rule.predates:
            if description_digest(spec.description) != rule.predates[spec.name]:
                raise SyncConfigError(
                    f"{where}: the description of a label exempt from the {rule.prefix}* patterns cannot change"
                )
            continue
        name_match = rule.name_pattern.fullmatch(spec.name) if rule.name_pattern else None
        if rule.name_pattern and not name_match:
            raise SyncConfigError(f"{where}: a {rule.prefix}* name must match {rule.name_pattern.pattern}")
        description_match = rule.description_pattern.fullmatch(spec.description) if rule.description_pattern else None
        if rule.description_pattern and not description_match:
            raise SyncConfigError(
                f"{where}: a {rule.prefix}* description must match {rule.description_pattern.pattern}; "
                "it names no person, client or instance"
            )
        if name_match and description_match:
            _check_groups_agree(where, name_match, description_match)


def _check_groups_agree(where: str, name_match: re.Match[str], description_match: re.Match[str]) -> None:
    for group, in_name in name_match.groupdict().items():
        in_description = description_match.groupdict().get(group)
        if in_name is None or in_description is None:
            continue
        shorter, longer = sorted((in_name.casefold(), in_description.casefold()), key=len)
        if not longer.startswith(shorter):
            raise SyncConfigError(
                f"{where}: the {group} in the name ({in_name}) and the description ({in_description}) differ"
            )


def description_digest(description: str) -> str:
    return hashlib.sha256(description.encode("utf-8")).hexdigest()[:DIGEST_LENGTH]


def _parse_entry(path: Path, index: int, entry: Any) -> LabelSpec:
    where = f"{path}: labels[{index}]"
    if not isinstance(entry, dict):
        raise SyncConfigError(f"{where} must be a mapping with name, color and description")
    name = entry.get("name")
    if not isinstance(name, str) or not name.strip() or name != name.strip():
        raise SyncConfigError(f"{where} needs a non-empty name without surrounding whitespace")
    if len(name) > MAX_NAME_LENGTH:
        raise SyncConfigError(f"{where} ({name}) has a name longer than {MAX_NAME_LENGTH} characters")
    color = entry.get("color")
    if not isinstance(color, str) or not COLOR_PATTERN.match(color):
        raise SyncConfigError(f"{where} ({name}) needs a color of six hex digits without '#'")
    description = entry.get("description")
    if not isinstance(description, str):
        raise SyncConfigError(f"{where} ({name}) needs a description string")
    if len(description) > MAX_DESCRIPTION_LENGTH:
        raise SyncConfigError(f"{where} ({name}) has a description longer than {MAX_DESCRIPTION_LENGTH} characters")
    return LabelSpec(name, color.lower(), description)


def run_gh(args: Sequence[str]) -> str:
    try:
        completed = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise GhError("gh CLI not found on PATH") from exc
    if completed.returncode != 0:
        raise GhError(f"gh {' '.join(args[:2])} failed: {completed.stderr.strip()}")
    return completed.stdout


def fetch_labels(repo: str) -> list[LabelSpec]:
    raw = run_gh(["api", f"repos/{repo}/labels?per_page={PAGE_SIZE}", "--method=GET", "--paginate", "--slurp"])
    try:
        pages = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise GhError(f"gh api labels returned invalid JSON: {exc}") from exc
    if not isinstance(pages, list) or not all(isinstance(page, list) for page in pages):
        raise GhError("gh api labels did not return a list of label pages")
    labels: list[LabelSpec] = []
    for item in (item for page in pages for item in page):
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            raise GhError("gh api labels returned an entry without a name")
        labels.append(LabelSpec(item["name"], str(item.get("color") or "").lower(), str(item.get("description") or "")))
    return labels


def plan_sync(specs: Sequence[LabelSpec], existing: Sequence[LabelSpec]) -> Plan:
    by_key = {label.name.casefold(): label for label in existing}
    create: list[LabelSpec] = []
    update: list[Update] = []
    unchanged = 0
    for spec in specs:
        current = by_key.get(spec.name.casefold())
        if current is None:
            create.append(spec)
        elif current.color != spec.color or current.description != spec.description:
            update.append(Update(current.name, spec))
        else:
            unchanged += 1
    return Plan(tuple(create), tuple(update), unchanged)


def apply_plan(repo: str, plan: Plan) -> None:
    for spec in plan.create:
        run_gh(_write_args("create", repo, spec, spec.name))
    for item in plan.update:
        run_gh(_write_args("edit", repo, item.spec, item.current_name))


def _write_args(verb: str, repo: str, spec: LabelSpec, name: str) -> list[str]:
    return [
        "label",
        verb,
        f"--repo={repo}",
        f"--color={spec.color}",
        f"--description={spec.description}",
        "--",
        name,
    ]


def summary(plan: Plan, dry_run: bool) -> dict[str, Any]:
    return {
        "created": [spec.name for spec in plan.create],
        "updated": [item.current_name for item in plan.update],
        "unchanged": plan.unchanged,
        "dry_run": dry_run,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sync_labels.py",
        description=(
            "Create or update the GitHub labels listed under `labels` in a backlog labels.yml. "
            "Labels missing from the file are never deleted or renamed."
        ),
    )
    parser.add_argument("--labels", required=True, type=Path, help="Path to the labels.yml allowlist.")
    parser.add_argument("--repo", required=True, help="owner/name of the repository whose labels are synced.")
    parser.add_argument("--dry-run", action="store_true", help="Print what would change and write nothing.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not REPO_PATTERN.match(args.repo):
        parser.error("--repo must be owner/name")
    try:
        specs = load_label_specs(args.labels)
        plan = plan_sync(specs, fetch_labels(args.repo))
        if not args.dry_run:
            apply_plan(args.repo, plan)
    except (SyncConfigError, GhError) as exc:
        print(f"sync_labels: {exc}", file=sys.stderr)
        return EXIT_ERROR
    print(json.dumps(summary(plan, args.dry_run), indent=2, ensure_ascii=False))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
