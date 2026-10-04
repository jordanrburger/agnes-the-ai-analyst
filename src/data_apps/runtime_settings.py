from __future__ import annotations

import hashlib
import json
import re

VAR_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
PLATFORM_PREFIX = "AGNES_"

MAX_ENV_VARS = 64
MAX_ENV_VALUE_BYTES = 2048

SLEEP_MODES = ("recreate", "pause")

MEM_LIMIT_RE = re.compile(r"^([1-9][0-9]{0,5})([mMgG])$")
MIN_MEM_MIB = 128
MAX_MEM_MIB = 64 * 1024
MIN_CPUS = 0.1
MAX_CPUS = 64.0

REDEPLOY_FIELDS = ("mem_limit", "cpus", "env")


class SettingsError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def check_var_name(name: str, kind: str) -> str | None:
    if not VAR_NAME_RE.match(name):
        return f"invalid_{kind}_name"
    if name.upper().startswith(PLATFORM_PREFIX):
        return f"reserved_{kind}_name"
    return None


def normalise_mem_limit(raw: str) -> str:
    value = raw.strip()
    if value == "":
        return ""
    match = MEM_LIMIT_RE.match(value)
    if not match:
        raise SettingsError("invalid_mem_limit")
    amount = int(match.group(1))
    unit = match.group(2).lower()
    mib = amount * 1024 if unit == "g" else amount
    if mib < MIN_MEM_MIB or mib > MAX_MEM_MIB:
        raise SettingsError("invalid_mem_limit")
    return f"{amount}{unit}"


def normalise_cpus(value: float) -> str:
    cpus = float(value)
    if cpus < MIN_CPUS or cpus > MAX_CPUS:
        raise SettingsError("invalid_cpus")
    return str(cpus)


def _load_env(stored: str | None) -> dict[str, str]:
    try:
        parsed = json.loads(stored or "{}")
    except json.JSONDecodeError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {str(k): str(v) for k, v in parsed.items()}


def stored_env(stored: str | None) -> dict[str, str]:
    return _load_env(stored)


def merge_env(stored: str | None, to_set: dict[str, str], to_unset: list[str]) -> dict[str, str]:
    merged = _load_env(stored)
    for name, value in to_set.items():
        code = check_var_name(name, "env")
        if code:
            raise SettingsError(code)
        if len(value.encode("utf-8")) > MAX_ENV_VALUE_BYTES:
            raise SettingsError("env_value_too_large")
        merged[name] = value
    for name in to_unset:
        merged.pop(name, None)
    if len(merged) > MAX_ENV_VARS:
        raise SettingsError("too_many_env_vars")
    return merged


def env_digest(env: dict[str, str]) -> str:
    canonical = json.dumps(env, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def env_audit_summary(before: dict[str, str], to_set: dict[str, str], to_unset: list[str]) -> dict:
    after = dict(before)
    after.update(to_set)
    for name in to_unset:
        after.pop(name, None)
    return {
        "keys_set": sorted(to_set),
        "keys_unset": sorted(to_unset),
        "sha256": env_digest(after),
    }
