#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx

EXIT_EQUAL = 0
EXIT_DIFFERENT = 1
EXIT_USAGE = 2

VERSION_PATH = "/api/version"
SETTINGS_PATH = "/api/admin/server-config/settings"
UNCOMPARED_SETTING_KINDS = frozenset({"secret", "readonly"})
IGNORED_KEYS = frozenset({"build_tag", "version"})
NEVER_HASHED_LEAVES = frozenset({"project_id"})
PER_INSTANCE_PATHS = (
    "data_apps.object_store.bucket",
    "data_apps.object_store.prefix",
    "data_apps.object_store.root",
    "data_apps.object_store.endpoint_url",
    "data_apps.object_store.region",
    "artifacts.object_store.endpoint_url",
    "artifacts.object_store.region",
    "artifacts.usage_telemetry.endpoint",
    "chat.kai_agent_url",
    "ai.base_url",
    "wallet.discovery_url",
    "mcp.oauth_redirect_uri_allowlist",
    "product_events.instance_slug",
    "instance.privacy_policy_url",
    "instance.slug",
    "instance.favicon",
)
PER_INSTANCE_PATTERN = re.compile(r"^ai\.providers\.[^.\[]+\.base_url$")
CREDENTIAL_URL = re.compile(r"://[^/@\s]+@")


