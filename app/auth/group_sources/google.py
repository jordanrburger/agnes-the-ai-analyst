from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass

from app.auth.group_sources import google_config
from app.auth.group_sources.google_client import RATE_REASONS, keyless_failure
from app.auth.group_sources.google_config import GoogleConfig

logger = logging.getLogger(__name__)

_PROBE_CODES = {"scope_not_granted": "delegation_denied"}


@dataclass(frozen=True)
class ProbeGroup:
    email: str
    matches_prefix: bool


@dataclass(frozen=True)
class AdminGroupProbe:
    email: str
    in_groups: bool
    matches_prefix: bool
    error_code: str


@dataclass(frozen=True)
class ProbeResult:
    ok: bool
    error_code: str
    login: str
    groups: tuple[ProbeGroup, ...]
    admin_group: AdminGroupProbe | None = None
    would_deny_sign_in: bool = False
    error_detail: str = ""


def _failed(code: str, login: str, detail: str = "") -> ProbeResult:
    return ProbeResult(False, code, login, (), error_detail=detail)


def _http_reason(exc: Exception) -> str | None:
    try:
        reason = json.loads(getattr(exc, "content", b"") or b"{}")["error"]["errors"][0]["reason"]
    except (ValueError, KeyError, IndexError, TypeError):
        return None
    return reason if isinstance(reason, str) else None


def _http_code(status: int | None, reason: str | None = None) -> str:
    if status == 401:
        return "token_rejected"
    if status == 403 and reason in RATE_REASONS:
        return "rate_limited"
    if status == 403:
        return "permission_missing"
    if status == 404:
        return "user_not_found"
    if status == 429:
        return "rate_limited"
    if status is not None and status >= 500:
        return "server_error"
    return "bad_response"


def failure_code(exc: Exception, sa_email: str | None, *, building: bool = False) -> str:
    from google.auth.exceptions import DefaultCredentialsError, RefreshError, TransportError
    from googleapiclient.errors import HttpError

    if building:
        if isinstance(exc, ValueError):
            return "bad_key"
        return "not_configured" if isinstance(exc, DefaultCredentialsError) else "network"
    if isinstance(exc, HttpError):
        return _http_code(getattr(exc.resp, "status", None), _http_reason(exc))
    if isinstance(exc, RefreshError | TransportError):
        code = keyless_failure(exc, sa_email).code
        return _PROBE_CODES.get(code, code)
    return "network" if isinstance(exc, OSError) else "bad_response"


def effective_for_test(
    saved: GoogleConfig, env: GoogleConfig, *, taken_over: bool, admin_group_saved: bool
) -> GoogleConfig:
    if taken_over:
        return saved
    return GoogleConfig(
        managed=True,
        enabled=saved.enabled,
        subject=saved.subject or env.subject,
        sa_email=saved.sa_email or env.sa_email,
        group_prefix=saved.group_prefix or env.group_prefix,
        admin_group=saved.admin_group if admin_group_saved else env.admin_group,
    )


def _report(cfg: GoogleConfig, login: str, emails: list[str]) -> ProbeResult:
    prefix = cfg.group_prefix
    groups = tuple(ProbeGroup(e, e.startswith(prefix)) for e in emails)
    admin = None
    if cfg.admin_group:
        matches = cfg.admin_group.startswith(prefix)
        admin = AdminGroupProbe(
            cfg.admin_group,
            cfg.admin_group in emails,
            matches,
            "" if matches else "admin_group_skipped",
        )
    denied = bool(prefix) and not any(g.matches_prefix for g in groups)
    return ProbeResult(True, "", login, groups, admin_group=admin, would_deny_sign_in=denied)


def probe(login: str, cfg: GoogleConfig) -> ProbeResult:
    from app.auth import group_sync

    mock = os.environ.get(google_config.MOCK_ENV)
    if mock is not None:
        return _report(cfg, login, [g.strip().lower() for g in mock.split(",") if g.strip()])
    if google_config.subject_error(cfg.subject) or google_config.sa_email_error(cfg.sa_email):
        return _failed("not_configured", login)
    try:
        from google.auth.exceptions import DefaultCredentialsError, RefreshError, TransportError
        from googleapiclient.errors import HttpError
    except ImportError:
        return _failed("not_configured", login)

    key = None
    if google_config.key_present():
        key = google_config.service_account_key()
        if key is None:
            return _failed("bad_key", login)
    sa_email = None
    if key is None:
        sa_email = group_sync._detect_sa_email(cfg.sa_email)
        if not sa_email:
            return _failed("not_configured", login)
    try:
        service = group_sync.build_directory_service(cfg.subject, sa_email, key)
    except ValueError:
        return _failed("bad_key", login)
    except DefaultCredentialsError:
        return _failed("not_configured", login)
    except Exception:
        logger.warning("google group source: could not build the Admin SDK client", exc_info=True)
        return _failed("network", login)
    try:
        emails = group_sync.list_directory_groups(service, login)
    except HttpError as exc:
        return _failed(_http_code(getattr(exc.resp, "status", None), _http_reason(exc)), login)
    except (RefreshError, TransportError) as exc:
        failure = keyless_failure(exc, sa_email)
        return _failed(_PROBE_CODES.get(failure.code, failure.code), login, failure.detail or "")
    except OSError:
        return _failed("network", login)
    except Exception:
        logger.warning("google group source: unexpected probe failure", exc_info=True)
        return _failed("bad_response", login)
    return _report(cfg, login, [e.lower() for e in emails])
