"""Resolving a `document:` source claim's ref to a real, RBAC-safe file link.

`app/chat/sources.py` renders a `document:` claim as a plain label, never a
link — its docstring on `_document_needles` explains why: the ref is a
filename (or occasionally a fact-graph subject id) as the model wrote it, not
a stable id like a `table:`'s registry id or a `metric:`'s `family/name`.
Document detail lives at `/library/{slug}/f/{file_id}`, and nothing in the
claim names either half of that path.

This module is the "own change" that comment deferred: given a claim's ref,
find the ONE corpus file it names, scoped to collections the caller can
actually reach (`app.auth.access.accessible_collection_ids` — the same
fail-closed set `/api/collections` and `/library` already use), and report
back `/library/{slug}/f/{file_id}` for a chip to link to.

Deliberately conservative about the CHIP. `CorpusFilesRepository.match_filenames`
runs a substring LIKE scan for candidates — necessary because a citation ref may
be peeled (a directory prefix, an extension, a model's own description tail; see
`_document_needles`) and a stored filename may itself be rewritten (spaces to
underscores, a timestamp before the extension; see `sources._normalize`'s
docstring) — but a substring hit is a CANDIDATE, not a citation. A chip links
only when EXACTLY one distinct, accessible file id survives re-normalized
equality (`resolve_document_file`/`resolve_document_url`); a wrong link would
be worse than no link, since the chip is the one thing on the row a reader can
click without checking anything first.

Zero matches and more than one used to collapse to the same `None` and the same
message, which inverted itself on a real corpus (#2591): a document mirrored out
of an external DMS is routinely filed in several folders (a working copy, a
client-shared copy, a reference copy), so the MORE canonical a document, the
MORE copies it has, and the LESS likely a single-match guard ever links it. The
two outcomes are told apart now: `resolve_document_matches` is the shared match
set both the single-link decision and the citation panel's ambiguous branch
read, so a reader facing several accessible copies gets a real list to choose
from (server-scoped, never a client-side guess) instead of a dead label that
claims nothing matched.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from app.chat.sources import SourceClaim, _document_needles, _normalize

if TYPE_CHECKING:
    from src.sharepoint_access.scope import ReadScope


def _candidate_names(row: dict[str, Any]) -> set[str]:
    """Every spelling of a stored file's name worth comparing against a
    citation's needles — mirrors the peeling `_document_needles` does on the
    OTHER side of the match: basename and extensionless stem, of both the
    stored `filename` and the last path segment of `path` (a SharePoint-style
    corpus stores the citable name in `path`, a plain upload in `filename`)."""
    names: set[str] = set()
    for raw in (row.get("filename"), row.get("path")):
        if not raw:
            continue
        base = raw.rsplit("/", 1)[-1]
        names.add(base)
        names.add(base.rsplit(".", 1)[0])
    return {n for n in names if n}


def resolve_document_url(ref: str, user: Any, scope: ReadScope | None = None) -> str | None:
    """`/library/{slug}/f/{file_id}` for the one accessible file ``ref``
    names, or ``None`` when nothing resolves unambiguously.

    The link half of :func:`resolve_document_file`, kept as its own name
    because that is what every chip needs and what the callers already say.
    """
    hit = resolve_document_file(ref, user, scope)
    return hit["url"] if hit else None


def resolve_document_matches(ref: str, user: Any, scope: ReadScope | None = None) -> list[dict[str, Any]]:
    """Every accessible, linkable corpus file ``ref`` names — the match set
    behind two different questions asked of the same evidence.

    :func:`resolve_document_file` asks "is there EXACTLY one" (only then is a
    chip allowed to link). The citation panel asks the other question when
    there is not — "which several are there" — because #2591 found that on a
    real corpus (files mirrored out of an external DMS routinely have a
    working copy, a shared copy, a reference copy) an ambiguous name is the
    COMMON case for an important document, not a rare one: the more canonical
    a file, the more copies, the less likely a single-match guard ever links
    it. Neither caller re-runs the match; both read this list, which is what
    keeps them from ever disagreeing about which files a citation means.

    Each element is ``{"file": <corpus_files row>, "corpus": <file_corpora
    row>, "url": "/library/{slug}/f/{file_id}"}`` — same shape
    :func:`resolve_document_file` has always returned, just not unwrapped.
    Scoped by the same RBAC rule as the single-match case (`accessible_
    collection_ids`, plus a per-file grant) — an inaccessible file is never a
    candidate, ambiguous or not. Empty when nothing (accessible and
    linkable) matches ``ref``; ``None``/falsy ``ref`` short-circuits to `[]`.

    ``scope`` is the reader's ``ReadScope``: a caller holding the
    authenticated request passes ``read_scope_for_request``; without one it
    is built from ``user`` and never carries the admin bypass.

    TODO(#2591): when the turn's own tool record shows a `collection_file_read
    (collection_id=..., file_id=...)` call, that call's ARGUMENTS already name
    the exact file the answer read — no LIKE-scan/needle matching needed, and
    this ambiguous branch mostly stops firing. Wiring that through is a
    separate change: it means correlating a specific claim's ref against a
    specific tool call (not the single flattened haystack `app.chat.sources.
    verify` builds today for the true/false verdict), and reaching a file id
    from `app/chat/manager.py`/`app/chat/sources.py` into resolution. Left
    for a follow-up rather than folded into this fix.
    """
    if not ref:
        return []

    from app.auth.access import PRINCIPAL_TYPES
    from app.resource_types import ResourceType
    from src.repositories import corpus_files_repo, file_corpora_repo, resource_grants_repo
    from src.sharepoint_access.scope import read_scope_for_user

    if scope is None:
        scope = read_scope_for_user(user)
    allowed = scope.accessible_collection_ids
    corpus_ids = None if allowed is None else list(allowed)

    # A file shared out of its collection (per-file grant) is reachable at
    # its own `/library/{slug}/f/{file_id}` page — `library_file_detail`'s
    # `can_parent OR file_granted` check — even when the PARENT collection is
    # not itself in `corpus_ids`. Without folding that same grant in here,
    # this resolver's scope would be narrower than the page it links to: a
    # legitimate citation would silently stay unlinked rather than resolve.
    # Skipped for admins (corpus_ids is None already covers everything) and
    # for a restricted Principal (no per-user grant identity to look up —
    # its authority is the collection-level intersection alone, same as
    # `accessible_collection_ids`'s own ownership-union skip).
    extra_file_ids: list[str] | None = None
    if corpus_ids is not None and not isinstance(user, PRINCIPAL_TYPES):
        user_id = user.get("id") if hasattr(user, "get") else None
        if user_id:
            extra_file_ids = resource_grants_repo().list_resource_ids_for_user(user_id, ResourceType.CORPUS_FILE.value)

    if corpus_ids is not None and not corpus_ids and not extra_file_ids:
        return []

    needles = _document_needles(ref.lower())
    if not needles:
        return []

    rows = corpus_files_repo().match_filenames(scope, needles, extra_file_ids=extra_file_ids, limit=20)
    if not rows:
        return []

    normalized_needles = {_normalize(n) for n in needles}
    matched_rows: dict[str, dict[str, Any]] = {}
    for row in rows:
        if any(_normalize(cand) in normalized_needles for cand in _candidate_names(row)):
            matched_rows[row["id"]] = row

    out: list[dict[str, Any]] = []
    for row in matched_rows.values():
        corpus = file_corpora_repo().get(row["corpus_id"])
        if not corpus or not corpus.get("slug"):
            continue
        out.append({"file": row, "corpus": corpus, "url": f"/library/{corpus['slug']}/f/{row['id']}"})
    return out


def resolve_document_file(ref: str, user: Any, scope: ReadScope | None = None) -> dict[str, Any] | None:
    """The one accessible corpus file ``ref`` names, with its collection, or
    ``None`` when nothing resolves unambiguously — zero matches and more than
    one both refuse, deliberately: a wrong guess would be worse than no link
    (see :func:`resolve_document_matches` for the case split the panel makes
    out of the ``None``, and why an ambiguous name is common, not rare).

    Returns ``{"file": <corpus_files row>, "corpus": <file_corpora row>,
    "url": "/library/{slug}/f/{file_id}"}``.

    ``user`` is whatever `app.auth.access.accessible_collection_ids` accepts
    (a plain user dict, at minimum carrying ``id`` — a restricted
    ``SessionPrincipal``/``AgentPrincipal`` works too, since that function
    already handles both). ``None``/falsy ``ref`` short-circuits.

    The chip only ever needed the URL; the chat's citation panel needs to SAY
    what the file is (#2258), and re-running this match from a second place to
    get the row back would be two resolvers that can disagree about which file
    a citation means.
    """
    matches = resolve_document_matches(ref, user, scope)
    return matches[0] if len(matches) == 1 else None


def resolve_document_claim_urls(
    sources: dict[str, Any], user: Any, scope: ReadScope | None = None, deadline: float | None = None
) -> dict[int, str]:
    """The resolved ``url`` for each ``document:`` claim of a serialized
    verdict that resolves, keyed by the claim's index in ``sources["claims"]``.
    Reads only; it never touches ``sources``, so it may run on a worker thread
    while the caller keeps the dict."""
    claims = sources.get("claims") or []
    if not user:
        return {}
    urls: dict[int, str] = {}
    for index, claim in enumerate(claims):
        if claim.get("kind") != "document":
            continue
        if deadline is not None and time.monotonic() >= deadline:
            break
        url = resolve_document_url(claim.get("ref", ""), user, scope)
        if url:
            urls[index] = url
    return urls


def apply_document_claim_urls(sources: dict[str, Any], urls: dict[int, str]) -> dict[str, Any]:
    claims = sources.get("claims") or []
    for index, url in urls.items():
        if index < len(claims):
            claims[index]["url"] = url
    return sources


def attach_document_urls(sources: dict[str, Any], user: Any, scope: ReadScope | None = None) -> dict[str, Any]:
    """Adds a ``url`` key to every ``document:`` claim in a serialized
    :class:`~app.chat.sources.SourcesVerdict` dict that resolves — the
    server-side half of the chip-link contract, mirroring how `table`/
    `metric`/`glossary` links are already built (client-side, because their
    ref IS a stable id — see ``_claimHref`` in ``chat.js``).

    Mutates and returns ``sources`` in place; a no-op when there is no
    ``user`` to scope resolution to, or no document claim to resolve.
    """
    return apply_document_claim_urls(sources, resolve_document_claim_urls(sources, user, scope))


__all__ = [
    "SourceClaim",
    "apply_document_claim_urls",
    "attach_document_urls",
    "resolve_document_claim_urls",
    "resolve_document_file",
    "resolve_document_matches",
    "resolve_document_url",
]
