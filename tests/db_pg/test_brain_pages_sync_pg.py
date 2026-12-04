from __future__ import annotations

import html
import json
import re
import uuid
from collections import Counter

import pytest

from src.artifacts.errors import ArtifactError
from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg._memory_delivery_util import memory_world

pytestmark = pytest.mark.pg

REVENUE = "Revenue is booked monthly."
REFUNDS = "Refunds over 500 EUR need approval."
PAYROLL = "Payroll closes on the 25th."
SECRET = "Sales bonus pool is 2 percent."
MORE = {
    "revenue": ("Revenue is reported in EUR.", "Revenue excludes VAT."),
    "refunds": ("Refunds are paid within 14 days.", "Refunds go back to the original card."),
    "payroll": ("Payroll runs in the HR tool.", "Payroll changes need two approvals."),
}
INVENTED = "Revenue doubles every year."
TOPICS = {
    "revenue": ("finance", "Finance", "revenue", "Revenue"),
    "refunds": ("finance", "Finance", "refunds", "Refunds"),
    "payroll": ("finance", "Finance", "payroll", "Payroll"),
    "bonus": ("finance", "Finance", "bonus", "Bonus"),
    "pipeline": ("sales", "Sales", "pipeline", "Pipeline"),
    "falcon": ("finance", "Falcon finance", "falcon-acquisition", "Falcon acquisition"),
    "deals": "join",
}
ITEM_LINE = re.compile(r"^- item_id: (\S+) \| title: (.*)\n    statement: (.*)$", re.M)
STRUCTURE_LINE = re.compile(r"^- area: (\S+) \| topic: (\S+) \| title: (.*?) \|", re.M)


class FakeExtractor:
    def __init__(self, topics: dict | None = None) -> None:
        self.topics = {**TOPICS, **(topics or {})}
        self.assign_calls = 0
        self.write_calls = 0
        self.check_calls = 0
        self.restructures: list[dict] = []
        self.prompts: list[str] = []
        self.write_prompts: list[str] = []
        self.invent_on: set[str] = set()
        self.check_error = False
        self.reject_title = False
        self.bill = 0.0
        self.classify: dict | None = None
        self.classify_prompts: list[str] = []
        self.uncite: dict[str, int] = {}
        self.drop: dict[str, int] = {}
        self.writes: Counter[str] = Counter()
        self.checks: Counter[str] = Counter()
        self.off_subject: set[str] = set()

    def extract_json(self, prompt, *, max_tokens, json_schema, schema_name, system):
        if schema_name == "brain_pages_write":
            return self._write(prompt)
        if schema_name == "brain_pages_check":
            return self._check(prompt)
        if schema_name == "brain_pages_comment":
            return self._classify(prompt)
        if schema_name == "brain_pages_off_subject":
            return {"off_subject": [i for i in re.findall(r"^- id: (\S+) \|", prompt, re.M) if i in self.off_subject]}
        self.assign_calls += 1
        self.prompts.append(prompt)
        rows = []
        for item_id, title, statement in ITEM_LINE.findall(prompt):
            wanted = self.topics[title.strip().split()[0]]
            if wanted == "join":
                lines = STRUCTURE_LINE.findall(prompt)
                words = set(statement.lower().replace(".", "").split())
                area, topic, topic_title = next((x for x in lines if words & set(x[1].split("-"))), lines[0])
                area_title = area
            else:
                area, area_title, topic, topic_title = wanted
            rows.append(
                {
                    "item_id": item_id,
                    "area_slug": area,
                    "area_title": area_title,
                    "topic_slug": topic,
                    "topic_title": topic_title,
                }
            )
        restructures, self.restructures = self.restructures, []
        return {"assignments": rows, "restructures": restructures}

    def _write(self, prompt: str) -> dict:
        self.write_calls += 1
        self.write_prompts.append(prompt)
        if self.bill:
            _bill("brain_pages_write", self.bill)
            _bill("brain_pages_audit", self.bill)
        lines = prompt.splitlines()
        title = json.loads(lines[0].removeprefix("Page title: "))
        items = [json.loads(line) for line in lines[lines.index("Items:") + 1 : lines.index("Entities:")]]
        self.writes[title] += 1
        cited = items[:-1] if self.writes[title] <= self.uncite.get(title, 0) else items
        body = [{"text": i["statement"], "item_ids": [i["id"]], "links": []} for i in cited]
        paragraphs = [{"sentences": body}]
        if title in self.invent_on:
            paragraphs.append({"sentences": [{"text": INVENTED, "item_ids": [items[0]["id"]], "links": []}]})
        return {
            "in_short": [{"text": items[0]["statement"], "item_ids": [items[0]["id"]]}],
            "sections": [{"heading": "Overview", "item_ids": [i["id"] for i in items], "paragraphs": paragraphs}],
        }

    def _classify(self, prompt: str) -> dict:
        self.classify_prompts.append(prompt)
        if self.classify is not None:
            return self.classify
        if "Quoted passage: (none)" not in prompt:
            return {"kind": "correction", "item_ids": []}
        if "(none: the comment is on a list of pages)" in prompt:
            return {"kind": "structure", "item_ids": []}
        return {"kind": "new_knowledge", "item_ids": []}

    def _check(self, prompt: str) -> dict:
        self.check_calls += 1
        if self.check_error:
            raise RuntimeError("check down")
        lines = prompt.splitlines()
        claims = [json.loads(line) for line in lines[lines.index("Page claims:") + 1 :]]
        items = [json.loads(line) for line in lines[lines.index("Items:") + 1 : lines.index("Page claims:")]]
        title = claims[0]["text"]
        self.checks[title] += 1
        dropped = [items[-1]["id"]] if self.checks[title] <= self.drop.get(title, 0) else []
        return {
            "unsupported": [
                c["ref"] for c in claims if c["text"] == INVENTED or (self.reject_title and c["ref"] == "title")
            ],
            "dropped_item_ids": dropped,
            "blended": [],
        }


def _bill(purpose: str, cost: float, *, created_at: str = "now()") -> None:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO llm_calls (id, created_at, kind, provider, upstream, status, workload, purpose, cost_usd) "
                f"VALUES (:id, {created_at}, 'structured', 'anthropic', 'anthropic', 'ok', 'corporate_memory', :p, :c)"
            ),
            {"id": uuid.uuid4().hex, "p": purpose, "c": cost},
        )


def _switches(monkeypatch, **overrides):
    from app import switches

    real = switches.switch_value
    values = {
        "brain_pages": True,
        "artifact_knowledge_spaces": True,
        "artifact_viewer": True,
        "artifact_space_reader": True,
        **overrides,
    }
    monkeypatch.setattr(switches, "switch_value", lambda name: values[name] if name in values else real(name))


