"""The one scheme gate on ``data_apps.external_url``.

A linked (``repo_mode='linked'``) app's ``external_url`` is stored verbatim
and rendered as a raw ``href`` on the web pages, and returned as-is by the
API/MCP/CLI surfaces — Jinja2 autoescaping does not neutralize a
``javascript:`` scheme inside an href. So every writer of the column has to
scheme-gate first, and there are now two of them: the MCP-source ingest
reconciler (``src/data_apps/keboola_adapter.py``, untrusted upstream data)
and the operator-facing create path (``POST /api/data-apps`` with
``repo_mode='linked'``). This module is that single definition, so a third
writer cannot reintroduce the hole by forgetting a check that lived inside
one connector's adapter (security playbook: validate untrusted input).

``http``/``https`` only, a non-empty host required, and a length cap — a
2 KB "URL" is not an app someone browses to, and the column feeds hrefs and
JSON payloads on every list render.
"""

from __future__ import annotations

from urllib.parse import urlparse

#: Longest ``external_url`` accepted. Comfortably above any real app URL and
#: below the ~2083-char limit older browsers impose on an href.
MAX_EXTERNAL_URL_LEN = 2048

_ALLOWED_SCHEMES = ("http", "https")


def is_safe_external_url(value: str) -> bool:
    """True when *value* is an absolute ``http(s)`` URL with a host, within
    :data:`MAX_EXTERNAL_URL_LEN`."""
    v = (value or "").strip()
    if not v or len(v) > MAX_EXTERNAL_URL_LEN:
        return False
    try:
        parsed = urlparse(v)
    except ValueError:
        # urlparse raises on a few malformed inputs (e.g. an invalid IPv6
        # literal in the netloc) rather than returning an empty result.
        return False
    return parsed.scheme.lower() in _ALLOWED_SCHEMES and bool(parsed.netloc)


def safe_external_url(value: str) -> str:
    """The stripped URL when :func:`is_safe_external_url`, else ``""``.

    The empty return is the ingest path's "drop this row" signal — a record
    with no URL cannot be linked and is skipped by the projection.
    """
    v = (value or "").strip()
    return v if is_safe_external_url(v) else ""
