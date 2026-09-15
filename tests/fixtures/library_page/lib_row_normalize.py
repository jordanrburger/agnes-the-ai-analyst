"""Shared normalization for the /library "before vs after" parity fixture.

Full-page byte-identity is not achievable across two separate git worktrees
for reasons that have nothing to do with the code under test: `_static_url`
(app/web/router.py) cache-busts every asset URL with the FILE's mtime, and a
fresh `git worktree add` checkout stamps mtimes at checkout time, not commit
time — so every asset URL differs between the base and head worktrees no
matter what. What is meaningful, and what this compares, is the Library
ROW content the extraction actually touches: each row's visible text
(title, description, owner, sharing, access state), with the one genuinely
random bit — the row's own generated id (`col_...`, `pkg_...`) — replaced by
a stable, rank-based placeholder so two independent seed runs (which mint
fresh random ids each time) compare equal when the CONTENT is equal.
"""

import re

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_ROW_RE = re.compile(r'<tr[^>]*\bdata-item-id="([^"\'+\s]+)"[^>]*>(.*?)</tr>', re.DOTALL)


def row_fragments(html: str) -> dict[str, str]:
    """{generated_id: normalized visible text} for every top-level row."""
    out = {}
    for row_id, fragment in _ROW_RE.findall(html):
        text = _TAG_RE.sub(" ", fragment)
        text = _WS_RE.sub(" ", text).strip()
        out[row_id] = text
    return out


def normalized_rows(html: str) -> list[str]:
    """Row texts with the row's own id occurrence replaced by a stable,
    rank-based placeholder (rank = position after sorting ids), then the
    whole list sorted by (placeholder) text so row ORDER never matters
    here — `library_sections`'s own section+order is covered separately by
    the row-id-set comparison, and reordering-without-content-change is not
    what byte-identity should fail on for a page whose sort control is
    entirely client-side."""
    fragments = row_fragments(html)
    ids_sorted = sorted(fragments)
    placeholder = {rid: f"<ROW_{i}>" for i, rid in enumerate(ids_sorted)}
    out = []
    for rid, text in fragments.items():
        for other_id, ph in placeholder.items():
            if other_id in text:
                text = text.replace(other_id, ph)
        out.append(text)
    return sorted(out)
