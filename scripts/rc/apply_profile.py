#!/usr/bin/env python3
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any, TextIO

import httpx
import yaml

ENV_URL = "AGNES_RC_URL"
ENV_TOKEN = "AGNES_RC_TOKEN"
ENV_TIMEOUT = "AGNES_RC_HTTP_TIMEOUT_S"
DEFAULT_TIMEOUT_S = 30.0
DEFAULT_PROFILE = Path(__file__).resolve().parents[2] / "tests" / "remote" / "profiles" / "regression.yaml"

SERVER_CONFIG_PATH = "/api/admin/server-config"
OVERLAY_PATH = "/api/admin/server-config/overlay"
GROUPS_PATH = "/api/admin/groups"

EXIT_OK = 0
EXIT_DRIFT = 1
EXIT_USAGE = 2
EXIT_RESTART = 3

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
PROFILE_KEYS = frozenset({"name", "switches", "settings", "required_groups"})
SWITCH_KEYS = frozenset({"path", "value"})
SEGMENT = re.compile(r"^[a-z0-9_][a-z0-9_-]*$")
NEVER_WRITTEN_LEAVES = frozenset({"project_id"})
DETAIL_LIMIT = 200

IN_SYNC = "in sync"
CHANGE = "change"
UNSET = "unset"
SKIP = "skip"
BLOCKED = "blocked"


