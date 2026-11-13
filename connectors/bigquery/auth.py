"""BigQuery auth helper — fetch ephemeral access token.

Resolution order (first one that returns a token wins):

1. **GOOGLE_APPLICATION_CREDENTIALS** — env-pinned SA key file, read through
   google-auth's Application Default Credentials.
2. **Vault ``BIGQUERY_SERVICE_ACCOUNT_JSON``** — admin-pasted SA key JSON,
   stored encrypted in ``system_secrets``. In-memory only — the key is never
   written to disk. Wins over the VM's ambient identity deliberately: an admin
   who pastes a key via the UI expects it to take effect on every host,
   GCE VMs included.
3. **GCE metadata server** — production path on a GCP VM with an attached
   service account. Fast (no library overhead) and what most GCE deployments
   use when no explicit key is provided.
4. **Application Default Credentials via google-auth** — gcloud ADC and other
   ambient sources, reached only when GCE metadata is unavailable.

Tiers 1 and 2 are the explicit identities, resolved by
``_explicit_credentials``. Both ``get_metadata_token`` (the DuckDB extension
token) and ``resolve_credentials`` (the Python ``bigquery.Client``) go through
it, so every BigQuery call of a process runs under one identity.

The fallback chain lets developers test BQ-touching codepaths
(``/api/v2/scan``, ``/api/v2/sample``, ``/api/v2/schema``, hybrid query)
on a Mac/Linux laptop without provisioning a GCE VM. Issue #112.

Tokens are cached in process memory until they expire (with a 60s safety
buffer), so consumers like ``src/db.py::_reattach_remote_extensions`` —
which runs on every readonly conn open — don't pay the round-trip cost
on every request.
"""

import json
import logging
import os
import threading
import time
import urllib.request
import urllib.error
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

_METADATA_TOKEN_URL = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"
_METADATA_TIMEOUT_S = 5
# Refresh the cached token this many seconds before its declared expiry.
# 60 s is enough to cover slow callers without making the cache too noisy.
_CACHE_SAFETY_BUFFER_S = 60
_CLOUD_PLATFORM_SCOPE = "https://www.googleapis.com/auth/cloud-platform"

# Module-level cache: (token, expiry_monotonic) or None.
_token_cache: Optional[Tuple[str, float]] = None
_cache_lock = threading.Lock()


class BQMetadataAuthError(RuntimeError):
    """Raised when GCE metadata token cannot be obtained."""


def clear_token_cache() -> None:
    """Drop the cached token so the next get_metadata_token() forces a refetch.

    Useful in tests and after authoritative auth failures (e.g. 401 from BQ).
    """
    global _token_cache
    with _cache_lock:
        _token_cache = None


def _fetch_metadata_token() -> Tuple[str, int]:
    """Make the actual HTTP call. Returns ``(access_token, expires_in_seconds)``.

    Raises ``BQMetadataAuthError`` on any failure.
    """
    req = urllib.request.Request(
        _METADATA_TOKEN_URL,
        headers={"Metadata-Flavor": "Google"},
    )
    try:
        with urllib.request.urlopen(req, timeout=_METADATA_TIMEOUT_S) as resp:
            payload = json.loads(resp.read())
    except urllib.error.URLError as e:
        raise BQMetadataAuthError(f"metadata server unreachable: {e}") from e
    except json.JSONDecodeError as e:
        raise BQMetadataAuthError(f"metadata response not JSON: {e}") from e

    token = payload.get("access_token")
    if not token:
        raise BQMetadataAuthError("no access_token in response")
    # GCE metadata server always returns expires_in (seconds). Default 0 if
    # missing so a malformed response doesn't poison the cache for an hour.
    try:
        expires_in = int(payload.get("expires_in", 0) or 0)
    except (TypeError, ValueError):
        expires_in = 0
    return token, expires_in


def _expires_in(creds) -> int:
    import datetime as _dt  # noqa: PLC0415

    if not creds.expiry:
        return 0
    now_utc = _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None)
    return max(0, int((creds.expiry - now_utc).total_seconds()))


def _refresh(creds, label: str):
    try:
        from google.auth.transport.requests import Request as _GAuthRequest  # noqa: PLC0415
    except ImportError as e:
        raise BQMetadataAuthError(f"google-auth not installed; cannot refresh {label} credentials") from e
    try:
        creds.refresh(_GAuthRequest())
    except Exception as e:
        raise BQMetadataAuthError(f"{label} token refresh failed: {e}") from e
    if not creds.token:
        raise BQMetadataAuthError(f"{label} refresh returned no token")
    return creds


def _adc_credentials():
    """Application Default Credentials with the cloud-platform scope, not yet refreshed.

    Covers ``GOOGLE_APPLICATION_CREDENTIALS``, gcloud ADC and, on a GCE VM,
    the metadata server. Raises ``BQMetadataAuthError`` if google-auth isn't
    installed or no credentials are discoverable.
    """
    try:
        import google.auth  # noqa: PLC0415
    except ImportError as e:
        raise BQMetadataAuthError("google-auth not installed; cannot fall back to ADC") from e
    try:
        creds, _project = google.auth.default(scopes=[_CLOUD_PLATFORM_SCOPE])
    except Exception as e:
        raise BQMetadataAuthError(
            f"no Application Default Credentials found: {e}. "
            f"Run `gcloud auth application-default login` or set "
            f"GOOGLE_APPLICATION_CREDENTIALS to a service-account key file."
        ) from e
    return creds


