from __future__ import annotations

from app.chat.answer_card import CardFilter, parse_card
from scripts.eval.card_format import CardAnswer, card_format, figure_matches, value_leads

CARD = (
    "Net revenue was **4.2M EUR** in Q3 2026. It grew on renewals.\n\n"
    "```sources\n"
    "table: finance_revenue\n"
    "- kpi: Net revenue | 4.2M EUR | ↑ 6% vs Q2 | ↓ 3% vs plan\n"
    "period: Q3 2026\n"
    "compare: Q2 2026\n"
    "filter: without intercompany | origin: judgment\n"
    "```"
)
NO_PERIOD = "Net revenue was 4.2M EUR.\n\n```sources\nkpi: Net revenue | 4.2M EUR\n```"
BURIED = "Revenue grew on renewals.\n\n```sources\nkpi: Net revenue | 4.2M EUR\nperiod: Q3 2026\n```"


def test_card_parses_from_the_sources_trailer_and_needs_a_kpi_and_a_period():
    card = parse_card(CARD)

    assert card is not None
    assert (card.label, card.value, card.change) == ("Net revenue", "4.2M EUR", "↑ 6% vs Q2 | ↓ 3% vs plan")
    assert (card.period, card.compare) == ("Q3 2026", "Q2 2026")
    assert card.filters == (CardFilter("without intercompany", "judgment"),)
    assert parse_card(NO_PERIOD) is None
    assert parse_card("Plain prose, no trailer.") is None


def test_card_format_scores_compliance_figure_match_wrong_cards_and_kept_correctness():
    baseline = [
        CardAnswer("4.2M", "Net revenue was 4.2M EUR in Q3.", True),
        CardAnswer("4.2M", "About 4.2M.", True),
        CardAnswer(None, "Maya Stone owns it.", True),
    ]
    candidate = [
        CardAnswer("4.2M", CARD, True),
        CardAnswer("4.2M", BURIED, True),
        CardAnswer(None, CARD.replace("Net revenue was", "Maya Stone owns"), False),
    ]

    block = card_format(baseline, candidate, drop_bar=0.05)

    assert block["baseline"]["compliance"] == 0.0
    assert block["candidate"]["compliance"] == 0.5
    assert block["candidate"]["figure_match"] == 1.0
    assert block["candidate"]["wrong_card"] == 1.0
    assert block["pass_rate_change"] == -0.3333
    assert block["correctness_kept"] is False


def test_only_the_headline_quantity_counts_and_a_failed_answer_makes_correctness_unknown():
    assert not figure_matches("5 stores in Q2 2026", "2")
    assert not figure_matches("-15%", "15")
    assert not figure_matches("4.48 out of 5", "4.5")
    assert not figure_matches("-€15", "15")
    assert not value_leads("3 products", "The store stocks 2 products [plan](https://example.com/(archived)/3).")
    assert value_leads("3 products", "1. Cedar Junction stocks 3 products.")
    assert not value_leads("4.2M EUR", "Revenue was 4.2 EUR.")
    assert value_leads("4.2M EUR", "### Revenue\nNet revenue was\n4.2 million EUR in Q3. More.")

    block = card_format(
        [CardAnswer("4.2M", CARD, True)],
        [CardAnswer("4.2M", CARD, True), CardAnswer("4.2M", "", None, failed=True)],
        drop_bar=0.05,
    )

    assert block["candidate"]["compliance"] == 0.5
    assert block["candidate"]["failed"] == 1
    assert block["correctness_kept"] is None
