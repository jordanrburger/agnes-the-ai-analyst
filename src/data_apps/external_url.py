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
    :data:`MAX_EXTERNAL_URL_LEN`.

    "With a host" is ``parsed.hostname``, never ``parsed.netloc``. The netloc
    is the whole authority — userinfo and port included — so it is truthy for
    authorities that name no host at all: ``https://@/x`` has netloc ``"@"``,
    ``https://:443/x`` has ``":443"``, and ``https://user:pw@/x`` has
    ``"user:pw@"``. Each passed a netloc check and became a live href on every
    surface that lists apps (security review on #2549). ``hostname`` is the
    parsed host alone, so all of them read as ``None``.
    """
    v = (value or "").strip()
    if not v or len(v) > MAX_EXTERNAL_URL_LEN:
        return False
    try:
        parsed = urlparse(v)
        host = parsed.hostname
        # Reading `.port` is the check: it raises for a port that is not a
        # number in 0-65535, which `.hostname` happily ignores.
        #
        # Syntax only, deliberately. Browsers refuse a further ~80 "bad ports"
        # (22, 25, 6000, …) before connecting, and mirroring that list here
        # was suggested — but this validator never dials anything: the value
        # becomes an href somebody clicks, and a link the browser declines to
        # open is inert, not dangerous. A vendored copy of a list that grows
        # would eventually refuse a port browsers still allow, which is the
        # expensive direction to be wrong in — an operator locked out of
        # cataloguing a real internal app, versus a link that shows the
        # browser's own clear error (Devin Review on #2549).
        _ = parsed.port
    except ValueError:
        # `urlparse` raises on an unterminated IPv6 literal and `.port` on a
        # bad port, rather than returning an empty result — a validator that
        # propagates that turns a bad request into a 500.
        return False
    return parsed.scheme.lower() in _ALLOWED_SCHEMES and bool(host)


def safe_external_url(value: str) -> str:
    """The stripped URL when :func:`is_safe_external_url`, else ``""``.

    The empty return is the ingest path's "drop this row" signal — a record
    with no URL cannot be linked and is skipped by the projection.
    """
    v = (value or "").strip()
    return v if is_safe_external_url(v) else ""
