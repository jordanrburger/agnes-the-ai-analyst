from __future__ import annotations

import unicodedata


from src.artifacts.nearby_explanation import excluded_words, explanation, shared_terms

SOURCE = (
    "The warehouse backfill raised consumer lag for two hours. Consumer lag stayed high while the "
    "warehouse backfill ran, see [the runbook](https://example.com/warehouse/runbook). 2026 was the year."
)
TARGET = (
    "Downstream consumer lag grew because the warehouse backfill competed for writes. "
    "The warehouse team paused the backfill in 2026 and consumer lag fell; Incident review follows."
)


def test_shared_terms_keep_words_both_sides_use_and_drop_stopwords_numbers_links_and_labels():
    terms = shared_terms([SOURCE], [TARGET], excluded_words(["Incident review", "Root cause"]))

    assert terms == ["backfill", "consumer lag", "warehouse", "warehouse backfill"]
    assert not {"the", "2026", "runbook", "https", "incident", "review"} & set(terms)


def test_shared_terms_rank_by_the_smaller_count_then_alphabetically_and_stop_at_six():
    source = ["alpha bravo charlie delta echo foxtrot golf hotel " * 2 + "zulu zulu zulu"]
    target = ["hotel golf foxtrot echo delta charlie bravo alpha zulu zulu"]

    assert shared_terms(source, target) == ["zulu", "alpha", "bravo", "charlie", "delta", "echo"]
    assert shared_terms(["nothing in common here"], ["completely different words"]) == []


def test_explanation_builds_the_sentence_from_its_fields():
    found = explanation(
        0.6249,
        ("Postmortem > Root cause", "Pipeline > Downstream write pressure"),
        [SOURCE],
        [TARGET],
        ["Postmortem", "Postmortem > Root cause", "Pipeline", "Pipeline > Downstream write pressure"],
    )

    assert found["coverage_pct"] == 62
    assert found["top_pair"] == {"source_heading": "Root cause", "heading": "Downstream write pressure"}
    assert found["shared_terms"] == ["backfill", "consumer lag", "warehouse", "warehouse backfill"]
    assert found["sentence"] == (
        'Covers 62% of this document; strongest match: "Root cause" and "Downstream write pressure"; '
        "shared terms: backfill, consumer lag, warehouse, warehouse backfill."
    )

    section = explanation(0.81, ("", "Plan"), ["a b"], ["c d"], [], section_level=True)
    assert section["shared_terms"] == []
    assert section["sentence"] == 'Matches this section at 81%; strongest match: the text without a heading and "Plan".'


def test_shared_terms_match_composed_and_decomposed_unicode_and_exclude_across_forms():
    composed = unicodedata.normalize("NFC", "Příčina přetížení byla v disku.")
    decomposed = unicodedata.normalize("NFD", "PŘÍČINA PŘETÍŽENÍ zůstala v disku.")

    terms = shared_terms([composed], [decomposed])
    assert terms == ["disku", "příčina přetížení"]
    assert not {"eni", "eti", "ina"} & {word for term in terms for word in term.split()}

    title = excluded_words([unicodedata.normalize("NFD", "Přetížení serveru")])
    assert shared_terms([composed], [decomposed], title) == ["disku", "příčina"]


def test_shared_terms_come_from_every_contributing_pair_not_only_the_pairs_shown():
    from src.artifacts.nearby import Match, Scored, SourceSection, Target, explain

    texts = ["alpha notes here", "bravo notes here", "charlie notes here", "kafka partitions rebalance"]
    sources = {
        i: SourceSection(index=i, page_id="", heading=f"Doc > S{i}", chars=500, vector=(), text=text, prefix="Doc")
        for i, text in enumerate(texts)
    }
    targets = [Target("art_t", "", i, f"Other > T{i}", 1, 0, 1) for i in range(4)]
    target_texts = ["delta words", "echo words", "foxtrot words", "kafka partitions moved"]
    rows = {
        ("art_t", "", i): {
            "title": "Other",
            "page_id": "",
            "page_title": None,
            "heading_path": f"Other > T{i}",
            "text": target_texts[i],
        }
        for i in range(4)
    }
    matches = tuple(Match(i, targets[i], 0.9 - i / 10) for i in range(4))
    result = Scored(score=0.7, matched=4, pairs=matches[:3], contributors=tuple(targets), contributing=matches)

    found = explain(result, sources, rows, section_level=False)
    assert found["shared_terms"] == ["kafka partitions"]
    assert found["top_pair"] == {"source_heading": "S0", "heading": "T0"}

    shown_only = Scored(score=0.7, matched=4, pairs=matches[:3], contributors=tuple(targets[:3]))
    assert explain(shown_only, sources, rows, section_level=False)["shared_terms"] == []
