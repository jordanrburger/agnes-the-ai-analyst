from __future__ import annotations

import ast
from functools import cache
from pathlib import Path

from app import instance_config
from app.api import admin

ROOT = Path(__file__).resolve().parents[1]
INSTANCE_CONFIG = ROOT / "app" / "instance_config.py"
RUNTIME_ROOTS = ("app", "src", "cli", "services", "connectors")
READER_FILES = sorted(p for root in RUNTIME_ROOTS for p in (ROOT / root).rglob("*.py") if "/tests/" not in p.as_posix())

NOT_EDITABLE: dict[tuple[str, ...], str] = {
    ("enabled",): "locked switch: turning the feature on needs a reader host and a bucket",
    ("host",): "reader hostname is startup-owned and validated by validate_artifacts",
    ("default_visibility",): "instance-wide sharing default not yet exposed in the admin panel",
    ("reader_menu_default",): "reader-menu default not yet exposed in the admin panel",
    ("upload_grace_seconds",): "upload grace window not yet exposed in the admin panel",
    ("summaries", "llm_enabled"): "sends document text to the AI provider, deliberately not runtime-editable",
    ("summaries", "suggest_per_minute"): "rate limit not yet exposed in the admin panel",
    ("summaries", "suggest_timeout_seconds"): "model budget not yet exposed in the admin panel",
    ("code_review", "enabled"): "security review switch, deliberately not runtime-editable",
    ("code_review", "timeout_seconds"): "review tuning not yet exposed in the admin panel",
    ("code_review", "max_input_chars"): "review tuning not yet exposed in the admin panel",
    ("code_review", "chunk_chars"): "review tuning not yet exposed in the admin panel",
    ("code_review", "rerun_limit"): "review tuning not yet exposed in the admin panel",
    ("code_review", "rerun_window_seconds"): "review tuning not yet exposed in the admin panel",
    ("code_review", "error_cooldown_seconds"): "review tuning not yet exposed in the admin panel",
    ("object_store", "backend"): "storage backend is startup-owned",
    ("object_store", "root"): "local store root is startup-owned",
    ("object_store", "prefix"): "storage layout is startup-owned",
    ("object_store", "bucket"): "bucket is startup-owned",
    ("object_store", "access_key_env"): "legacy credential indirection, credentials live in the vault",
    ("object_store", "secret_key_env"): "legacy credential indirection, credentials live in the vault",
    ("limits", "default_refresh_interval_s"): "size or rate cap not yet exposed in the admin panel",
    ("limits", "diff_max_bytes"): "size or rate cap not yet exposed in the admin panel",
    ("limits", "max_comments_per_hour"): "size or rate cap not yet exposed in the admin panel",
    ("limits", "max_concurrent_streams"): "size or rate cap not yet exposed in the admin panel",
    ("limits", "max_exports_per_hour"): "size or rate cap not yet exposed in the admin panel",
    ("limits", "max_html_bytes"): "size or rate cap not yet exposed in the admin panel",
    ("limits", "max_live_versions"): "size or rate cap not yet exposed in the admin panel",
    ("limits", "max_reads_listed"): "size or rate cap not yet exposed in the admin panel",
    ("limits", "max_refreshes_per_day"): "size or rate cap not yet exposed in the admin panel",
    ("limits", "max_versions_per_day"): "size or rate cap not yet exposed in the admin panel",
    ("limits", "max_watch_channels_per_user"): "size or rate cap not yet exposed in the admin panel",
    ("limits", "max_webhook_tests_per_hour"): "size or rate cap not yet exposed in the admin panel",
    ("limits", "max_webhooks_per_artifact"): "size or rate cap not yet exposed in the admin panel",
    ("limits", "min_refresh_interval_s"): "size or rate cap not yet exposed in the admin panel",
    ("limits", "query_timeout_s"): "size or rate cap not yet exposed in the admin panel",
    ("design_systems", "font_hosts"): "design-system cap not yet exposed in the admin panel",
    ("design_systems", "max_alias_depth"): "design-system cap not yet exposed in the admin panel",
    ("design_systems", "max_bundle_bytes"): "design-system cap not yet exposed in the admin panel",
    ("design_systems", "max_component_bytes"): "design-system cap not yet exposed in the admin panel",
    ("design_systems", "max_components"): "design-system cap not yet exposed in the admin panel",
    ("design_systems", "max_description_chars"): "design-system cap not yet exposed in the admin panel",
    ("design_systems", "max_font_links"): "design-system cap not yet exposed in the admin panel",
    ("design_systems", "max_guidance_bytes"): "design-system cap not yet exposed in the admin panel",
    ("design_systems", "max_palette"): "design-system cap not yet exposed in the admin panel",
    ("design_systems", "max_per_owner"): "design-system cap not yet exposed in the admin panel",
    ("design_systems", "max_token_depth"): "design-system cap not yet exposed in the admin panel",
    ("design_systems", "max_tokens"): "design-system cap not yet exposed in the admin panel",
    ("design_systems", "max_versions"): "design-system cap not yet exposed in the admin panel",
    ("design_systems", "max_versions_per_day"): "design-system cap not yet exposed in the admin panel",
}