@pytest.fixture
def world(pg_engine_with_schema, monkeypatch, tmp_path):
    from app.services.library_sharing import set_shares
    from src.corporate_memory import review
    from src.grant_scopes import EVERYONE_TARGET_ID

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    w = memory_world(pg_engine_with_schema, monkeypatch, tmp_path)
    config = {"enabled": True, "approval_policy": "review", "min_distinct_users": 2}
    monkeypatch.setattr(review, "get_memory_config", lambda: config)
    monkeypatch.setattr("app.instance_config.get_memory_config", lambda: config)
    _switches(monkeypatch)
    w.extractor = FakeExtractor()
    monkeypatch.setattr("src.corporate_memory.llm_client.build_memory_extractor", lambda *a, **k: w.extractor)
    monkeypatch.setattr("src.corporate_memory.llm_client.build_brain_pages_extractor", lambda *a, **k: w.extractor)
    w.add_domain("md_company", "company", "Company")
    w.add_domain("md_finance", "finance", "Finance")
    set_shares(
        resource_type="memory_domain",
        resource_id="md_company",
        group_ids=[EVERYONE_TARGET_ID],
        actor_id="admin1",
        is_admin=True,
    )
    w.add_group("Finance", ["fin1"], ["md_finance"])
    w.add_group("Sales", ["sales1"], [])
    w.ids = {
        "revenue": _approve(REVENUE, "revenue", ["md_company"], quote="we book revenue each month"),
        "refunds": _approve(REFUNDS, "refunds", ["md_company"]),
        "payroll": _approve(PAYROLL, "payroll", ["md_finance"]),
        "bonus": _approve(SECRET, "bonus", ["md_finance"], audience=f"group:{w.groups['Sales']}"),
    }
    domains = {"revenue": "md_company", "refunds": "md_company", "payroll": "md_finance"}
    for slug, statements in MORE.items():
        for n, statement in enumerate(statements, start=2):
            w.ids[f"{slug}{n}"] = _approve(statement, f"{slug} {n}", [domains[slug]])
    return w


def _approve(
    statement, title, domains, *, audience="all", action="create", target_id=None, quote=None, evidence=None
) -> str:
    from src.corporate_memory.review import decide
    from src.repositories import improvement_proposals_repo

    evidence = list(evidence or [])
    if quote:
        evidence.append(
            {
                "evidence_kind": "signal",
                "source": "chat",
                "thread_id": f"thread-{title}",
                "user_id": "fin1",
                "signal_kind": "user_taught",
                "statement": statement,
                "evidence_quote": quote,
            }
        )
    proposal = improvement_proposals_repo().create(
        action=action,
        subject=title,
        target_id=target_id,
        payload={
            "title": title,
            "statement": statement,
            "entities": [],
            "scope": audience,
            "domain_ids": list(domains),
            "conflict_item_ids": [],
        },
        evidence=evidence,
    )
    return decide(proposal["id"], decision="approve", actor_id="admin1")["item"]["id"]


def _sync(extractor, **kwargs) -> dict:
    from src.brain_pages.sync import sync

    return sync(extractor=extractor, **kwargs)


def _service():
    from src.artifacts.service import service

    return service()


def _brain_actor() -> dict:
    from app.auth.system_users import ensure_brain_user

    user = ensure_brain_user()
    return {"id": user["id"], "email": user["email"]}


def _areas() -> dict[str, dict]:
    from src.repositories import brain_pages_repo

    return {a["slug"]: a for a in brain_pages_repo().areas()}


def _topic(area_slug: str, slug: str) -> dict:
    from src.repositories import brain_pages_repo

    return next(t for t in brain_pages_repo().topics(area_slug) if t["slug"] == slug)


def _topic_by_slug(slug: str, *, everyone: bool = True) -> dict:
    from src.repositories import brain_pages_repo

    found = [
        t for t in brain_pages_repo().topics() if t["slug"] == slug and t["area_slug"].endswith("~everyone") == everyone
    ]
    assert len(found) == 1, found
    return found[0]


def _head_version(artifact_id: str) -> dict:
    from src.repositories import artifacts_repo

    repo = artifacts_repo()
    return repo.get_version(artifact_id, int(repo.get(artifact_id)["head_version"]))


def _artifact_html(artifact_id: str) -> str:
    return _service().read_html_text(artifact_id)


def _page_count(artifact_id: str) -> int:
    from src.artifacts.pages import ArtifactPagesService

    return len(ArtifactPagesService(_service()).list(actor=_brain_actor(), artifact_id=artifact_id))


def _record(artifact_id: str, revision: int | None = None) -> dict | None:
    from src.repositories import artifacts_repo, brain_pages_repo

    number = revision if revision is not None else int(artifacts_repo().get(artifact_id)["head_version"])
    return brain_pages_repo().page_record(artifact_id, number)


def _finance_slug(world) -> str:
    key = "domain:md_finance"
    return next(slug for slug, area in _areas().items() if area["audience_key"] == key and not slug.startswith("~"))


def _everyone_topics() -> list[dict]:
    from src.repositories import brain_pages_repo

    return [t for t in brain_pages_repo().topics() if t["area_slug"].endswith("~everyone")]


def _page_artifacts() -> list[str]:
    from src.repositories import brain_pages_repo

    return [str(t["artifact_id"]) for t in brain_pages_repo().topics() if t.get("artifact_id")]


def _shares(artifact_id: str) -> set[str]:
    from app.services.library_sharing import current_share_group_ids

    return set(current_share_group_ids("artifact", artifact_id))


def _home_of(audience_key: str) -> dict:
    return next(a for slug, a in _areas().items() if slug.startswith("~home") and a["audience_key"] == audience_key)


def _share_domain_only_with(world, domain_id: str, group: str) -> None:
    from app.services.library_sharing import set_shares

    set_shares(
        resource_type="memory_domain",
        resource_id=domain_id,
        group_ids=[world.groups[group]],
        actor_id="admin1",
        is_admin=True,
    )


def _status(artifact_id: str) -> str:
    return _service().repo.get(artifact_id)["status"]


def _open(artifact_id: str) -> bool:
    from src.repositories import brain_pages_repo

    return brain_pages_repo().audience_key_of(artifact_id) is not None


def _topic_of(repo, item_id: str) -> str:
    return next(a["topic_id"] for a in repo.assignments() if a["item_id"] == item_id)


def test_each_topic_is_one_brain_page_artifact(world):
    _sync(world.extractor)
    topic = _topic_by_slug("revenue")
    art = _service().repo.get(topic["artifact_id"])
    version = _head_version(art["id"])
    assert art["title"] == "Revenue" and art["origin"] == "brain" and not version["keywords"]
    page = _artifact_html(art["id"])
    assert "data-bp" not in page and "<style>" not in _service().read_source(art["id"])[1]
    for banned in ("mem_", "Sources", "What changed", "Summary written by Agnes"):
        assert banned not in page
    assert _page_count(art["id"]) == 1
    assert _service().read_source(art["id"])[0].startswith("text/markdown")


def test_first_sync_counts_spaces_and_page_urls(world):
    from src.brain_pages.sync import HOME_SLUG, page_url_for_item
    from src.repositories import artifact_spaces_repo, artifacts_repo

    result = _sync(world.extractor)
    assert result["items"] == 10 and result["off_pages"] == 1
    assert result["topics"] == 3 and result["rewritten"] == 3 and result["too_few"] == 0
    assert result["failed"] == 0 and result["fallbacks"] == 0
    revenue = _topic_by_slug("revenue")["artifact_id"]
    refunds = _topic_by_slug("refunds")["artifact_id"]
    payroll = _topic_by_slug("payroll", everyone=False)["artifact_id"]
    home = _areas()[HOME_SLUG]["artifact_id"]
    assert {m["member_artifact_id"] for m in artifact_spaces_repo().list_members(home)} == {revenue, refunds}
    assert _shares(home) == set() and _open(home)
    finance_home = _home_of("domain:md_finance")["artifact_id"]
    assert {m["member_artifact_id"] for m in artifact_spaces_repo().list_members(finance_home)} == {payroll}
    assert _shares(finance_home) == set() and _open(finance_home)

    url = page_url_for_item(world.ids["revenue"], {"id": "fin1"})
    assert url is not None and artifacts_repo().get(revenue)["share_id"] in url
    assert page_url_for_item(world.ids["bonus"], {"id": "fin1"}) is None
    assert all(SECRET not in _artifact_html(a) for a in _page_artifacts())


