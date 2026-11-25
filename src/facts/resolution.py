"""Name-similarity rules for fact-graph entity resolution.

The graph's node identity is a deterministic slug (``<type>:<kebab-slug>``)
and merging is exact string equality on it, which is what makes an upsert an
idempotent merge and a re-run safe. The cost of that property is
fragmentation: "Acme Corp", "Acme Corporation" and "ACME" are three nodes,
and every aggregate computed over them is wrong in a way that looks fine.

This module does not fix that. It MEASURES it, and it does so with the rules
a candidate generator would later use, so the audit and the proposal can
never disagree about what "looks like a duplicate" means. Nothing here
decides identity, merges anything, or touches the database — a hit is a
candidate for a human, exactly as the ontology's own ``entity_resolution``
convention requires.

The rules are tiered by how much confidence they deserve, strongest first:

``exact_core``
    The names are equal once generic corporate/legal tokens are dropped
    (``acme-corp`` / ``acme-corporation`` / ``acme``). The strongest signal
    available without reading evidence, and still not proof: dropping
    ``group`` also collapses a holding company into its operating company.
``typo``
    One character apart over the whole name (``corundum-foods`` /
    ``corundum-food``) — a slip in one of two independent extractions.
``acronym``
    One name is a 3+ letter initialism of the other (``ofg`` /
    ``osprey-fulfillment-group``).
``subset``
    One name's tokens are a proper subset of the other's (``acme`` /
    ``acme-industrial``). Weak: this is equally the shape of a parent and
    its division.
``fuzzy``
    Half or more of the tokens are shared. Weakest; present so an audit can
    report an honest upper bound rather than a flattering one.

Two names that merely share a leading word (``acme-east`` / ``acme-west``)
match at no tier. That pair is the reason auto-merge is dangerous, so it is
the case the rules are tuned against.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

#: Tiers, strongest first. `classify` returns the strongest that fires and
#: `measure` reports them cumulatively in this order.
TIERS: tuple[str, ...] = ("exact_core", "typo", "acronym", "subset", "fuzzy")

#: Corporate/legal form tokens that carry no identity of their own. Kept
#: deliberately short and international, and containing nothing specific to
#: any one deployment's vocabulary — an instance whose entity names really
#: are distinguished by one of these words can override it at the call site.
LEGAL_FORM_TOKENS: frozenset = frozenset(
    {
        "inc",
        "incorporated",
        "corp",
        "corporation",
        "co",
        "company",
        "llc",
        "llp",
        "lp",
        "ltd",
        "limited",
        "plc",
        "group",
        "holding",
        "holdings",
        "gmbh",
        "gesellschaft",
        "aktiengesellschaft",
        "ag",
        "sa",
        "sas",
        "srl",
        "spa",
        "bv",
        "nv",
        "ab",
        "as",
        "oy",
        "aps",
        "pty",
        "kk",
        "kft",
        "sro",
        "zoo",
        "sarl",
        "ltda",
        "pte",
        "bhd",
    }
)

#: Function words that survive slugification and mean nothing for identity.
STOPWORD_TOKENS: frozenset = frozenset({"the", "a", "an", "and", "of", "for"})

GENERIC_TOKENS: frozenset = LEGAL_FORM_TOKENS | STOPWORD_TOKENS

#: Below this many combined characters a name is too short to carry identity
#: on its own — a 2-char stub trivially subsets almost anything. Mirrors
#: `_MIN_PREFIX_TOKEN_CHARS` in the existing ingest-side rule.
_MIN_CORE_CHARS = 4
#: Shorter than this, two names one edit apart are more likely two different
#: short names than one typo.
_MIN_TYPO_CHARS = 5
#: An initialism shorter than this is noise, not a name.
_MIN_ACRONYM_CHARS = 3
#: At or below this length a name also gets its full one-deletion
#: neighbourhood as typo blocking keys — the prefix/suffix windows alone
#: are only provably complete once BOTH names are longer than this.
_TYPO_NEIGHBOURHOOD_MAX_CHARS = 8
#: Token overlap at or above this counts as a `fuzzy` candidate.
_MIN_FUZZY_JACCARD = 0.5
#: A block bigger than this is a common word rather than N variants of one
#: entity; `candidate_pairs` skips it and reports it rather than emitting
#: the O(n^2) pairs it would otherwise produce.
DEFAULT_MAX_BLOCK = 500

_TOKEN_SPLIT = re.compile(r"[^0-9a-z]+")


@dataclass(frozen=True)
class Name:
    """One ``node_aliases`` natural key, normalized for comparison."""

    natural_key: str
    type: str
    slug: str
    tokens: tuple[str, ...]
    core: tuple[str, ...]

    @property
    def core_set(self) -> frozenset:
        return frozenset(self.core)

    @property
    def normalized(self) -> str:
        """The token sequence rejoined — what the character-level rules
        compare, so ``ACME Corp`` and ``acme-corp`` are one string."""
        return "-".join(self.tokens)

    @property
    def acronym(self) -> str:
        return "".join(t[0] for t in self.tokens if t)


def normalize(natural_key: str, *, type: str | None = None, generic: frozenset = GENERIC_TOKENS) -> Name | None:
    """Parse a ``<type>:<slug>`` natural key into a :class:`Name`, or
    ``None`` when it is not one (the same malformed-node-id shape
    ``_resolve_alias`` itemizes rather than trusting).

    ``type`` overrides the key prefix and should be passed whenever the
    caller holds the authoritative value. ``node_aliases.type`` IS that
    value — ``_resolve_alias`` stores ``declared_type or prefix_type``, so a
    producer's declared type can disagree with the node id's own prefix, and
    comparing on the prefix would refuse to compare two aliases of one type.

    The comparison ``core`` is the token tuple with ``generic`` tokens
    removed — unless that would empty it, in which case the full tuple
    stands: a name made entirely of generic words must not match every
    other such name.
    """
    if not natural_key or ":" not in natural_key:
        return None
    prefix, _, slug = natural_key.partition(":")
    if not prefix or not slug:
        return None
    resolved_type = type or prefix
    tokens = tuple(t for t in _TOKEN_SPLIT.split(slug.lower()) if t)
    if not tokens:
        return None
    core = tuple(t for t in tokens if t not in generic)
    if not core:
        core = tokens
    return Name(natural_key=natural_key, type=resolved_type, slug=slug, tokens=tokens, core=core)


def _edit_distance_at_most(a: str, b: str, max_d: int) -> int | None:
    """Levenshtein distance, or ``None`` as soon as it provably exceeds
    ``max_d``. Banded so a long pair costs O(len * max_d), not O(len^2)."""
    if abs(len(a) - len(b)) > max_d:
        return None
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        curr = [i] + [0] * len(b)
        lo = max(1, i - max_d)
        hi = min(len(b), i + max_d)
        for j in range(1, len(b) + 1):
            if j < lo or j > hi:
                curr[j] = max_d + 1
                continue
            cost = 0 if ca == b[j - 1] else 1
            curr[j] = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
        if min(curr[lo : hi + 1] or [max_d + 1]) > max_d:
            return None
        prev = curr
    return prev[-1] if prev[-1] <= max_d else None


def classify(a: Name, b: Name) -> tuple[str, str] | None:
    """``(tier, reason)`` for the strongest rule that fires on this pair, or
    ``None``. Never decides identity — see the module docstring."""
    if a.type != b.type:
        return None
    # Only an identical natural key is the SAME alias row. Two different
    # keys that merely normalize alike (`client:ACME Corp` /
    # `client:acme-corp`) are the most certain duplicates in the graph, and
    # rejecting them dropped exactly the case this audit exists to count.
    if a.natural_key == b.natural_key:
        return None

    core_a, core_b = a.core_set, b.core_set

    # Sequence, not set: `exact_core` is the tier an auto-merge would ever
    # be argued from, and a permutation (`first-national-bank` /
    # `national-first-bank`) is a weaker signal than an identical sequence.
    # `core_set` still drives the order-insensitive subset/fuzzy rules below,
    # so a permutation is still a candidate — at `fuzzy`, where it belongs.
    if a.core and a.core == b.core:
        return ("exact_core", "same name once generic/legal tokens are dropped")

    shortest = min(len(a.normalized), len(b.normalized))
    if shortest >= _MIN_TYPO_CHARS:
        distance = _edit_distance_at_most(a.normalized, b.normalized, 1)
        if distance is not None and distance == 1:
            return ("typo", "one character apart — probable typo in one extraction")

    for short, long_ in ((a, b), (b, a)):
        if len(short.tokens) != 1 or len(long_.tokens) < 2:
            continue
        if len(short.normalized) < _MIN_ACRONYM_CHARS:
            continue
        if short.normalized == long_.acronym:
            return ("acronym", "initialism of the longer name")

    if core_a and core_b and core_a != core_b:
        smaller, larger = (core_a, core_b) if len(core_a) < len(core_b) else (core_b, core_a)
        if smaller < larger and sum(len(t) for t in smaller) >= _MIN_CORE_CHARS:
            return ("subset", "every token of the shorter name appears in the longer one")

    if len(core_a) >= 2 and len(core_b) >= 2:
        union = core_a | core_b
        if union:
            jaccard = len(core_a & core_b) / len(union)
            if jaccard >= _MIN_FUZZY_JACCARD:
                return ("fuzzy", f"{len(core_a & core_b)} of {len(union)} tokens shared")

    return None


@dataclass(frozen=True)
class Pair:
    """A candidate, never a decision. ``a`` sorts before ``b`` so a pair has
    exactly one representation regardless of input order."""

    a: str
    b: str
    tier: str
    reason: str

    def sort_key(self) -> tuple[str, str, str]:
        return (self.a, self.b, self.tier)


def _blocks(names: Sequence[Name]) -> dict[tuple[str, ...], list[int]]:
    """Group name indices by cheap keys that any matching pair must share.

    Blocking is an optimisation, so it must not change the answer: every
    pair :func:`classify` would accept has to share at least one key here.
    ``tests/test_facts_entity_resolution.py`` checks that against brute
    force, because two earlier key sets looked reasonable and silently
    dropped whole tiers (a one-token acronym never met the name it
    abbreviates; a typo in the first four characters split the prefix
    block).

    - **core / token** — `exact_core`, `subset` and `fuzzy` all require a
      shared core token, so the sorted core and each individual token suffice.
    - **acronym** — a one-token name is indexed under ITSELF, and a
      multi-token name under its initialism, so the two meet on the same key.
    - **typo** — a four-character prefix and suffix. With one edit and both
      names at least eight characters, the edit cannot fall inside both
      windows. Shorter names get their full one-deletion neighbourhood
      instead (at most nine extra keys each), which closes the short-name
      and length-boundary cases the two windows miss.
    """
    blocks: dict[tuple[str, ...], list[int]] = {}

    def add(key: tuple[str, ...], index: int) -> None:
        blocks.setdefault(key, []).append(index)

    for index, name in enumerate(names):
        add(("core", name.type) + tuple(sorted(name.core_set)), index)
        for token in sorted(name.core_set):
            add(("token", name.type, token), index)

        if len(name.tokens) == 1:
            if len(name.normalized) >= _MIN_ACRONYM_CHARS:
                add(("acronym", name.type, name.normalized), index)
        elif len(name.acronym) >= _MIN_ACRONYM_CHARS:
            add(("acronym", name.type, name.acronym), index)

        norm = name.normalized
        add(("typo", name.type, norm[:4]), index)
        add(("typo", name.type, norm[-4:]), index)
        if len(norm) <= _TYPO_NEIGHBOURHOOD_MAX_CHARS:
            add(("typo", name.type, norm), index)
            for k in range(len(norm)):
                add(("typo", name.type, norm[:k] + norm[k + 1 :]), index)
    return blocks


def candidate_pairs(
    names: Sequence[Name],
    *,
    max_block: int = DEFAULT_MAX_BLOCK,
    report_skipped: bool = False,
):
    """Every pair of ``names`` that :func:`classify` accepts, deterministically
    ordered.

    Blocking keeps this near-linear on a real graph: a pair is only scored
    when it already shares a core, a token, an acronym or a leading
    character prefix. A block larger than ``max_block`` is a common word
    rather than N variants of one entity, so it is SKIPPED — with
    ``report_skipped=True`` the caller also gets those block keys and sizes,
    because an audit that silently drops its hardest cases is not an audit.
    """
    pairs: dict[tuple[int, int], Pair] = {}
    skipped: list[tuple[str, int]] = []

    for key, members in _blocks(names).items():
        if len(members) < 2:
            continue
        if len(members) > max_block:
            skipped.append((":".join(key), len(members)))
            continue
        for offset, i in enumerate(members):
            for j in members[offset + 1 :]:
                slot = (i, j) if i < j else (j, i)
                if slot in pairs:
                    continue
                verdict = classify(names[slot[0]], names[slot[1]])
                if verdict is None:
                    continue
                tier, reason = verdict
                left, right = names[slot[0]].natural_key, names[slot[1]].natural_key
                if left > right:
                    left, right = right, left
                pairs[slot] = Pair(a=left, b=right, tier=tier, reason=reason)

    ordered = sorted(pairs.values(), key=Pair.sort_key)
    if report_skipped:
        return ordered, sorted(set(skipped))
    return ordered


def cluster(names: Sequence[Name], pairs: Iterable[Pair], *, tiers: Sequence[str]) -> list[tuple[str, ...]]:
    """Connected components over the pairs whose tier is in ``tiers``.

    Transitive closure is what makes three spellings of one client a single
    cluster, and it is also how a cluster over-grows: one wrong pair welds
    two real entities together. That is a reason to keep the human in the
    loop and to report cluster SIZES, not a reason to cluster differently —
    a review that hides the chain cannot catch the bad link in it.
    """
    selected = set(tiers)
    parent: dict[str, str] = {name.natural_key: name.natural_key for name in names}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for pair in pairs:
        if pair.tier not in selected:
            continue
        if pair.a not in parent or pair.b not in parent:
            continue
        root_a, root_b = find(pair.a), find(pair.b)
        if root_a != root_b:
            # Union by key so the component's root — and therefore the whole
            # result — does not depend on input order.
            if root_a < root_b:
                parent[root_b] = root_a
            else:
                parent[root_a] = root_b

    groups: dict[str, set[str]] = {}
    for key in parent:
        groups.setdefault(find(key), set()).add(key)
    return sorted(tuple(sorted(members)) for members in groups.values() if len(members) > 1)


def _summarize(names: Sequence[Name], clusters: Sequence[tuple[str, ...]]) -> dict[str, object]:
    in_clusters = sum(len(c) for c in clusters)
    redundant = in_clusters - len(clusters)
    return {
        "aliases": len(names),
        "clusters": len(clusters),
        "aliases_in_clusters": in_clusters,
        # The honest headline: how many nodes are surplus — how many would
        # disappear if every cluster collapsed to one entity.
        "redundant_aliases": redundant,
        "largest_cluster": max((len(c) for c in clusters), default=0),
        "fragmentation_rate": (redundant / len(names)) if names else 0.0,
    }


def measure(names: Sequence[Name], *, tiers: Sequence[str] = TIERS, max_block: int = DEFAULT_MAX_BLOCK) -> dict:
    """Fragmentation of one set of same-type names.

    The top-level figures use every tier in ``tiers``; ``by_tier`` reports
    them CUMULATIVELY in :data:`TIERS` order, so a reader can see how much
    of the total rests on the weak rules and discount it accordingly.
    """
    pairs, skipped = candidate_pairs(names, max_block=max_block, report_skipped=True)
    selected = [t for t in TIERS if t in set(tiers)]

    by_tier: dict[str, dict] = {}
    cumulative: list[str] = []
    for tier in selected:
        cumulative.append(tier)
        by_tier[tier] = _summarize(names, cluster(names, pairs, tiers=tuple(cumulative)))

    report = dict(_summarize(names, cluster(names, pairs, tiers=selected)))
    report["by_tier"] = by_tier
    report["skipped_blocks"] = [{"key": key, "size": size} for key, size in skipped]
    return report


def fact_level_summary(
    clusters: Sequence[tuple[str, ...]],
    fact_by_key: dict[str, str],
    *,
    total_facts: int,
) -> dict:
    """Collapse alias clusters onto the FACTS they name.

    An alias cluster is not fragmentation by itself: one fact legitimately
    carries several aliases — that is precisely what a completed
    ``merge_nodes`` leaves behind, and counting those as duplicates would
    make the graph look worse every time somebody repaired it. Only a
    grouping spanning two or more distinct ``fact_id`` values is
    fragmentation, and the surplus is the number of nodes that would
    disappear if each such grouping collapsed to one.

    Alias clusters are disjoint in ALIAS space but not in FACT space: a
    fact with two aliases can sit in two different clusters and weld them
    together. Summing the clusters separately then counts that fact twice
    and can report more surplus than the graph contains at all (review
    finding on #2752). So the clusters are re-united into connected
    components over FACT ids, and the surplus is counted there.
    """
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        root_a, root_b = find(a), find(b)
        if root_a == root_b:
            return
        # Union by key so the result does not depend on input order.
        if root_a < root_b:
            parent[root_b] = root_a
        else:
            parent[root_a] = root_b

    aliases_by_fact: dict[str, set[str]] = {}
    for members in clusters:
        ids = sorted({fact_by_key[k] for k in members if k in fact_by_key})
        for key in members:
            fact_id = fact_by_key.get(key)
            if fact_id is not None:
                aliases_by_fact.setdefault(fact_id, set()).add(key)
        for other in ids[1:]:
            union(ids[0], other)

    components: dict[str, set[str]] = {}
    for fact_id in list(parent):
        components.setdefault(find(fact_id), set()).add(fact_id)

    fragmented: list[dict] = []
    for fact_ids in components.values():
        if len(fact_ids) < 2:
            continue
        ordered = sorted(fact_ids)
        fragmented.append(
            {
                "aliases": sorted({a for fid in ordered for a in aliases_by_fact.get(fid, ())}),
                "fact_ids": ordered,
            }
        )
    fragmented.sort(key=lambda entry: entry["fact_ids"])

    facts_in_clusters = sum(len(entry["fact_ids"]) for entry in fragmented)
    redundant = facts_in_clusters - len(fragmented)
    return {
        "facts": total_facts,
        "clusters": len(fragmented),
        "facts_in_clusters": facts_in_clusters,
        "redundant_facts": redundant,
        "largest_cluster": max((len(e["fact_ids"]) for e in fragmented), default=0),
        "fragmentation_rate": (redundant / total_facts) if total_facts else 0.0,
        "members": fragmented,
    }
