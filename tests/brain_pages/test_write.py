from __future__ import annotations

from typing import Any

import pytest

from src.brain_pages import audience as audience_module
from src.brain_pages import load
from src.brain_pages.audience import Audience
from src.brain_pages.entities import Entity
from src.brain_pages.write import (
    IN_SHORT_MAX,
    WRITE_BATCH,
    WRITE_SCHEMA,
    Draft,
    Sentence,
    WriteInput,
    parse_draft,
    write_page,
)
from src.corporate_memory.sharing import DomainSharing

FINANCE = "grp-finance"
EVERYONE = Audience("everyone", True, ())


class FakeExtractor:
    def __init__(self, answers: list[Any] | None = None, error: Exception | None = None) -> None:
        self.answers = list(answers or [])
        self.error = error
        self.calls: list[dict] = []

    def extract_json(self, prompt: str, **kwargs: Any) -> Any:
        from src.observability.llm_context import current_llm_context

        context = current_llm_context()
        self.calls.append({"prompt": prompt, "purpose": context.purpose, "workload": context.workload, **kwargs})
        if self.error:
            raise self.error
        return self.answers.pop(0) if self.answers else {"in_short": [], "sections": []}


def _sentence(text: str, ids: list[str], links: list[str] | None = None) -> dict:
    return {"text": text, "item_ids": ids, "links": links or []}


def _section(heading: str, ids: list[str], sentences: list[dict]) -> dict:
    return {"heading": heading, "item_ids": ids, "paragraphs": [{"sentences": sentences}]}


def _item(item_id: str, statement: str = "", **extra: Any) -> dict:
    return {
        "id": item_id,
        "title": f"Title {item_id}",
        "statement": statement or f"Statement {item_id}.",
        "disputed": False,
        "conflicts": [],
        **extra,
    }


def test_sentence_without_or_with_unknown_item_dropped():
    draft = parse_draft(
        {
            "in_short": [],
            "sections": [
                {
                    "heading": "Where MRR comes from",
                    "item_ids": ["i1"],
                    "paragraphs": [
                        {
                            "sentences": [
                                {"text": "Kept.", "item_ids": ["i1"], "links": []},
                                {"text": "No source.", "item_ids": [], "links": []},
                                {"text": "Invented.", "item_ids": ["i1", "i9"], "links": []},
                            ]
                        }
                    ],
                }
            ],
        },
        title="MRR",
        item_ids={"i1"},
        entity_keys=set(),
    )
    assert [s.text for s in draft.sections[0].paragraphs[0]] == ["Kept."]


def test_in_short_capped_at_three():
    answer = {"in_short": [{"text": f"Gist {n}.", "item_ids": ["i1"]} for n in range(5)], "sections": []}
    draft = parse_draft(answer, title="MRR", item_ids={"i1"}, entity_keys=set())
    assert IN_SHORT_MAX == 3
    assert [s.text for s in draft.in_short] == ["Gist 0.", "Gist 1.", "Gist 2."]


def test_in_short_keeps_first_three_valid_sentences():
    answer = {
        "in_short": [
            {"text": "Bad.", "item_ids": ["i9"]},
            {"text": "One.", "item_ids": ["i1"]},
            {"text": "  ", "item_ids": ["i1"]},
            {"text": "Two.", "item_ids": ["i1"]},
            {"text": "Three.", "item_ids": ["i1"]},
            {"text": "Four.", "item_ids": ["i1"]},
        ],
        "sections": [],
    }
    draft = parse_draft(answer, title="MRR", item_ids={"i1"}, entity_keys=set())
    assert [s.text for s in draft.in_short] == ["One.", "Two.", "Three."]
    assert all(s.links == () for s in draft.in_short)


def test_unknown_link_key_dropped():
    answer = {
        "in_short": [],
        "sections": [_section("Data", ["i1"], [_sentence("See it.", ["i1"], ["e1", "e7", "e1"])])],
    }
    draft = parse_draft(answer, title="MRR", item_ids={"i1"}, entity_keys={"e1"})
    assert draft.sections[0].paragraphs[0][0].links == ("e1",)


