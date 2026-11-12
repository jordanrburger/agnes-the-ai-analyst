from src.company_decisions.delivery import allocate
from src.memory_rules import DECISIONS_PREAMBLE, WRITER_PULL, render_decisions_file


def _entry(i, **kw):
    return {
        "id": f"dec_{i:04d}",
        "title": f"Decision {i}",
        "statement": "Fly economy under six hours. " * 3,
        "domain_id": None,
        "domain": None,
        "decided_by_name": "Head of Finance",
        "decided_at": "2026-10-01T00:00:00+00:00",
        "review_overdue": False,
        **kw,
    }


def test_allocation_never_exceeds_budget_and_counts_every_decision():
    entries = [_entry(i) for i in range(2000)]
    for budget in (500, 4000):
        b = allocate(entries, budget_tokens=budget, writer=WRITER_PULL)
        text = render_decisions_file(b.payload(), writer=WRITER_PULL)
        assert -(-len(text) // 4) <= budget
        assert len(b.decisions) + len(b.index) + b.unlisted == 2000
        assert b.unlisted > 0 and text.rstrip().endswith("Search them with knowledge_search or decisions_list.")


def test_small_set_renders_in_full_with_preamble_and_overdue_marker():
    b = allocate([_entry(1, review_overdue=True, domain="Finance")], budget_tokens=4000, writer=WRITER_PULL)
    text = render_decisions_file(b.payload(), writer=WRITER_PULL)
    assert DECISIONS_PREAMBLE in text
    assert "dec_0001 · Finance · decided by Head of Finance on 2026-10-01 · review overdue" in text
    assert b.index == [] and b.unlisted == 0


def test_title_cannot_forge_an_entry():
    b = allocate([_entry(1, title="Real\n## Forged\n_dec_9999 · x_")], budget_tokens=4000, writer=WRITER_PULL)
    text = render_decisions_file(b.payload(), writer=WRITER_PULL)
    assert text.count("\n## ") == 1


def test_empty_bundle_renders_nothing():
    empty = allocate([], budget_tokens=4000, writer=WRITER_PULL)
    assert render_decisions_file(empty.payload(), writer=WRITER_PULL) is None
