"""Tier 1b -- realistic conversion artifacts over a clean generated corpus.

The planted corpus is script-written markdown. Real documents arrive via
PDF/DOCX/PPTX conversion and carry curly apostrophes, NFC/NFD variation,
soft hyphens, non-breaking spaces and doubled spaces -- exactly the surface
the verbatim gate and the deterministic repair pass operate on (spec 4.2).

Fact IDENTITY is deliberately untouched: only text changes, and ground-truth
evidence quotes are re-derived so the F1 scoreboard carries over intact.

Quote relocation is exact, not a heuristic. Both mutation passes below build
an explicit offset map (original character index -> noised character index)
as they go, so a ground-truth quote's span is looked up once in the
ORIGINAL text and sliced directly out of the noised text through that map --
no re-searching, and no assumption that sentence boundaries (or anything
else about document structure) survived noising. That is more robust than
locating the quote's containing sentence in the mutated text and hoping the
same sentence index lines up: a quote spanning an inserted soft hyphen or a
doubled space is still found exactly, and a text with different sentence
counts before/after (an abbreviation whose "." reads as a sentence break)
cannot desync the mapping the way a sentence-index re-search could.
"""

from __future__ import annotations

import copy
import random
import unicodedata
from dataclasses import replace
from typing import Any

from scripts.bench_extraction.corpus import Document
from src.ingest.chunking import chunk_text

_SOFT_HYPHEN = "­"
_NBSP = " "
_CURLY_APOSTROPHE = "’"
_CURLY_QUOTE = "“"


def _mutate_chars(text: str, rng: random.Random) -> tuple[str, list[int]]:
    """Curly quotes, NBSP, doubled spaces and soft hyphens, one pass.

    Returns the mutated text together with ``offsets``: ``offsets[i]`` is
    where original character ``i`` begins in the mutated text
    (``offsets[len(text)]`` is ``len(mutated)``). Every mutation here is a
    1:1 substitution or an insertion right after the original character, so
    the map falls out of the same loop that builds the text -- nothing to
    reconstruct afterward.
    """
    parts: list[str] = []
    offsets = [0] * (len(text) + 1)
    pos = 0
    for i, ch in enumerate(text):
        offsets[i] = pos
        base = _CURLY_APOSTROPHE if ch == "'" else _CURLY_QUOTE if ch == '"' else ch
        roll = rng.random()
        if base == " " and roll < 0.03:
            piece = _NBSP
        elif base == " " and roll < 0.05:
            piece = "  "
        elif base.isalpha() and roll < 0.004:
            piece = base + _SOFT_HYPHEN
        else:
            piece = base
        parts.append(piece)
        pos += len(piece)
    offsets[len(text)] = pos
    return "".join(parts), offsets


def _apply_nfd_variation(text: str) -> tuple[str, list[int]]:
    """Decompose the back half of ``text`` to NFD so a corpus contains both
    NFC and NFD spans in the same document, the way a multi-tool conversion
    pipeline would produce them.

    Returns the result together with an offset map (input index -> output
    index) built by decomposing character-by-character rather than by
    normalizing the whole tail and re-diffing it afterward -- the map and
    the text it describes are constructed from the same per-character
    values, so they cannot disagree.
    """
    cut = len(text) // 2
    offsets = list(range(cut)) + [0] * (len(text) - cut + 1)
    parts = [text[:cut]]
    pos = cut
    for i in range(cut, len(text)):
        offsets[i] = pos
        piece = unicodedata.normalize("NFD", text[i])
        parts.append(piece)
        pos += len(piece)
    offsets[len(text)] = pos
    return "".join(parts), offsets


def _noise_text(text: str, rng: random.Random) -> tuple[str, list[int]]:
    """Noise one document's text; return it with an exact offset map back
    to the original, composed from the two mutation passes above."""
    mutated, char_map = _mutate_chars(text, rng)
    final, nfd_map = _apply_nfd_variation(mutated)
    offsets = [nfd_map[i] for i in char_map]
    return final, offsets


def _relocate_quote(quote: str, original: str, noised: str, offsets: list[int]) -> str | None:
    """The noised rendering of ``quote``'s exact span, via the offset map.

    Locates the quote once in the ORIGINAL text and reads its start/end
    off ``offsets`` rather than re-searching the noised text -- so this
    always succeeds whenever the quote is genuinely a substring of
    ``original``, regardless of what noising did to sentence punctuation,
    paragraph breaks, or anything else a heuristic re-search would lean on.
    """
    if not quote:
        return None
    start = original.find(quote)
    if start < 0:
        return None
    end = start + len(quote)
    relocated = noised[offsets[start] : offsets[end]]
    return relocated or None


def inject(docs: list[Document], truth: dict[str, Any], *, seed: int) -> tuple[list[Document], dict[str, Any]]:
    """Return noised documents and ground truth whose evidence quotes have
    been re-derived against the noised text.

    Node ids, edge triples and types carry over byte-unchanged (only text
    changes) so the F1 scoreboard from Tier 1 stays valid for Tier 1b; only
    the evidence surface moves. ``noised_truth["evidence_survival"]``
    reports how many of the original evidence entries were re-derivable,
    so a caller (the Tier 1b runner) can abort loudly instead of silently
    scoring a thinned-out corpus.

    Noise is generated ONCE per unique ``doc_id``, not once per `Document`
    in the list. The planted corpus deliberately includes byte-identical
    duplicate files at different paths (e.g. a retrospective note filed
    under both a client-services folder and a delivery archive) that share
    one content-hash doc_id -- harmless in Tier 1, where both copies simply
    carry the same text. Noising each list entry independently would give
    those two copies of the SAME doc_id two DIFFERENT noised texts, which
    breaks every downstream `dict[doc_id, Document]` lookup (scoring's own
    evidence check included): whichever copy that dict happens to keep
    would silently fail evidence that was sliced, correctly, from the
    OTHER copy's noised text. Keying the noise (and the RNG draws that
    produce it) on doc_id first keeps the "one doc_id, one canonical text"
    invariant the rest of the harness already assumes.
    """
    rng = random.Random(seed)
    # doc_id -> (original text, noised text, offset map, chunk texts)
    canonical: dict[str, tuple[str, str, list[int], list[str]]] = {}
    noised_docs: list[Document] = []

    for doc in docs:
        cached = canonical.get(doc.doc_id)
        if cached is None:
            noised_text, offsets = _noise_text(doc.text, rng)
            chunk_texts = [c.text for c in chunk_text(noised_text)]
            cached = (doc.text, noised_text, offsets, chunk_texts)
            canonical[doc.doc_id] = cached
        _, noised_text, _, chunk_texts = cached
        noised_docs.append(replace(doc, text=noised_text, chunk_texts=chunk_texts))

    noised_truth = copy.deepcopy(truth)
    total = 0
    survived = 0
    for fact in [*noised_truth.get("nodes", []), *noised_truth.get("edges", [])]:
        kept = []
        for entry in fact.get("evidence") or []:
            total += 1
            cached = canonical.get(entry.get("doc_id"))
            if cached is None:
                continue
            original, noised, quote_offsets, _ = cached
            relocated = _relocate_quote(entry.get("quote", ""), original, noised, quote_offsets)
            if relocated is not None:
                kept.append({**entry, "quote": relocated})
                survived += 1
        fact["evidence"] = kept

    noised_truth["evidence_survival"] = {
        "total": total,
        "survived": survived,
        "rate": (survived / total) if total else 1.0,
    }

    return noised_docs, noised_truth