def test_second_sync_writes_nothing(world):
    _sync(world.extractor)
    calls = (world.extractor.assign_calls, world.extractor.write_calls, world.extractor.check_calls)
    again = _sync(world.extractor)
    assert (world.extractor.assign_calls, world.extractor.write_calls, world.extractor.check_calls) == calls
    assert again["rewritten"] == 0 and again["unchanged"] == again["topics"] == 3


def test_page_format_change_rewrites_every_page(world, monkeypatch):
    _sync(world.extractor)
    monkeypatch.setattr("src.brain_pages.build.PAGE_FORMAT", "x")
    result = _sync(world.extractor)
    assert result["rewritten"] == result["topics"] == 3
    assert _sync(world.extractor)["rewritten"] == 0


def test_rewrite_cap_defers_to_next_run(world, monkeypatch):
    monkeypatch.setattr("src.brain_pages.build.REWRITES_PER_RUN", 1)
    first = _sync(world.extractor)
    assert (first["rewritten"], first["deferred"]) == (1, 2)
    second = _sync(world.extractor)
    assert (second["rewritten"], second["deferred"], second["unchanged"]) == (1, 1, 1)
    third = _sync(world.extractor)
    assert (third["rewritten"], third["deferred"], third["unchanged"]) == (1, 0, 2)


def test_reach_shrink_trashes_page_before_any_rewrite(world, monkeypatch):
    _sync(world.extractor)
    everyone = _topic_by_slug("revenue")["artifact_id"]
    _share_domain_only_with(world, "md_company", "Finance")
    monkeypatch.setattr("src.brain_pages.build.REWRITES_PER_RUN", 0)
    result = _sync(world.extractor)
    assert _status(everyone) == "trashed" and result["trashed"] >= 1
    assert _topic_by_slug("revenue")["artifact_id"] is None


def test_one_narrowed_item_trashes_a_page_that_keeps_enough_items(world, monkeypatch):
    world.ids["revenue4"] = _approve("Revenue is recognised on delivery.", "revenue 4", ["md_company"])
    _sync(world.extractor)
    everyone = _topic_by_slug("revenue")["artifact_id"]
    _approve(REVENUE, "revenue", ["md_finance"], action="update", target_id=world.ids["revenue"])
    monkeypatch.setattr("src.brain_pages.build.REWRITES_PER_RUN", 0)
    result = _sync(world.extractor)
    assert _status(everyone) == "trashed" and result["trashed"] == 1 and result["deferred"] >= 1
    monkeypatch.setattr("src.brain_pages.build.REWRITES_PER_RUN", 25)
    _sync(world.extractor)
    fresh = _topic_by_slug("revenue")["artifact_id"]
    assert fresh and fresh != everyone
    assert world.ids["revenue"] not in _record(fresh)["items"]
    assert REVENUE not in _artifact_html(fresh)


def test_topic_shrinking_to_two_items_moves_to_the_general_page_and_is_trashed(world):
    from src.brain_pages.naming import GENERAL_PAGE_SLUG

    _sync(world.extractor)
    old = _topic_by_slug("revenue")
    world.retire(world.ids["revenue3"])
    result = _sync(world.extractor)
    assert _status(old["artifact_id"]) == "trashed" and result["trashed"] == 1
    assert _topic_by_slug("revenue")["artifact_id"] is None
    general = _topic_by_slug(GENERAL_PAGE_SLUG)
    assert set(_record(general["artifact_id"])["items"]) == {world.ids["revenue"], world.ids["revenue2"]}
    assert world.ids["revenue"] not in _record(_topic_by_slug("refunds")["artifact_id"])["items"]
    assert REVENUE in html.unescape(_artifact_html(general["artifact_id"]))


def test_TEAG_3304_an_unrelated_fact_filed_before_one_subject_placement_is_refiled_once(world):
    from src.brain_pages.naming import GENERAL_PAGE_SLUG
    from src.brain_pages.sync import PLACEMENT_KEY
    from src.repositories import brain_pages_repo

    world.extractor.topics["warranty"] = TOPICS["revenue"]
    warranty = _approve("E-bike batteries are covered for 2 years.", "warranty", ["md_company"])
    _sync(world.extractor)
    assert warranty in _record(_topic_by_slug("revenue")["artifact_id"])["items"]

    brain_pages_repo().delete_page_state(PLACEMENT_KEY)
    world.extractor.topics["warranty"] = ("product", "Product", "warranty", "Warranty")
    world.extractor.off_subject = {warranty}
    result = _sync(world.extractor)
    assert result["refiled"] == 1
    assert warranty not in _record(_topic_by_slug("revenue")["artifact_id"])["items"]
    assert warranty in _record(_topic_by_slug(GENERAL_PAGE_SLUG)["artifact_id"])["items"]

    calls = world.extractor.assign_calls
    assert _sync(world.extractor)["refiled"] == 0 and world.extractor.assign_calls == calls


def test_item_in_two_brains_gets_a_page_in_each(world):
    from src.brain_pages.sync import page_urls_for_items
    from src.repositories import artifacts_repo, brain_pages_repo

    world.add_domain("md_sales", "sales", "Sales")
    _share_domain_only_with(world, "md_sales", "Sales")
    statements = ("The pipeline is reviewed on Mondays.", "Pipeline stages follow the playbook.", "Pipeline is in EUR.")
    ids = [_approve(s, f"pipeline {n}", ["md_finance", "md_sales"]) for n, s in enumerate(statements, start=1)]
    result = _sync(world.extractor)
    assert result["failed"] == 0
    finance, sales = _home_of("domain:md_finance"), _home_of("domain:md_sales")
    titles = {artifacts_repo().get(a["artifact_id"])["title"] for a in (finance, sales)}
    assert titles == {"Brain · Finance", "Brain · Sales"}
    spaces = {artifacts_repo().get(a["artifact_id"])["title"] for a in _areas().values() if a.get("artifact_id")}
    assert "Brain · Finance, Sales" not in spaces and "Brain · Company" in spaces
    pages = {
        a["audience_key"]: t["artifact_id"]
        for t in brain_pages_repo().topics()
        if t["slug"] == "pipeline"
        for a in [_areas()[t["area_slug"]]]
    }
    assert set(pages) == {"domain:md_finance", "domain:md_sales"}
    assert {artifacts_repo().get(a)["title"] for a in pages.values()} == {"Pipeline · Finance", "Pipeline · Sales"}
    rows = [r for r in brain_pages_repo().assignments() if r["item_id"] in ids]
    assert sorted({r["audience_key"] for r in rows}) == ["domain:md_finance", "domain:md_sales"] and len(rows) == 6
    assert set(page_urls_for_items(ids, {"id": "fin1"})) == set(ids)


def test_reading_order_puts_domain_brains_before_company():
    from src.brain_pages.sync import reading_order

    places = [{"audience_key": "everyone"}, {"audience_key": "domain:b"}, {"audience_key": "domain:a"}]
    assert [p["audience_key"] for p in reading_order(places)] == ["domain:a", "domain:b", "everyone"]


def test_reach_with_two_items_shows_them_on_its_general_page(world):
    from src.brain_pages.naming import GENERAL_PAGE_SLUG

    world.add_domain("md_sales", "sales", "Sales")
    _share_domain_only_with(world, "md_sales", "Sales")
    ids = [
        _approve("The pipeline is reviewed on Mondays.", "pipeline 1", ["md_sales"]),
        _approve("Pipeline stages follow the playbook.", "pipeline 2", ["md_sales"]),
    ]
    result = _sync(world.extractor)
    assert result["too_few"] == 0 and result["topics"] == 4
    assert _topic_by_slug("pipeline", everyone=False)["artifact_id"] is None
    general = _topic_by_slug(GENERAL_PAGE_SLUG, everyone=False)
    assert set(_record(general["artifact_id"])["items"]) == set(ids)
    assert _home_of("domain:md_sales")["artifact_id"]


