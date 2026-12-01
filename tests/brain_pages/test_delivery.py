from src.brain_pages.delivery import Page, best_page, build_index, find_page
from src.corporate_memory import delivery
from src.corporate_memory.scope import MemoryReader
from src.memory_rules import BRAIN_PAGES_FILENAME, WRITER_SANDBOX, render_rule_files


def _page(artifact_id: str, title: str, short: str, body: str = "") -> Page:
    return Page(
        artifact_id=artifact_id,
        title=title,
        url=f"https://reader.example/p/{artifact_id}",
        version=1,
        in_short=(short,),
        sentences=((0, body),) if body else (),
        items={f"mi_{artifact_id}": 3},
        in_short_items=(f"mi_{artifact_id}",),
    )


PAGES = [
    _page("art_fin", "Finance", "ARR excludes one-off implementation fees.", "ARR is annual recurring revenue."),
    _page("art_sales", "Sales pipeline", "Deals are staged in the CRM.", "A lead becomes a deal after a demo."),
    _page("art_hr", "People", "Holidays are booked in the HR tool.", "Each person has 25 days."),
]


def test_index_fits_the_budget_and_drops_summaries_before_pages():
    full = build_index(PAGES, None)
    assert full is not None and full.unlisted == 0 and len(full.summarised) == 3
    assert "ARR excludes one-off implementation fees." in full.text
    assert sorted(full.refs()) == [("mi_art_fin", 3), ("mi_art_hr", 3), ("mi_art_sales", 3)]
    tight = build_index(PAGES, full.tokens - 20)
    assert tight is not None and tight.tokens <= full.tokens - 20
    assert len(tight.pages) == 3 and len(tight.summarised) < 3
    assert build_index([], 1000) is None


def test_pages_are_found_by_id_title_and_question():
    assert find_page(PAGES, "art_sales").title == "Sales pipeline"
    assert find_page(PAGES, "finance").artifact_id == "art_fin"
    assert find_page(PAGES, "nothing like it") is None
    assert best_page(PAGES, "Does ARR include implementation fees?").artifact_id == "art_fin"


def test_rule_files_carry_the_index_and_the_disputed_note():
    disputed = {
        "id": "mi_1",
        "revision": 2,
        "title": "ARR",
        "content": "ARR excludes one-off implementation fees.",
        "disputed": True,
        "disputed_notes": ["Disputed: Jana says ARR includes fees on multi-year deals. Being decided."],
    }
    files = render_rule_files([], [disputed], writer=WRITER_SANDBOX, pages={"text": "# Brain pages\n"})
    assert files[BRAIN_PAGES_FILENAME] == "# Brain pages\n"
    assert "> Disputed: Jana says ARR includes fees on multi-year deals. Being decided." in files["km_approved.md"]


def test_autopilot_lifts_the_domain_filter_for_company_items_only(monkeypatch):
    audience = delivery.DeliveryAudience(reader=MemoryReader.member(()), domain_ids=frozenset())
    company = {"id": "mi_1", "status": "active", "scope": "all", "domain_ids": ["dom_x"]}
    group = {"id": "mi_2", "status": "active", "scope": "group:g1", "domain_ids": ["dom_x"]}
    monkeypatch.setattr(delivery, "autopilot_on", lambda: False)
    assert not delivery.admits(audience, company)
    monkeypatch.setattr(delivery, "autopilot_on", lambda: True)
    assert delivery.admits(audience, company)
    assert not delivery.admits(audience, group)
    restricted = delivery.DeliveryAudience(reader=MemoryReader.member(()), domain_ids=frozenset(), restricted=True)
    assert not delivery.admits(restricted, company)


