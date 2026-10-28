from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from app.instance_config import coerce_flag_value, get_value
from src.repositories import system_secrets_repo

SECRET_NAMES: tuple[str, ...] = ("gemini_api_key", "twilio_account_sid", "twilio_auth_token")
VAULT_KEYS: dict[str, str] = {name: f"voice/{name}" for name in SECRET_NAMES}
SUPPORTED_PROVIDERS: tuple[str, ...] = ("gemini",)


@dataclass(frozen=True)
class VoiceConfig:
    enabled: bool
    provider: str
    model: str
    api_version: str
    max_concurrent_calls: int
    agent_max_concurrent_calls: int
    max_call_minutes: int
    agent_monthly_minutes: int
    user_daily_minutes: int
    default_voice: str
    enrolment_from_number: str
    connect_timeout_s: int
    drain_timeout_s: int


@dataclass(frozen=True)
class VoiceCredentials:
    gemini_api_key: str
    twilio_account_sid: str | None
    twilio_auth_token: str | None


class VoiceNotConfigured(Exception):
    pass


def _int(key: str, default: int) -> int:
    raw: Any = get_value("voice", key, default=default)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return value if value >= 0 else default


def _str(key: str, default: str) -> str:
    raw = get_value("voice", key, default=default)
    if raw is None:
        return default
    text = str(raw).strip()
    return text or default


def conversation_context_limits() -> tuple[int, int]:
    return _int("context_turns", 12), _int("context_max_chars", 6000)


def voice_config() -> VoiceConfig:
    return VoiceConfig(
        enabled=coerce_flag_value(get_value("voice", "enabled", default=False), False),
        provider=_str("provider", "gemini").lower(),
        model=_str("model", "gemini-3.1-flash-live-preview"),
        api_version=_str("api_version", "v1alpha"),
        max_concurrent_calls=_int("max_concurrent_calls", 20),
        agent_max_concurrent_calls=_int("agent_max_concurrent_calls", 10),
        max_call_minutes=_int("max_call_minutes", 20),
        agent_monthly_minutes=_int("agent_monthly_minutes", 600),
        user_daily_minutes=_int("user_daily_minutes", 60),
        default_voice=_str("default_voice", "Kore"),
        enrolment_from_number=str(get_value("voice", "enrolment_from_number", default="") or "").strip(),
        connect_timeout_s=_int("connect_timeout_s", 5),
        drain_timeout_s=_int("drain_timeout_s", 120),
    )


def _secret(repo: Any, name: str) -> str | None:
    value = repo.get(VAULT_KEYS[name])
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def voice_credentials() -> VoiceCredentials | None:
    repo = system_secrets_repo()
    gemini_api_key = _secret(repo, "gemini_api_key")
    if gemini_api_key is None:
        return None
    return VoiceCredentials(
        gemini_api_key=gemini_api_key,
        twilio_account_sid=_secret(repo, "twilio_account_sid"),
        twilio_auth_token=_secret(repo, "twilio_auth_token"),
    )


def twilio_credentials() -> tuple[str, str] | None:
    repo = system_secrets_repo()
    account_sid = _secret(repo, "twilio_account_sid")
    auth_token = _secret(repo, "twilio_auth_token")
    if account_sid is None or auth_token is None:
        return None
    return account_sid, auth_token


def require_voice_ready(*, phone: bool = False) -> tuple[VoiceConfig, VoiceCredentials]:
    config = voice_config()
    if not config.enabled:
        raise VoiceNotConfigured("voice_calls_disabled")
    if config.provider not in SUPPORTED_PROVIDERS:
        raise VoiceNotConfigured("voice_provider_unsupported")
    credentials = voice_credentials()
    if credentials is None:
        raise VoiceNotConfigured("voice_gemini_key_missing")
    if phone and not (credentials.twilio_account_sid and credentials.twilio_auth_token):
        raise VoiceNotConfigured("voice_twilio_credentials_missing")
    return config, credentials


@dataclass(frozen=True)
class OutboundConfig:
    max_calls_per_day: int
    cooldown_minutes: int
    telephony_usd_per_minute: Decimal


def outbound_config() -> OutboundConfig:
    raw_rate: Any = get_value("voice", "outbound", "telephony_usd_per_minute", default="0.15")
    try:
        rate = Decimal(str(raw_rate))
    except (InvalidOperation, ValueError):
        rate = Decimal("0.15")
    if rate < 0:
        rate = Decimal("0.15")
    return OutboundConfig(
        max_calls_per_day=_outbound_int("max_calls_per_day", 20),
        cooldown_minutes=_outbound_int("cooldown_minutes", 10),
        telephony_usd_per_minute=rate,
    )


def _outbound_int(key: str, default: int) -> int:
    raw: Any = get_value("voice", "outbound", key, default=default)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return value if value >= 0 else default