def test_TEAG_3304_small_subject_under_autopilot_is_on_the_general_page_until_it_has_three(world, monkeypatch):
    from src.brain_pages.delivery import build_index, readable_pages
    from src.brain_pages.naming import GENERAL_PAGE_SLUG

    _switches(monkeypatch, brain_autopilot=True)
    statements = ("The pipeline is reviewed on Mondays.", "Pipeline stages follow the playbook.", "Pipeline is in EUR.")
    small = [_approve(s, f"pipeline {n}", ["md_company"]) for n, s in enumerate(statements[:2], start=1)]
    result = _sync(world.extractor)
    assert result["too_few"] == 0
    general = _topic_by_slug(GENERAL_PAGE_SLUG)
    assert set(_record(general["artifact_id"])["items"]) == set(small)
    assert _topic_by_slug("pipeline")["artifact_id"] is None
    assert any('"subject": "Pipeline"' in prompt for prompt in world.extractor.write_prompts)
    index = build_index(readable_pages({"id": "fin1"}), None)
    assert any(page.general for page in index.pages) and not set(small) & set(index.covered)

    third = _approve(statements[2], "pipeline 3", ["md_company"])
    result = _sync(world.extractor)
    assert result["too_few"] == 0
    pipeline = _topic_by_slug("pipeline")
    assert set(_record(pipeline["artifact_id"])["items"]) == {*small, third}
    assert _status(general["artifact_id"]) == "trashed"


def test_unsupported_sentence_replaced_verbatim(world):
    world.extractor.invent_on = {"Revenue"}
    result = _sync(world.extractor)
    assert result["check_replaced"] == 1 and result["fallbacks"] == 0
    artifact_id = _topic_by_slug("revenue")["artifact_id"]
    page = html.unescape(_artifact_html(artifact_id))
    assert INVENTED not in page
    assert sorted(page.count(s) for s in (REVENUE, *MORE["revenue"])) == [1, 1, 3]
    assert _record(artifact_id)["layout"] == "prose"


def test_failed_check_publishes_fallback(world):
    world.extractor.check_error = True
    result = _sync(world.extractor)
    assert result["fallbacks"] == 3
    artifact_id = _topic_by_slug("revenue")["artifact_id"]
    record = _record(artifact_id)
    assert record["layout"] == "fallback"
    page = html.unescape(_artifact_html(artifact_id))
    assert "<h2" not in page and "data-bp" not in page
    assert all(row["text"] in page and row["section"] == 0 for row in record["sentences"].values())
    assert len(record["order"]) == 3
    assert set(record["items"]) == {world.ids["revenue"], world.ids["revenue2"], world.ids["revenue3"]}


def _repair_prompts(world, title: str) -> list[str]:
    return [p for p in world.extractor.write_prompts if p.startswith(f"Page title: {json.dumps(title)}")]


def test_uncited_first_draft_is_repaired_into_prose(world):
    world.extractor.uncite = {"Revenue": 1}
    result = _sync(world.extractor)
    assert result["repaired"] == 1 and result["fallbacks"] == 0 and result["rewritten"] == 3
    first, repair = _repair_prompts(world, "Revenue")
    assert "Problems to fix:" not in first and "Problems to fix:" in repair
    left_out = [line for line in repair.split("Problems to fix:\n")[1].splitlines()]
    assert len(left_out) == 1 and "cites this item" in left_out[0]
    assert world.extractor.checks["Revenue"] == 1
    artifact_id = _topic_by_slug("revenue")["artifact_id"]
    assert _record(artifact_id)["layout"] == "prose"
    page = html.unescape(_artifact_html(artifact_id))
    assert all(s in page for s in (REVENUE, *MORE["revenue"]))


def test_dropped_fact_in_first_check_is_repaired_into_prose(world):
    world.extractor.drop = {"Refunds": 1}
    result = _sync(world.extractor)
    assert result["repaired"] == 1 and result["fallbacks"] == 0
    assert world.extractor.writes["Refunds"] == 2 and world.extractor.checks["Refunds"] == 2
    repair = _repair_prompts(world, "Refunds")[1]
    assert "leaves out this item's fact" in repair
    assert _record(_topic_by_slug("refunds")["artifact_id"])["layout"] == "prose"


def test_failed_repair_publishes_the_fallback_without_a_third_call(world):
    world.extractor.uncite = {"Revenue": 9}
    world.extractor.drop = {"Refunds": 9}
    result = _sync(world.extractor)
    assert result["repaired"] == 0 and result["fallbacks"] == 2 and result["rewritten"] == 3
    assert world.extractor.writes["Revenue"] == 2 and world.extractor.checks["Revenue"] == 0
    assert world.extractor.writes["Refunds"] == 2 and world.extractor.checks["Refunds"] == 2
    assert _record(_topic_by_slug("revenue")["artifact_id"])["layout"] == "fallback"
    assert _record(_topic_by_slug("refunds")["artifact_id"])["layout"] == "fallback"


def test_repair_counts_inside_the_rewrite_cap_as_the_same_page(world, monkeypatch):
    monkeypatch.setattr("src.brain_pages.build.REWRITES_PER_RUN", 1)
    world.extractor.uncite = {"Refunds": 1, "Revenue": 1, "Payroll": 1}
    first = _sync(world.extractor)
    assert (first["rewritten"], first["deferred"], first["repaired"]) == (1, 2, 1)
    assert sum(world.extractor.writes.values()) == 2


def test_check_error_keeps_the_published_prose_page(world):
    _sync(world.extractor)
    artifact_id = _topic_by_slug("revenue")["artifact_id"]
    head = _service().repo.get(artifact_id)["head_version"]
    _approve("Revenue is booked weekly.", "revenue", ["md_company"], action="update", target_id=world.ids["revenue"])
    world.extractor.check_error = True
    kept = _sync(world.extractor)
    assert kept["check_errors"] == 1 and kept["fallbacks"] == 0 and kept["rewritten"] == 0
    assert _service().repo.get(artifact_id)["head_version"] == head
    assert _record(artifact_id)["layout"] == "prose"
    world.extractor.check_error = False
    healed = _sync(world.extractor)
    assert healed["rewritten"] == 1 and healed["check_errors"] == 0
    assert "Revenue is booked weekly." in _artifact_html(artifact_id)


def test_rejected_title_is_replaced_in_the_heading_and_the_artifact_title(world):
    world.extractor.reject_title = True
    _sync(world.extractor)
    artifact_id = _topic_by_slug("revenue")["artifact_id"]
    title = _service().repo.get(artifact_id)["title"]
    assert title in {"revenue", "revenue 2", "revenue 3"}
    assert _service().read_source(artifact_id)[1].startswith(f"# {title}\n")
    assert f"<title>{title}</title>" in _artifact_html(artifact_id)


def test_fallback_is_retried_after_an_hour_without_version_churn(world):
    from datetime import UTC, datetime, timedelta

    start = datetime.now(UTC)
    world.extractor.check_error = True
    _sync(world.extractor, now=start)
    artifact_id = _topic_by_slug("revenue")["artifact_id"]
    head = _service().repo.get(artifact_id)["head_version"]
    writes = world.extractor.write_calls
    assert _sync(world.extractor, now=start + timedelta(minutes=30))["rewritten"] == 0
    assert world.extractor.write_calls == writes
    again = _sync(world.extractor, now=start + timedelta(hours=2))
    assert world.extractor.write_calls == writes + 3
    assert again["rewritten"] == 0 and again["fallbacks"] == 3
    assert _service().repo.get(artifact_id)["head_version"] == head
    _sync(world.extractor, now=start + timedelta(hours=2, minutes=30))
    assert world.extractor.write_calls == writes + 3
    world.extractor.check_error = False
    healed = _sync(world.extractor, now=start + timedelta(hours=4))
    assert healed["rewritten"] == 3 and healed["fallbacks"] == 0
    assert _record(artifact_id)["layout"] == "prose"


