"""Pure-core entity-resolution tests (no DB, no HTTP, no LLM).

These pin the MEASUREMENT semantics first: the instrument that answers
"how much fragmentation exists in this graph" has to be trustworthy before
any of its rules are promoted into the ingest path as candidate proposals.
"""

from __future__ import annotations

import pytest

from src.facts.resolution import (
    TIERS,
    Name,
    candidate_pairs,
    classify,
    cluster,
    fact_level_summary,
    measure,
    normalize,
)


def _names(*natural_keys: str) -> list[Name]:
    out = []
    for key in natural_keys:
        name = normalize(key)
        assert name is not None, key
        out.append(name)
    return out


# ---------------------------------------------------------------------------
# normalize
# ---------------------------------------------------------------------------


def test_normalize_splits_type_prefix_and_tokens():
    name = normalize("client:acme-corp")
    assert name is not None
    assert name.type == "client"
    assert name.slug == "acme-corp"
    assert name.tokens == ("acme", "corp")
    # "corp" is a legal form -> dropped from the comparison core.
    assert name.core == ("acme",)


def test_normalize_rejects_malformed_node_ids():
    for bad in ("", "client:", ":acme", "acme", "client", ":"):
        assert normalize(bad) is None, bad


def test_normalize_keeps_full_tokens_when_stripping_would_empty_the_core():
    # "the-group" is generic end to end. Dropping everything would make it
    # match every other emptied name, so the core falls back to the full
    # token tuple.
    name = normalize("client:the-group")
    assert name is not None
    assert name.core == ("the", "group")


def test_normalize_is_case_and_whitespace_insensitive():
    a = normalize("client:ACME Corp")
    b = normalize("client:acme-corp")
    assert a is not None and b is not None
    assert a.core == b.core


# ---------------------------------------------------------------------------
# classify — the pairwise rules, strongest tier wins
# ---------------------------------------------------------------------------


def test_the_motivating_case_acme_variants_are_one_cluster():
    names = _names("client:acme-corp", "client:acme-corporation", "client:acme")
    clusters = cluster(names, candidate_pairs(names), tiers=("exact_core",))
    assert clusters == [("client:acme", "client:acme-corp", "client:acme-corporation")]


def test_sibling_entities_sharing_a_head_token_do_not_cluster():
    # The failure mode that makes auto-merge dangerous: two REAL, different
    # entities that share a leading word. No tier may join these.
    names = _names("client:acme-east", "client:acme-west")
    assert cluster(names, candidate_pairs(names), tiers=TIERS) == []


def test_typo_tier_catches_a_single_character_slip():
    a, b = _names("client:corundum-foods", "client:corundum-food")
    result = classify(a, b)
    assert result is not None
    assert result[0] == "typo"


def test_acronym_tier_matches_initials_of_a_multi_token_name():
    a, b = _names("client:ofg", "client:osprey-fulfillment-group")
    result = classify(a, b)
    assert result is not None
    assert result[0] == "acronym"


def test_single_letter_acronyms_are_not_matched():
    a, b = _names("client:a", "client:acme")
    result = classify(a, b)
    assert result is None or result[0] != "acronym"


def test_subset_tier_is_weaker_than_exact_core():
    # {acme} is a proper subset of {acme, industrial} -> a candidate, but
    # only at the `subset` tier, never `exact_core`.
    a, b = _names("client:acme", "client:acme-industrial")
    result = classify(a, b)
    assert result is not None
    assert result[0] == "subset"


def test_short_stub_tokens_do_not_earn_a_subset_match():
    # A 2-char stub trivially subsets almost anything; the existing
    # `_duplicate_candidate_reason` guards this and so must we.
    a, b = _names("client:hq", "client:hq-industrial-systems")
    result = classify(a, b)
    assert result is None


def test_classify_never_pairs_a_name_with_itself():
    (a,) = _names("client:acme-corp")
    assert classify(a, a) is None


def test_exact_core_outranks_weaker_tiers():
    a, b = _names("client:acme-inc", "client:acme-corporation")
    result = classify(a, b)
    assert result is not None
    assert result[0] == "exact_core"


# ---------------------------------------------------------------------------
# candidate_pairs — blocking
# ---------------------------------------------------------------------------