def _fetch_adc_token() -> Tuple[str, int]:
    """Tier 4 (and tier 1 when ``GOOGLE_APPLICATION_CREDENTIALS`` is set).

    Returns ``(token, expires_in_seconds)``; raises ``BQMetadataAuthError``.
    """
    creds = _refresh(_adc_credentials(), "ADC")
    return creds.token, _expires_in(creds)


def _vault_sa_credentials():
    """Tier 2: vault ``BIGQUERY_SERVICE_ACCOUNT_JSON`` → refreshed in-memory credentials.

    Raises ``BQMetadataAuthError`` if the vault entry is absent, the JSON is
    invalid, or google-auth is not installed.  The SA JSON is never written to
    disk — credentials are constructed in-memory only.
    """
    try:
        from app.datasource_secrets import datasource_secret  # noqa: PLC0415

        sa_json = datasource_secret("BIGQUERY_SERVICE_ACCOUNT_JSON")
    except Exception as e:
        raise BQMetadataAuthError(f"vault lookup failed: {e}") from e

    if not sa_json:
        raise BQMetadataAuthError("BIGQUERY_SERVICE_ACCOUNT_JSON not in vault")

    try:
        from google.oauth2 import service_account  # noqa: PLC0415
    except ImportError as e:
        raise BQMetadataAuthError("google-auth not installed; cannot use vault SA JSON") from e

    try:
        creds = service_account.Credentials.from_service_account_info(
            json.loads(sa_json), scopes=[_CLOUD_PLATFORM_SCOPE]
        )
    except Exception as e:
        raise BQMetadataAuthError(f"vault SA credentials error: {e}") from e
    return _refresh(creds, "vault SA")


def _explicit_credentials() -> Optional[Tuple[object, str]]:
    """Tiers 1 and 2: ``(refreshed credentials, source label)`` or None.

    ``GOOGLE_APPLICATION_CREDENTIALS`` first, then the vault key. A source
    that fails to produce a token falls through to the next one.
    """
    if os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
        try:
            return _refresh(_adc_credentials(), "ADC"), "GOOGLE_APPLICATION_CREDENTIALS"
        except BQMetadataAuthError as e:
            logger.warning("BQ auth: GOOGLE_APPLICATION_CREDENTIALS unusable (%s); trying vault", e)
    try:
        return _vault_sa_credentials(), "vault BIGQUERY_SERVICE_ACCOUNT_JSON"
    except BQMetadataAuthError:
        return None


def resolve_credentials():
    """google-auth credentials for a Python ``bigquery.Client``.

    Same order as ``get_metadata_token``: the explicit identities
    (``GOOGLE_APPLICATION_CREDENTIALS``, then the vault key), then ambient
    Application Default Credentials, which on a GCE VM is the metadata server.

    Raises:
        BQMetadataAuthError: if no source yields credentials.
    """
    explicit = _explicit_credentials()
    if explicit is not None:
        creds, source = explicit
        logger.info("BQ Python client: using %s", source)
        return creds
    return _adc_credentials()


def get_metadata_token() -> str:
    """Return an OAuth access token suitable for BigQuery, cached in process.

    Resolution order (matches module-level docstring):
    1. ``GOOGLE_APPLICATION_CREDENTIALS`` env var set → ADC path honours it first.
    2. Vault ``BIGQUERY_SERVICE_ACCOUNT_JSON`` — in-memory, never written to disk.
    3. GCE metadata server — production fast-path.
    4. gcloud ADC / other ADC sources — laptop fallback.

    The function name keeps ``_metadata_`` for backwards compat — call sites
    don't need to know which path won.

    Returns the cached token when ``time.monotonic() < cached_expiry`` (with a
    60-second safety buffer applied at fetch time). Refreshes otherwise.

    Raises:
        BQMetadataAuthError: if all paths fail.
    """
    global _token_cache
    now = time.monotonic()

    with _cache_lock:
        cached = _token_cache
    if cached is not None and now < cached[1]:
        return cached[0]

    token: Optional[str] = None
    expires_in: int = 0

    explicit = _explicit_credentials()
    if explicit is not None:
        creds, source = explicit
        token, expires_in = creds.token, _expires_in(creds)
        logger.info("BQ auth: using %s", source)

    if not token:
        # Tier 3: GCE metadata server — production fast path (no library import,
        # one HTTP call to a link-local address).
        metadata_err: Optional[BQMetadataAuthError] = None
        try:
            token, expires_in = _fetch_metadata_token()
        except BQMetadataAuthError as e:
            metadata_err = e
            # Tier 4: ADC (gcloud / other ADC sources without GAC env var).
            try:
                token, expires_in = _fetch_adc_token()
                logger.info(
                    "BQ auth: GCE metadata unreachable (%s); using ADC fallback",
                    e,
                )
            except BQMetadataAuthError as adc_err:
                # Surface BOTH error messages — operators on a laptop that
                # forgot `gcloud auth application-default login` should see
                # what to do next, not just the metadata-server failure.
                raise BQMetadataAuthError(f"GCE metadata: {metadata_err}; ADC fallback: {adc_err}") from adc_err

    # Only cache if expires_in is meaningfully large; if the response lacks the
    # field or returns 0/negative, skip caching so the next call retries.
    if token and expires_in > _CACHE_SAFETY_BUFFER_S:
        new_expiry = time.monotonic() + (expires_in - _CACHE_SAFETY_BUFFER_S)
        with _cache_lock:
            _token_cache = (token, new_expiry)
    return token  # type: ignore[return-value]
