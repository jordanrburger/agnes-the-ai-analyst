from __future__ import annotations

import hashlib

import pytest

from src.brain_pages import audience as audience_module
from src.brain_pages.audience import (
    COMPANY,
    Audience,
    audience_tag,
    brain_from_key,
    brains_of,
    item_in_brain,
    proposal_in_brain,
)
from src.corporate_memory.sharing import DomainSharing
from src.sharepoint_access.dependencies import KNOWN_EMPTY, UNKNOWN, FileSet

FINANCE = "grp-finance"
SALES = "grp-sales"
EVERYONE_GROUP = "grp-everyone"
NAMES = {FINANCE: "Finance", SALES: "Sales"}


def _grant(domain: str, group: str | None = None) -> dict:
    if group is None:
        return {"resource_type": "memory_domain", "resource_id": domain, "scope": "everyone"}
    return {"resource_type": "memory_domain", "resource_id": domain, "scope": "group", "group_id": group}


def _item(scope: str = "all", domains: list[str] | None = None) -> dict:
    return {"id": "m1", "revision": 3, "scope": scope, "domain_ids": domains or []}


def _keys(item: dict, sharing: DomainSharing) -> list[str]:
    return [b.key for b in brains_of(item, sharing)]


@pytest.fixture(autouse=True)
def sharepoint_off(monkeypatch):
    monkeypatch.setattr(audience_module, "sp_enforced_now", lambda: False)


def test_everyone_item_goes_to_company():
    sharing = DomainSharing([_grant("d1"), _grant("d2", FINANCE)], NAMES)
    assert brains_of(_item(domains=["d1"]), sharing) == [COMPANY]
    assert brains_of(_item(domains=["d1", "d2"]), sharing) == [COMPANY]
    assert brains_of(_item(), sharing) == [COMPANY]
    assert COMPANY == Audience("everyone", True, (), None)


def test_two_domain_item_lands_in_both_brains():
    sharing = DomainSharing([_grant("d1", FINANCE), _grant("d2", SALES)], NAMES)
    found = brains_of(_item(domains=["d2", "d1"]), sharing)
    assert [b.key for b in found] == ["domain:d1", "domain:d2"]
    assert [(b.domain_id, b.group_ids, b.everyone) for b in found] == [
        ("d1", (FINANCE,), False),
        ("d2", (SALES,), False),
    ]


def test_group_scoped_item_only_in_single_group_domain():
    sharing = DomainSharing(
        [_grant("d1", FINANCE), _grant("d2", FINANCE), _grant("d2", SALES), _grant("d3", SALES)], NAMES
    )
    assert _keys(_item(scope=f"group:{FINANCE}", domains=["d1", "d2"]), sharing) == ["domain:d1"]
    assert _keys(_item(scope=f"group:{FINANCE}", domains=["d2"]), sharing) == []
    assert _keys(_item(scope=f"group:{FINANCE}", domains=["d3"]), sharing) == []
    assert _keys(_item(scope=f"group:{FINANCE}"), sharing) == []


def test_domain_without_grants_is_no_brain():
    sharing = DomainSharing([_grant("d2", FINANCE)], NAMES)
    assert _keys(_item(domains=["d1"]), sharing) == []
    assert _keys(_item(domains=["d1", "d2"]), sharing) == ["domain:d2"]
    assert _keys(_item(scope="private"), sharing) == []


def test_everyone_group_grant_is_a_domain_brain(monkeypatch):
    class Grants:
        def list_all(self, resource_type):
            return [_grant("d1", EVERYONE_GROUP), _grant("d1", FINANCE)]

    class Groups:
        def list_all(self):
            return []

    monkeypatch.setattr("src.repositories.resource_grants_repo", lambda: Grants())
    monkeypatch.setattr("src.repositories.user_groups_repo", lambda: Groups())
    monkeypatch.setattr("src.grant_scopes.carrier_group_id", lambda: EVERYONE_GROUP)
    found = brains_of(_item(domains=["d1"]), DomainSharing.load())
    assert [(b.key, b.group_ids) for b in found] == [("domain:d1", tuple(sorted((EVERYONE_GROUP, FINANCE))))]


def test_brain_from_key():
    assert brain_from_key("everyone") == COMPANY
    assert brain_from_key("domain:d1") == Audience("domain:d1", False, (), "d1")
    assert brain_from_key(f"groups:{FINANCE}") is None
    assert brain_from_key("domain:") is None