def test_candidate_pairs_never_crosses_types():
    names = _names("client:acme-corp", "person:acme-corp")
    assert candidate_pairs(names) == []


def test_candidate_pairs_is_order_independent():
    keys = [
        "client:acme-corp",
        "client:acme-corporation",
        "client:acme",
        "client:vantable-systems",
        "client:vantable-systems-inc",
    ]
    forward = candidate_pairs(_names(*keys))
    backward = candidate_pairs(_names(*reversed(keys)))
    assert forward == backward


def test_oversized_blocks_are_skipped_and_reported():
    # A token shared by a large number of names is a common word, not N
    # variants of one entity. The instrument must skip it AND say so.
    alphabet = "abcdefghijklmnopqrstuvwxyz"
    # Distinct enough that no PAIR of them matches any rule — the only thing
    # they share is the common token, so the only block worth skipping is
    # that one. (Sequential ids like `jan-001`/`jan-002` would not do: they
    # are genuinely one edit apart and SHOULD be proposed.)
    keys = [f"person:jan-{alphabet[i // 10] * 3}{alphabet[i % 10] * 3}" for i in range(60)]
    names = _names(*keys)
    pairs, skipped = candidate_pairs(names, max_block=10, report_skipped=True)
    assert pairs == []
    assert skipped, "an oversized block must be reported, not silently dropped"


# ---------------------------------------------------------------------------
# cluster
# ---------------------------------------------------------------------------


def test_cluster_output_is_deterministic_and_sorted():
    names = _names("client:zeta-inc", "client:zeta", "client:alpha-llc", "client:alpha")
    clusters = cluster(names, candidate_pairs(names), tiers=("exact_core",))
    assert clusters == [
        ("client:alpha", "client:alpha-llc"),
        ("client:zeta", "client:zeta-inc"),
    ]


def test_cluster_ignores_tiers_not_selected():
    names = _names("client:acme", "client:acme-industrial")
    assert cluster(names, candidate_pairs(names), tiers=("exact_core",)) == []
    assert len(cluster(names, candidate_pairs(names), tiers=("exact_core", "subset"))) == 1


def test_cluster_takes_the_transitive_closure_within_selected_tiers():
    names = _names("client:acme", "client:acme-inc", "client:acme-corporation")
    clusters = cluster(names, candidate_pairs(names), tiers=("exact_core",))
    assert len(clusters) == 1
    assert len(clusters[0]) == 3


# ---------------------------------------------------------------------------
# measure — the number the design decision hangs on
# ---------------------------------------------------------------------------


def test_measure_counts_redundant_aliases_not_clusters():
    # Three names for one entity + two for another = 5 aliases, 2 clusters,
    # 3 redundant (5 - 2): the honest "how many nodes are surplus" figure.
    names = _names(
        "client:acme",
        "client:acme-inc",
        "client:acme-corporation",
        "client:vantable",
        "client:vantable-llc",
    )
    report = measure(names, tiers=("exact_core",))
    assert report["aliases"] == 5
    assert report["clusters"] == 2
    assert report["aliases_in_clusters"] == 5
    assert report["redundant_aliases"] == 3
    assert report["largest_cluster"] == 3


def test_measure_on_a_clean_graph_reports_zero():
    names = _names("client:acme", "client:vantable", "client:corundum")
    report = measure(names, tiers=TIERS)
    assert report["clusters"] == 0
    assert report["redundant_aliases"] == 0
    assert report["fragmentation_rate"] == 0.0


def test_measure_reports_each_tier_cumulatively():
    names = _names("client:acme", "client:acme-inc", "client:acme-industrial")
    report = measure(names, tiers=TIERS)
    # exact_core alone joins acme + acme-inc; adding subset pulls in
    # acme-industrial, so the cumulative count can only grow.
    assert report["by_tier"]["exact_core"]["redundant_aliases"] == 1
    assert report["by_tier"]["subset"]["redundant_aliases"] == 2


def test_measure_handles_an_empty_graph():
    report = measure([], tiers=TIERS)
    assert report["aliases"] == 0
    assert report["fragmentation_rate"] == 0.0


@pytest.mark.parametrize("tier", TIERS)
def test_every_tier_is_measurable(tier):
    assert measure([], tiers=(tier,))["by_tier"][tier]["clusters"] == 0


