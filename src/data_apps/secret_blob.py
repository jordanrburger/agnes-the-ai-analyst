from __future__ import annotations

import json

from src.data_apps.runtime_settings import SettingsError

META_KEY = "@meta"
MAX_SECRETS = 64
MAX_SECRET_VALUE_BYTES = 8192


def load(plain: str | None) -> tuple[dict[str, str], dict[str, str]]:
    if not plain:
        return {}, {}
    parsed = json.loads(plain)
    if not isinstance(parsed, dict):
        return {}, {}
    updated: dict[str, str] = {}
    meta = parsed.get(META_KEY)
    if isinstance(meta, dict):
        updated = {str(k): str(v) for k, v in meta.items()}
    values = {str(k): v for k, v in parsed.items() if not (k == META_KEY and isinstance(v, dict))}
    return values, updated


def dump(values: dict[str, str], updated: dict[str, str]) -> str:
    out: dict = dict(values)
    kept = {name: ts for name, ts in updated.items() if name in values}
    if kept:
        out[META_KEY] = kept
    return json.dumps(out)


def check_value(value: str) -> None:
    if len(value.encode("utf-8")) > MAX_SECRET_VALUE_BYTES:
        raise SettingsError("secret_value_too_large")


def check_capacity(values: dict[str, str], name: str) -> None:
    if name not in values and len(values) >= MAX_SECRETS:
        raise SettingsError("too_many_secrets")