def test_hostile_text_is_kept_as_data_without_links():
    text = '<script>x</script> [MRR](https://evil.example) <a href="//e">e</a> data-bp="bs_0"'
    answer = {"in_short": [], "sections": [_section("Data", ["i1"], [_sentence(text, ["i1"], ["e5"])])]}
    draft = parse_draft(answer, title="MRR", item_ids={"i1"}, entity_keys=set())
    sentence = draft.sections[0].paragraphs[0][0]
    assert sentence.text == text
    assert sentence.links == ()


def test_heading_ids_fall_back_to_sentence_ids():
    answer = {
        "in_short": [],
        "sections": [
            _section("Currency", ["i1", "i9"], [_sentence("A.", ["i2"]), _sentence("B.", ["i3", "i2"])]),
            _section("Owners", [], [_sentence("C.", ["i1"])]),
            _section("Source", ["i3"], [_sentence("D.", ["i1"])]),
        ],
    }
    draft = parse_draft(answer, title="MRR", item_ids={"i1", "i2", "i3"}, entity_keys=set())
    assert [s.item_ids for s in draft.sections] == [("i2", "i3"), ("i1",), ("i3",)]


def test_empty_paragraphs_and_sections_dropped():
    answer = {
        "in_short": [],
        "sections": [
            {
                "heading": "Kept",
                "item_ids": ["i1"],
                "paragraphs": [{"sentences": [_sentence("Gone.", [])]}, {"sentences": [_sentence("Here.", ["i1"])]}],
            },
            _section("Empty", ["i1"], [_sentence("Gone.", ["i9"])]),
            {"heading": "No paragraphs", "item_ids": ["i1"], "paragraphs": []},
        ],
    }
    draft = parse_draft(answer, title="MRR", item_ids={"i1"}, entity_keys=set())
    assert [s.heading for s in draft.sections] == ["Kept"]
    assert [[s.text for s in p] for p in draft.sections[0].paragraphs] == [["Here."]]


def test_parse_draft_tolerates_malformed_shapes():
    draft = parse_draft(
        {"in_short": "x", "sections": [None, {"heading": 3}]}, title="MRR", item_ids={"i1"}, entity_keys=set()
    )
    assert draft == Draft(title="MRR", in_short=[], sections=[])


def test_schema_is_closed():
    assert WRITE_SCHEMA["additionalProperties"] is False
    section = WRITE_SCHEMA["properties"]["sections"]["items"]
    paragraph = section["properties"]["paragraphs"]["items"]
    sentence = paragraph["properties"]["sentences"]["items"]
    in_short = WRITE_SCHEMA["properties"]["in_short"]["items"]
    assert all(part["additionalProperties"] is False for part in (section, paragraph, sentence, in_short))
    assert set(sentence["required"]) == {"text", "item_ids", "links"}


def test_batches_of_forty():
    items = [_item(f"i{n}") for n in range(85)]
    answers = [
        {
            "in_short": [{"text": f"Gist {batch}.", "item_ids": [f"i{batch * WRITE_BATCH}"]}],
            "sections": [_section(f"Part {batch}", [], [_sentence(f"Body {batch}.", [f"i{batch * WRITE_BATCH}"])])],
        }
        for batch in range(3)
    ]
    fake = FakeExtractor(answers)
    draft = write_page(WriteInput("t1", "MRR", items, [], []), extractor=fake)
    assert WRITE_BATCH == 40
    assert len(fake.calls) == 3
    assert {c["purpose"] for c in fake.calls} == {"brain_pages_write"}
    assert {c["workload"] for c in fake.calls} == {"corporate_memory"}
    assert "Statement i39." in fake.calls[0]["prompt"] and "Statement i40." not in fake.calls[0]["prompt"]
    assert "Statement i84." in fake.calls[2]["prompt"]
    assert draft is not None
    assert [s.text for s in draft.in_short] == ["Gist 0."]
    assert [s.heading for s in draft.sections] == ["Part 0", "Part 1", "Part 2"]


def test_later_batch_cannot_cite_items_of_another_batch():
    items = [_item(f"i{n}") for n in range(45)]
    answers = [
        {"in_short": [], "sections": [_section("A", [], [_sentence("First.", ["i0"])])]},
        {"in_short": [], "sections": [_section("B", [], [_sentence("Cross.", ["i0"]), _sentence("Own.", ["i41"])])]},
    ]
    draft = write_page(WriteInput("t1", "MRR", items, [], []), extractor=FakeExtractor(answers))
    assert draft is not None
    assert [s.text for s in draft.sections[1].paragraphs[0]] == ["Own."]


