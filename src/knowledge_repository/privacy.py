from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import cache, lru_cache
from pathlib import Path
from typing import Any

import yaml

POLICY_PATH = ".scout-state/privacy-policy.json"
HEAD_BYTES = 64 * 1024
FENCE = "---"
POLICY_UNREADABLE = "privacy-policy-unreadable"
CLASSIFIER_VERSION = 4
CEILING_LEVELS = ("none", "people", "org")
FROM_AGENTS = "knowledge-base/from-agents/"

_PERSON_RE = re.compile(r"^person:[^\s@,\[\]]+@[^\s@,\[\]]+$", re.IGNORECASE)
_GROUP_RE = re.compile(r"^group:[A-Za-z0-9_-]{1,64}$")
_DELEGATE_REF_RE = re.compile(r"^delegate:([a-z0-9][a-z0-9-]{0,39})\Z")
_SNAPSHOT = Path(__file__).with_name("privacy_snapshot.json")


@dataclass(frozen=True)
class CeilingRule:
    glob: str
    ceiling: str
    kinds: tuple[str, ...] | None = None

    def matches(self, rel: str, kind: str | None) -> bool:
        if not glob_match(self.glob, rel):
            return False
        return self.kinds is None or (kind is not None and kind in self.kinds)


@dataclass(frozen=True)
class ScopeDefault:
    glob: str
    scope: str | tuple[str, ...]


@dataclass(frozen=True)
class Policy:
    local_only_always: tuple[str, ...]
    local_only: tuple[str, ...]
    sync_allow: tuple[str, ...]
    visibility_defaults: tuple[tuple[str, str], ...]
    shared_files: tuple[str, ...]
    unreadable: bool = False
    federation_enabled: bool = False
    federation_ceilings: tuple[CeilingRule, ...] = ()
    federation_ceilings_overlay: tuple[CeilingRule, ...] = ()
    federation_defaults: tuple[ScopeDefault, ...] = ()


@dataclass(frozen=True)
class Label:
    path: str
    visibility: str
    visibility_source: str
    federation_scope: str | tuple[str, ...] = "none"
    federation_scope_declared: str | tuple[str, ...] = "none"
    federation_source: str = "disabled"
    ceiling: str = "none"
    local_only: bool = False
    shared_file: bool = False
    warnings: tuple[str, ...] = field(default=())

    def to_json(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "visibility": self.visibility,
            "visibility_source": self.visibility_source,
            "federation_scope": _scope_json(self.federation_scope),
            "federation_scope_declared": _scope_json(self.federation_scope_declared),
            "federation_source": self.federation_source,
            "ceiling": self.ceiling,
            "local_only": self.local_only,
            "shared_file": self.shared_file,
            "warnings": list(self.warnings),
        }


def _scope_json(scope: str | tuple[str, ...]) -> str | list[str]:
    return list(scope) if isinstance(scope, tuple) else scope


def scope_text(scope: str | list[str] | tuple[str, ...]) -> str:
    return scope if isinstance(scope, str) else ",".join(scope)