def _load_apply_profile() -> ModuleType:
    spec = importlib.util.spec_from_file_location("rc_apply_profile", Path(__file__).with_name("apply_profile.py"))
    if spec is None or spec.loader is None:
        raise ImportError("apply_profile.py not found next to fingerprint.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ap = _load_apply_profile()


def _flatten(tree: Any, prefix: tuple[str, ...] = ()) -> dict[str, Any]:
    if not isinstance(tree, dict):
        return {".".join(prefix): tree} if prefix else {}
    leaves: dict[str, Any] = {}
    for key, child in tree.items():
        leaves.update(_flatten(child, (*prefix, str(key))))
    return leaves


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()


def _secret_shaped(path: str, value: Any, patterns: Sequence[str]) -> bool:
    if isinstance(value, (bool, int, float)):
        return False
    lowered = path.lower()
    return any(pattern in lowered for pattern in patterns)


def config_leaves(profile: Any, snapshot: Any) -> dict[str, str]:
    touched = touched_sections(profile)
    leaves: dict[str, str] = {}
    for section in sorted(touched):
        effective = _flatten({section: _mapping(snapshot.merged.get(section))})
        effective.update(_flatten({section: _mapping(snapshot.overlay.get(section))}))
        for path, value in effective.items():
            if path.rsplit(".", 1)[-1] in NEVER_HASHED_LEAVES or _per_instance(path):
                continue
            if _secret_shaped(path, value, snapshot.secret_patterns) or _holds_credential_url(value):
                continue
            if any(_under(omitted, (path,)) for omitted in snapshot.omitted):
                continue
            leaves[path] = _digest(value)
    return leaves


def touched_sections(profile: Any) -> set[str]:
    return (
        {entry.path[0] for entry in profile.switches}
        | {entry.path[0] for entry in profile.settings}
        | set(profile.fingerprint_sections)
    )


def _under(path: str, prefixes: Sequence[str]) -> bool:
    return any(path == prefix or path.startswith((prefix + ".", prefix + "[")) for prefix in prefixes)


def _holds_credential_url(value: Any) -> bool:
    if isinstance(value, str):
        return bool(CREDENTIAL_URL.search(value))
    if isinstance(value, dict):
        return any(_holds_credential_url(v) for v in value.values())
    if isinstance(value, list):
        return any(_holds_credential_url(v) for v in value)
    return False


def setting_values(
    client: httpx.Client, sections: set[str], patterns: Sequence[str], omitted: frozenset[str]
) -> dict[str, dict[str, Any]]:
    try:
        response = client.get(SETTINGS_PATH)
        body = response.json() if response.status_code == 200 else None
    except (httpx.HTTPError, ValueError) as exc:
        raise ap.InstanceError(f"GET {SETTINGS_PATH} failed: {type(exc).__name__}") from exc
    rows = body.get("settings") if isinstance(body, dict) else None
    if not isinstance(rows, list):
        raise ap.InstanceError(f"GET {SETTINGS_PATH} did not return a settings list")
    values: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("section") not in sections:
            continue
        key = str(row.get("key", ""))
        if not key or row.get("kind") in UNCOMPARED_SETTING_KINDS or row.get("secret_set") is not None:
            continue
        if key.rsplit(".", 1)[-1] in NEVER_HASHED_LEAVES or _secret_shaped(key, row.get("value"), patterns):
            continue
        if _per_instance(key) or any(_under(path, (key,)) for path in omitted):
            continue
        if _holds_credential_url(row.get("value")):
            continue
        value = _without_never_hashed(row.get("value"), key)
        values[key] = {"value": _digest(value), "configured": row.get("source") != "default"}
    return values


def _per_instance(path: str) -> bool:
    return _under(path, PER_INSTANCE_PATHS) or bool(PER_INSTANCE_PATTERN.match(path))


def _without_never_hashed(value: Any, path: str) -> Any:
    if isinstance(value, dict):
        return {
            k: _without_never_hashed(v, f"{path}.{k}")
            for k, v in value.items()
            if str(k) not in NEVER_HASHED_LEAVES and not _per_instance(f"{path}.{k}")
        }
    if isinstance(value, list):
        return [_without_never_hashed(v, f"{path}[{i}]") for i, v in enumerate(value)]
    return value


def _merged_value(snapshot: Any, dotted_path: str) -> str:
    present, value = ap._leaf(snapshot.merged, tuple(dotted_path.split(".")))
    return str(value) if present and value is not None else ""


def build_fingerprint(profile: Any, client: httpx.Client) -> dict[str, Any]:
    try:
        response = client.get(VERSION_PATH)
        version = response.json() if response.status_code == 200 else {}
    except (httpx.HTTPError, ValueError) as exc:
        raise ap.InstanceError(f"GET {VERSION_PATH} failed: {type(exc).__name__}") from exc
    if not isinstance(version, dict):
        raise ap.InstanceError(f"GET {VERSION_PATH} did not return a JSON object")
    snapshot = ap.fetch_snapshot(client)
    plan = ap.plan_document(ap.build_plan(profile, snapshot))
    leaves = config_leaves(profile, snapshot)
    return {
        "build_tag": str(version.get("build_tag", "")),
        "version": str(version.get("version", "")),
        "profile": {
            "in_sync": not plan["changes"] and not plan["blocked"],
            "unknown_on_release": sorted(entry["path"] for entry in plan["unknown_on_release"] if entry["path"]),
        },
        "retired_keys": sorted(snapshot.retired),
        "config_sha256": _digest(leaves),
        "chat_provider": _merged_value(snapshot, "chat.provider"),
        "engine": _merged_value(snapshot, "chat.llm.provider"),
        "leaves": leaves,
        "switches": switch_states(snapshot),
        "settings": setting_values(client, touched_sections(profile), snapshot.secret_patterns, snapshot.omitted),
    }


DEFAULT_SWITCH_SOURCES = frozenset({"default", "preset"})


def switch_states(snapshot: Any) -> dict[str, dict[str, Any]]:
    return {
        name: {
            "value": row["value_label"] if row.get("value_label") is not None else row.get("effective"),
            "pinned": row.get("editable") is not True or row.get("source") not in DEFAULT_SWITCH_SOURCES,
        }
        for name, row in sorted(snapshot.flags.items())
    }


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _unknown(fp: Mapping[str, Any]) -> list[str]:
    profile = fp.get("profile")
    raw = profile.get("unknown_on_release") if isinstance(profile, dict) else None
    return [str(path) for path in raw or []]


def _retired(fp: Mapping[str, Any]) -> list[str]:
    raw = fp.get("retired_keys")
    return [str(path) for path in raw] if isinstance(raw, list) else []


def _excluded(path: str, unknown: Sequence[str]) -> bool:
    return any(path == prefix or path.startswith(prefix + ".") for prefix in unknown)


def differing_keys(a: Mapping[str, Any], b: Mapping[str, Any]) -> list[str]:
    unknown = sorted(set(_unknown(a)) | set(_unknown(b)))
    skipped = sorted(set(unknown) | set(_retired(a)))
    differing: list[str] = []
    for key in sorted(
        (set(a) | set(b))
        - IGNORED_KEYS
        - {"profile", "leaves", "config_sha256", "switches", "settings", "retired_keys"}
    ):
        if a.get(key) != b.get(key):
            differing.append(key)
    profile_a = _mapping(a.get("profile"))
    profile_b = _mapping(b.get("profile"))
    if profile_a.get("in_sync") != profile_b.get("in_sync"):
        differing.append("profile.in_sync")
    switches_a = _mapping(a.get("switches"))
    switches_b = _mapping(b.get("switches"))
    for name in sorted(set(switches_a) & set(switches_b)):
        state_a, state_b = _mapping(switches_a[name]), _mapping(switches_b[name])
        if not (state_a.get("pinned") or state_b.get("pinned")):
            continue
        if state_a.get("value") != state_b.get("value"):
            differing.append(f"switch.{name}")
    settings_a = _mapping(a.get("settings"))
    settings_b = _mapping(b.get("settings"))
    leaves_a = _mapping(a.get("leaves"))
    leaves_b = _mapping(b.get("leaves"))
    for key in sorted(set(settings_a) & set(settings_b)):
        state_a, state_b = _mapping(settings_a[key]), _mapping(settings_b[key])
        if (
            _excluded(key, skipped)
            or _per_instance(key)
            or not (state_a.get("configured") or state_b.get("configured"))
        ):
            continue
        if state_a.get("value") != state_b.get("value"):
            differing.append(f"setting.{key}")
    for path in sorted(set(leaves_a) | set(leaves_b)):
        if _excluded(path, skipped) or _per_instance(path):
            continue
        if leaves_a.get(path) != leaves_b.get(path):
            differing.append(f"config.{path}")
    if not leaves_a and not leaves_b and a.get("config_sha256") != b.get("config_sha256") and not unknown:
        differing.append("config_sha256")
    return differing


def compare(path_a: Path, path_b: Path) -> int:
    try:
        a = json.loads(path_a.read_text())
        b = json.loads(path_b.read_text())
    except (OSError, ValueError) as exc:
        print(f"error: cannot read fingerprints ({type(exc).__name__})", file=sys.stderr)
        return EXIT_USAGE
    if not isinstance(a, dict) or not isinstance(b, dict):
        print("error: a fingerprint must be a JSON object", file=sys.stderr)
        return EXIT_USAGE
    differing = differing_keys(a, b)
    for key in differing:
        print(f"differs: {key}")
    return EXIT_DIFFERENT if differing else EXIT_EQUAL


def capture(args: argparse.Namespace, environ: Mapping[str, str], transport: httpx.BaseTransport | None) -> int:
    try:
        profile = ap.load_profile(args.profile)
        target = ap.load_target(environ)
    except (ap.ProfileError, ap.ConfigError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    try:
        with ap.build_client(target, transport) as client:
            fingerprint = build_fingerprint(profile, client)
    except ap.InstanceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    args.out.write_text(json.dumps(fingerprint, sort_keys=True, indent=2) + "\n")
    return EXIT_EQUAL


def main(
    argv: Sequence[str] | None = None,
    environ: Mapping[str, str] | None = None,
    transport: httpx.BaseTransport | None = None,
) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments[:1] == ["compare"]:
        parser = argparse.ArgumentParser(
            prog="fingerprint.py compare",
            description="Exit 0 when the candidate's and the baseline's fingerprints agree, 1 when they differ. "
            "What the comparison leaves out: docs/RELEASING.md, S1 align.",
        )
        parser.add_argument("candidate", type=Path)
        parser.add_argument("baseline", type=Path)
        parsed = parser.parse_args(arguments[1:])
        return compare(parsed.candidate, parsed.baseline)
    parser = argparse.ArgumentParser(
        description=(
            "Write a fingerprint of an Agnes instance (version, whether the regression profile is in sync, a hash "
            f"of the overlay sections the profile touches, chat provider, engine). Reads {ap.ENV_URL} and "
            f"{ap.ENV_TOKEN} from the environment. 'fingerprint.py compare CANDIDATE BASELINE' exits 0 when two "
            "fingerprints agree and 1 when they differ; build tag, version, the listed per-instance paths, "
            "profile keys unknown on either release and keys the candidate retired are ignored."
        )
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--profile", type=Path, default=ap.DEFAULT_PROFILE)
    return capture(parser.parse_args(arguments), os.environ if environ is None else environ, transport)


if __name__ == "__main__":
    raise SystemExit(main())
