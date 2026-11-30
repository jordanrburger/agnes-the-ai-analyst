from __future__ import annotations

from typing import Any

from src.brain_pages.check import (
    CHECK_SCHEMA,
    CheckResult,
    apply_check,
    check_page,
    fallback_page,
    needs_repair,
    repair_findings,
    uncited,
)
from src.brain_pages.write import Draft, Section, Sentence

ITEM1 = {"id": "i1", "title": "MRR currency", "statement": "MRR is reported in EUR."}
ITEM2 = {"id": "i2", "title": "MRR source", "statement": "MRR comes from finance.mrr_monthly."}
ITEM3 = {"id": "i3", "title": "Churn", "statement": "Churn is counted monthly."}


class FakeExtractor:
    def __init__(self, answer: Any = None, error: Exception | None = None) -> None:
        self.answer = answer
        self.error = error
        self.calls: list[dict] = []

    def extract_json(self, prompt: str, **kwargs: Any) -> Any:
        from src.observability.llm_context import current_llm_context

        self.calls.append({"prompt": prompt, "purpose": current_llm_context().purpose, **kwargs})
        if self.error:
            raise self.error
        return self.answer


def draft_with(text: str, ids: list[str], in_short: list[Sentence] | None = None) -> Draft:
    section = Section("Currency", tuple(ids), [[Sentence(text, tuple(ids))]])
    return Draft("MRR", in_short or [], [section])


def test_unsupported_sentence_replaced_verbatim():
    out, replaced = apply_check(
        draft_with("MRR is in USD.", ["i1"]), CheckResult({"sentence.0.0.0"}, set(), set()), [ITEM1]
    )
    sentence = out.sections[0].paragraphs[0][0]
    assert sentence.text == ITEM1["statement"] and sentence.item_ids == ("i1",) and sentence.links == ()
    assert replaced == 1


def test_unsupported_in_short_heading_and_title_use_first_item():
    draft = draft_with("MRR is in EUR.", ["i1"], [Sentence("Wrong.", ("i1",))])
    result = CheckResult({"title", "in_short.0", "heading.0"}, set(), set())
    out, replaced = apply_check(draft, result, [ITEM1])
    assert out.in_short[0].text == ITEM1["statement"]
    assert out.sections[0].heading == ITEM1["title"] and out.title == ITEM1["title"]
    assert replaced == 3


def test_clean_result_keeps_draft():
    draft = draft_with("MRR is in EUR.", ["i1"])
    out, replaced = apply_check(draft, CheckResult(set(), set(), set()), [ITEM1])
    assert out.sections[0].paragraphs[0][0].text == "MRR is in EUR." and replaced == 0


def test_blended_disagreement_falls_back():
    out, replaced = apply_check(draft_with("x", ["i1"]), CheckResult(set(), set(), {"sentence.0.0.0"}), [ITEM1])
    assert out is None and replaced == 0


def test_dropped_fact_falls_back():
    draft = draft_with("x", ["i1"])
    assert apply_check(draft, CheckResult(set(), {"i2"}, set()), [ITEM1, ITEM2])[0] is None


def test_uncited_item_falls_back_without_model():
    draft = draft_with("x", ["i1"])
    assert uncited(draft, {"i1", "i3"}) == {"i3"}
    assert apply_check(draft, CheckResult(set(), set(), set()), [ITEM1, ITEM3])[0] is None
    extractor = FakeExtractor({"unsupported": [], "dropped_item_ids": [], "blended": []})
    result = check_page(draft, [ITEM1, ITEM3], extractor=extractor)
    assert extractor.calls == [] and result.dropped_item_ids == {"i3"}


def test_check_error_falls_back():
    assert apply_check(draft_with("x", ["i1"]), None, [ITEM1]) == (None, 0)


def test_fallback_is_one_section_with_a_paragraph_per_item():
    page = fallback_page("MRR", [ITEM2, ITEM1, ITEM3])
    assert page.in_short == [] and len(page.sections) == 1
    section = page.sections[0]
    assert section.heading == "" and section.item_ids == ("i2", "i1", "i3")
    assert [[(s.text, s.item_ids) for s in p] for p in section.paragraphs] == [
        [(ITEM2["statement"], ("i2",))],
        [(ITEM1["statement"], ("i1",))],
        [(ITEM3["statement"], ("i3",))],
    ]


def test_fallback_keeps_a_disagreement_attributed():
    disputed = {
        **ITEM1,
        "conflicts": [{"statement": "MRR is reported in USD.", "who": "Jana Novak"}, {"statement": "In CZK."}],
    }
    page = fallback_page("MRR", [disputed, ITEM3])
    texts = [p[0].text for p in page.sections[0].paragraphs]
    assert texts == [
        "Some say MRR is reported in EUR; Jana Novak says MRR is reported in USD; others say In CZK.",
        ITEM3["statement"],
    ]


def test_fallback_without_items_has_no_section():
    assert fallback_page("MRR", []).sections == []