def _str_args(call: ast.Call) -> tuple[str, ...] | None:
    out = []
    for arg in call.args:
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            out.append(arg.value)
        else:
            break
    return tuple(out)


def _is_name(node: ast.AST, name: str) -> bool:
    return isinstance(node, ast.Name) and node.id == name


def _get_call_target(call: ast.AST) -> tuple[ast.AST, str] | None:
    if not (
        isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and call.func.attr == "get"
        and call.args
        and isinstance(call.args[0], ast.Constant)
        and isinstance(call.args[0].value, str)
    ):
        return None
    receiver = call.func.value
    if isinstance(receiver, ast.BoolOp):
        receiver = receiver.values[0]
    return receiver, call.args[0].value


def _artifacts_config_paths(func: ast.FunctionDef) -> set[tuple[str, ...]]:
    scope: dict[str, tuple[str, ...]] = {"raw": ()}
    paths: set[tuple[str, ...]] = set()

    def resolve(receiver: ast.AST) -> tuple[str, ...] | None:
        if isinstance(receiver, ast.Name):
            return scope.get(receiver.id)
        target = _get_call_target(receiver)
        if target is None:
            return None
        inner, key = target
        base = resolve(inner)
        return None if base is None else (*base, key)

    for node in ast.walk(func):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            value = node.value.body if isinstance(node.value, ast.IfExp) else node.value
            resolved = resolve(value)
            if resolved is not None and resolved:
                scope[node.targets[0].id] = resolved
    for node in ast.walk(func):
        target = _get_call_target(node)
        if target is None:
            continue
        base = resolve(target[0])
        if base is not None:
            paths.add((*base, target[1]))
    parents = {p[:i] for p in paths for i in range(1, len(p))}
    return {p for p in paths if p not in parents}


def _wrapped_get_value_paths(tree: ast.Module) -> set[tuple[str, ...]]:
    wrappers: dict[str, tuple[tuple[str, ...], int]] = {}
    for func in ast.walk(tree):
        if not isinstance(func, ast.FunctionDef):
            continue
        params = [a.arg for a in func.args.args]
        for node in ast.walk(func):
            if not (isinstance(node, ast.Call) and _is_name(node.func, "get_value")):
                continue
            strs = _str_args(node)
            if not strs or strs[0] != "artifacts" or len(node.args) <= len(strs):
                continue
            tail = node.args[len(strs)]
            if isinstance(tail, ast.Starred):
                tail = tail.value
            if isinstance(tail, ast.Name) and tail.id in params:
                wrappers[func.name] = (strs[1:], params.index(tail.id))
    paths: set[tuple[str, ...]] = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in wrappers):
            continue
        prefix, index = wrappers[node.func.id]
        if index < len(node.args):
            arg = node.args[index]
            items = arg.elts if isinstance(arg, ast.Tuple) else [arg]
            if items and all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in items):
                paths.add((*prefix, *(e.value for e in items)))
    return paths


@cache
def _read_paths() -> frozenset[tuple[str, ...]]:
    paths: set[tuple[str, ...]] = set()
    for file in READER_FILES:
        text = file.read_text(encoding="utf-8")
        if "artifacts" not in text:
            continue
        tree = ast.parse(text)
        paths |= _wrapped_get_value_paths(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "artifacts_config" and file == INSTANCE_CONFIG:
                paths |= _artifacts_config_paths(node)
            if isinstance(node, ast.FunctionDef) and node.name == "artifacts_object_store_config":
                for inner in ast.walk(node):
                    if isinstance(inner, ast.Call) and _is_name(inner.func, "_v"):
                        strs = _str_args(inner)
                        if strs:
                            paths.add(("object_store", strs[0]))
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Name) and func.id == "_artifacts_section":
                strs = _str_args(node)
                if len(strs) >= 2:
                    paths.add(strs)
            if isinstance(func, ast.Name) and func.id == "get_value":
                strs = _str_args(node)
                if len(strs) >= 2 and strs[0] == "artifacts" and len(node.args) == len(strs):
                    paths.add(strs[1:])
    for key in instance_config._ARTIFACTS_LIMIT_DEFAULTS:
        paths.add(("limits", key))
    for key in instance_config._ARTIFACTS_DS_LIMIT_DEFAULTS:
        paths.add(("design_systems", key))
    return frozenset(paths)