# ---------------------------------------------------------------------------
# fact_level_summary — alias clusters are not themselves fragmentation
# ---------------------------------------------------------------------------


def test_aliases_already_merged_onto_one_fact_are_not_fragmentation():
    # The post-merge shape: one fact, three names. Counting this as three
    # duplicates would make the graph look worse every time it was repaired.
    clusters = [("client:acme", "client:acme-corp", "client:acme-corporation")]
    fact_by_key = {
        "client:acme": "f_1",
        "client:acme-corp": "f_1",
        "client:acme-corporation": "f_1",
    }
    summary = fact_level_summary(clusters, fact_by_key, total_facts=1)
    assert summary["clusters"] == 0
    assert summary["redundant_facts"] == 0
    assert summary["fragmentation_rate"] == 0.0


def test_a_cluster_spanning_distinct_facts_counts_its_surplus():
    clusters = [("client:acme", "client:acme-corp", "client:acme-corporation")]
    fact_by_key = {
        "client:acme": "f_1",
        "client:acme-corp": "f_2",
        "client:acme-corporation": "f_3",
    }
    summary = fact_level_summary(clusters, fact_by_key, total_facts=10)
    assert summary["clusters"] == 1
    assert summary["facts_in_clusters"] == 3
    assert summary["redundant_facts"] == 2
    assert summary["fragmentation_rate"] == pytest.approx(0.2)


def test_partially_merged_cluster_counts_only_the_remaining_surplus():
    # Two of the three names already share a fact; one node is still adrift.
    clusters = [("client:acme", "client:acme-corp", "client:acme-corporation")]
    fact_by_key = {
        "client:acme": "f_1",
        "client:acme-corp": "f_1",
        "client:acme-corporation": "f_2",
    }
    summary = fact_level_summary(clusters, fact_by_key, total_facts=2)
    assert summary["clusters"] == 1
    assert summary["redundant_facts"] == 1


# ---------------------------------------------------------------------------
# Blocking completeness (review findings on #2752).
#
# The tests above prove the RULES. They said nothing about the pipeline, and
# the pipeline was dropping pairs the rules accept: a one-token acronym never
# shared a block with the name it abbreviates, and a typo in the first four
# characters put the two names in different prefix blocks. The invariant
# below is the one that matters — blocking is an optimisation, so it must not
# change the answer.
# ---------------------------------------------------------------------------


def _brute_force_pairs(names):
    out = set()
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            if classify(names[i], names[j]) is not None:
                out.add(tuple(sorted((names[i].natural_key, names[j].natural_key))))
    return out


def _emitted_pairs(names):
    return {tuple(sorted((p.a, p.b))) for p in candidate_pairs(names, max_block=10**6)}


def test_candidate_pairs_finds_the_acronym_pair_end_to_end():
    names = _names("client:ofg", "client:osprey-fulfillment-group")
    assert _emitted_pairs(names) == {("client:ofg", "client:osprey-fulfillment-group")}


def test_candidate_pairs_finds_a_typo_in_the_first_characters():
    names = _names("client:corundum", "client:xorundum")
    assert _emitted_pairs(names) == {("client:corundum", "client:xorundum")}


def test_blocking_emits_every_pair_the_rules_accept():
    """Blocking must be lossless against brute force.

    Generated so the set contains real near-duplicates of every shape —
    legal-form variants, typos at each position, acronyms, subsets — rather
    than random strings that would mostly classify as nothing.
    """
    import random

    rng = random.Random(20260923)
    alphabet = "abcdefghijklmnopqrstuvwxyz"
    bases = ["corundum", "osprey-fulfillment-group", "acme-industrial", "vantable", "halyard-precision"]

    keys = set()
    for base in bases:
        keys.add(f"client:{base}")
        keys.add(f"client:{base}-inc")
        keys.add(f"client:{base.split('-')[0]}")
        keys.add("client:" + "".join(t[0] for t in base.split("-")))
        for _ in range(6):
            pos = rng.randrange(len(base))
            kind = rng.choice(("sub", "ins", "del"))
            if kind == "sub":
                mutated = base[:pos] + rng.choice(alphabet) + base[pos + 1 :]
            elif kind == "ins":
                mutated = base[:pos] + rng.choice(alphabet) + base[pos:]
            else:
                mutated = base[:pos] + base[pos + 1 :]
            keys.add(f"client:{mutated}")
    for _ in range(40):
        keys.add("client:" + "".join(rng.choices(alphabet, k=rng.randint(4, 10))))

    names = _names(*sorted(keys))
    expected = _brute_force_pairs(names)
    assert expected, "the fixture must actually contain matchable pairs"
    assert _emitted_pairs(names) == expected