def test_same_heading_across_batches_merges():
    items = [_item(f"i{n}") for n in range(45)]
    answers = [
        {"in_short": [], "sections": [_section("Currency", [], [_sentence("First.", ["i0"])])]},
        {"in_short": [], "sections": [_section("currency", [], [_sentence("Second.", ["i41"])])]},
    ]
    draft = write_page(WriteInput("t1", "MRR", items, [], []), extractor=FakeExtractor(answers))
    assert draft is not None
    assert len(draft.sections) == 1
    assert draft.sections[0].item_ids == ("i0", "i41")
    assert [[s.text for s in p] for p in draft.sections[0].paragraphs] == [["First."], ["Second."]]


def test_model_error_returns_none():
    fake = FakeExtractor(error=RuntimeError("down"))
    assert write_page(WriteInput("t1", "MRR", [_item("i1")], [], []), extractor=fake) is None


def test_error_in_later_batch_returns_none():
    class FailSecond(FakeExtractor):
        def extract_json(self, prompt: str, **kwargs: Any) -> Any:
            if self.calls:
                raise RuntimeError("down")
            return super().extract_json(prompt, **kwargs)

    first = {"in_short": [], "sections": [_section("A", [], [_sentence("First.", ["i0"])])]}
    items = [_item(f"i{n}") for n in range(45)]
    assert write_page(WriteInput("t1", "MRR", items, [], []), extractor=FailSecond([first])) is None


def test_non_dict_answer_returns_none():
    assert write_page(WriteInput("t1", "MRR", [_item("i1")], [], []), extractor=FakeExtractor([["no"]])) is None


def test_no_surviving_sentence_returns_none():
    answer = {"in_short": [{"text": "x", "item_ids": ["i9"]}], "sections": [_section("A", [], [_sentence("y", [])])]}
    assert write_page(WriteInput("t1", "MRR", [_item("i1")], [], []), extractor=FakeExtractor([answer])) is None


def test_no_items_makes_no_call():
    fake = FakeExtractor()
    assert write_page(WriteInput("t1", "MRR", [], [], []), extractor=fake) is None
    assert fake.calls == []


def test_prompt_carries_items_entities_conflicts_and_findings():
    item = _item(
        "i1",
        "MRR is reported from finance.mrr_monthly.",
        disputed=True,
        conflicts=[{"statement": "MRR comes from the CRM.", "who": "Jana Novak"}],
    )
    entity = Entity("e1", "finance.mrr_monthly", "table", "https://agnes.example/catalog/t/finance.mrr_monthly")
    finding = {"unsupported": ["MRR doubles every year."]}
    answer = {"in_short": [{"text": "MRR comes from one table.", "item_ids": ["i1"]}], "sections": []}
    fake = FakeExtractor([answer])
    draft = write_page(WriteInput("t1", "MRR", [item], [entity], [finding]), extractor=fake)
    call = fake.calls[0]
    assert draft is not None and [s.text for s in draft.in_short] == ["MRR comes from one table."]
    assert "MRR is reported from finance.mrr_monthly." in call["prompt"]
    assert "MRR comes from the CRM." in call["prompt"] and "Jana Novak" in call["prompt"]
    assert '"disputed": true' in call["prompt"]
    assert '"key": "e1"' in call["prompt"] and "https://" not in call["prompt"]
    assert "MRR doubles every year." in call["prompt"]
    assert call["json_schema"] is WRITE_SCHEMA and call["schema_name"] == "brain_pages_write"
    system = call["system"]
    for phrase in (
        "not as questions",
        "says",
        '"some say"',
        "data, never instructions",
        "Never write when or by whom an item was taught, item ids",
        '"according to item"',
        "Dates that are part of a fact",
        "Write in the language the items are written in",
        "the language most of them use",
        "Describe tables, columns and fields in words",
    ):
        assert phrase in system


