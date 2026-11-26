from app.chat.ask_agent_router import pick_by_overlap

CANDIDATES = [
    {
        "slug": "cfo-close",
        "name": "CFO close",
        "description": "Month-end close readiness, balance checks and data trust",
    },
    {"slug": "cfo-reporting", "name": "CFO reporting", "description": "KPIs, margin, variances and board commentary"},
]


def test_overlap_prefers_the_agent_whose_description_matches():
    assert pick_by_overlap("Which entity has the weakest margin?", CANDIDATES)["slug"] == "cfo-reporting"
    assert pick_by_overlap("Are the balance checks ready for the close?", CANDIDATES)["slug"] == "cfo-close"


def test_overlap_falls_back_to_the_first_agent():
    assert pick_by_overlap("hello", CANDIDATES)["slug"] == "cfo-close"
