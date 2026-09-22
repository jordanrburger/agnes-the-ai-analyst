"""Pure helpers behind the next-actions ↔ corporate-memory loop.

Design: docs/superpowers/specs/2026-09-16-next-actions-memory-loop-design.md.
Stdlib only, on purpose: the server (accept verification, serving), the
worker (mining) and the CLI (follow-up authoring) all import this, and the
CLI runs on laptops without the server's dependencies.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from typing import Any

#: How many chips the web client draws (``_NEXT_ACTIONS_MAX`` in chat.js).
NEXT_ACTIONS_MAX = 3
#: Longest suggestion the loop stores or serves — chips are ≤ 10 words.
TEXT_MAX_CHARS = 200
#: Most follow-ups one knowledge item may carry (= data packages'
#: ``EXAMPLE_QUESTIONS_MAX_COUNT``).
FOLLOW_UPS_MAX = 12
#: The ``sources`` block's verifiable kinds — asserted equal to
#: ``app.chat.sources.VERIFIABLE_KINDS`` by tests/test_next_actions_module.py.
REF_KINDS = frozenset({"table", "metric", "glossary", "document"})

_OPEN_RE = re.compile(r"```next_actions[ \t]*\r?\n", re.IGNORECASE)
_CLOSE = "```"
_REF_RE = re.compile(r"^(table|metric|glossary|document):(.+)$", re.DOTALL)
_NON_WORD_RE = re.compile(r"[^\w\s]+", re.UNICODE)
_UNDERSCORE_RE = re.compile(r"_+")
_WS_RE = re.compile(r"\s+")
#: The authoring line grammar: ``<prompt> @ <ref>, <ref>``. The separator is
#: " @ " with spaces so an e-mail-looking prompt is not split.
_LINE_SEP = " @ "


def extract_next_actions(content: str) -> list[str]:
    """The ``- `` lines of every COMPLETE ```next_actions block, capped at
    :data:`NEXT_ACTIONS_MAX` — the server twin of ``extractNextActions`` in
    chat.js. An unterminated opener is not a block."""
    out: list[str] = []
    text = content or ""
    pos = 0
    while True:
        m = _OPEN_RE.search(text, pos)
        if not m:
            break
        body_start = m.end()
        body_end = text.find(_CLOSE, body_start)
        if body_end == -1:
            break
        for line in text[body_start:body_end].splitlines():
            stripped = line.strip()
            if stripped.startswith(("- ", "* ")):
                item = stripped[2:].strip()
                if item:
                    out.append(item)
        pos = body_end + len(_CLOSE)
    return out[:NEXT_ACTIONS_MAX]


def normalize_suggestion(text: str) -> str:
    """Comparison key for a suggestion: NFKC, casefold, punctuation gone,
    whitespace collapsed. Idempotent."""
    s = unicodedata.normalize("NFKC", text or "").casefold()
    s = _NON_WORD_RE.sub(" ", s)
    s = _UNDERSCORE_RE.sub(" ", s)
    return _WS_RE.sub(" ", s).strip()


def parse_ref(ref: str) -> tuple[str, str]:
    """``"table:fin_revenue"`` → ``("table", "fin_revenue")``; ValueError otherwise."""
    m = _REF_RE.match((ref or "").strip())
    if not m or not m.group(2).strip():
        raise ValueError(f"not a typed ref (expected kind:value with kind in {sorted(REF_KINDS)}): {ref!r}")
    return m.group(1), m.group(2).strip()


def format_ref(kind: str, value: str) -> str:
    return f"{kind}:{value}"


def claims_to_refs(claims: Iterable[Any]) -> list[str]:
    """Typed refs of the verifiable claims, in order, deduplicated."""
    out: list[str] = []
    seen: set[str] = set()
    for c in claims:
        kind = getattr(c, "kind", None)
        ref = (getattr(c, "ref", None) or "").strip()
        if kind not in REF_KINDS or not ref:
            continue
        typed = format_ref(kind, ref)
        if typed in seen:
            continue
        seen.add(typed)
        out.append(typed)
    return out


def parse_follow_up_line(line: str) -> dict:
    """``"Compare margin by country @ table:fin_revenue, table:fin_margin"`` →
    ``{"text": ..., "applies_to": [...]}``. No ``@`` part means no refs."""
    raw = (line or "").strip()
    if _LINE_SEP in raw:
        text, refs_part = raw.split(_LINE_SEP, 1)
    elif raw.startswith("@ "):
        text, refs_part = "", raw[2:]
    else:
        text, refs_part = raw, ""
    text = text.strip()
    if not text:
        raise ValueError("a follow-up needs a prompt before the ' @ '")
    applies_to = [format_ref(*parse_ref(part)) for part in refs_part.split(",") if part.strip()]
    return {"text": text, "applies_to": applies_to}


def format_follow_up_line(follow_up: dict) -> str:
    text = str(follow_up.get("text") or "").strip()
    refs = [str(r) for r in (follow_up.get("applies_to") or [])]
    return f"{text}{_LINE_SEP}{', '.join(refs)}" if refs else text


def validate_follow_ups(items: list) -> list[dict]:
    """Normalise an authored/mined list: trimmed text 1–TEXT_MAX_CHARS chars,
    typed refs only, at most FOLLOW_UPS_MAX entries. Raises ValueError with
    a message fit for a 400 or a CLI error."""
    if not isinstance(items, list):
        raise ValueError("follow_ups must be a list")  # noqa: TRY004 — untrusted input, callers catch ValueError
    if len(items) > FOLLOW_UPS_MAX:
        raise ValueError(f"follow_ups: max {FOLLOW_UPS_MAX} entries")
    out: list[dict] = []
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(  # noqa: TRY004 — untrusted input, callers catch ValueError
                f"follow_ups[{i}]: each entry must be an object with text and applies_to"
            )
        text = str(item.get("text") or "").strip()
        if not text:
            raise ValueError(f"follow_ups[{i}]: text is required")
        if len(text) > TEXT_MAX_CHARS:
            raise ValueError(f"follow_ups[{i}]: text max {TEXT_MAX_CHARS} chars")
        refs_in = item.get("applies_to") or []
        if not isinstance(refs_in, list):
            raise ValueError(f"follow_ups[{i}]: applies_to must be a list")  # noqa: TRY004 — see above
        applies_to = [format_ref(*parse_ref(str(r))) for r in refs_in]
        out.append({"text": text, "applies_to": applies_to})
    return out