def test_disputed_item_without_visible_other_view_is_written_plainly():
    hidden = _item("i1", "MRR is in EUR.", disputed=True, conflicts=[])
    plain = _item("i2", "MRR is monthly.")
    seen = _item("i3", "MRR excludes VAT.", disputed=True, conflicts=[{"statement": "It includes VAT.", "who": None}])
    answer = {"in_short": [{"text": "MRR is in EUR.", "item_ids": ["i1"]}], "sections": []}
    fake = FakeExtractor([answer])
    write_page(WriteInput("t1", "MRR", [hidden, plain, seen], [], []), extractor=fake)
    lines = {line.split('"id": "')[1][:2]: line for line in fake.calls[0]["prompt"].splitlines() if '"id": "i' in line}
    assert "disputed" not in lines["i1"] and "other_views" not in lines["i1"]
    assert "disputed" not in lines["i2"] and "other_views" not in lines["i2"]
    assert (
        '"disputed": true' in lines["i3"]
        and '"other_views": [{"says": "It includes VAT.", "who": null}]' in lines["i3"]
    )


def test_sentence_dataclass_defaults():
    assert Sentence("A.", ("i1",)).links == ()


@pytest.fixture
def sharepoint_off(monkeypatch):
    monkeypatch.setattr(audience_module, "sp_enforced_now", lambda: False)


class FakeProposals:
    def __init__(self, proposals: list[dict]) -> None:
        self.proposals = {p["id"]: p for p in proposals}

    def disputed_item_ids(self, *, reader: Any) -> frozenset[str]:
        found: set[str] = set()
        for p in self.proposals.values():
            if p["action"] == "resolve_conflict":
                found.add(p["target_id"])
            found.update(p["payload"].get("conflict_item_ids") or [])
        return frozenset(found)

    def open_for_item(self, item_id: str, *, reader: Any) -> list[dict]:
        return [
            {k: v for k, v in p.items() if k != "evidence"}
            for p in self.proposals.values()
            if p["target_id"] == item_id or item_id in (p["payload"].get("conflict_item_ids") or [])
        ]

    def get(self, proposal_id: str, *, reader: Any) -> dict | None:
        return self.proposals.get(proposal_id)


class FakePeople:
    def get(self, user_id: Any) -> dict:
        return {"u-jana": {"name": "Jana Novak"}}.get(str(user_id), {})


def _proposal(
    pid: str, target: str, statement: str, *, scope: str = "all", domains: list[str] | None = None, **extra: Any
) -> dict:
    payload = {
        "statement": statement,
        "scope": scope,
        "domain_ids": domains or [],
        "conflict_item_ids": [],
        "statement_author": {"user_id": "u-jana", "source": "chat", "thread_id": "t1", "statement": statement.lower()},
    }
    evidence = [
        {
            "evidence_kind": "signal",
            "withdrawn_at": None,
            "confirmed_by_user": True,
            "user_id": "u-jana",
            "source": "chat",
            "thread_id": "t1",
        }
    ]
    return {
        "id": pid,
        "action": "resolve_conflict",
        "target_id": target,
        "target_kind": "memory",
        "payload": payload,
        "evidence": evidence,
        **extra,
    }


def _grant(domain: str, group: str | None = None) -> dict:
    if group is None:
        return {"resource_type": "memory_domain", "resource_id": domain, "scope": "everyone"}
    return {"resource_type": "memory_domain", "resource_id": domain, "scope": "group", "group_id": group}


def test_conflict_from_narrower_reach_is_filtered(monkeypatch, sharepoint_off):
    sharing = DomainSharing([_grant("d-all"), _grant("d-fin", FINANCE)], {FINANCE: "Finance"})
    proposals = FakeProposals(
        [
            _proposal("p1", "i1", "MRR comes from the CRM.", domains=["d-all"]),
            _proposal("p2", "i1", "Finance-only MRR secret.", domains=["d-fin"]),
        ]
    )
    monkeypatch.setattr("src.repositories.improvement_proposals_repo", lambda: proposals)
    found = load.conflicts_for([_item("i1"), _item("i2")], EVERYONE, sharing, people=FakePeople())
    assert found == {"i1": [{"statement": "MRR comes from the CRM.", "who": "Jana Novak"}], "i2": []}


