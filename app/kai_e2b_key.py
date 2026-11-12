from __future__ import annotations

import re

from src.repositories import system_secrets_repo

SECRET_NAME = "kai/e2b_api_key"
_KEY_SHAPE = re.compile(r"^e2b_[A-Za-z0-9]+$")
ALLOWED_DOMAINS = ("e2b.dev", "e2b-juliett.dev")


class InvalidE2bKey(ValueError):
    pass


class InvalidE2bDomain(ValueError):
    pass


def validate(value: str) -> str:
    candidate = (value or "").strip()
    if not _KEY_SHAPE.fullmatch(candidate):
        raise InvalidE2bKey("an E2B API key looks like e2b_ followed by letters and digits")
    return candidate


def read() -> str | None:
    return system_secrets_repo().get(SECRET_NAME)


def has_value() -> bool:
    return system_secrets_repo().has(SECRET_NAME)


def store(value: str) -> None:
    system_secrets_repo().upsert(SECRET_NAME, validate(value))


def clear() -> None:
    system_secrets_repo().delete(SECRET_NAME)


def validate_domain(value: object) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise InvalidE2bDomain("the E2B domain must be a string")
    candidate = value.strip().lower()
    if candidate and candidate not in ALLOWED_DOMAINS:
        raise InvalidE2bDomain("the E2B domain must be one of: " + ", ".join(ALLOWED_DOMAINS))
    return candidate


def stored_domain() -> object:
    from app.instance_config import get_value

    return get_value("kai", "e2b_domain", default=None)


def read_domain() -> str:
    return validate_domain(stored_domain())


def displayed_domain() -> str:
    value = stored_domain()
    if value is None:
        return ""
    return value.strip() if isinstance(value, str) else str(value)


def _strict_static_config() -> dict:
    from config.loader import load_instance_config

    try:
        return load_instance_config()
    except FileNotFoundError:
        return {}
    except ValueError as exc:
        if str(exc) == "instance.yaml is empty":
            return {}
        raise


def _strict_overlay() -> dict:
    import yaml

    from app.secrets import _state_dir

    path = _state_dir() / "instance.yaml"
    if not path.exists():
        return {}
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise InvalidE2bDomain("the instance config overlay cannot be read") from exc
    if document is None:
        return {}
    if not isinstance(document, dict):
        raise InvalidE2bDomain("the instance config overlay is not a mapping")
    return document


def read_domain_strict() -> str:
    from app.config_env_refs import resolve_overlay_env_refs
    from app.instance_config import _deep_merge

    try:
        static = _strict_static_config()
    except Exception as exc:
        raise InvalidE2bDomain("the static instance config cannot be read") from exc
    effective = _deep_merge(static, resolve_overlay_env_refs(_strict_overlay()))
    section = effective.get("kai")
    if section is None:
        return ""
    if not isinstance(section, dict):
        raise InvalidE2bDomain("the kai section of the instance config is not a mapping")
    value = section.get("e2b_domain")
    if value is None or value == "":
        return ""
    return validate_domain(value)
