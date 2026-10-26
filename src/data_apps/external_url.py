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
JSON payloads on every list render. The mechanics (scheme detection, host
requirement via ``hostname`` rather than the netloc pitfall from #2549) live
in :mod:`src.url_safety` now — this module is the ``EXTERNAL_HTTP`` policy
plus the length cap this call site has always enforced (#2664).
"""

from __future__ import annotations

from urllib.parse import urlsplit

from src.url_safety import EXTERNAL_HTTP, classify

#: Longest ``external_url`` accepted. Comfortably above any real app URL and
#: below the ~2083-char limit older browsers impose on an href.
MAX_EXTERNAL_URL_LEN = 2048


def is_safe_external_url(value: str) -> bool:
    """True when *value* is an absolute ``http(s)`` URL with a host, within
    :data:`MAX_EXTERNAL_URL_LEN`.

    "With a host" means :data:`~src.url_safety.EXTERNAL_HTTP` reads the
    parsed ``hostname``, never the raw ``netloc`` — the netloc is the whole
    authority, userinfo and port included, so it is truthy for authorities
    that name no host at all: ``https://@/x`` has netloc ``"@"``,
    ``https://:443/x`` has ``":443"``, and ``https://user:pw@/x`` has
    ``"user:pw@"``. Each passed a netloc check and became a live href on
    every surface that lists apps (security review on #2549). ``hostname``
    is the parsed host alone, so all of them read as ``None``.
    """
    return classify(value, EXTERNAL_HTTP, max_length=MAX_EXTERNAL_URL_LEN).ok


def safe_external_url(value: str) -> str:
    """The stripped URL when :func:`is_safe_external_url`, else ``""``.

    The empty return is the ingest path's "drop this row" signal — a record
    with no URL cannot be linked and is skipped by the projection.
    """
    v = (value or "").strip()
    return v if is_safe_external_url(v) else ""


def is_safe_operator_link_url(value: str) -> bool:
    if not is_safe_external_url(value):
        return False
    if any(ch.isspace() or ord(ch) < 32 for ch in value):
        return False
    try:
        parts = urlsplit(value)
        return parts.username is None and parts.password is None and "@" not in parts.netloc
    except ValueError:
        return False
