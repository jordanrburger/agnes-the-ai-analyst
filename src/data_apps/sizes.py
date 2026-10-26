from __future__ import annotations

import re
from typing import Any, Mapping, NamedTuple


class AppSize(NamedTuple):
    mem_limit: str
    cpus: float


SIZES: dict[str, AppSize] = {
    "xsmall": AppSize("512m", 0.5),
    "small": AppSize("1g", 1.0),
    "medium": AppSize("2g", 2.0),
    "large": AppSize("4g", 4.0),
}

DEFAULT_SIZE = "small"
CUSTOM_SIZE = "custom"

_MEMORY_RE = re.compile(r"^([0-9]+)([mg])$")


def is_valid(name: object) -> bool:
    return isinstance(name, str) and name in SIZES


def instance_default(defaults: Mapping[str, Any] | None = None, slug: str | None = None) -> AppSize:
    base = SIZES[DEFAULT_SIZE]
    if defaults is None:
        from app.instance_config import get_value

        memory = get_value("data_apps", "default_mem_limit", default=base.mem_limit)
        cpus_raw = get_value("data_apps", "default_cpus", default=base.cpus)
    else:
        memory = defaults.get("default_mem_limit") or base.mem_limit
        cpus_raw = defaults.get("default_cpus") or base.cpus
    try:
        cpus = float(cpus_raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"data app {slug}: invalid default_cpus '{cpus_raw}': {exc}") from exc
    return AppSize(str(memory), cpus)


def class_matching(size: AppSize) -> str | None:
    for name, candidate in SIZES.items():
        if candidate.mem_limit == size.mem_limit.lower() and candidate.cpus == size.cpus:
            return name
    return None


def resolve(row: Mapping[str, Any], defaults: Mapping[str, Any] | None = None) -> tuple[str, AppSize]:
    stored = row.get("size")
    if is_valid(stored):
        return stored, SIZES[stored]
    fallback = instance_default(defaults, row.get("slug"))
    legacy_memory = row.get("mem_limit") or ""
    legacy_cpus = row.get("cpu_limit") or ""
    if not legacy_memory and not legacy_cpus:
        return class_matching(fallback) or CUSTOM_SIZE, fallback
    try:
        cpus = float(legacy_cpus) if legacy_cpus else fallback.cpus
    except ValueError as exc:
        raise ValueError(f"data app {row.get('slug')}: invalid cpu_limit '{legacy_cpus}': {exc}") from exc
    return CUSTOM_SIZE, AppSize(legacy_memory or fallback.mem_limit, cpus)


def resources(size: AppSize) -> dict[str, Any]:
    return {"memory": size.mem_limit, "cpus": size.cpus}


def describe(size: AppSize) -> str:
    match = _MEMORY_RE.match(size.mem_limit)
    if match:
        amount, unit = match.groups()
        memory = f"{amount} {'GiB' if unit == 'g' else 'MiB'}"
    else:
        memory = size.mem_limit
    noun = "CPU" if size.cpus <= 1 else "CPUs"
    return f"{memory} memory, {size.cpus:g} {noun}"


def catalogue() -> list[dict[str, Any]]:
    return [{"name": name, **resources(size), "label": describe(size)} for name, size in SIZES.items()]


def short(memory: str, cpus: float | None) -> str:
    if cpus is None:
        return memory
    noun = "CPU" if cpus <= 1 else "CPUs"
    return f"{memory}, {cpus:g} {noun}"


def label_for(name: str, resources_payload: Mapping[str, Any] | None) -> str:
    if name in SIZES:
        return describe(SIZES[name])
    if not resources_payload:
        return ""
    cpus = resources_payload.get("cpus")
    memory = f"{resources_payload['memory']} memory"
    if cpus is None:
        return memory
    noun = "CPU" if cpus <= 1 else "CPUs"
    return f"{memory}, {cpus:g} {noun}"