def test_failed_sharepoint_check_closes_pages_instead_of_trashing(world, monkeypatch):
    from types import SimpleNamespace

    _sync(world.extractor)
    artifact_id = _topic_by_slug("revenue")["artifact_id"]

    def broken(kind, ids):
        raise RuntimeError("graph down")

    monkeypatch.setattr("src.brain_pages.audience.sp_enforced_now", lambda: True)
    monkeypatch.setattr("src.brain_pages.audience.file_sets", broken)
    writes = world.extractor.write_calls
    result = _sync(world.extractor)
    assert result["trashed"] == 0 and _status(artifact_id) != "trashed"
    assert not _open(artifact_id)
    assert world.extractor.write_calls == writes
    assert _topic_by_slug("revenue")["artifact_id"] == artifact_id

    clear = SimpleNamespace(unknown=False, files=())
    monkeypatch.setattr("src.brain_pages.audience.file_sets", lambda kind, ids: {i: clear for i in ids})
    healed = _sync(world.extractor)
    assert healed["trashed"] == 0 and healed["rewritten"] == 0
    assert _open(artifact_id)


def test_reach_widening_moves_items_to_the_everyone_page(world):
    from app.services.library_sharing import set_shares
    from src.grant_scopes import EVERYONE_TARGET_ID

    _sync(world.extractor)
    finance = _topic_by_slug("payroll", everyone=False)["artifact_id"]
    set_shares(
        resource_type="memory_domain",
        resource_id="md_finance",
        group_ids=[EVERYONE_TARGET_ID],
        actor_id="admin1",
        is_admin=True,
    )
    _sync(world.extractor)
    everyone = _topic_by_slug("payroll")["artifact_id"]
    assert PAYROLL in _artifact_html(everyone)
    assert _open(everyone) and _shares(everyone) == set()
    assert _status(finance) == "trashed"


def test_sentence_map_kept_per_revision(world):
    _sync(world.extractor)
    artifact_id = _topic_by_slug("revenue")["artifact_id"]
    first = int(_service().repo.get(artifact_id)["head_version"])
    _approve("Revenue is booked weekly.", "revenue", ["md_company"], action="update", target_id=world.ids["revenue"])
    _sync(world.extractor)
    second = int(_service().repo.get(artifact_id)["head_version"])
    assert second > first
    assert _record(artifact_id, first)["items"][world.ids["revenue"]] == 1
    assert _record(artifact_id, second)["items"][world.ids["revenue"]] == 2
    assert "Revenue is booked weekly." in _artifact_html(artifact_id)


def test_finance_item_only_in_finance_page(world):
    from app.artifacts.access import effective_level
    from src.repositories import artifacts_repo

    _sync(world.extractor)
    finance = _topic_by_slug("payroll", everyone=False)["artifact_id"]
    everyone = _topic_by_slug("revenue")["artifact_id"]
    assert _shares(finance) == set() and _shares(everyone) == set()
    assert artifacts_repo().get(finance)["instance_audience"] == "shared"
    assert artifacts_repo().get(everyone)["instance_audience"] == "shared"
    assert artifacts_repo().get(finance)["title"] == "Payroll · Finance"
    assert PAYROLL in _artifact_html(finance)
    assert all(PAYROLL not in _artifact_html(t["artifact_id"]) for t in _everyone_topics() if t.get("artifact_id"))
    sales = world.add_user("sales1")
    assert effective_level({**sales, "is_admin": False}, artifacts_repo().get(finance)) is None


def test_spend_logged_per_purpose(world, caplog):
    import logging

    _bill("brain_pages_write", 9.0, created_at="now() - interval '1 day'")
    world.extractor.bill = 0.25
    with caplog.at_level(logging.INFO, logger="src.brain_pages.sync"):
        result = _sync(world.extractor)
    spend = result["spend_usd"]
    assert {"brain_pages_write", "brain_pages_check"} <= set(spend)
    assert spend["brain_pages_write"] == pytest.approx(0.75)
    assert spend["brain_pages_check"] == 0.0 and "brain_pages_audit" not in spend
    assert any("spend" in r.getMessage() for r in caplog.records if r.name == "src.brain_pages.sync")


def test_conflict_from_narrower_reach_never_reaches_everyone_writer(world):
    from src.repositories import improvement_proposals_repo

    def conflict(statement: str, domain: str) -> None:
        improvement_proposals_repo().create(
            action="create",
            subject="revenue",
            target_id=None,
            payload={
                "title": "revenue",
                "statement": statement,
                "entities": [],
                "scope": "all",
                "domain_ids": [domain],
                "conflict_item_ids": [world.ids["revenue"]],
            },
        )

    conflict("Finance books revenue weekly.", "md_finance")
    conflict("Sales books revenue on signature.", "md_company")
    _sync(world.extractor)
    prompt = next(p for p in world.extractor.write_prompts if p.startswith('Page title: "Revenue"'))
    assert "Sales books revenue on signature." in prompt
    assert "Finance books revenue weekly." not in prompt


def test_base_not_head_retries_once(world, monkeypatch):
    from src.artifacts.service import ArtifactsService

    _sync(world.extractor)
    artifact_id = _topic_by_slug("revenue")["artifact_id"]
    head = int(_service().repo.get(artifact_id)["head_version"])
    _service().submit_version(
        actor=_brain_actor(),
        artifact_id=artifact_id,
        content={"html": "<h1>Someone else</h1>"},
        note=None,
        base_version=head,
        title=None,
        design_system_ref=None,
    )
    _approve("Revenue is booked weekly.", "revenue", ["md_company"], action="update", target_id=world.ids["revenue"])
    real = ArtifactsService.submit_version
    bases = []

    def counted(self, **kwargs):
        bases.append(kwargs["base_version"])
        return real(self, **kwargs)

    monkeypatch.setattr(ArtifactsService, "submit_version", counted)
    result = _sync(world.extractor)
    assert bases == [head, head + 1]
    assert "Revenue is booked weekly." in _artifact_html(artifact_id)
    assert result["failed"] == 0


def test_base_not_head_twice_skips_page(world, monkeypatch):
    from src.artifacts.errors import BaseNotHead
    from src.artifacts.service import ArtifactsService
    from src.repositories import brain_pages_repo

    _sync(world.extractor)
    artifact_id = _topic_by_slug("revenue")["artifact_id"]
    _approve("Revenue is booked weekly.", "revenue", ["md_company"], action="update", target_id=world.ids["revenue"])
    calls = {"n": 0}

    def always(self, **kwargs):
        calls["n"] += 1
        raise BaseNotHead("moved")

    monkeypatch.setattr(ArtifactsService, "submit_version", always)
    before = brain_pages_repo().page_state(artifact_id)
    result = _sync(world.extractor)
    assert calls["n"] == 2
    assert result["failed"] == 1
    assert brain_pages_repo().page_state(artifact_id) == before


