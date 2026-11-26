from __future__ import annotations

import unicodedata

from src.artifacts.nearby_common_terms import COMMON_TERM_SHARE, common_terms_of, common_terms_of_rows, sampled_rows
from src.artifacts.nearby_explanation import excluded_words, explanation, sentence, shared_terms, term_counts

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
    assert section["top_pair"] == {"source_heading": "", "heading": ""}
    assert section["sentence"] == "Matches this section at 81%."


def test_a_heading_equal_to_a_title_is_not_the_strongest_match():
    source_title = "Incident 2019-04-13 - Failed orchestrations (Syrup API errors)"
    target_title = "Incident 2019-04-13 - Failed orchestrations (Elastic 503 responses)"
    whole = explanation(
        0.7,
        (source_title, unicodedata.normalize("NFD", target_title.upper()).replace(" ", "  ")),
        [SOURCE],
        [TARGET],
        [],
        source_titles=[source_title],
        target_titles=[target_title],
    )
    assert whole["top_pair"] == {"source_heading": "", "heading": ""}
    assert "strongest match" not in whole["sentence"]

    nested = explanation(
        0.7,
        (f"{source_title} > Root cause", f"{target_title} > Timeline"),
        [SOURCE],
        [TARGET],
        [],
        source_titles=[source_title],
        target_titles=[target_title],
    )
    assert nested["top_pair"] == {"source_heading": "Root cause", "heading": "Timeline"}
    assert 'strongest match: "Root cause" and "Timeline"' in nested["sentence"]


def test_markup_leftovers_are_not_terms():
    text = (
        '<strong>Rollback</strong> <span style="color: red">plan</span> &lt;em&gt;agreed&lt;/em&gt; '
        'data-link=abc123 class="confluenceTable" rollback plan'
    )

    assert set(term_counts([text])) == {"rollback", "plan", "rollback plan", "agreed", "plan agreed"}
    assert set(term_counts(['<p title="a b c">Praha</p> &#80;raha'])) == {"praha", "praha praha"}
    assert term_counts(['x="unclosed ' + "word " * 20])["word"] == 20 - 8
    assert set(term_counts(['mode="fast", warehouse backlog grows'])) == {
        "warehouse",
        "backlog",
        "grows",
        "warehouse backlog",
        "backlog grows",
    }


def test_a_thin_tablesample_draw_falls_back_to_a_full_draw_and_a_thin_one_is_not_cached():
    row = {"text": "x"}
    calls: list[bool] = []

    def draw(sizes: dict[bool, int]):
        def run(tablesample: bool):
            calls.append(tablesample)
            return [row] * sizes[tablesample]

        return run

    assert sampled_rows(draw({True: 60, False: 0}), minimum=50) == [row] * 60
    assert calls == [True]
    calls.clear()
    assert sampled_rows(draw({True: 3, False: 70}), minimum=50) == [row] * 70
    assert calls == [True, False]
    assert sampled_rows(draw({True: 3, False: 10}), minimum=50) is None


def test_adversarial_text_tokenizes_in_linear_time():
    for text in ("a" * 200_000, "a=" * 100_000, "<a" * 100_000, "](" * 100_000, 'k="' * 70_000, "&" * 200_000):
        assert term_counts([text]) is not None


def test_common_terms_are_the_ones_in_more_than_a_tenth_of_the_sample():
    bodies = [f"note {i} migrated from confluence" for i in range(8)] + [
        f"kafka partitions moved {i}" for i in range(5)
    ]
    bodies += [f"unrelated text number {i}" for i in range(60 - len(bodies))]

    common = common_terms_of(bodies)
    assert {"migrated", "confluence"} <= common
    assert not {"kafka", "partitions"} & common
    assert COMMON_TERM_SHARE == 0.10
    assert common_terms_of(bodies[:10]) == frozenset()

    source = ["The kafka partitions migrated from confluence."]
    target = ["Kafka partitions were migrated from confluence too."]
    assert shared_terms(source, target, common=common) == ["kafka partitions"]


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


