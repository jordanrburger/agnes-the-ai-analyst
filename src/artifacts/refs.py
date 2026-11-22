"""What a user may hand a CLI command or an MCP tool as "the artifact".

Wave 3 ("here is Pavel's link"): anywhere an artifact id is accepted, a
reader link, a share id or the main site's detail-page URL works too. This
module only PARSES — it never touches the network or the database — so the
CLI (``cli/commands/artifact.py``) and the MCP tools
(``app/api/mcp/foundation_tools.py``) share one definition of what a link
looks like. Turning a share id into the API id is a read-gated server call,
``GET /api/artifacts/by-share/{share_id}`` (``app/api/artifact_comments.py``).

The three kinds:

- ``("share", share_id)`` — a reader link ``https://<reader host>/p/<share_id>[/…]``
  (any trailing route, query or ``#`` fragment is ignored);
- ``("id", id)`` — the main site's ``https://<agnes>/artifacts/<id>`` page;
- ``("bare", token)`` — a plain token, which is either an id or a share id:
  both are the same ``token_urlsafe`` shape (``src/artifacts/ids.py``), so
  only the server can tell. Callers try it as a share id first and fall back
  to using it as the id.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from src.artifacts.link_words import normalize

#: An id or share id: ``secrets.token_urlsafe`` output (and nothing that
#: could smuggle a path segment or a query into an API URL).
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")

#: Detail-page segments under ``/artifacts/`` that are pages, not ids.
_NOT_IDS = frozenset({"handoff", "design-systems"})


class ArtifactRefError(ValueError):
    """The value is neither an artifact id, a share id nor an artifact link."""


def parse_artifact_ref(ref: str) -> tuple[str, str]:
    """``(kind, value)`` for an id / share id / link — see the module docstring."""
    raw = (ref or "").strip()
    if not raw:
        raise ArtifactRefError("an artifact id or link is required")
    if "://" not in raw:
        if _TOKEN_RE.match(raw):
            return "bare", raw
        raise ArtifactRefError(f"{raw!r} is not an artifact id, share id or link")
    parts = urlsplit(raw)
    if parts.scheme not in ("http", "https"):
        raise ArtifactRefError(f"{raw!r} is not an http(s) link")
    segments = [s for s in parts.path.split("/") if s]
    if len(segments) == 2 and segments[0] == "a":
        words = normalize(segments[1])
        if words is None:
            raise ArtifactRefError(f"{raw!r} is not a readable artifact link")
        return "words", words
    # A reader link: /p/<share_id>[/...]. The reader host also answers under
    # an internal prefix (/_pub/p/...), so look for the `p` segment rather
    # than requiring it first.
    for index, segment in enumerate(segments[:-1]):
        if segment == "p" and _TOKEN_RE.match(segments[index + 1]):
            return "share", segments[index + 1]
    if (
        len(segments) >= 2
        and segments[0] == "artifacts"
        and segments[1] not in _NOT_IDS
        and _TOKEN_RE.match(segments[1])
    ):
        return "id", segments[1]
    raise ArtifactRefError(
        f"{raw!r} is not an artifact link — expected https://<agnes>/a/<four-words>, "
        "https://<reader host>/p/<share_id> or https://<agnes>/artifacts/<id>"
    )


def parse_argument_ref(ref: str) -> tuple[str, str]:
    """:func:`parse_artifact_ref` for a value a person or an agent passes as
    the artifact argument: a bare token that is a readable link's four words
    (``aloha-good-femur-thing``) is the ``words`` kind, which it is in
    practice, because an agent often hands over only the last segment of a
    ``/a/<four-words>`` link."""
    kind, token = parse_artifact_ref(ref)
    if kind == "bare":
        words = normalize(token)
        if words is not None:
            return "words", words
    return kind, token


def link_origin(ref: str) -> str:
    parts = urlsplit((ref or "").strip())
    if not parts.scheme or not parts.netloc:
        return ""
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}"


__all__ = ["ArtifactRefError", "link_origin", "parse_argument_ref", "parse_artifact_ref"]