# ---------------------------------------------------------------------------
# fact_level_summary over OVERLAPPING alias clusters (review finding on #2752).
# ---------------------------------------------------------------------------


def test_overlapping_alias_clusters_do_not_double_count_a_shared_fact():
    """Alias clusters can share a fact, so they are not independent once
    projected onto facts. Summing them separately counts the same node
    several times and can report more surplus than the graph even has.
    """
    clusters = [
        ("client:acme", "client:acme-inc"),
        ("client:globex", "client:globex-inc"),
        ("client:initech", "client:initech-inc"),
    ]
    fact_by_key = {
        "client:acme": "F1",
        "client:globex": "F1",
        "client:acme-inc": "F2",
        "client:initech": "F2",
        "client:globex-inc": "F3",
        "client:initech-inc": "F3",
    }
    summary = fact_level_summary(clusters, fact_by_key, total_facts=3)
    # Three facts, all transitively linked: collapsing removes two, not three.
    assert summary["clusters"] == 1
    assert summary["facts_in_clusters"] == 3
    assert summary["redundant_facts"] == 2


def test_redundant_facts_can_never_exceed_the_graph():
    clusters = [
        ("client:a", "client:b"),
        ("client:b2", "client:c"),
        ("client:c2", "client:a2"),
    ]
    fact_by_key = {
        "client:a": "F1",
        "client:a2": "F1",
        "client:b": "F2",
        "client:b2": "F2",
        "client:c": "F3",
        "client:c2": "F3",
    }
    summary = fact_level_summary(clusters, fact_by_key, total_facts=3)
    assert summary["redundant_facts"] <= summary["facts"]
    assert summary["fragmentation_rate"] <= 1.0


# ---------------------------------------------------------------------------
# Type authority, normalized duplicates, and exact_core's contract (#2752).
# ---------------------------------------------------------------------------


def test_case_and_punctuation_variants_are_candidates_not_rejections():
    """Two DIFFERENT natural keys that normalize the same are the most
    certain duplicates the audit can find, not a self-comparison.

    `fact_aliases` is keyed on `(type, natural_key)`, so both rows can exist
    on different facts; resolution is exact natural-key equality, so nothing
    merges them. Rejecting the pair dropped the strongest case there is.
    """
    a, b = _names("client:ACME Corp", "client:acme-corp")
    result = classify(a, b)
    assert result is not None
    assert result[0] == "exact_core"
    assert _emitted_pairs([a, b]) == {("client:ACME Corp", "client:acme-corp")}


def test_an_alias_is_never_compared_with_itself():
    (a,) = _names("client:acme-corp")
    assert classify(a, a) is None


def test_token_order_variants_do_not_earn_the_strongest_tier():
    """`exact_core` means "the same name once generic tokens are dropped",
    and it is the tier an auto-merge would ever be argued from. A
    permutation is a weaker signal than an identical sequence — two real,
    different companies can share a word bag — so it belongs in `fuzzy`.
    """
    a, b = _names("client:first-national-bank", "client:national-first-bank")
    result = classify(a, b)
    assert result is not None
    assert result[0] == "fuzzy"


def test_the_motivating_case_still_lands_in_exact_core():
    # Guard against over-tightening the rule above.
    a, b = _names("client:acme-corp", "client:acme-corporation")
    assert classify(a, b)[0] == "exact_core"


def test_an_authoritative_type_overrides_the_key_prefix():
    """`fact_aliases.type` is authoritative — `_resolve_alias` writes
    `declared_type or prefix_type`, so a producer's declared type can
    disagree with the node id's prefix. Comparison must use the stored type
    or two aliases of one type refuse to be compared.
    """
    a = normalize("client:acme", type="organization")
    b = normalize("organization:acme-corp", type="organization")
    assert a is not None and b is not None
    assert a.type == b.type == "organization"
    result = classify(a, b)
    assert result is not None
    assert result[0] == "exact_core"
