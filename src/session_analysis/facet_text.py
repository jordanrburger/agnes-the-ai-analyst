"""The text that gets embedded, and its cache identity (design 2026-09-16).

Pure and stdlib-only, like every other module in this package: no database, no
network, no LLM client, and — unlike ``fit.py`` — not even numpy.

What this composes is the ENTIRE input to the vector, which makes its
exclusions load-bearing. ``task_category`` and ``outcome_type`` are
deliberately absent: an enum in the vector pulls clusters toward that enum's
own boundaries, after which the discovered leaves can only ever confirm it.
Left out, a cluster that straddles two categories is evidence ABOUT the enum,
which is what increment 4 needs when it decides who owns the hierarchy's
middle tier.
"""

from __future__ import annotations

import hashlib

#: Bumped when the composition, the normalization, or the embedding model
#: changes. Stored on every embedding row and on every topic run.
#:
#: A bump invalidates BOTH tiers below it, and both invalidations are
#: required. The embedding rows need it because ``text_sha256`` is computed
#: from the composed text alone and does not move when only the model
#: changes. The active run needs it because its stored centroids are points
#: in the old vector space, so assigning a newly-embedded row against them is
#: meaningless rather than merely imprecise.
EMBEDDING_VERSION = 1


def compose_facet_text(task_label: str | None, task_summary: str | None) -> str | None:
    """Join the two free-text facets into one normalized line, or None.

    Returns ``None`` when neither facet has content — extraction failed for
    that conversation, and an empty string would embed to a meaningless point
    that still competes for a centroid. Such rows are excluded from
    clustering rather than clustered badly.
    """
    parts = [p.strip() for p in (task_label, task_summary) if p and p.strip()]
    if not parts:
        return None
    return " ".join(". ".join(parts).split())


def text_sha256(text: str) -> str:
    """Stable content hash of the composed text — the embedding cache key."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
