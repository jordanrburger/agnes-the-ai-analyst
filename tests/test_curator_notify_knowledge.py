from app.services import curator_notify
from src.corporate_memory.curator_queue import DomainTally


def _tally(ready: int, waiting: int) -> DomainTally:
    return DomainTally(ready=ready, waiting=waiting)


def test_with_knowledge_the_review_item_opens_knowledge_memory():
    payload = curator_notify._payload("md_data", "Data", _tally(1, 2), in_knowledge=True)
    assert payload["url"] == "/knowledge/memory"
    assert payload["body"] == "2 proposals to review · 1 checked and ready"
    assert payload["title"] == "Data memory: 2 to review"


def test_one_waiting_proposal_is_named_in_the_inbox_item():
    payload = curator_notify._payload("md_data", "Data", _tally(0, 1), in_knowledge=True, only="Keep “Daily active means a calendar day”")
    assert payload["title"] == "Keep “Daily active means a calendar day”"
    assert payload["body"] == "Data memory · waiting for your review"


def test_the_named_proposal_is_one_the_curator_can_decide():
    proposals = [
        {"title": "Elsewhere", "payload": {"domain_ids": ["md_sales"]}},
        {"payload": {"title": "Retire the calendar-year fiscal note", "domain_ids": ["md_data"]}},
    ]
    assert curator_notify._only_title(proposals, frozenset({"md_data"}), "md_data") == "Retire the calendar-year fiscal note"


def test_without_knowledge_the_review_item_keeps_improvement():
    payload = curator_notify._payload("md_data", "Data", _tally(0, 1))
    assert payload["url"].startswith("/admin/improvement")
    assert payload["body"] == "1 waiting"


def test_a_new_curator_is_pointed_at_knowledge():
    payload = curator_notify._role_payload("md_data", "Data", "g1", in_knowledge=True)
    assert payload["url"] == "/knowledge/memory"
    assert "Brain → Company memory" in payload["body"]


def test_metric_owners_and_switch_off_stay_in_improvement(monkeypatch):
    monkeypatch.setattr("app.instance_config.get_knowledge_enabled", lambda: False)
    assert curator_notify._in_knowledge("u1") is False