def test_check_page_one_call_and_parse():
    draft = draft_with("MRR is in USD.", ["i1"], [Sentence("MRR is a metric.", ("i1",))])
    extractor = FakeExtractor({"unsupported": ["sentence.0.0.0"], "dropped_item_ids": [], "blended": []})
    result = check_page(draft, [ITEM1], extractor=extractor)
    assert result == CheckResult({"sentence.0.0.0"}, set(), set())
    assert len(extractor.calls) == 1
    call = extractor.calls[0]
    assert call["purpose"] == "brain_pages_check" and call["json_schema"] == CHECK_SCHEMA
    assert '"ref": "in_short.0"' in call["prompt"] and '"ref": "sentence.0.0.0"' in call["prompt"]


def test_check_page_invalid_answers_are_none():
    draft = draft_with("x", ["i1"])
    for answer in (
        None,
        [],
        {"unsupported": ["sentence.9.9.9"], "dropped_item_ids": [], "blended": []},
        {"unsupported": [], "dropped_item_ids": ["nope"], "blended": []},
        {"unsupported": []},
    ):
        assert check_page(draft, [ITEM1], extractor=FakeExtractor(answer)) is None
    assert check_page(draft, [ITEM1], extractor=FakeExtractor(error=RuntimeError("boom"))) is None


def test_replacement_that_drops_a_cited_item_falls_back():
    draft = draft_with("MRR is in USD and comes from finance.mrr_monthly.", ["i1", "i2"])
    result = CheckResult({"sentence.0.0.0"}, set(), set())
    assert apply_check(draft, result, [ITEM1, ITEM2]) == (None, 0)


def test_unsupported_claim_without_item_ids_falls_back():
    cited = Sentence(ITEM1["statement"], ("i1",))
    draft = Draft("MRR", [], [Section("Currency", ("i1",), [[cited, Sentence("x", ())]])])
    assert uncited(draft, {"i1"}) == set()
    assert apply_check(draft, CheckResult({"sentence.0.0.1"}, set(), set()), [ITEM1]) == (None, 0)
    assert apply_check(draft, CheckResult(set(), set(), set()), [ITEM1])[0] is not None
    draft = draft_with("x", ["i1"])
    draft.sections[0].item_ids = ()
    assert apply_check(draft, CheckResult({"heading.0"}, set(), set()), [ITEM1])[0] is None


def test_unknown_first_item_falls_back():
    draft = draft_with("x", ["gone", "i1"])
    assert apply_check(draft, CheckResult({"sentence.0.0.0"}, set(), set()), [ITEM1])[0] is None


def test_empty_statement_falls_back():
    blank = {"id": "i1", "title": "T", "statement": "  "}
    assert apply_check(draft_with("x", ["i1"]), CheckResult({"sentence.0.0.0"}, set(), set()), [blank])[0] is None


def test_blended_title_or_heading_falls_back():
    draft = draft_with("x", ["i1"])
    for ref in ("title", "heading.0"):
        assert apply_check(draft, CheckResult(set(), set(), {ref}), [ITEM1]) == (None, 0)


def test_needs_repair_only_for_dropped_or_blended():
    assert not needs_repair(None)
    assert not needs_repair(CheckResult({"sentence.0.0.0"}, set(), set()))
    assert needs_repair(CheckResult(set(), {"i2"}, set()))
    assert needs_repair(CheckResult(set(), set(), {"sentence.0.0.0"}))


def test_repair_findings_name_uncited_and_dropped_items_with_their_statements():
    draft = draft_with("MRR is in EUR.", ["i1"])
    result = CheckResult(set(), {"i3", "i2"}, set())
    found = repair_findings(draft, result, [ITEM1, ITEM2, ITEM3])
    assert [f["item_id"] for f in found] == ["i2", "i3"]
    assert [f["statement"] for f in found] == [ITEM2["statement"], ITEM3["statement"]]
    assert all("cite" in f["problem"] for f in found)
    covered = Draft(
        "MRR", [], [Section("All", ("i1", "i2"), [[Sentence("MRR is in EUR from a table.", ("i1", "i2"))]])]
    )
    dropped = repair_findings(covered, CheckResult(set(), {"i2"}, set()), [ITEM1, ITEM2])
    assert [f["item_id"] for f in dropped] == ["i2"]
    assert "leaves out" in dropped[0]["problem"] and "cite" not in dropped[0]["problem"]


def test_repair_findings_quote_a_blended_sentence_and_the_disputed_items():
    disputed = {**ITEM1, "conflicts": [{"statement": "MRR is reported in USD.", "who": "Jana Novak"}]}
    section = Section("Currency", ("i1", "i3"), [[Sentence("MRR is in EUR, not USD, monthly.", ("i1", "i3"))]])
    draft = Draft("MRR", [], [section])
    found = repair_findings(draft, CheckResult({"title"}, set(), {"sentence.0.0.0"}), [disputed, ITEM3])
    assert found == [
        {
            "problem": found[0]["problem"],
            "sentence": "MRR is in EUR, not USD, monthly.",
            "item_ids": ["i1"],
        }
    ]
    assert "attributed" in found[0]["problem"]