def _load_scanner() -> ModuleType:
    spec = importlib.util.spec_from_file_location("rc_scan_secrets", Path(__file__).with_name("scan_secrets.py"))
    if spec is None or spec.loader is None:
        raise ImportError("scan_secrets.py not found next to apply_profile.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scanner = _load_scanner()


class ProfileError(Exception):
    pass


class ConfigError(Exception):
    pass


class InstanceError(Exception):
    pass


Scalar = bool | int | float | str
ConfigPath = tuple[str, ...]


@dataclass(frozen=True)
class SwitchEntry:
    name: str
    path: ConfigPath
    value: Scalar


@dataclass(frozen=True)
class SettingEntry:
    path: ConfigPath
    value: Scalar


@dataclass(frozen=True)
class Profile:
    name: str
    switches: tuple[SwitchEntry, ...]
    settings: tuple[SettingEntry, ...]
    required_groups: tuple[str, ...]


@dataclass(frozen=True)
class Target:
    base_url: str
    token: str = field(repr=False)
    timeout_s: float


@dataclass(frozen=True)
class NullLeaf:
    path: ConfigPath
    removable: bool
    masks_static: bool | None


@dataclass(frozen=True)
class Snapshot:
    flags: dict[str, dict[str, Any]]
    merged: dict[str, Any]
    overlay: dict[str, Any]
    omitted: frozenset[str]
    editable_sections: frozenset[str]
    danger_sections: frozenset[str]
    danger_fields: dict[str, frozenset[str]]
    secret_patterns: tuple[str, ...]
    groups: frozenset[str]
    null_leaves: tuple[NullLeaf, ...] = ()


@dataclass(frozen=True)
class Item:
    kind: str
    label: str
    action: str
    path: ConfigPath | None = None
    desired: Any = None
    current: str = ""
    reason: str = ""
    effect: str = ""


def dotted(path: ConfigPath) -> str:
    return ".".join(path)


def _path(raw: object, where: str) -> ConfigPath:
    if not isinstance(raw, str):
        raise ProfileError(f"{where}: path must be a dotted string, got {type(raw).__name__}")
    parts = tuple(raw.split("."))
    if len(parts) < 2 or not all(SEGMENT.match(part) for part in parts):
        raise ProfileError(f"{where}: path {raw!r} must be section.key with lower-case segments")
    if parts[-1] in NEVER_WRITTEN_LEAVES:
        raise ProfileError(f"{where}: {raw} is per-instance infrastructure; a profile never writes it")
    return parts


def _scalar(raw: object, where: str) -> Scalar:
    if raw is None:
        raise ProfileError(
            f"{where}: null is refused; a posted null unsets the overlay leaf (C7-005), so the result would "
            "depend on the static instance.yaml instead of the profile. Leave the key out instead."
        )
    if not isinstance(raw, bool | int | float | str):
        raise ProfileError(f"{where}: value must be a boolean, number or string, got {type(raw).__name__}")
    if isinstance(raw, str) and "${" in raw:
        raise ProfileError(f"{where}: ${{VAR}} references are refused; a profile holds literal non-secret values")
    return raw


def parse_profile(raw: object, source: str) -> Profile:
    if not isinstance(raw, dict):
        raise ProfileError(f"{source}: the profile must be a mapping")
    unknown = sorted(set(raw) - PROFILE_KEYS)
    if unknown:
        raise ProfileError(f"{source}: unknown top-level key(s) {unknown}; allowed {sorted(PROFILE_KEYS)}")
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ProfileError(f"{source}: 'name' must be a non-empty string")
    switches_raw = raw.get("switches") or {}
    settings_raw = raw.get("settings") or {}
    groups_raw = raw.get("required_groups") or []
    if not isinstance(switches_raw, dict) or not isinstance(settings_raw, dict) or not isinstance(groups_raw, list):
        raise ProfileError(f"{source}: 'switches' and 'settings' must be mappings, 'required_groups' a list")
    switches: list[SwitchEntry] = []
    for switch_name, entry in switches_raw.items():
        where = f"{source}: switch {switch_name!r}"
        if not isinstance(entry, dict) or set(entry) != SWITCH_KEYS:
            raise ProfileError(f"{where} must have exactly the keys {sorted(SWITCH_KEYS)}")
        switches.append(SwitchEntry(str(switch_name), _path(entry["path"], where), _scalar(entry["value"], where)))
    settings = [
        SettingEntry(_path(key, f"{source}: setting {key!r}"), _scalar(value, f"{source}: setting {key!r}"))
        for key, value in settings_raw.items()
    ]
    paths = [entry.path for entry in switches] + [entry.path for entry in settings]
    duplicates = sorted({dotted(p) for p in paths if paths.count(p) > 1})
    if duplicates:
        raise ProfileError(f"{source}: path(s) declared twice: {duplicates}")
    nested = sorted(
        {dotted(a) for a in paths for b in paths if a != b and b[: len(a)] == a},
    )
    if nested:
        raise ProfileError(f"{source}: path(s) {nested} are both a value and a parent of another path")
    if not all(isinstance(group, str) and group.strip() for group in groups_raw):
        raise ProfileError(f"{source}: 'required_groups' must list non-empty group names")
    return Profile(name.strip(), tuple(switches), tuple(settings), tuple(groups_raw))


def load_profile(path: Path) -> Profile:
    try:
        text = path.read_text()
    except OSError as exc:
        raise ProfileError(f"cannot read profile {path}: {exc.strerror}") from exc
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ProfileError(f"{path}: not valid YAML: {exc}") from exc
    return parse_profile(raw, path.name)


def load_target(environ: Mapping[str, str]) -> Target:
    base_url = environ.get(ENV_URL, "").strip().rstrip("/")
    token = environ.get(ENV_TOKEN, "").strip()
    missing = [name for name, value in ((ENV_URL, base_url), (ENV_TOKEN, token)) if not value]
    if missing:
        raise ConfigError(f"missing required environment variable(s): {', '.join(missing)}")
    url = httpx.URL(base_url)
    if url.scheme != "https" and not (url.scheme == "http" and url.host in LOCAL_HOSTS):
        raise ConfigError(
            f"{ENV_URL} must be an https:// URL (plain http only for localhost), got scheme {url.scheme!r}"
        )
    if not url.host or url.path not in ("", "/") or url.query or url.userinfo:
        raise ConfigError(f"{ENV_URL} must be the instance origin only, e.g. https://agnes.example.com")
    raw_timeout = environ.get(ENV_TIMEOUT, "").strip()
    try:
        timeout_s = float(raw_timeout) if raw_timeout else DEFAULT_TIMEOUT_S
    except ValueError as exc:
        raise ConfigError(f"{ENV_TIMEOUT} must be a number of seconds") from exc
    if timeout_s <= 0:
        raise ConfigError(f"{ENV_TIMEOUT} must be positive")
    return Target(base_url=base_url, token=token, timeout_s=timeout_s)


def build_client(target: Target, transport: httpx.BaseTransport | None = None) -> httpx.Client:
    return httpx.Client(
        base_url=target.base_url,
        headers={"Authorization": f"Bearer {target.token}"},
        timeout=target.timeout_s,
        follow_redirects=False,
        transport=transport,
    )


def _brief(response: httpx.Response) -> str:
    text = f"{response.request.method} {response.request.url.path} answered {response.status_code}"
    try:
        body = response.json()
    except ValueError:
        return text
    detail = body.get("detail") if isinstance(body, dict) else None
    if detail is None:
        return text
    rendered = detail if isinstance(detail, str) else json.dumps(detail, sort_keys=True)
    return f"{text}: {scanner.redact(rendered)[:DETAIL_LIMIT]}"


def _get_json(client: httpx.Client, path: str) -> Any:
    try:
        response = client.get(path)
    except httpx.HTTPError as exc:
        raise InstanceError(f"GET {path} failed: {type(exc).__name__}") from exc
    if response.status_code != 200:
        raise InstanceError(_brief(response))
    try:
        return response.json()
    except ValueError as exc:
        raise InstanceError(f"GET {path} did not return JSON") from exc


def fetch_snapshot(client: httpx.Client) -> Snapshot:
    config = _get_json(client, SERVER_CONFIG_PATH)
    overlay = _get_json(client, OVERLAY_PATH)
    groups = _get_json(client, GROUPS_PATH)

    if not isinstance(config, dict) or not isinstance(overlay, dict) or not isinstance(groups, list):
        raise InstanceError("the admin API answered with an unexpected shape")
    patterns = config.get("secret_key_patterns")
    if not isinstance(patterns, list) or not patterns:
        raise InstanceError(f"GET {SERVER_CONFIG_PATH} reported no secret_key_patterns; refusing to plan without them")
    flags = {
        str(row["name"]): row for row in config.get("feature_flags") or [] if isinstance(row, dict) and "name" in row
    }
    danger_fields = {
        str(section): frozenset(str(name) for name in names)
        for section, names in (config.get("danger_fields") or {}).items()
        if isinstance(names, list)
    }
    return Snapshot(
        flags=flags,
        merged=config.get("sections") or {},
        overlay=overlay.get("sections") or {},
        omitted=frozenset(str(key) for key in overlay.get("omitted_keys") or []),
        editable_sections=frozenset(str(s) for s in config.get("editable_sections") or []),
        danger_sections=frozenset(str(s) for s in config.get("danger_sections") or []),
        danger_fields=danger_fields,
        secret_patterns=tuple(str(p).lower() for p in patterns),
        groups=frozenset(str(g.get("name")) for g in groups if isinstance(g, dict)),
        null_leaves=_null_leaves(overlay),
    )


def _null_leaves(overlay: dict[str, Any]) -> tuple[NullLeaf, ...]:
    reported = overlay.get("null_leaves")
    if not isinstance(reported, list):
        return tuple(NullLeaf(path, True, None) for path in null_leaf_paths(overlay.get("sections") or {}))
    leaves = []
    for row in reported:
        path = row.get("path") if isinstance(row, dict) else None
        if not isinstance(path, list) or not path or not all(isinstance(key, str) for key in path):
            raise InstanceError(f"GET {OVERLAY_PATH} reported a malformed null_leaves entry")
        masks = row.get("masks_static")
        leaves.append(NullLeaf(tuple(path), row.get("removable") is True, masks if isinstance(masks, bool) else None))
    return tuple(leaves)


def _leaf(tree: Any, path: ConfigPath) -> tuple[bool, Any]:
    node = tree
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return False, None
        node = node[key]
    return True, node


def same(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    return a == b


def _show(value: Any) -> str:
    return json.dumps(value)


def _refusal(path: ConfigPath, value: Scalar, snapshot: Snapshot) -> str | None:
    section, leaf = path[0], path[1]
    if section in snapshot.danger_sections:
        return f"section {section!r} is a danger section; the profile never confirms danger edits"
    if leaf in snapshot.danger_fields.get(section, frozenset()):
        return f"{dotted(path)} is a danger field; the profile never confirms danger edits"
    if isinstance(value, str) and any(p in key.lower() for key in path for p in snapshot.secret_patterns):
        return f"{dotted(path)} is secret-shaped; secrets go through the write-only vault endpoints, not a profile"
    if dotted(path) in snapshot.omitted:
        return f"the overlay export omits {dotted(path)}, so its current value cannot be compared"
    return None


def refusals(profile: Profile, snapshot: Snapshot) -> list[str]:
    entries = [(e.path, e.value) for e in profile.switches] + [(e.path, e.value) for e in profile.settings]
    return [reason for path, value in entries if (reason := _refusal(path, value, snapshot))]


def _overlay_state(snapshot: Snapshot, path: ConfigPath) -> str:
    present, value = _leaf(snapshot.overlay, path)
    return f"overlay {_show(value)}" if present else "overlay unset"


def plan_switch(entry: SwitchEntry, snapshot: Snapshot) -> Item:
    base = {
        "kind": "switch",
        "label": f"{entry.name} ({dotted(entry.path)})",
        "path": entry.path,
        "desired": entry.value,
    }
    row = snapshot.flags.get(entry.name)
    if row is None:
        return Item(action=SKIP, reason="this instance has no such switch (older release?)", **base)
    base["effect"] = str(row.get("effect"))
    is_select = row.get("value_label") is not None
    if is_select is isinstance(entry.value, bool):
        kind = "select" if is_select else "boolean"
        return Item(
            action=BLOCKED, reason=f"the instance reports a {kind} switch; the profile value does not fit", **base
        )
    effective = str(row["value_label"]) if is_select else row.get("effective")
    current = f"effective {_show(effective)}, source {row.get('source')}"
    if row.get("editable") is not True:
        if same(effective, entry.value):
            return Item(action=IN_SYNC, current=current + ", locked", **base)
        reason = f"locked on this instance: {row.get('lock_reason') or 'not editable'}"
        return Item(action=BLOCKED, current=current, reason=reason, **base)
    if row.get("source") == "env":
        if same(effective, entry.value):
            return Item(action=IN_SYNC, current=current, **base)
        return Item(
            action=BLOCKED, current=current, reason=f"pinned by the {row.get('env_var')} environment variable", **base
        )
    present, overlay_value = _leaf(snapshot.overlay, entry.path)
    current = f"{current}, {_overlay_state(snapshot, entry.path)}"
    if not (present and same(overlay_value, entry.value)):
        if entry.path[0] not in snapshot.editable_sections:
            return Item(
                action=BLOCKED, current=current, reason=f"section {entry.path[0]!r} is not editable here", **base
            )
        if reason := masking_null_parent(entry.path, snapshot):
            return Item(action=BLOCKED, current=current, reason=reason, **base)
        return Item(action=CHANGE, current=current, **base)
    if same(effective, entry.value):
        return Item(action=IN_SYNC, current=current, **base)
    return Item(
        action=BLOCKED, current=current, reason="the overlay holds the value but the switch resolves otherwise", **base
    )


def plan_setting(entry: SettingEntry, snapshot: Snapshot) -> Item:
    base = {"kind": "setting", "label": dotted(entry.path), "path": entry.path, "desired": entry.value}
    if entry.path[0] not in snapshot.editable_sections:
        return Item(action=SKIP, reason=f"section {entry.path[0]!r} is not editable on this instance", **base)
    present, overlay_value = _leaf(snapshot.overlay, entry.path)
    merged_present, merged_value = _leaf(snapshot.merged, entry.path)
    current = f"effective {_show(merged_value) if merged_present else 'unset'}, {_overlay_state(snapshot, entry.path)}"
    if not (present and same(overlay_value, entry.value)):
        if reason := masking_null_parent(entry.path, snapshot):
            return Item(action=BLOCKED, current=current, reason=reason, **base)
        return Item(action=CHANGE, current=current, **base)
    if merged_present and same(merged_value, entry.value):
        return Item(action=IN_SYNC, current=current, **base)
    return Item(
        action=BLOCKED, current=current, reason="the overlay holds the value but the deployment overrides it", **base
    )


def null_leaf_paths(tree: Any, prefix: ConfigPath = ()) -> list[ConfigPath]:
    if tree is None and prefix:
        return [prefix]
    if not isinstance(tree, dict):
        return []
    return [path for key, child in tree.items() for path in null_leaf_paths(child, (*prefix, str(key)))]


def _masking_reason(leaf: NullLeaf, snapshot: Snapshot) -> str | None:
    path = leaf.path
    if path[-1] in NEVER_WRITTEN_LEAVES:
        return "per-instance infrastructure; the profile never writes it"
    if path[0] in snapshot.danger_sections or path[-1] in snapshot.danger_fields.get(path[0], frozenset()):
        return "a danger-zone key; the profile never confirms danger edits"
    if any(p in key.lower() for key in path for p in snapshot.secret_patterns):
        return "secret-shaped; secrets go through the write-only vault endpoints, not a profile"
    if path[0] not in snapshot.editable_sections:
        return f"section {path[0]!r} is not editable here"
    if leaf.masks_static is None:
        return "this instance does not report whether instance.yaml holds a value under it (no null_leaves)"
    if leaf.masks_static:
        return "removing it would let the static instance.yaml value take effect"
    return None


def _unset_refusal(leaf: NullLeaf, snapshot: Snapshot) -> str | None:
    if reason := _masking_reason(leaf, snapshot):
        return reason
    if not leaf.removable:
        return "the server refuses a null at this path; only a value below it can replace it"
    return None


def masking_null_parent(path: ConfigPath, snapshot: Snapshot) -> str | None:
    parents = {leaf.path: leaf for leaf in snapshot.null_leaves}
    for depth in range(1, len(path)):
        leaf = parents.get(path[:depth])
        if leaf is not None:
            reason = _masking_reason(leaf, snapshot)
            if reason:
                return (
                    f"{dotted(leaf.path)} is a null overlay leaf ({reason}); writing below it would undo what it hides"
                )
            return None
    return None


def plan_null_leaf(leaf: NullLeaf, snapshot: Snapshot) -> Item:
    base = {"kind": "null-leaf", "label": dotted(leaf.path), "path": leaf.path, "current": "overlay null"}
    reason = _unset_refusal(leaf, snapshot)
    if reason:
        return Item(action=BLOCKED, reason=f"left in place: {reason}", **base)
    return Item(action=UNSET, reason="nothing below it, so removing it changes nothing in effect", **base)


def plan_null_leaves(profile: Profile, snapshot: Snapshot) -> list[Item]:
    declared = [entry.path for entry in profile.switches] + [entry.path for entry in profile.settings]
    return [
        plan_null_leaf(leaf, snapshot)
        for leaf in snapshot.null_leaves
        if leaf.path not in declared
        and not (
            any(other[: len(leaf.path)] == leaf.path for other in declared) and _masking_reason(leaf, snapshot) is None
        )
    ]


def plan_group(name: str, snapshot: Snapshot) -> Item:
    if name in snapshot.groups:
        return Item(kind="group", label=name, action=IN_SYNC, current="exists")
    return Item(
        kind="group", label=name, action=BLOCKED, reason="missing; the profile only checks groups, it never creates one"
    )


def build_plan(profile: Profile, snapshot: Snapshot) -> list[Item]:
    return (
        [plan_switch(entry, snapshot) for entry in profile.switches]
        + [plan_setting(entry, snapshot) for entry in profile.settings]
        + plan_null_leaves(profile, snapshot)
        + [plan_group(name, snapshot) for name in profile.required_groups]
    )


def write_payload(items: Sequence[Item]) -> dict[str, Any]:
    sections: dict[str, Any] = {}
    for item in items:
        if item.action not in (CHANGE, UNSET):
            continue
        if item.path is None or (item.action == CHANGE and item.desired is None):
            raise ProfileError(f"refusing to write {item.label}: no value to write")
        node = sections
        for key in item.path[:-1]:
            node = node.setdefault(key, {})
        node[item.path[-1]] = item.desired if item.action == CHANGE else None
    return {"sections": sections}


def post_changes(client: httpx.Client, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        response = client.post(SERVER_CONFIG_PATH, json=payload)
    except httpx.HTTPError as exc:
        raise InstanceError(f"POST {SERVER_CONFIG_PATH} failed: {type(exc).__name__}") from exc
    if response.status_code != 200:
        raise InstanceError(_brief(response))
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _say(out: TextIO, line: str) -> None:
    out.write(scanner.redact(line) + "\n")


def render_plan(items: Sequence[Item], out: TextIO, *, verbose: bool) -> None:
    marks = {CHANGE: "~", UNSET: "x", SKIP: "-", BLOCKED: "!", IN_SYNC: "="}
    for item in items:
        if item.action == IN_SYNC and not verbose:
            continue
        line = f"  {marks[item.action]} {item.kind} {item.label}"
        if item.action == CHANGE:
            line += f": {item.current} -> {_show(item.desired)}"
        elif item.action == UNSET:
            line += f": {item.current} -> unset"
        elif item.current:
            line += f": {item.current}"
        if item.reason:
            line += f" [{item.reason}]"
        _say(out, line)
    counts = {action: sum(1 for i in items if i.action == action) for action in (CHANGE, IN_SYNC, SKIP, BLOCKED, UNSET)}
    _say(out, "Plan: " + ", ".join(f"{n} {action}" for action, n in counts.items()))


def restart_pending(result: Mapping[str, Any], written: Sequence[Item]) -> bool:
    if result.get("restart_required") is not False:
        return True
    effects = result.get("sections_effect")
    if isinstance(effects, dict) and any(effect != "live" for effect in effects.values()):
        return True
    return any(item.kind == "switch" and item.effect != "live" for item in written)


def _exit_code(items: Sequence[Item], *, restart: bool) -> int:
    actions = {item.action for item in items}
    if actions & {BLOCKED, CHANGE, UNSET}:
        return EXIT_DRIFT
    if restart:
        return EXIT_RESTART
    return EXIT_OK


def run(profile: Profile, client: httpx.Client, *, apply: bool, verbose: bool, out: TextIO) -> int:
    snapshot = fetch_snapshot(client)
    refused = refusals(profile, snapshot)
    if refused:
        raise ProfileError("; ".join(refused))
    items = build_plan(profile, snapshot)
    render_plan(items, out, verbose=verbose)
    if not apply:
        changes = sum(1 for item in items if item.action == CHANGE)
        unsets = sum(1 for item in items if item.action == UNSET)
        _say(
            out,
            f"Plan only: {changes} change(s) and {unsets} null leaf removal(s) would be written. "
            "Re-run with --apply to write them.",
        )
        return EXIT_DRIFT if BLOCKED in {item.action for item in items} else EXIT_OK
    payload = write_payload(items)
    restart = False
    if payload["sections"]:
        result = post_changes(client, payload)
        targets = result.get("restart_targets") or []
        _say(out, f"Applied: restart_required={result.get('restart_required')} restart_targets={targets}")
        restart = restart_pending(result, [item for item in items if item.action in (CHANGE, UNSET)])
    else:
        _say(out, "Nothing to write.")
    after = build_plan(profile, fetch_snapshot(client))
    pending = [item for item in after if item.action not in (IN_SYNC, SKIP)]
    if pending:
        _say(out, "After apply:")
        render_plan(after, out, verbose=False)
    if restart:
        _say(out, "Restart pending: the written values apply after the named processes restart.")
    return _exit_code(after, restart=restart)


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Converge an Agnes instance on a declarative profile of server-config values, feature switches and "
            f"required groups. Reads the instance URL from {ENV_URL} and an admin token from {ENV_TOKEN} (never "
            "from arguments) and never prints the token. Without --apply it only prints the plan. With --apply it "
            "writes the differences through POST /api/admin/server-config, never a danger-zone edit, a secret or a "
            "project_id, then re-reads the instance to verify. A null leaf left in the overlay is reported as drift; "
            "--apply removes it (posts null) only when the instance reports that nothing below it would take effect "
            "(null_leaves), and otherwise leaves it in place. Exit 0 in sync (or plan computed), 1 drift that the "
            "profile cannot fix, 2 bad profile or configuration, 3 written but a restart is pending. The server "
            "reports a value as effective as soon as it is written, so only the run that writes it can report the "
            "pending restart; a later run exits 0 even when that restart has not happened yet."
        )
    )
    parser.add_argument(
        "--profile", type=Path, default=DEFAULT_PROFILE, help="profile YAML (default: the regression profile)"
    )
    parser.add_argument("--apply", action="store_true", help="write the differences; without it, print the plan only")
    parser.add_argument("--verbose", action="store_true", help="also list the entries already in sync")
    return parser.parse_args(argv)


def main(
    argv: Sequence[str] | None = None,
    environ: Mapping[str, str] | None = None,
    transport: httpx.BaseTransport | None = None,
    out: TextIO | None = None,
) -> int:
    args = parse_args(argv)
    stream = out or sys.stdout
    try:
        profile = load_profile(args.profile)
        target = load_target(os.environ if environ is None else environ)
    except (ProfileError, ConfigError) as exc:
        _say(sys.stderr if out is None else stream, f"error: {exc}")
        return EXIT_USAGE
    mode = "apply" if args.apply else "plan"
    _say(stream, f"Profile {profile.name} ({args.profile.name}) against {target.base_url}, mode {mode}")
    try:
        with build_client(target, transport) as client:
            return run(profile, client, apply=args.apply, verbose=args.verbose, out=stream)
    except ProfileError as exc:
        _say(stream, f"error: profile refused, nothing written: {exc}")
        return EXIT_USAGE
    except InstanceError as exc:
        _say(stream, f"error: {exc}")
        return EXIT_DRIFT


if __name__ == "__main__":
    raise SystemExit(main())