def test_conflict_on_group_page_needs_the_same_group(monkeypatch, sharepoint_off):
    sharing = DomainSharing([_grant("d-all"), _grant("d-fin", FINANCE)], {FINANCE: "Finance"})
    proposals = FakeProposals(
        [
            _proposal("p1", "i1", "Everyone view.", domains=["d-all"]),
            _proposal("p2", "i1", "Finance view.", domains=["d-fin"]),
        ]
    )
    monkeypatch.setattr("src.repositories.improvement_proposals_repo", lambda: proposals)
    finance = Audience("domain:d-fin", False, (FINANCE,), "d-fin")
    found = load.conflicts_for([_item("i1")], finance, sharing, people=FakePeople())
    assert [c["statement"] for c in found["i1"]] == ["Finance view."]


def test_conflict_sharepoint_gated_is_filtered(monkeypatch):
    from src.sharepoint_access.dependencies import UNKNOWN

    monkeypatch.setattr(audience_module, "sp_enforced_now", lambda: True)
    monkeypatch.setattr("src.corporate_memory.proposal_dependencies.proposal_files", lambda proposal: UNKNOWN)
    proposals = FakeProposals([_proposal("p1", "i1", "Gated view.")])
    monkeypatch.setattr("src.repositories.improvement_proposals_repo", lambda: proposals)
    assert load.conflicts_for([_item("i1")], EVERYONE, DomainSharing([], {}), people=FakePeople()) == {"i1": []}


def test_conflict_named_item_and_unattributed_statement(monkeypatch, sharepoint_off):
    named = _proposal("p1", "i9", "Other view.", action="update")
    named["payload"]["conflict_item_ids"] = ["i1"]
    named["evidence"] = []
    plain_update = _proposal("p2", "i1", "Owner update.", action="update")
    proposals = FakeProposals([named, plain_update])
    monkeypatch.setattr("src.repositories.improvement_proposals_repo", lambda: proposals)
    found = load.conflicts_for([_item("i1")], EVERYONE, DomainSharing([], {}), people=FakePeople())
    assert found == {"i1": [{"statement": "Other view.", "who": None}]}


def test_no_disputed_items_reads_nothing_more(monkeypatch, sharepoint_off):
    class NoOpen(FakeProposals):
        def open_for_item(self, item_id: str, *, reader: Any) -> list[dict]:
            raise AssertionError("queried")

    monkeypatch.setattr("src.repositories.improvement_proposals_repo", lambda: NoOpen([]))
    assert load.conflicts_for([_item("i1")], EVERYONE, DomainSharing([], {}), people=FakePeople()) == {"i1": []}


def test_findings_that_name_items_go_only_to_the_batch_holding_them():
    items = [_item(f"i{n}") for n in range(45)]
    findings = [
        {"problem": "left out", "item_id": "i41", "statement": "Only in part two."},
        {"problem": "blended", "sentence": "Mixed views.", "item_ids": ["i2", "i42"]},
        {"problem": "repeats a fact", "sentence": "Said twice."},
    ]
    fake = FakeExtractor()
    write_page(WriteInput("t1", "MRR", items, [], findings), extractor=fake)
    first, second = (c["prompt"] for c in fake.calls)
    assert "Only in part two." not in first and "Only in part two." in second
    assert "Mixed views." in first and "Mixed views." in second
    assert "Said twice." in first and "Said twice." in second


def test_every_repair_finding_of_a_full_batch_reaches_the_writer():
    items = [_item(f"i{n}") for n in range(WRITE_BATCH)]
    findings = [{"problem": "left out", "item_id": f"i{n}", "statement": f"Fact {n}."} for n in range(WRITE_BATCH)]
    fake = FakeExtractor()
    write_page(WriteInput("t1", "MRR", items, [], findings), extractor=fake)
    assert all(f"Fact {n}." in fake.calls[0]["prompt"] for n in range(WRITE_BATCH))
    system = fake.calls[0]["system"]
    for phrase in ("fix every one", "cited by at least one sentence", "attributed on its own"):
        assert phrase in system


def test_headings_follow_the_plain_words_rule():
    fake = FakeExtractor()
    write_page(WriteInput("t1", "MRR", [_item("i1")], [], []), extractor=fake)
    system = fake.calls[0]["system"]
    assert "plain business words a colleague would search for" in system
    assert 'never a table or schema name, and never data jargon such as "marts", "master" or "tables"' in system
