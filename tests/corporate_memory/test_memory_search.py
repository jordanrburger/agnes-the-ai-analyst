from __future__ import annotations

from src.corporate_memory.search import rank_items


def _item(item_id, title, statement):
    return {"id": item_id, "revision": 1, "title": title, "statement": statement, "domain_ids": ["md_finance"]}


ITEMS = [
    _item("mem_a", "Definition of bench", "Bench is the is_bench flag on assignments."),
    _item("mem_b", "Churn", "Paused members are not churned."),
    _item("mem_c", "Bench reporting", "Report bench weekly."),
]


def test_rank_items_scores_by_share_of_query_terms_and_drops_misses():
    hits = rank_items(ITEMS, "bench flag", k=10)
    assert [h["id"] for h in hits] == ["mem_a", "mem_c"]
    assert hits[0]["score"] == 1.0
    assert hits[1]["score"] == 0.5
    assert hits[0] == {
        "type": "knowledge",
        "id": "mem_a",
        "revision": 1,
        "title": "Definition of bench",
        "snippet": "Bench is the is_bench flag on assignments.",
        "domain": None,
        "domain_ids": ["md_finance"],
        "score": 1.0,
        "origin": "organisation",
        "origin_label": "organisation",
    }


def test_rank_items_honours_k_and_an_empty_query():
    assert [h["id"] for h in rank_items(ITEMS, "bench", k=1)] == ["mem_a"]
    assert rank_items(ITEMS, "   ", k=10) == []
    assert rank_items(ITEMS, "!!!", k=10) == []


def test_a_long_statement_is_cut_to_a_snippet():
    hits = rank_items([_item("mem_long", "Long", "bench " * 200)], "bench", k=1)
    assert len(hits[0]["snippet"]) == 280


def test_a_natural_language_query_matches_on_content_words_not_stop_words():
    payroll = _item("mem_pay", "Payroll", "Payroll is the monthly run of salaries for the team.")
    active = _item("mem_act", "Active customer", "An active customer placed an order in the last 90 days.")
    query = "what is the definition of an active customer"
    assert rank_items([payroll], query, k=10) == []
    assert [h["id"] for h in rank_items([payroll, active], query, k=10)] == ["mem_act"]


def test_a_non_ascii_word_matches_whole_not_its_ascii_fragments():
    revenue = _item("mem_trzby", "Tržby", "Tržby se počítají bez DPH.")
    other = _item("mem_by", "Revenue by month", "Revenue is grouped by month.")
    assert [h["id"] for h in rank_items([revenue, other], "tržby", k=10)] == ["mem_trzby"]