def test_missing_revision_off_pages_when_sharepoint_enforced(monkeypatch):
    monkeypatch.setattr(audience_module, "sp_enforced_now", lambda: True)
    item = {"id": "m1", "scope": "all", "domain_ids": []}
    unchecked: set[str] = set()
    assert brains_of(item, DomainSharing([], NAMES), unchecked=unchecked) == []
    assert unchecked == {"m1"}


@pytest.mark.parametrize("file_set", [FileSet(frozenset({("f1", "abc")})), UNKNOWN])
def test_sharepoint_gated_off_pages(monkeypatch, file_set):
    monkeypatch.setattr(audience_module, "sp_enforced_now", lambda: True)
    monkeypatch.setattr(audience_module, "file_sets", lambda kind, ids: {i: file_set for i in ids})
    assert brains_of(_item(), DomainSharing([], NAMES)) == []


def test_sharepoint_known_empty_keeps_brains(monkeypatch):
    monkeypatch.setattr(audience_module, "sp_enforced_now", lambda: True)
    monkeypatch.setattr(audience_module, "file_sets", lambda kind, ids: {i: KNOWN_EMPTY for i in ids})
    assert brains_of(_item(), DomainSharing([], NAMES)) == [COMPANY]


def test_sharepoint_lookup_error_off_pages(monkeypatch):
    def boom(kind, ids):
        raise RuntimeError("down")

    monkeypatch.setattr(audience_module, "sp_enforced_now", lambda: True)
    monkeypatch.setattr(audience_module, "file_sets", boom)
    unchecked: set[str] = set()
    assert brains_of(_item(), DomainSharing([], NAMES), unchecked=unchecked) == []
    assert unchecked == {"m1"}


def test_sharepoint_off_does_not_query(monkeypatch):
    def boom(kind, ids):
        raise AssertionError("queried")

    monkeypatch.setattr(audience_module, "file_sets", boom)
    assert brains_of(_item(), DomainSharing([], NAMES)) == [COMPANY]


def test_audience_tag():
    assert audience_tag(COMPANY) == "everyone"
    brain = brain_from_key("domain:d1")
    assert brain is not None
    assert audience_tag(brain) == hashlib.sha256(b"domain:d1").hexdigest()[:10]


def test_item_in_brain():
    sharing = DomainSharing([_grant("d1"), _grant("d2", FINANCE), _grant("d3", SALES)], NAMES)
    d2, d3 = brain_from_key("domain:d2"), brain_from_key("domain:d3")
    assert d2 is not None and d3 is not None
    assert item_in_brain(_item(domains=["d1"]), COMPANY, sharing)
    assert not item_in_brain(_item(domains=["d1"]), d2, sharing)
    assert item_in_brain(_item(domains=["d2", "d3"]), d2, sharing)
    assert item_in_brain(_item(domains=["d2", "d3"]), d3, sharing)
    assert not item_in_brain(_item(domains=["d2"]), COMPANY, sharing)
    assert not item_in_brain(_item(scope="private"), COMPANY, sharing)


def test_proposal_in_brain_reads_payload_and_sharepoint(monkeypatch):
    sharing = DomainSharing([_grant("d2", FINANCE)], NAMES)
    d2 = brain_from_key("domain:d2")
    assert d2 is not None
    proposal = {"id": "p1", "payload": {"scope": "all", "domain_ids": ["d2"]}}
    assert proposal_in_brain(proposal, d2, sharing)
    assert not proposal_in_brain(proposal, COMPANY, sharing)
    monkeypatch.setattr(audience_module, "sp_enforced_now", lambda: True)
    monkeypatch.setattr("src.corporate_memory.proposal_dependencies.proposal_files", lambda p: UNKNOWN)
    assert not proposal_in_brain(proposal, d2, sharing)
    monkeypatch.setattr("src.corporate_memory.proposal_dependencies.proposal_files", lambda p: KNOWN_EMPTY)
    assert proposal_in_brain(proposal, d2, sharing)


def test_autopilot_puts_every_company_item_in_company_only(monkeypatch):
    monkeypatch.setattr(audience_module, "autopilot", lambda: True)
    sharing = DomainSharing([_grant("d1", FINANCE)], NAMES)
    assert brains_of(_item(domains=["d1"]), sharing) == [COMPANY]
    assert brains_of(_item(scope="group:" + FINANCE, domains=["d1"]), sharing) == []
    assert brains_of({**_item(), "private_source_at": "2026-11-01"}, sharing) == []
