"""One shared definition of "is this URL safe to put in an href", judged by
a caller-chosen named policy.

Before this module, five server-side call sites each re-derived the same two
non-obvious pitfalls from scratch (#2664):

- The control-character scheme probe: ``java\\tscript:`` still navigates in a
  browser (the control character is ignored when resolving the scheme), so a
  prefix test on the raw string is wrong — the probe here strips whitespace
  and C0 controls before ever looking for a scheme.
- The backslash spellings of a protocol-relative URL: ``/\\host``,
  ``\\\\host`` and ``\\/host`` all resolve to ``https://host/`` for a special
  scheme exactly like ``//host`` does (verified against browsers, not just
  Python's own lenient parser) — anything that accepts a bare relative path
  must refuse these spellings too, not just literal ``//``.

Four policies cover the five current call sites. The policies differ
legitimately — only ``PAGE_LINK`` has to accept both an absolute URL and a
bare relative path, and only ``SAME_ORIGIN`` must refuse an absolute URL
outright — but the mechanics above are written once and shared by all four,
which is the whole point: a sixth call site picks a policy instead of
re-deriving the pitfalls.

Each existing call site keeps its OWN error contract (a raised
``HTTPException``, a ``(url, reason)`` tuple, a silent fallback to a
default, a typed 400) — this module only classifies, it never raises or
defaults. See ``classify()``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from urllib.parse import unquote, urlparse

#: Whitespace and C0/DEL control characters, plus a leading BOM, ANYWHERE in
#: the value — a browser ignores all of these when resolving a URL's scheme
#: no matter where they sit, so a hidden ``java\tscript:`` is judged as the
#: ``javascript:`` it is. Used only to catch a DISGUISED bad scheme, never to
#: decide a value is safe — see :func:`classify` and its ``_ACCURATE_NOISE``
#: neighbor for why the two probes must stay separate (#2775 review).
_SCHEME_NOISE = re.compile(r"[\s\x00-\x20\x7f﻿]")

#: The narrower, browser-ACCURATE version: TAB/CR/LF are invisible to a URL
#: parser wherever they occur, but a C0 control, space or BOM is invisible
#: only at the two ends (WHATWG URL Standard's parsing preprocessing steps).
#: An INTERNAL space — ``https ://evil`` — is not noise, it is part of a
#: value no real browser resolves as that scheme at all. Deciding a value is
#: OK must use this probe, not the paranoid one above: judging "OK" by a
#: probe stripped more aggressively than any browser's own parsing accepts
#: a malformed value as safe while the ORIGINAL (unparseable) string is what
#: gets stored and later fails to link (found in review of #2775).
_EDGE_NOISE = re.compile(r"^[\s\x00-\x20\x7f﻿]+|[\s\x00-\x20\x7f﻿]+$")
_INTERNAL_NOISE = re.compile(r"[\t\r\n]")

#: A leading ``scheme:`` on the (noise-stripped) probe.
_URL_SCHEME = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.\-]*):")

#: Two slashes, where a backslash counts as a slash — see the module
#: docstring. Matched against the noise-stripped probe.
_PROTOCOL_RELATIVE = re.compile(r"^[/\\][/\\]")


class UrlReason(str, Enum):
    """Why :func:`classify` accepted or refused a value.

    Each call site maps the subset it cares about onto its own contract —
    e.g. a policy with a single allowed scheme reports ``BAD_SCHEME`` for
    "wrong scheme", which the caller may render as ``not_https``.
    """

    OK = "ok"
    EMPTY = "empty"
    TOO_LONG = "too_long"
    UNPARSEABLE = "unparseable"
    BAD_SCHEME = "bad_scheme"
    NO_HOST = "no_host"
    PROTOCOL_RELATIVE = "protocol_relative"
    NOT_RELATIVE = "not_relative"


class RelativeMode(str, Enum):
    """How a policy treats a value with no recognized ``scheme:`` prefix."""

    #: No relative value is ever acceptable — the value must be an absolute
    #: URL with an allowed scheme.
    NONE = "none"
    #: Any value that is not itself protocol-relative is acceptable — a bare
    #: path, a fragment, a query string, all stay on this instance.
    ANY = "any"
    #: Only a value starting with exactly one ``/`` is acceptable.
    ABSOLUTE_PATH = "absolute_path"


@dataclass(frozen=True)
class UrlPolicy:
    """A named set of rules :func:`classify` judges a value against.

    ``require_host`` and ``strip_input`` exist because the five original
    call sites disagreed on both, and the policies below preserve each
    site's original choice rather than silently tightening or loosening it.
    """

    name: str
    allowed_schemes: frozenset[str]
    relative: RelativeMode
    require_host: bool = True
    strip_input: bool = True
    #: Whether an unparseable port (e.g. ``:notaport``) is refused, on top of
    #: requiring a host. Only :data:`EXTERNAL_HTTP` sets this — it is the one
    #: original implementation (``external_url.py``) that deliberately read
    #: ``.port`` already; the others never validated it, and preserving that
    #: is what keeps this migration behavior-neutral for them (#2775 review).
    validate_port: bool = False


#: Absolute ``http(s)`` URL with a host. Data-app external links, video
#: URLs — anything stored verbatim and rendered as a raw ``href`` with no
#: relative form ever meaningful.
EXTERNAL_HTTP = UrlPolicy(
    name="EXTERNAL_HTTP",
    allowed_schemes=frozenset({"http", "https"}),
    relative=RelativeMode.NONE,
    require_host=True,
    validate_port=True,
)

#: ``http``, ``https``, ``mailto``, or a path relative to this instance.
#: Host is deliberately NOT required for an absolute URL here — matches
#: ``app/api/issues.py``'s ``_page_url``, which never checked for one.
PAGE_LINK = UrlPolicy(
    name="PAGE_LINK",
    allowed_schemes=frozenset({"http", "https", "mailto"}),
    relative=RelativeMode.ANY,
    require_host=False,
)

#: ``https`` only, host required. A citation deep-link into a producer's own
#: system — never rendered without a scheme, so no relative form applies.
SOURCE_CITATION = UrlPolicy(
    name="SOURCE_CITATION",
    allowed_schemes=frozenset({"https"}),
    relative=RelativeMode.NONE,
    require_host=True,
)

#: Only a same-origin absolute path (``/foo``, never ``//foo`` or a
#: backslash spelling of it). Never strips the candidate — the post-login
#: redirect target is compared to the raw value the client sent, exactly as
#: ``app/auth/_common.py::safe_next_path`` always has.
SAME_ORIGIN = UrlPolicy(
    name="SAME_ORIGIN",
    allowed_schemes=frozenset(),
    relative=RelativeMode.ABSOLUTE_PATH,
    require_host=False,
    strip_input=False,
)


@dataclass(frozen=True)
class UrlCheck:
    """The verdict from :func:`classify`.

    ``value`` is the (policy-stripped) input whenever a verdict was reached
    from a non-empty string — including refusals — so a caller that wants to
    echo back what it looked at does not need to re-strip. It is ``None``
    only for :attr:`UrlReason.EMPTY`.
    """

    reason: UrlReason
    value: str | None

    @property
    def ok(self) -> bool:
        return self.reason is UrlReason.OK


def classify(value: str | None, policy: UrlPolicy, *, max_length: int | None = None) -> UrlCheck:
    """Judge *value* against *policy*. Never raises on malformed input.

    ``max_length`` is a call-site choice, not baked into the policy: two
    sites sharing :data:`EXTERNAL_HTTP` (a data-app URL capped at 2048 chars,
    a video URL with no cap at all) legitimately disagree on it.
    """
    if value is None or not isinstance(value, str):
        return UrlCheck(UrlReason.EMPTY, None)
    v = value.strip() if policy.strip_input else value
    if not v:
        return UrlCheck(UrlReason.EMPTY, None)
    if max_length is not None and len(v) > max_length:
        return UrlCheck(UrlReason.TOO_LONG, v)

    if policy.relative is RelativeMode.ABSOLUTE_PATH:
        # Judged on the browser's view of *v* (TAB/CR/LF removed wherever
        # they sit — a browser discards these before anything else), never
        # on the raw candidate: "/\t/evil.example" does not literally start
        # with "//", but a browser resolves it to "//evil.example" (leaves
        # the origin) once it drops the tab (#2775 review). The returned
        # value is still the untouched original -- only the verdict uses
        # the browser's view.
        browser_view = _INTERNAL_NOISE.sub("", v)
        if not browser_view.startswith("/"):
            return UrlCheck(UrlReason.NOT_RELATIVE, v)
        if _PROTOCOL_RELATIVE.match(browser_view) or _PROTOCOL_RELATIVE.match(unquote(browser_view)):
            return UrlCheck(UrlReason.PROTOCOL_RELATIVE, v)
        return UrlCheck(UrlReason.OK, v)

    # The paranoid probe only ever REJECTS: a scheme it can disguise as
    # disallowed is disallowed, full stop, even if the accurate probe below
    # would read it differently. It never promotes anything to OK.
    disguised = _URL_SCHEME.match(_SCHEME_NOISE.sub("", v))
    if disguised and disguised.group(1).lower() not in policy.allowed_schemes:
        return UrlCheck(UrlReason.BAD_SCHEME, v)

    # The accurate probe decides OK — noise a real browser would not treat
    # as invisible (e.g. an internal space) is left in place, so a value
    # that would not actually resolve to an allowed scheme+host is not
    # judged as if it did.
    probe = _INTERNAL_NOISE.sub("", _EDGE_NOISE.sub("", v))
    scheme_match = _URL_SCHEME.match(probe)
    if scheme_match:
        scheme = scheme_match.group(1).lower()
        if scheme not in policy.allowed_schemes:
            return UrlCheck(UrlReason.BAD_SCHEME, v)
        if not policy.require_host:
            return UrlCheck(UrlReason.OK, v)
        try:
            parsed = urlparse(probe)
            host = parsed.hostname
            # Reading `.port` is deliberate where the policy asks for it: it
            # raises for a port that is not a number in 0-65535, which
            # `.hostname` ignores.
            if policy.validate_port:
                _ = parsed.port
        except ValueError:
            return UrlCheck(UrlReason.UNPARSEABLE, v)
        if not host:
            return UrlCheck(UrlReason.NO_HOST, v)
        return UrlCheck(UrlReason.OK, v)

    if policy.relative is not RelativeMode.ANY:
        return UrlCheck(UrlReason.BAD_SCHEME, v)
    if _PROTOCOL_RELATIVE.match(probe):
        return UrlCheck(UrlReason.PROTOCOL_RELATIVE, v)
    return UrlCheck(UrlReason.OK, v)