def test_revert_restructure_restores_assignments(world):
    from src.brain_pages.sync import run_sync_job
    from src.repositories import brain_pages_repo

    _sync(world.extractor)
    repo = brain_pages_repo()
    old = _topic_by_slug("refunds")
    world.extractor.restructures = [
        {"kind": "rename", "from": ["finance/refunds"], "to": ["finance/returns"], "reason": "clearer name"},
        {"kind": "rename", "from": ["finance/nothing"], "to": ["finance/other"], "reason": "unknown ref"},
    ]
    _approve("Revenue is recognised on delivery.", "revenue 4", ["md_company"])
    result = _sync(world.extractor)
    assert result["restructures"] == 1
    new = _topic_by_slug("returns")
    assert _topic_of(repo, world.ids["refunds"]) == new["id"]
    assert REFUNDS in _artifact_html(new["artifact_id"])
    assert _status(old["artifact_id"]) == "trashed"
    restructure = repo.restructures()[-1]
    assert restructure["previous"][world.ids["refunds"]] == old["id"]

    run_sync_job({"revert_restructure": restructure["id"]})
    assert _topic_of(repo, world.ids["refunds"]) == old["id"]
    assert repo.restructure(restructure["id"])["reverted_at"] is not None
    assert REFUNDS in _artifact_html(_topic_by_slug("refunds")["artifact_id"])
    assert _status(new["artifact_id"]) == "trashed"


def test_switch_off_does_nothing(world, monkeypatch):
    import sqlalchemy as sa

    from src.brain_pages.sync import run_sync_job
    from src.db_pg import get_engine
    from src.repositories import brain_pages_repo

    _switches(monkeypatch, brain_pages=False)
    assert run_sync_job({}) == {"skipped": "disabled"}
    assert _sync(world.extractor) == {"skipped": "disabled"}
    assert brain_pages_repo().areas() == []
    assert world.extractor.assign_calls == 0 and world.extractor.write_calls == 0
    with get_engine().connect() as conn:
        assert conn.execute(sa.text("select count(*) from artifacts")).scalar() == 0


@pytest.mark.parametrize("off", ["artifacts", "knowledge_spaces"])
def test_brain_pages_are_off_while_artifacts_cannot_publish(world, monkeypatch, off):
    from app.artifacts import access
    from src.brain_pages import sync as brain_sync

    if off == "artifacts":
        monkeypatch.setattr(access, "artifacts_enabled", lambda: False)
    else:
        _switches(monkeypatch, artifact_knowledge_spaces=False)
    assert brain_sync.enabled() is False
    assert _sync(world.extractor) == {"skipped": "artifacts_disabled"}


def test_overlapping_run_is_skipped(world):
    import sqlalchemy as sa

    from src.brain_pages.sync import LOCK_KEY
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        conn.execute(sa.text("SELECT pg_advisory_lock(:k)"), {"k": LOCK_KEY})
        try:
            assert _sync(world.extractor) == {"skipped": "already_running"}
        finally:
            conn.execute(sa.text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})


def test_restricted_wording_never_reaches_the_everyone_pages(world):
    for n in range(3):
        _approve(f"Project Falcon closes in Q{n + 2}.", f"falcon {n}", ["md_finance"])
    _sync(world.extractor)
    falcon = _topic_by_slug("falcon-acquisition", everyone=False)["artifact_id"]
    assert "Falcon acquisition" in _service().repo.get(falcon)["title"]
    _approve("Acquisition deals over 1M need board approval.", "deals", ["md_company"])
    _sync(world.extractor)
    areas = _areas()
    pages = [_artifact_html(t["artifact_id"]) for t in _everyone_topics() if t.get("artifact_id")]
    visible = ("\n".join(pages) + _artifact_html(areas["~home"]["artifact_id"])).lower()
    assert "Acquisition deals over 1M need board approval." in "\n".join(pages)
    assert "falcon" not in visible
    assert all("falcon" not in slug for slug, area in areas.items() if area["audience_key"] == "everyone")
    assert all("falcon" not in t["slug"] for t in _everyone_topics())


def test_trashed_page_artifact_is_recreated(world):
    import sqlalchemy as sa

    from src.brain_pages.sync import HOME_SLUG
    from src.db_pg import get_engine
    from src.repositories import artifact_spaces_repo

    _sync(world.extractor)
    old = _topic_by_slug("revenue")["artifact_id"]
    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET status = 'trashed' WHERE id = :id"), {"id": old})
    result = _sync(world.extractor)
    new = _topic_by_slug("revenue")["artifact_id"]
    assert new != old and result["failed"] == 0 and result["rewritten"] == 1
    assert REVENUE in _artifact_html(new)
    home = _areas()[HOME_SLUG]["artifact_id"]
    members = {m["member_artifact_id"] for m in artifact_spaces_repo().list_members(home)}
    assert members == {new, _topic_by_slug("refunds")["artifact_id"]}


def test_reshare_removes_editor_levels_and_direct_grants(world):
    from src.repositories import artifacts_repo

    _sync(world.extractor)
    everyone = _topic_by_slug("revenue")["artifact_id"]
    repo = artifacts_repo()
    repo.set_grant(everyone, world.groups["Sales"], "manage")
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, everyone, {"sales1": "manage"}, actor_id="admin1")
    assert repo.grants_for(everyone) and repo.user_grants_for(everyone)
    _sync(world.extractor)
    assert repo.grants_for(everyone) == []
    assert repo.user_grants_for(everyone) == []


def test_domain_shared_with_the_everyone_group_is_its_own_brain(world):
    from src.grant_scopes import carrier_group_id
    from src.repositories import brain_pages_repo, resource_grants_repo

    world.add_domain("md_general", "general", "General")
    resource_grants_repo().create(carrier_group_id(), "memory_domain", "md_general", assigned_by="admin1")
    item_id = _approve("Invoices are due in 30 days.", "revenue 4", ["md_general"])
    for _ in range(2):
        assert _sync(world.extractor)["failed"] == 0
    assert {r["audience_key"] for r in brain_pages_repo().assignments() if r["item_id"] == item_id} == {
        "domain:md_general"
    }
    assert "Invoices are due in 30 days." not in _artifact_html(_topic_by_slug("revenue")["artifact_id"])


def _admin() -> dict:
    return {"id": "admin1", "email": "admin1@example.com", "is_admin": True}


def test_only_the_brain_identity_writes_brain_artifacts(world):
    from src.artifacts.errors import ArtifactError
    from src.artifacts.pages import ArtifactPagesService

    _sync(world.extractor)
    artifact_id = _topic_by_slug("revenue")["artifact_id"]
    head = _service().repo.get(artifact_id)["head_version"]
    attempts = [
        lambda: _service().submit_version(
            actor=_admin(),
            artifact_id=artifact_id,
            content={"html": "<h1>Hand edit</h1>"},
            note=None,
            base_version=head,
            title=None,
            design_system_ref=None,
        ),
        lambda: ArtifactPagesService(_service()).create(
            actor=_admin(), artifact_id=artifact_id, title="Extra", markdown="# Extra"
        ),
    ]
    for attempt in attempts:
        with pytest.raises(ArtifactError) as refused:
            attempt()
        assert refused.value.code == "brain_page_read_only"
    assert REVENUE in _artifact_html(artifact_id)


def test_a_foreign_head_is_replaced_on_the_next_run(world):
    _sync(world.extractor)
    artifact_id = _topic_by_slug("revenue")["artifact_id"]
    _service().submit_version(
        actor=_brain_actor(),
        artifact_id=artifact_id,
        content={"html": "<h1>Stray</h1>"},
        note=None,
        base_version=_service().repo.get(artifact_id)["head_version"],
        title=None,
        design_system_ref=None,
    )
    assert _sync(world.extractor)["rewritten"] == 1
    assert REVENUE in _artifact_html(artifact_id)
    assert "Stray" not in _artifact_html(artifact_id)
    assert _sync(world.extractor)["rewritten"] == 0