@cache
def _glob_re(glob: str) -> re.Pattern[str]:
    out: list[str] = []
    i = 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif glob.startswith("**", i):
            out.append(".*")
            i += 2
        elif glob[i] == "*":
            out.append("[^/]*")
            i += 1
        elif glob[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(glob[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def glob_match(glob: str, rel: str) -> bool:
    return bool(_glob_re(glob).match(rel))


def _any(globs: Iterable[str], rel: str) -> bool:
    return any(glob_match(g, rel) for g in globs)


def _dedup(items: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(items))


def _parse_visibility(value: Any) -> str | None:
    if isinstance(value, str):
        v = value.strip().lower()
        if v in ("normal", "private"):
            return v
    return None


def _str_list(value: Any) -> tuple[str, ...] | None:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        return None
    return tuple(value)


def _parse_ceiling(value: Any) -> str | None:
    if isinstance(value, str):
        v = value.strip().lower()
        if v in CEILING_LEVELS:
            return v
    return None


def _ceiling_rule(entry: Any) -> CeilingRule | None:
    if not isinstance(entry, Mapping) or not isinstance(entry.get("glob"), str):
        return None
    kinds: tuple[str, ...] | None = None
    if "kinds" in entry:
        raw = _str_list(entry["kinds"])
        if raw is not None:
            kinds = _dedup(k.strip().lower() for k in raw)
    return CeilingRule(glob=entry["glob"], ceiling=_parse_ceiling(entry.get("ceiling")) or "none", kinds=kinds)


def _scope_default(entry: Any) -> ScopeDefault | None:
    if not isinstance(entry, Mapping) or not isinstance(entry.get("glob"), str):
        return None
    return ScopeDefault(glob=entry["glob"], scope=_parse_federation_scope(entry.get("scope")) or "none")


def _ceiling_rules(entries: Any) -> tuple[CeilingRule, ...] | None:
    if not isinstance(entries, list):
        return None
    return tuple(rule for rule in map(_ceiling_rule, entries) if rule is not None)


def _scope_defaults(entries: Any) -> tuple[ScopeDefault, ...] | None:
    if not isinstance(entries, list):
        return None
    return tuple(default for default in map(_scope_default, entries) if default is not None)


def _federation_enabled(value: Any) -> bool:
    return isinstance(value, Mapping) and value.get("enabled") is True


def _policy_from_document(raw: Mapping[str, Any]) -> Policy | None:
    body = raw.get("policy", raw)
    if not isinstance(body, Mapping):
        return None
    local = body.get("local_only")
    if not isinstance(local, Mapping):
        return None
    always = _str_list(local.get("always", []))
    default = _str_list(local.get("default", []))
    sync_allow = _str_list(local.get("sync_allow", []))
    shared = _str_list(body.get("shared_files", []))
    entries = body.get("visibility_defaults", [])
    ceilings = _ceiling_rules(body.get("federation_ceilings", []))
    ceilings_overlay = _ceiling_rules(body.get("federation_ceilings_overlay", []))
    scope_defaults = _scope_defaults(body.get("federation_defaults", []))
    if (
        always is None
        or default is None
        or sync_allow is None
        or shared is None
        or not isinstance(entries, list)
        or ceilings is None
        or ceilings_overlay is None
        or scope_defaults is None
    ):
        return None
    defaults: list[tuple[str, str]] = []
    for entry in entries:
        if not isinstance(entry, Mapping) or not isinstance(entry.get("glob"), str):
            return None
        defaults.append((entry["glob"], _parse_visibility(entry.get("visibility")) or "private"))
    return Policy(
        local_only_always=always,
        local_only=default,
        sync_allow=sync_allow,
        visibility_defaults=tuple(defaults),
        shared_files=shared,
        federation_enabled=_federation_enabled(body.get("federation")),
        federation_ceilings=ceilings,
        federation_ceilings_overlay=ceilings_overlay,
        federation_defaults=scope_defaults,
    )


@lru_cache(maxsize=1)
def engine_default() -> Policy:
    policy = _policy_from_document(json.loads(_SNAPSHOT.read_text(encoding="utf-8")))
    if policy is None:
        raise ValueError("the bundled Scout privacy snapshot is malformed")
    return policy


def policy_from_overlay(overlay: Mapping[str, Any] | None) -> Policy:
    base = engine_default()
    if overlay is None or not isinstance(overlay, Mapping):
        return base
    local_only = base.local_only
    add = _str_list(overlay.get("local_only_add")) if "local_only_add" in overlay else None
    if add is not None:
        local_only = _dedup((*local_only, *add))
    vis_defaults = base.visibility_defaults
    entries = overlay.get("visibility_defaults")
    if isinstance(entries, list):
        added = [
            (entry["glob"], _parse_visibility(entry.get("visibility")) or "private")
            for entry in entries
            if isinstance(entry, dict) and isinstance(entry.get("glob"), str)
        ]
        vis_defaults = (*added, *vis_defaults)
    shared_files = base.shared_files
    shared_add = _str_list(overlay.get("shared_files_add")) if "shared_files_add" in overlay else None
    if shared_add is not None:
        shared_files = _dedup((*shared_files, *shared_add))
    enabled = base.federation_enabled
    federation = overlay.get("federation")
    if isinstance(federation, Mapping) and "enabled" in federation:
        enabled = federation["enabled"] is True
    return Policy(
        local_only_always=base.local_only_always,
        local_only=local_only,
        sync_allow=base.sync_allow,
        visibility_defaults=vis_defaults,
        shared_files=shared_files,
        federation_enabled=enabled,
        federation_ceilings=base.federation_ceilings,
        federation_ceilings_overlay=_ceiling_rules(overlay.get("federation_ceilings")) or (),
        federation_defaults=(*(_scope_defaults(overlay.get("federation_defaults")) or ()), *base.federation_defaults),
    )


def policy_from_bytes(data: bytes | None) -> Policy:
    base = engine_default()
    if data is None:
        return base
    try:
        raw = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raw = None
    policy = _policy_from_document(raw) if isinstance(raw, Mapping) else None
    if policy is None:
        return Policy(
            local_only_always=base.local_only_always,
            local_only=base.local_only,
            sync_allow=base.sync_allow,
            visibility_defaults=base.visibility_defaults,
            shared_files=base.shared_files,
            unreadable=True,
        )
    return Policy(
        local_only_always=_dedup((*base.local_only_always, *policy.local_only_always)),
        local_only=policy.local_only,
        sync_allow=base.sync_allow,
        visibility_defaults=policy.visibility_defaults,
        shared_files=_dedup((*base.shared_files, *policy.shared_files)),
        federation_enabled=policy.federation_enabled,
        federation_ceilings=policy.federation_ceilings,
        federation_ceilings_overlay=policy.federation_ceilings_overlay,
        federation_defaults=policy.federation_defaults,
    )


class Unparseable(Exception):
    pass


def frontmatter_lines(text: str) -> list[str] | None:
    lines = text.removeprefix("﻿").splitlines()
    if not lines or lines[0].rstrip() != FENCE:
        return None
    for i, raw in enumerate(lines[1:], 1):
        if raw.rstrip() == FENCE:
            return list(lines[1:i])
    raise Unparseable


def parse_frontmatter(text: str | None) -> dict[str, Any] | None:
    if text is None:
        return None
    block = frontmatter_lines(text)
    if block is None:
        return None
    try:
        data = yaml.safe_load("\n".join(block))
    except Exception as exc:
        raise Unparseable from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise Unparseable
    return data


def _parse_principal(entry: Any) -> str | None:
    if not isinstance(entry, str):
        return None
    p = entry.strip()
    if _PERSON_RE.match(p):
        return p.lower()
    if _GROUP_RE.match(p):
        return p
    return None


def _parse_federation_scope(value: Any) -> str | tuple[str, ...] | None:
    if isinstance(value, str):
        v = value.strip().lower()
        return v if v in ("none", "org") else None
    if isinstance(value, list):
        principals = [_parse_principal(e) for e in value]
        if any(p is None for p in principals):
            return None
        canon = _dedup(p for p in principals if p is not None)
        return canon or "none"
    return None


def decode_head(data: bytes) -> str:
    return data[:HEAD_BYTES].decode("utf-8", errors="replace")


def _level(level: str) -> int:
    return CEILING_LEVELS.index(level)


def _first_ceiling(rules: Iterable[CeilingRule], rel: str, kind: str | None) -> str | None:
    return next((rule.ceiling for rule in rules if rule.matches(rel, kind)), None)


def folder_ceiling(policy: Policy, rel: str, kind: str | None) -> str:
    levels = [
        _first_ceiling(engine_default().federation_ceilings, rel, kind),
        _first_ceiling(policy.federation_ceilings, rel, kind),
    ]
    if None in levels:
        return "none"
    narrowed = _first_ceiling(policy.federation_ceilings_overlay, rel, kind)
    return min((level for level in (*levels, narrowed) if level is not None), key=_level)


def cap_scope(scope: str | tuple[str, ...], ceiling: str) -> str | tuple[str, ...]:
    if scope == "none" or ceiling == "none":
        return "none"
    if ceiling == "org":
        return scope
    if not isinstance(scope, tuple):
        return "none"
    return tuple(p for p in scope if p.startswith("person:")) or "none"


def scope_admits(scope: Any, principals: Iterable[str]) -> tuple[str, ...]:
    if not isinstance(scope, list | tuple):
        return ()
    listed = set(scope)
    return tuple(p for p in principals if p in listed)


def _federation(
    policy: Policy, rel: str, declared: str | tuple[str, ...], declared_present: bool, ceiling: str
) -> tuple[str | tuple[str, ...], str]:
    if not policy.federation_enabled:
        return "none", "disabled"
    wanted: str | tuple[str, ...]
    if declared_present:
        wanted, source = declared, "frontmatter"
    else:
        default = next((d for d in policy.federation_defaults if glob_match(d.glob, rel)), None)
        wanted, source = (default.scope if default else "none"), "default"
    scope = cap_scope(wanted, ceiling)
    return scope, ("ceiling" if scope != wanted else source)


def classify(rel: str, text: str | None, policy: Policy) -> Label:
    local_only = (_any(policy.local_only_always, rel) and not _any(policy.sync_allow, rel)) or _any(
        policy.local_only, rel
    )
    shared_by_path = _any(policy.shared_files, rel)
    if policy.unreadable:
        return Label(
            path=rel,
            visibility="private",
            visibility_source="forced",
            local_only=local_only,
            shared_file=shared_by_path,
            warnings=(POLICY_UNREADABLE,),
        )
    try:
        fm = parse_frontmatter(text)
    except Unparseable:
        return Label(
            path=rel,
            visibility="private",
            visibility_source="forced",
            federation_source=_federation(policy, rel, "none", False, "none")[1],
            local_only=local_only,
            shared_file=shared_by_path,
            warnings=("frontmatter-unparseable",),
        )
    warnings: list[str] = []
    declared_visibility: str | None = None
    declared: str | tuple[str, ...] = "none"
    declared_present = False
    kind: str | None = None
    shared_source = False
    delegate_source = False
    promoted = False
    if fm:
        if "visibility" in fm:
            declared_visibility = _parse_visibility(fm["visibility"])
            if declared_visibility is None:
                warnings.append("visibility-value")
                declared_visibility = "private"
        if "federation_scope" in fm:
            declared_present = True
            scope = _parse_federation_scope(fm["federation_scope"])
            if scope is None:
                warnings.append("visibility-value")
            else:
                declared = scope
        raw_kind = fm.get("kind")
        kind = (raw_kind.strip().lower() or None) if isinstance(raw_kind, str) else None
        source_value = fm.get("source")
        sources = (
            [source_value] if isinstance(source_value, str) else source_value if isinstance(source_value, list) else []
        )
        shared_source = any(isinstance(v, str) and v.strip().casefold().startswith("shared:") for v in sources)
        delegate_source = any(isinstance(v, str) and v.strip().casefold().startswith("delegate:") for v in sources)
        promoted_from = fm.get("promoted_from")
        promoted = isinstance(promoted_from, str) and _DELEGATE_REF_RE.match(promoted_from) is not None
    if declared_visibility is not None:
        visibility, source = declared_visibility, "frontmatter"
    else:
        match = next((v for g, v in policy.visibility_defaults if glob_match(g, rel)), None)
        if match is None:
            visibility, source = "normal", "default"
        else:
            visibility, source = ("normal" if match == "normal" else "private"), "path_default"
    if visibility == "private" and declared != "none":
        warnings.append("privacy-contradiction")
    by_folder = folder_ceiling(policy, rel, kind)
    by_delegate = delegate_source or (rel.startswith(FROM_AGENTS) and not promoted)
    forced_none = visibility == "private" or local_only or by_delegate or shared_source
    ceiling = "none" if forced_none else by_folder
    if not forced_none and cap_scope(declared, by_folder) != declared:
        warnings.append("federation-ceiling")
    effective, federation_source = _federation(policy, rel, declared, declared_present, ceiling)
    return Label(
        path=rel,
        visibility=visibility,
        visibility_source=source,
        federation_scope=effective,
        federation_scope_declared=declared,
        federation_source=federation_source,
        ceiling=ceiling,
        local_only=local_only,
        shared_file=shared_by_path or declared != "none" or effective != "none",
        warnings=_dedup(warnings),
    )