def _declared_paths() -> set[tuple[str, ...]]:
    out: set[tuple[str, ...]] = set()

    def walk(prefix: tuple[str, ...], fields: dict) -> None:
        for name, spec in fields.items():
            if spec.get("kind") == "object" and "fields" in spec:
                walk((*prefix, name), spec["fields"])
            else:
                out.add((*prefix, name))

    walk((), admin._KNOWN_FIELDS["artifacts"])
    return out


def _allowlisted(path: tuple[str, ...]) -> bool:
    return path in NOT_EDITABLE


def _undeclared(read: set[tuple[str, ...]], declared: set[tuple[str, ...]]) -> list[str]:
    return sorted(".".join(p) for p in read if p not in declared and not _allowlisted(p))


def _message(keys: list[str]) -> str:
    return (
        "artifacts settings read by the config resolver are not editable in /admin/server-config: "
        + ", ".join(f"artifacts.{k}" for k in keys)
        + ". Declare each in app/api/admin.py _KNOWN_FIELDS['artifacts'] and in the matching "
        "_ARTIFACTS_EDITABLE_*_KEYS set (docs/CONFIGURATION.md), or add it to NOT_EDITABLE in "
        "tests/test_artifacts_config_editable.py with the reason it must stay file-only."
    )


def test_every_artifacts_setting_the_resolver_reads_is_admin_editable() -> None:
    undeclared = _undeclared(_read_paths(), _declared_paths())
    assert not undeclared, _message(undeclared)


def test_allowlist_has_no_stale_entries() -> None:
    read = _read_paths()
    declared = _declared_paths()
    stale = sorted(".".join(p) for p in NOT_EDITABLE if p not in read or p in declared)
    assert not stale, "NOT_EDITABLE lists keys that are no longer read or are now declared; remove them: " + ", ".join(
        stale
    )


def test_declared_keys_are_accepted_by_the_save_validator() -> None:
    sets = {
        "code_review": admin._ARTIFACTS_EDITABLE_CODE_REVIEW_KEYS,
        "editor_assistant": admin._ARTIFACTS_EDITABLE_EDITOR_ASSISTANT_KEYS,
        "status_bars": admin._ARTIFACTS_EDITABLE_STATUS_BARS_KEYS,
        "expiry_reminders": admin._ARTIFACTS_EDITABLE_EXPIRY_REMINDERS_KEYS,
        "usage_telemetry": admin._ARTIFACTS_EDITABLE_USAGE_TELEMETRY_KEYS,
        "chat": admin._ARTIFACTS_EDITABLE_CHAT_KEYS,
        "object_store": admin._ARTIFACTS_EDITABLE_OBJECT_STORE_KEYS,
        "limits": admin._ARTIFACTS_EDITABLE_LIMITS_KEYS,
        "reports": admin._ARTIFACTS_EDITABLE_REPORTS_KEYS,
        "follows": admin._ARTIFACTS_EDITABLE_FOLLOWS_KEYS,
    }
    missing = []
    for path in _declared_paths():
        if path[0] not in admin._ARTIFACTS_EDITABLE_TOP_KEYS or len(path) == 2 and path[1] not in sets[path[0]]:
            missing.append(".".join(path))
    assert not missing, (
        "declared in _KNOWN_FIELDS['artifacts'] but refused by _validate_artifacts_section; add to the matching "
        "_ARTIFACTS_EDITABLE_* set: " + ", ".join(missing)
    )


def test_planted_undeclared_key_is_caught() -> None:
    planted = _read_paths() | {("status_bars", "planted_new_key")}
    assert _undeclared(planted, _declared_paths()) == ["status_bars.planted_new_key"]
    assert "artifacts.status_bars.planted_new_key" in _message(["status_bars.planted_new_key"])


def test_every_declared_setting_is_read_by_the_scanner() -> None:
    unseen = sorted(".".join(p) for p in _declared_paths() - _read_paths())
    assert not unseen, (
        "declared in _KNOWN_FIELDS['artifacts'] but never seen by the resolver scan: either the setting is dead or "
        "it is read through a helper the scan cannot follow, so a new sibling would escape this guard: "
        + ", ".join(unseen)
    )