def test_switch_off_hides_brain_artifacts(world, monkeypatch):
    from app.artifacts.access import effective_level, effective_levels
    from app.artifacts.reader_auth import reader_level
    from src.repositories import artifacts_repo

    _sync(world.extractor)
    everyone = artifacts_repo().get(_topic_by_slug("revenue")["artifact_id"])
    reader = {**world.add_user("reader1"), "is_admin": False}
    assert effective_level(reader, everyone) == "read"
    _switches(monkeypatch, brain_pages=False)
    assert effective_level(reader, everyone) is None
    assert effective_levels(reader, {everyone["id"]: everyone}) == {everyone["id"]: None}
    assert reader_level(reader, everyone) is None
    assert world.client.get(f"/api/artifacts/{everyone['id']}", headers=world.headers("reader1")).status_code == 404


def _queued_syncs() -> int:
    from src.repositories import jobs_repo

    return len(jobs_repo().list(status="queued", kind="brain-pages-sync"))


def _clear_queued_syncs() -> None:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(sa.text("DELETE FROM jobs WHERE kind = 'brain-pages-sync' AND status = 'queued'"))


def test_domain_sharing_change_queues_a_sync(world):
    from app.services.library_sharing import set_shares

    _sync(world.extractor)
    _clear_queued_syncs()
    set_shares(
        resource_type="memory_domain",
        resource_id="md_finance",
        group_ids=[world.groups["Finance"], world.groups["Sales"]],
        actor_id="admin1",
        is_admin=True,
    )
    assert _queued_syncs() == 1


def test_item_scope_change_queues_a_sync(world):
    _sync(world.extractor)
    _clear_queued_syncs()
    _approve(REVENUE, "revenue", ["md_company"], action="update", target_id=world.ids["refunds"])
    assert _queued_syncs() == 0
    _approve(REVENUE, "revenue", ["md_finance"], action="update", target_id=world.ids["revenue"])
    assert _queued_syncs() == 1


def test_agent_artifact_reach_does_not_list_brain_artifacts(world, monkeypatch):
    from src.agent_scope_intersection import identity_ids_for_type

    _switches(monkeypatch, agent_artifact_reach=True)
    _sync(world.extractor)
    brain = {a["artifact_id"] for a in _areas().values() if a.get("artifact_id")} | set(_page_artifacts())
    world.add_user("reader1")
    assert not brain & identity_ids_for_type("reader1", "artifact")


def _brain_artifact(title: str, audience: str, visibility: str = "instance") -> str:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    created = _service().create(
        actor=_admin(),
        title=title,
        content={"html": "<html><head><title>T</title></head><body><p>x</p></body></html>", "markdown_source": "x"},
        visibility=visibility,
        instance_audience=audience,
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE artifacts SET status = 'final', brain_state = 'added' WHERE id = :id"),
            {"id": created["id"]},
        )
    return str(created["id"])


def test_company_brain_lists_a_brain_artifact_shared_with_everyone_only(world):
    from src.artifacts import spaces
    from src.brain_pages.sync import HOME_SLUG
    from src.repositories import artifact_spaces_repo

    everyone = _brain_artifact("Everyone Brain Artifact", "everyone")
    narrow = _brain_artifact("Narrow Brain Artifact", "shared")
    link_only = _brain_artifact("Public link Brain Artifact", "shared", visibility="public")
    for _ in range(2):
        assert _sync(world.extractor)["failed"] == 0
    home = _areas()[HOME_SLUG]["artifact_id"]
    members = {m["member_artifact_id"] for m in artifact_spaces_repo().list_members(home)}
    assert everyone in members
    assert narrow not in members
    assert link_only not in members
    other = {"id": "fin1", "email": "fin1@example.com", "is_admin": False}
    with pytest.raises(ArtifactError):
        spaces.service().put_member(user=other, artifact_id=home, member_artifact_id=narrow)


def _curation(artifact_id: str) -> dict:
    from src.artifacts import spaces

    return spaces.service().curation(user=_brain_actor(), artifact_id=artifact_id)


def _listed(world, user: str, **params) -> list[dict]:
    response = world.client.get("/api/artifacts", params={"limit": 200, **params}, headers=world.headers(user))
    assert response.status_code == 200, response.text
    return response.json()["data"]


def _three(prefix: str, statements: tuple[str, str, str]) -> list[str]:
    return [_approve(text, f"{prefix} {n}", ["md_company"]) for n, text in enumerate(statements, start=1)]


def _finance_and_general_areas(world) -> None:
    world.extractor.topics["invoices"] = ("finance", "Finance", "invoices", "Invoices")
    world.extractor.topics["holidays"] = ("general", "General", "holidays", "Holidays")
    _three("invoices", ("Invoices are due in 30 days.", "Invoices go out on the 1st.", "Invoices are in EUR."))
    _three("holidays", ("Holidays are booked in HR.", "Holidays carry over to March.", "Holidays need cover."))


def test_domain_rename_retitles_its_pages(world):
    from src.repositories import artifacts_repo, memory_domains_repo

    _sync(world.extractor)
    finance = _topic_by_slug("payroll", everyone=False)["artifact_id"]
    heads = {a: artifacts_repo().get(a)["head_version"] for a in (finance, _topic_by_slug("revenue")["artifact_id"])}
    writes = world.extractor.write_calls
    memory_domains_repo().update("md_finance", name="Accounting")
    result = _sync(world.extractor)
    assert artifacts_repo().get(finance)["title"] == "Payroll · Accounting"
    assert result["retitled"] >= 1 and result["rewritten"] == 0
    assert world.extractor.write_calls == writes
    assert {a: artifacts_repo().get(a)["head_version"] for a in heads} == heads
    assert _sync(world.extractor)["retitled"] == 0
    memory_domains_repo().update("md_finance", name="  Ledger   team  ")
    assert _sync(world.extractor)["retitled"] >= 1
    assert artifacts_repo().get(finance)["title"] == "Payroll · Ledger team"
    assert _sync(world.extractor)["retitled"] == 0


def test_space_per_reach_is_an_index_grouped_by_area(world):
    _finance_and_general_areas(world)
    _sync(world.extractor)
    space = _home_of("everyone")
    cur = _curation(space["artifact_id"])
    assert (cur["home_mode"], cur["index_layout"]) == ("index", "list")
    assert cur["navigation_enabled"] is True
    assert {m["group_label"] for m in cur["members"]} == {"Finance", "General"}
    expected = [_topic_by_slug(s)["artifact_id"] for s in ("invoices", "refunds", "revenue", "holidays")]
    assert [m["id"] for m in cur["members"]] == expected
    assert _service().repo.get(space["artifact_id"])["title"] == "Brain · Company"
    assert _service().repo.get(space["artifact_id"])["origin"] == "brain"
    assert not _head_version(space["artifact_id"])["keywords"]
    page = _artifact_html(space["artifact_id"])
    assert _service().read_source(space["artifact_id"])[1] == "# Brain · Company\n"
    assert "<li>" not in page and "open suggestion" not in page
    assert _service().read_source(space["artifact_id"])[0].startswith("text/markdown")
    finance = _home_of("domain:md_finance")
    assert _service().repo.get(finance["artifact_id"])["title"] == "Brain · Finance"
    assert all(not a.get("artifact_id") for slug, a in _areas().items() if not slug.startswith("~home"))
    assert _sync(world.extractor)["failed"] == 0
    assert _curation(space["artifact_id"])["revision"] == cur["revision"]


def test_space_members_are_cut_at_the_limit_with_a_warning(world, monkeypatch, caplog):
    import logging

    monkeypatch.setattr("src.brain_pages.publish.MAX_SPACE_MEMBERS", 1)
    with caplog.at_level(logging.WARNING, logger="src.brain_pages.publish"):
        _sync(world.extractor)
    members = _curation(_home_of("everyone")["artifact_id"])["members"]
    assert [m["id"] for m in members] == [_topic_by_slug("refunds")["artifact_id"]]
    warned = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("has 2 pages; only the first 1 are listed" in m for m in warned)