def test_autopilot_bundle_also_pushes_facts_no_page_holds_yet(monkeypatch):
    import src.brain_pages.delivery as pages

    monkeypatch.setattr(pages, "page_index", lambda subject, budget: build_index(PAGES, budget))
    monkeypatch.setattr(delivery, "pages_budget", lambda: 10_000)
    on_page = {"id": "mi_art_fin", "revision": 3, "title": "ARR", "content": "ARR excludes fees."}
    revised = {"id": "mi_art_hr", "revision": 4, "title": "Holidays", "content": "Each person has 26 days."}
    new = {"id": "mi_new", "revision": 1, "title": "Returns", "content": "Bikes can be returned within 30 days."}
    bundle = delivery.autopilot_bundle(object(), [on_page, revised, new], budget_tokens=None)
    assert bundle is not None and bundle["pages"]["pages"]
    assert [item["id"] for item in bundle["approved"]] == ["mi_art_hr", "mi_new"]


def test_a_reader_does_not_get_what_they_dismissed_through_a_page():
    from src.brain_pages.delivery import _page_from

    record = {
        "order": ["s1", "s2"],
        "sentences": {
            "s1": {"section": -1, "text": "Kept line.", "item_ids": ["mi_a"]},
            "s2": {"section": -1, "text": "Dismissed line.", "item_ids": ["mi_b"]},
        },
        "items": {"mi_a": 1, "mi_b": 2},
    }
    artifact = {"id": "art_x", "title": "X", "head_version": 1}
    page = _page_from(artifact, {}, record, None, frozenset({"mi_b"}))
    assert page.in_short == ("Kept line.",) and page.refs() == [("mi_a", 1)]
    assert not _page_from(artifact, {}, record, None, frozenset({"mi_a", "mi_b"})).items


def test_a_page_left_out_of_the_index_still_delivers_its_facts():
    items = [{"id": f"mi_{p.artifact_id}", "revision": 3, "title": p.title, "content": p.summary()} for p in PAGES]
    full = build_index(PAGES, None)
    partial = next(
        index
        for budget in range(full.tokens, 0, -1)
        if (index := build_index(PAGES, budget)) is not None and index.pages and index.unlisted
    )
    listed = {f"mi_{page.artifact_id}" for page in partial.pages}
    pushed = {item["id"] for item in delivery.unpaged_facts(partial, items, None)}
    assert listed and pushed and pushed == {item["id"] for item in items} - listed
    assert not delivery.unpaged_facts(full, items, None)


def test_an_answer_cites_a_page_it_linked_a_fact_it_cited_or_a_page_it_opened_and_named():
    import json

    from app.chat.brain_sources import cited_pages, might_cite, opened_pages

    def read(tool: str, args: dict, result: object, state: str = "output-available") -> dict:
        return {"type": "tool", "tool": tool, "args": args, "result": result, "state": state}

    opened = opened_pages(
        [
            read(
                "mcp__agnes__brain_page", {"ref": "People"}, json.dumps({"page": {"id": "art_hr", "title": "People"}})
            ),
            read(
                "Bash",
                {"command": "agnes memory page 'Sales pipeline'"},
                "https://reader.example/p/art_sales\n# Sales pipeline\n",
            ),
            read("mcp__agnes__brain_page", {"ref": "Finance"}, "boom", state="output-error"),
            read(
                "mcp__elsewhere__brain_page",
                {"ref": "Finance"},
                json.dumps({"page": {"id": "art_fin", "title": "Finance"}}),
            ),
        ]
    )
    assert [(o.key, o.title) for o in opened] == [("art_hr", "People"), ("art_sales", "Sales pipeline")]
    answer = "Deals move after a demo (https://reader.example/p/art_sales). People get 25 days. Finance agrees."
    assert [p.title for p, _ in cited_pages(PAGES, answer, opened, [])] == ["Sales pipeline", "People"]
    assert [p.title for p, _ in cited_pages(PAGES, answer, [], [])] == ["Sales pipeline"]
    cited = cited_pages(PAGES, answer, opened, ["mi_art_fin"])
    assert [(p.title, items) for p, items in cited][-1] == ("Finance", ["mi_art_fin"])
    assert not might_cite({"claims": []}, "391", opened)