def _word(n: int) -> str:
    return "".join(chr(97 + int(d)) for d in str(n))


def _footer_rows(line: str, carrying: int, artifacts: int = 100, per_artifact: int = 10, repeats: int = 1):
    rows = []
    for a in range(artifacts):
        for n in range(per_artifact):
            body = f"alpha{_word(a)} beta{_word(n)} gamma{_word(a)}{_word(n)}"
            if a < carrying and n < repeats:
                body += "\n" + line.format(w=_word(a))
            rows.append((f"art{a}", body))
    return rows


def test_a_footer_line_in_many_artifacts_makes_its_terms_common():
    common = common_terms_of_rows(_footer_rows("Migrated from Confluence.", 30))
    assert {"confluence", "migrated"} <= common


def test_a_minority_topic_inside_different_sentences_is_not_common():
    common = common_terms_of_rows(_footer_rows("Notes on vector indexing for {w} teams.", 12))
    assert not {"vector", "indexing"} & common


def test_a_boilerplate_line_in_only_four_artifacts_is_not_common():
    assert "confluence" not in common_terms_of_rows(_footer_rows("Migrated from Confluence.", 4))


def test_a_line_repeated_in_many_sections_of_one_artifact_counts_once():
    assert "confluence" not in common_terms_of_rows(_footer_rows("Migrated from Confluence.", 5, repeats=10))


def test_a_single_term_line_is_not_boilerplate():
    assert "kafka" not in common_terms_of_rows(_footer_rows("Kafka", 6))


def test_boilerplate_terms_keep_the_tokenizer_form_of_the_original_line():
    assert "sharepoint2019" in common_terms_of_rows(_footer_rows("Migrated from SharePoint2019.", 30))


def test_a_repeated_single_word_line_is_not_boilerplate():
    assert "kafka" not in common_terms_of_rows(_footer_rows("Kafka Kafka", 6))


def test_boilerplate_terms_are_the_union_over_every_original_line_of_a_key():
    rows = [
        (artifact, body.replace("2019", "2016") if int(artifact[3:]) < 6 else body)
        for artifact, body in _footer_rows("Migrated from SharePoint2019.", 12)
    ]
    assert {"sharepoint2016", "sharepoint2019"} <= common_terms_of_rows(rows)


def test_real_migration_footers_with_titles_and_urls_make_their_labels_common():
    confluence = (
        "_Migrated from Confluence: [Topic{w} report{w} (notes{w})]"
        "(https://example.atlassian.net/wiki/spaces/x/pages/{w}/Page{w})_"
    )
    slack = (
        "<strong>slack chat:</strong>[https://example.slack.com/archives/C{w}/p{w}]"
        "(https://example.slack.com/archives/C{w}/p{w})"
    )
    for line, expected in ((confluence, {"migrated", "confluence"}), (slack, {"slack", "chat"})):
        common = common_terms_of_rows(_footer_rows(line, 30))
        assert expected <= common
        assert not {term for term in common if term.startswith(("topic", "report", "notes", "page"))}


def test_a_single_word_label_is_not_boilerplate():
    assert "kafka" not in common_terms_of_rows(_footer_rows("Kafka: notes{w}", 30))


def test_a_label_in_only_four_artifacts_is_not_boilerplate():
    assert "confluence" not in common_terms_of_rows(_footer_rows("Migrated from Confluence: page{w}", 4))


def test_boilerplate_terms_are_flattened_exactly_once():
    common = common_terms_of_rows(_footer_rows("Migrated from SharePoint&amp;#50;019.", 30))
    assert {"migrated", "sharepoint"} <= common
    assert "sharepoint2019" not in common


def test_the_sentence_shows_an_identical_heading_once():
    same = {"source_heading": " External Message ", "heading": "external message"}
    assert sentence(40, same, [], False) == 'Covers 40% of this document; strongest match: "external message".'
    other = {"source_heading": "Risks", "heading": "Capacity"}
    assert 'strongest match: "Risks" and "Capacity"' in sentence(40, other, [], False)