def test_space_curation_conflict_is_retried_once(world, monkeypatch):
    from src.artifacts import spaces

    real = spaces.Spaces.curate
    calls = {"n": 0}

    def flaky(self, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise spaces.curation_conflict()
        return real(self, **kwargs)

    monkeypatch.setattr(spaces.Spaces, "curate", flaky)
    result = _sync(world.extractor)
    assert result["failed"] == 0
    assert _curation(_home_of("everyone")["artifact_id"])["home_mode"] == "index"


def test_finance_reader_sees_both_spaces_others_one(world):
    _sync(world.extractor)
    everyone = _home_of("everyone")["artifact_id"]
    finance = _home_of("domain:md_finance")["artifact_id"]
    spaces = {everyone, finance}
    assert {r["id"] for r in _listed(world, "fin1", origin="brain")} & spaces == spaces
    assert {r["id"] for r in _listed(world, "sales1", origin="brain")} & spaces == {everyone}


def test_no_page_links_a_twin(world, monkeypatch):
    monkeypatch.setattr("app.auth.public_url.shareable_origin", lambda: "https://agnes.example.com")
    for n, statement in enumerate(
        ("Revenue targets are set by finance.", "Revenue forecasts run weekly.", "Revenue bonuses follow targets."),
        start=5,
    ):
        _approve(statement, f"revenue {n}", ["md_finance"])
    _sync(world.extractor)
    finance = _topic_by_slug("revenue", everyone=False)["artifact_id"]
    assert "What everyone knows" not in _artifact_html(finance)
    assert "What everyone knows" not in _artifact_html(_topic_by_slug("revenue")["artifact_id"])
    assert _sync(world.extractor)["rewritten"] == 0


def test_live_brain_pages_are_absent_from_the_preview_sweep(world):
    from src.repositories import artifact_previews_repo

    _sync(world.extractor)
    brain = {_home_of("everyone")["artifact_id"], *(t["artifact_id"] for t in _everyone_topics())}
    assert brain
    missing = {r["artifact_id"] for r in artifact_previews_repo().missing_heads(limit=500, recent_s=3600)}
    assert not brain & missing


def test_brain_pages_carry_origin_not_keyword(world):
    world.add_user("analyst1")
    _sync(world.extractor)
    brain = {_home_of("everyone")["artifact_id"], *(t["artifact_id"] for t in _everyone_topics())}
    rows = [r for r in _listed(world, "analyst1", origin="brain") if r["id"] in brain]
    assert {r["id"] for r in rows} == brain
    assert {r["owner_name"] for r in rows} == {"Agnes Brain"}
    assert {r["origin"] for r in rows} == {"brain"}
    assert not {r["id"] for r in _listed(world, "analyst1", keyword="brain")} & brain


def test_space_is_trashed_when_its_reach_has_no_page(world):
    from app.services.library_sharing import set_shares
    from src.grant_scopes import EVERYONE_TARGET_ID

    _sync(world.extractor)
    finance = _home_of("domain:md_finance")["artifact_id"]
    set_shares(
        resource_type="memory_domain",
        resource_id="md_finance",
        group_ids=[EVERYONE_TARGET_ID],
        actor_id="admin1",
        is_admin=True,
    )
    _sync(world.extractor)
    assert _status(finance) == "trashed"
    assert _status(_home_of("everyone")["artifact_id"]) != "trashed"


def test_reset_trashes_not_purges_and_forgets(world):
    import sqlalchemy as sa

    from src.brain_pages.sync import run_sync_job
    from src.db_pg import get_engine
    from src.repositories import artifacts_repo, brain_pages_repo

    _sync(world.extractor)
    old = _service().create(
        actor=_brain_actor(),
        title="First experiment",
        content={"markdown": "# First experiment\n"},
        visibility="instance",
        instance_audience="everyone",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )["id"]
    owned = {r["id"] for r in artifacts_repo().owned_by([_brain_actor()["id"]])}
    assert old in owned and len(owned) >= 6
    _clear_queued_syncs()
    run_id = brain_pages_repo().start_audit_run("m")
    brain_pages_repo().finish_audit_run(run_id, {"pages": 2, "pages_with_findings": 1})
    result = run_sync_job({"reset": True})
    assert result["reset"] is True and result["trashed"] == len(owned)
    assert result["forgotten"]["brain_topics"] >= 3
    with get_engine().connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM brain_audit_runs")).scalar() == 1
    assert all(_status(a) == "trashed" for a in owned)
    assert artifacts_repo().owned_by([_brain_actor()["id"]]) == []
    assert brain_pages_repo().topics() == [] and brain_pages_repo().areas() == []
    assert _queued_syncs() == 1


def test_reset_keeps_state_when_a_trash_fails_and_the_next_reset_retries(world, monkeypatch):
    from src.artifacts.errors import ArtifactError
    from src.artifacts.service import ArtifactsService
    from src.brain_pages.sync import run_sync_job
    from src.repositories import artifacts_repo, brain_pages_repo

    _sync(world.extractor)
    stuck = _topic_by_slug("revenue")["artifact_id"]
    real = ArtifactsService.trash_result

    def refuse(self, *, actor, artifact_id, authorize=None):
        if artifact_id == stuck:
            raise ArtifactError("trash_failed", 500, "storage down")
        return real(self, actor=actor, artifact_id=artifact_id, authorize=authorize)

    monkeypatch.setattr(ArtifactsService, "trash_result", refuse)
    _clear_queued_syncs()
    failed = run_sync_job({"reset": True})
    assert (failed["reset"], failed["failed"], failed["forgotten"]) == (False, 1, {})
    assert _status(stuck) != "trashed"
    assert _topic_by_slug("revenue")["artifact_id"] == stuck
    assert _queued_syncs() == 0

    monkeypatch.setattr(ArtifactsService, "trash_result", real)
    again = run_sync_job({"reset": True})
    assert (again["reset"], again["failed"], again["trashed"]) == (True, 0, 1)
    assert _status(stuck) == "trashed"
    assert artifacts_repo().owned_by([_brain_actor()["id"]]) == []
    assert brain_pages_repo().topics() == []
    assert _queued_syncs() == 1


@pytest.mark.parametrize("key", [None, "brain-pages-reset"])
def test_admin_reset_request_is_not_deduped_by_a_queued_sync(world, monkeypatch, key):
    from app.worker.kinds import _run_brain_pages_sync
    from app.worker.registry import JOB_KINDS, LIGHT_LANE, JobKind
    from src.brain_pages.sync import SYNC_KIND, request_sync
    from src.repositories import artifacts_repo, jobs_repo

    monkeypatch.setitem(JOB_KINDS, SYNC_KIND, JobKind(name=SYNC_KIND, handler=_run_brain_pages_sync, lane=LIGHT_LANE))
    _sync(world.extractor)
    _clear_queued_syncs()
    request_sync()
    body = {"kind": "brain-pages-sync", "payload": {"reset": True}}
    if key:
        body["idempotency_key"] = key
    response = world.client.post("/api/jobs", json=body, headers=world.admin_headers)
    assert response.status_code == 202, response.text
    job = response.json()["job"]
    queued = jobs_repo().list(status="queued", kind="brain-pages-sync")
    assert len(queued) == 2 and job["id"] in {j["id"] for j in queued}
    result = _run_brain_pages_sync(job["payload"])
    assert result["reset"] is True and result["trashed"] >= 5
    assert artifacts_repo().owned_by([_brain_actor()["id"]]) == []
