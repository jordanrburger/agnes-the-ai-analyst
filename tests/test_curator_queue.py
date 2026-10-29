from src.corporate_memory.curator_queue import DomainTally, ready_count, review_url, tally_by_domain


def _proposal(status: str, *domains: str, admin_only: bool = False) -> dict:
    return {"status": status, "payload": {"domain_ids": list(domains), "admin_only": admin_only}}


def test_tally_counts_only_what_the_curator_may_decide():
    proposals = [
        _proposal("verified", "fin"),
        _proposal("evaluating", "fin"),
        _proposal("verified", "fin", "sales"),
        _proposal("verified", "fin", admin_only=True),
        _proposal("verified"),
    ]
    assert tally_by_domain(proposals, frozenset({"fin"})) == {"fin": DomainTally(ready=1, waiting=2)}
    assert tally_by_domain(proposals, frozenset({"fin", "sales"})) == {
        "fin": DomainTally(ready=2, waiting=3),
        "sales": DomainTally(ready=1, waiting=1),
    }
    assert ready_count(proposals, frozenset({"fin", "sales"})) == 2


def test_review_url_filters_review_by_domain_name():
    assert review_url("Finance") == "/admin/improvement?f=%7B%22domain%22%3A%5B%22Finance%22%5D%7D"
