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


def _strict_kai_section(path, label: str) -> dict:
    import yaml

    if not path.exists():
        return {}
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise InvalidE2bDomain(f"the {label} cannot be read") from exc
    if document is None:
        return {}
    if not isinstance(document, dict):
        raise InvalidE2bDomain(f"the {label} is not a mapping")
    section = document.get("kai")
    if section is None:
        return {}
    if not isinstance(section, dict):
        raise InvalidE2bDomain(f"the kai section of the {label} is not a mapping")
    return section


def _static_config_path():
    from pathlib import Path

    from config.loader import CONFIG_DIR

    path = CONFIG_DIR / "instance.yaml"
    return path if path.exists() else Path("./config/instance.yaml")


def read_domain_strict() -> str:
    from app.secrets import _state_dir

    static = _strict_kai_section(_static_config_path(), "static instance config")
    overlay = _strict_kai_section(_state_dir() / "instance.yaml", "instance config overlay")
    merged = {**static, **overlay}
    return validate_domain(merged.get("e2b_domain"))
