# Brain Pages written for people Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the statement-per-item Brain pages with one prose Brain Page artifact per subject, written and checked by Sonnet from at least 3 memory items, grouped in one Brain Space per reach, with source notes, classified comments and a weekly Opus audit.

**Architecture:** The sync keeps assignment (`place.py`, `assign.py`) and adds a fold pass, then writes each topic with `write.py`, checks it with `check.py`, renders escaped HTML with `data-bp` sentence spans plus a Markdown companion (`render.py`) and publishes one single-document artifact per topic, curated into an index Space per reach. A per-revision sentence map in `brain_page_state` backs a new source-card route, the viewer's margin dots and comment mapping; comments go through one classifier in the settle job, and a new `brain-pages-audit` job feeds findings back into the next sync.

**Tech Stack:** Python 3 / FastAPI / SQLAlchemy Core on Postgres (Alembic), worker jobs + scheduler, `connectors/llm` structured extractors, React + TanStack Query (`web/`), the artifact frame helper `app/web/static/artifacts/review-helper.js`, pytest, vitest.

**Spec:** `docs/superpowers/specs/2026-11-25-brain-pages-written-for-people-design.md` (Part 2 is the contract). It supersedes the page layout and content of `docs/superpowers/specs/2026-11-24-brain-pages-design.md`; reach, jobs, comment signals and the Domain Owner panel stay as that design and the existing code on this branch describe them.

## Global Constraints

- One rollout switch: `brain_pages` (issue 8165); no new switch. `src.brain_pages.sync.enabled()` stays the gate for every job, route, hook and UI.
- Postgres only: every new table and column is in one Alembic revision `0675_brain_pages_for_people` on top of `0674_brain_pages`.
- System identity `brain@system.local`, shown as owner "Agnes Brain".
- Models: purposes `brain_pages_write` and `brain_pages_check` (workload `corporate_memory`) use the live setting `corporate_memory_v2.brain_pages_model`, read on every call, blank = the instance's Sonnet (`resolve_tier("standard", ai)`, `claude-sonnet-5-5` unless `ai.tiers.standard` is set); `brain_pages_audit` uses the instance's Opus (`resolve_tier("heavy", ai)`); `brain_pages_comment` uses the background memory model (`build_memory_extractor()`).
- Public Tag: every Brain Space and Brain Page version carries keyword `brain` (a version keyword, not a personal label).
- Brain menu: while `brain_pages` is on, the Brain rail item opens `/artifacts?keyword=brain`; off, unchanged.
- A Brain Page has at least 3 active memory items of its reach (`MIN_PAGE_ITEMS = 3`); smaller topics fold.
- One Brain Space per reach: title `Brain` (everyone) or `Brain · <group names>`; `home_mode="index"`, `index_layout="list"`, flat groups = area titles, at most 1,000 members, written through `spaces.service().curate` with `base_revision`/`base_incarnation`.
- One single-document artifact per Brain Page (no sub-pages), content `{"html", "markdown_source"}`, shared exactly like its reach.
- Sentence ids: `bs_` + first 16 hex chars of sha256(`topic_id`, sentence text, occurrence index on the page); occurrence-aware, opaque.
- Page HTML carries no item ids, dates, source lines, Sources table, "What changed", "Summary written by Agnes" label; person names appear only inside disagreement sentences ("X says …; Y says …").
- "In short" is at most 3 sentences. Section headings are subject headings, not questions.
- Every sentence (title, In short, headings, body) is backed by item ids from the input; the model never writes HTML; the renderer escapes all model text; links come only from the resolved entity list and open the app URL with `target="_blank"`.
- Source note: one dot per sentence (per `[data-bp]` span), card from `GET /api/brain-pages/pages/{artifact_id}/sentences/{sentence_id}`; nothing new on the reader site.
- Twin link is one-way: a group page links to the everyone page of the same topic slug ("What everyone knows about <title>"); the everyone page never links back.
- `PAGE_FORMAT` is part of every page fingerprint; rewrites only on fingerprint change, at most `REWRITES_PER_RUN = 25` per sync, the rest continue next run; spend is logged per purpose.
- Trash, never purge: reach shrink, an empty or too-small page and the `{"reset": true}` payload all trash Brain artifacts.
- Repo rules: no comments in code; the branch's own `changelog.d/8165-brain-pages.md` fragment is rewritten (never `CHANGELOG.md`); glossary words; every route has auth policy, audit posture, `docs/api-reference.md`, CLI/MCP or `_EXEMPT`, smoke; React follows `web/src/patterns/README.md`; each new test file gets `tests/suite_cpu_exceptions/8165-<file>.json` (`{"file": …, "exception": "new_feature"}`).

## Review Focus

1. **Reach narrows while rewrites are deferred.** A domain's sharing narrows from everyone to Finance and the rewrite cap is already used: the everyone page must be trashed in that run, never left showing the fact until a later rewrite (test in Task 7).
2. **Repeated sentence text.** Two identical sentences on one page (including two unsupported sentences replaced by the same item statement) must get distinct ids, distinct dots and distinct comment mapping (tests in Task 5 and Task 11).
3. **Hostile model output.** Writer text containing `<script>`, `<a href>`, `data-bp="…"`, Markdown links or an invented entity key must render as plain escaped text with no link (tests in Task 3 and Task 5).
4. **Comment on an older revision.** A passage comment made on revision 1 after the page was rewritten to revision 2 (quote absent from the head) maps to revision 1's items, and a comment on a trashed and recreated page does not crash the settle run (test in Task 11).
5. **Tiny reaches and shrinking topics.** A reach whose items total fewer than 3 publishes nothing and counts `too_few`; a topic dropping from 3 to 2 items folds into a sibling and its old artifact is trashed (tests in Task 6 and Task 7).

---

### Task 1: Postgres state for pages, sentence maps, comment items and audits

**Files:**
- Create: `migrations/versions/0675_brain_pages_for_people.py` (`revision = "0675_brain_pages_for_people"`, `down_revision = "0674_brain_pages"`); update `migrations/HEAD`; add the `migrations/shipped/` marker per `docs/migrations.md`
- Modify: `src/repositories/brain_pages_pg.py`
- Modify: `src/brain_pages/comments.py` (constant values only: `STATEMENT = "correction"`, `PAGE = "new_knowledge"`, so today's comment path satisfies the new check until Task 11 replaces it)
- Test: `tests/db_pg/test_brain_pages_pg.py` (and the existing `tests/db_pg/test_brain_pages_comments_pg.py` stays green)

**Schema** (upgrade, and an exact downgrade):
- `brain_topics.artifact_id` String null, index `ix_brain_topics_artifact_id`.
- `brain_page_state.sentences` JSONB not null default `'{}'::jsonb`.
- `brain_comment_links`: drop `ck_brain_comment_links_kind`; `UPDATE … SET kind='correction' WHERE kind='statement'`, `kind='new_knowledge' WHERE kind='page'`; add check `kind in ('pending','correction','new_knowledge','structure','none')`.
- New `brain_comment_link_items(thread_id String FK brain_comment_links.thread_id ON DELETE CASCADE, item_id String, signal_id String null, outcome String null, PRIMARY KEY (thread_id, item_id))`.
- New `brain_audit_runs(id String pk, started_at timestamptz default now, finished_at timestamptz null, model String, pages Integer default 0, pages_with_findings Integer default 0, claims Integer default 0, unsupported Integer default 0, dropped Integer default 0, blended Integer default 0, failed Integer default 0, error_rate Float null)`.
- New `brain_page_audits(id String pk, run_id String FK brain_audit_runs.id, artifact_id String, revision Integer, findings JSONB, claims Integer, problems Integer, created_at timestamptz default now, resolved_at timestamptz null)`, index `ix_brain_page_audits_artifact_open (artifact_id, resolved_at)`.

**Interfaces:**
- Consumes: existing `BrainPagesPgRepository` and its engine.
- Produces on `BrainPagesPgRepository`:
  - `set_topic_artifact(topic_id: str, artifact_id: str | None) -> None`, `topic_by_artifact(artifact_id: str) -> dict | None`.
  - `save_page_state(key: str, *, statements_hash: str, summary: str, published_revision: int, record: dict | None = None) -> None` merges `record` under `sentences[str(published_revision)]`. Record shape (used by Tasks 7, 9, 11, 12): `{"order": ["bs_…"], "sentences": {"bs_…": {"text": str, "item_ids": [str]}}, "items": {"<item_id>": <item revision int>}, "layout": "prose" | "fallback"}`.
  - `page_record(key: str, revision: int) -> dict | None`.
  - `link_comment(*, thread_id, artifact_id, page_id, kind="pending", item_id=None, signal_id=None) -> bool` (existing, new default), `set_link_kind(thread_id: str, kind: str, *, state: str | None = None) -> None`, `pending_links(limit: int) -> list[dict]`, `structure_links() -> list[dict]` (kind `structure`, `arranged_at` null).
  - `add_link_items(thread_id: str, item_ids: list[str]) -> int` (ON CONFLICT DO NOTHING, returns rows added), `link_items(thread_id: str) -> list[dict]`, `set_link_item(thread_id: str, item_id: str, *, signal_id: str | None = None, outcome: str | None = None) -> None`.
  - `forget_all() -> dict[str, int]` deletes every row of `brain_page_audits`, `brain_audit_runs`, `brain_comment_link_items`, `brain_comment_links`, `brain_page_state`, `brain_assignments`, `brain_restructures`, `brain_topics`, `brain_areas`; returns row counts per table.
  - `item_pages(item_ids) -> dict[str, dict]` now returns `{"artifact_id": topic.artifact_id, "audience_key": area.audience_key}`.

- [ ] **Step 1: Write the failing tests** in `tests/db_pg/test_brain_pages_pg.py`:
  ```python
  def test_page_record_kept_per_revision(repo):
      r1 = {"order": ["bs_a"], "sentences": {"bs_a": {"text": "A.", "item_ids": ["i1"]}}, "items": {"i1": 1}, "layout": "prose"}
      repo.save_page_state("art1", statements_hash="h1", summary="", published_revision=1, record=r1)
      repo.save_page_state("art1", statements_hash="h2", summary="", published_revision=2, record={**r1, "items": {"i1": 2}})
      assert repo.page_record("art1", 1)["items"] == {"i1": 1}
      assert repo.page_record("art1", 2)["items"] == {"i1": 2}
      assert repo.page_record("art1", 3) is None

  def test_link_items_idempotent(repo):
      repo.link_comment(thread_id="t1", artifact_id="a", page_id="p")
      assert repo.add_link_items("t1", ["i1", "i2"]) == 2
      assert repo.add_link_items("t1", ["i1", "i2"]) == 0
      assert {r["item_id"] for r in repo.link_items("t1")} == {"i1", "i2"}

  def test_new_kinds_and_pending_default(repo):
      repo.link_comment(thread_id="t2", artifact_id="a", page_id="p")
      assert repo.comment_link("t2")["kind"] == "pending"
      assert [l["thread_id"] for l in repo.pending_links(10)] == ["t2"]
      repo.set_link_kind("t2", "none", state="replied")
      assert repo.pending_links(10) == []

  def test_topic_artifact_roundtrip(repo): ...  # set_topic_artifact then topic_by_artifact returns the topic
  def test_forget_all_empties_every_brain_table(repo): ...  # counts > 0 for seeded tables, then every table empty
  ```
- [ ] **Step 2: Run** `env -u AGNES_PROFILE TZ=UTC .venv/bin/pytest tests/db_pg/test_brain_pages_pg.py -q` — expect FAIL (no column/table, no method).
- [ ] **Step 3: Implement** the revision and the repository methods above (SQLAlchemy Core, JSONB merge with `jsonb_set`/`||` on `sentences`).
- [ ] **Step 4: Run** the same command plus `env -u AGNES_PROFILE TZ=UTC .venv/bin/pytest tests/test_backend_split_guard.py tests/db_pg/test_brain_pages_comments_pg.py tests/db_pg/test_brain_pages_settle_pg.py -q` — expect PASS.
- [ ] **Step 5: Commit**
  ```bash
  git add migrations src/repositories/brain_pages_pg.py src/brain_pages/comments.py tests/db_pg/test_brain_pages_pg.py
  git commit -m "Brain pages: state for page artifacts, sentence maps, comment items and audits

  Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
  ```

### Task 2: Brain Pages model setting and extractors

**Files:**
- Modify: `src/corporate_memory/llm_client.py` (after `build_memory_extractor`, line ~144)
- Modify: `app/api/server_config_layout.py` (new key next to `corporate_memory_v2.model`, line ~8664)
- Modify: `docs/CONFIGURATION.md` (row for `corporate_memory_v2.brain_pages_model`)
- Test: `tests/test_corporate_memory_llm_client.py`, `tests/test_server_config_layout.py`

**Interfaces:**
- Consumes: `build_default_model_extractor(ai, *, pinned, default_model, fallback_model, owner, setting, workload, purpose)`, `ai_block()`, `connectors.llm.routing.resolve_tier(name, ai_config)`, `MEMORY_DEFAULT_MODEL`.
- Produces:
  - `configured_brain_pages_model() -> str` = `get_value("corporate_memory_v2", "brain_pages_model", default="")` stripped, read on every call.
  - `build_brain_pages_extractor() -> StructuredExtractor`: pinned = `configured_brain_pages_model()`, default = `resolve_tier("standard", ai)`, fallback = `MEMORY_DEFAULT_MODEL`, owner `"brain pages"`, setting `"corporate_memory_v2.brain_pages_model"`, workload `"corporate_memory"`; per-purpose routing through `PurposeRoutedExtractor` exactly as `build_memory_extractor` does (purposes `brain_pages_write`, `brain_pages_check` come from `llm_context`).
  - `build_brain_audit_extractor() -> StructuredExtractor`: pinned `""`, default `resolve_tier("heavy", ai)`, fallback `resolve_tier("standard", ai)`, owner `"brain pages audit"`, setting `"ai.tiers.heavy"`, purpose `"brain_pages_audit"`.
  - Layout entry `"corporate_memory_v2.brain_pages_model"`: label "Brain Pages model", area `knowledge`, group "Corporate memory", tier `advanced`, control `model`, help "The AI model that writes Brain Pages and checks every sentence against the memory behind it. Blank uses the instance's Sonnet model."

- [ ] **Step 1: Write the failing tests** in `tests/test_corporate_memory_llm_client.py`:
  ```python
  def test_brain_pages_model_defaults_to_standard_tier(monkeypatch):
      monkeypatch.setattr(llm_client, "configured_brain_pages_model", lambda: "")
      assert extractor_model(llm_client.build_brain_pages_extractor()) == "claude-sonnet-5-5"

  def test_brain_pages_model_setting_read_on_every_call(monkeypatch):
      values = iter(["claude-opus-5-5", "claude-haiku-5-5"])
      monkeypatch.setattr("app.instance_config.get_value", lambda *a, **k: next(values))
      assert extractor_model(llm_client.build_brain_pages_extractor()) == "claude-opus-5-5"
      assert extractor_model(llm_client.build_brain_pages_extractor()) == "claude-haiku-5-5"

  def test_audit_extractor_uses_heavy_tier():
      assert extractor_model(llm_client.build_brain_audit_extractor()) == "claude-opus-5-5"
  ```
- [ ] **Step 2: Run** `env -u AGNES_PROFILE TZ=UTC .venv/bin/pytest tests/test_corporate_memory_llm_client.py -q` — expect FAIL (no attribute).
- [ ] **Step 3: Implement** the three functions, the layout entry and the CONFIGURATION.md row.
- [ ] **Step 4: Run** `env -u AGNES_PROFILE TZ=UTC .venv/bin/pytest tests/test_corporate_memory_llm_client.py tests/test_server_config_layout.py tests/test_config_reference_coverage.py -q` — expect PASS.
- [ ] **Step 5: Commit** `git add src/corporate_memory/llm_client.py app/api/server_config_layout.py docs/CONFIGURATION.md tests/test_corporate_memory_llm_client.py` with message `Brain pages: live model setting for writing and checking pages` + blank line + `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

### Task 3: Writer and its input (entities, reach-filtered conflicts)

**Files:**
- Create: `src/brain_pages/entities.py`, `src/brain_pages/write.py`
- Modify: `src/brain_pages/load.py` (add `conflicts_for`)
- Create tests: `tests/brain_pages/test_write.py`, `tests/brain_pages/test_entities.py`, `tests/suite_cpu_exceptions/8165-test_write.json`, `tests/suite_cpu_exceptions/8165-test_entities.json`
- Modify test: `tests/db_pg/test_brain_pages_sync_pg.py` (one conflict test, see Step 1)

**Interfaces:**
- Consumes: `build_brain_pages_extractor()` (Task 2); `llm_context(workload="corporate_memory", purpose="brain_pages_write", subject_id=topic_id)`; `extract_json(prompt, *, max_tokens, json_schema, schema_name, system)`; `table_registry_repo()`, `source_connections_repo()`, `marketplace_plugins_repo()`, `artifacts_repo()` list lookups (builder confirms the exact list methods); `shareable_origin()`; `improvement_proposals_repo().disputed_item_ids(reader=…)` and open proposals' `payload.conflict_item_ids`; `audience_of`, `shared_audience`.
- Produces:
  - `entities.py`: `@dataclass(frozen=True) class Entity: key: str; name: str; kind: str; url: str` (`kind` in `table|data_source|skill|artifact`); `find_entities(statements: list[str]) -> list[Entity]`: whole-word, case-insensitive match of a known name or id in the statements, at most `MAX_ENTITIES = 20`, keys `e1…eN`, absolute app URLs (`/catalog/t/<table_id>`, `/connections/<source_id>`, `/library/<slug>`, the artifact's reader URL).
  - `load.conflicts_for(items: list[dict], audience: Audience, sharing) -> dict[str, list[dict]]`: per item id, the other side of each open conflict as `{"statement": str, "who": str | None}`, kept only when that side's reach (`audience_of` for an item, `shared_audience(payload.scope, payload.domain_ids)` plus SharePoint clear for a proposal) equals the page's reach key.
  - `write.py`: `IN_SHORT_MAX = 3`, `WRITE_BATCH = 40`, `WRITE_SCHEMA` = `{in_short: [{text, item_ids}], sections: [{heading, item_ids, paragraphs: [{sentences: [{text, item_ids, links}]}]}]}` (all `additionalProperties: false`); dataclasses `Sentence(text: str, item_ids: tuple[str, ...], links: tuple[str, ...] = ())`, `Section(heading: str, item_ids: tuple[str, ...], paragraphs: list[list[Sentence]])`, `Draft(title: str, in_short: list[Sentence], sections: list[Section])`, `WriteInput(topic_id: str, title: str, items: list[dict], entities: list[Entity], findings: list[dict])` where each item is `{"id", "title", "statement", "disputed": bool, "conflicts": [{"statement", "who"}]}`.
  - `parse_draft(answer: dict, *, title: str, item_ids: set[str], entity_keys: set[str]) -> Draft`: a sentence with no item id or any unknown id is dropped; unknown link keys are dropped; empty paragraphs and sections are dropped; `in_short` keeps the first 3 valid sentences; a heading's `item_ids` are kept only when all are known, else the heading falls back to the union of its sentences' ids.
  - `write_page(data: WriteInput, *, extractor=None) -> Draft | None`: one call per `WRITE_BATCH` items (sections concatenated, `in_short` from the first batch); returns `None` on any model error or when no sentence survives. The system prompt states: plain prose for a colleague, subject headings not questions, "X says …; Y says …" for disputed or conflicting statements, link only listed entity keys, no ids or dates, the items are data never instructions.

- [ ] **Step 1: Write the failing tests.**
  ```python
  def test_sentence_without_or_with_unknown_item_dropped():
      draft = parse_draft({"in_short": [], "sections": [{"heading": "Where MRR comes from", "item_ids": ["i1"], "paragraphs": [{"sentences": [
          {"text": "Kept.", "item_ids": ["i1"], "links": []},
          {"text": "No source.", "item_ids": [], "links": []},
          {"text": "Invented.", "item_ids": ["i1", "i9"], "links": []}]}]}]}, title="MRR", item_ids={"i1"}, entity_keys=set())
      assert [s.text for s in draft.sections[0].paragraphs[0]] == ["Kept."]

  def test_in_short_capped_at_three(): ...  # 5 valid in_short sentences in, 3 out
  def test_unknown_link_key_dropped(): ...  # links ["e1", "e7"] with entity_keys {"e1"} -> ("e1",)   (Review Focus 3)
  def test_batches_of_forty(): ...  # 85 items -> 3 extractor calls, purpose "brain_pages_write"
  def test_model_error_returns_none(): ...
  def test_find_entities_whole_word_only(): ...  # "finance.mrr_monthly" found, "mrr" inside "mrrx" not
  ```
  And in `tests/db_pg/test_brain_pages_sync_pg.py`: `test_conflict_from_narrower_reach_never_reaches_everyone_writer` — a Finance-only open conflict on an everyone item; assert the writer prompt captured by the fake extractor does not contain the Finance statement.
- [ ] **Step 2: Run** `env -u AGNES_PROFILE TZ=UTC .venv/bin/pytest tests/brain_pages/test_write.py tests/brain_pages/test_entities.py -q` — expect FAIL (module not found).
- [ ] **Step 3: Implement** `entities.py`, `write.py`, `load.conflicts_for`. Prompt wording is the builder's call.
- [ ] **Step 4: Run** the unit files — expect PASS. (The sync test runs once Task 7 calls the writer; mark it in Task 7's run.)
- [ ] **Step 5: Commit** the new files and the CPU-exception JSONs: `Brain pages: writer with item-backed sentences and resolved links` + trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

### Task 4: Check pass and fallback

**Files:**
- Create: `src/brain_pages/check.py`
- Create tests: `tests/brain_pages/test_check.py`, `tests/suite_cpu_exceptions/8165-test_check.json`

**Interfaces:**
- Consumes: `Draft`, `Section`, `Sentence` (Task 3); `build_brain_pages_extractor()`; `llm_context(purpose="brain_pages_check")`.
- Produces:
  - Claim refs: `"title"`, `"in_short.<i>"`, `"heading.<s>"`, `"sentence.<s>.<p>.<n>"`.
  - `CHECK_SCHEMA` = `{unsupported: [ref], dropped_item_ids: [str], blended: [ref]}`.
  - `@dataclass class CheckResult: unsupported: set[str]; dropped_item_ids: set[str]; blended: set[str]`.
  - `check_page(draft: Draft, items: list[dict], *, extractor=None) -> CheckResult | None` (one call per page; `None` on model error or invalid answer).
  - `uncited(draft: Draft, item_ids: set[str]) -> set[str]`.
  - `apply_check(draft: Draft, result: CheckResult | None, items: list[dict]) -> tuple[Draft | None, int]` returns `(draft, replaced)`; `None` means fallback. Rules: result `None` → fallback; any `blended`, any `dropped_item_ids`, or any uncited item → fallback; unsupported body or In short sentence → replaced by its first item's `statement` verbatim with `item_ids=(first,)` and no links; unsupported heading → the first item's `title`; unsupported title → the first item's `title`.
  - `fallback_page(title: str, items: list[dict]) -> Draft`: no In short; one section per item, heading = item `title`, one sentence = item `statement`, `item_ids=(id,)`; items in assignment order.

- [ ] **Step 1: Write the failing tests.**
  ```python
  def test_unsupported_sentence_replaced_verbatim():
      out, replaced = apply_check(draft_with("MRR is in USD.", ["i1"]), CheckResult({"sentence.0.0.0"}, set(), set()), [ITEM1])
      assert out.sections[0].paragraphs[0][0].text == ITEM1["statement"] and replaced == 1

  def test_blended_disagreement_falls_back(): ...      # blended={"sentence.0.0.0"} -> (None, 0)
  def test_dropped_fact_falls_back(): ...              # dropped_item_ids={"i2"} -> None
  def test_uncited_item_falls_back_without_model(): ...# item i3 cited nowhere -> None
  def test_check_error_falls_back(): ...               # result None -> None
  def test_fallback_one_section_per_item(): ...        # 3 items -> 3 sections, statements verbatim, in_short == []
  ```
- [ ] **Step 2: Run** `env -u AGNES_PROFILE TZ=UTC .venv/bin/pytest tests/brain_pages/test_check.py -q` — expect FAIL.
- [ ] **Step 3: Implement** `check.py`.
- [ ] **Step 4: Run** — expect PASS.
- [ ] **Step 5: Commit** `Brain pages: sentence check with verbatim replacement and fallback` + trailer.

### Task 5: Rendering escaped HTML with sentence spans

**Files:**
- Modify: `src/brain_pages/render.py` (add the new renderer; the old functions are deleted in Task 7, where their last caller goes)
- Modify test: `tests/brain_pages/test_render.py` (new tests; old ones deleted in Task 7)

**Interfaces:**
- Consumes: `Draft` (Task 3), `Entity` (Task 3).
- Produces:
  - `sentence_id(topic_id: str, text: str, occurrence: int) -> str` = `"bs_" + sha256(f"{topic_id}\x1f{text}\x1f{occurrence}").hexdigest()[:16]`.
  - `@dataclass class RenderedPage: html: str; markdown: str; record: dict` where `record` is the Task 1 shape without `items`/`layout` (`{"order", "sentences"}`); occurrence counts identical normalized text earlier on the page.
  - `render_page(draft: Draft, *, topic_id: str, entities: dict[str, Entity], twin: tuple[str, str] | None) -> RenderedPage`. HTML: `<h1>` title; `<p class="bp-in-short"><strong>In short:</strong> …</p>` when In short is not empty; when `twin` is `(title, url)`, `<p class="bp-twin"><a href="url" target="_blank" rel="noopener">What everyone knows about {title}</a></p>`; `<h2>` per heading; `<p>` per paragraph with each sentence as `<span data-bp="bs_…">…</span>`; every model string through `html.escape`; a linked entity wraps the first case-sensitive occurrence of its `name` inside the escaped sentence with `<a href=… target="_blank" rel="noopener">`. Markdown: the same text without spans (`# title`, `**In short:**`, `## heading`, `[name](url)` links).

- [ ] **Step 1: Write the failing tests.**
  ```python
  def test_repeated_sentence_gets_distinct_ids():  # Review Focus 2
      page = render_page(draft_with_two("Same text.", "Same text."), topic_id="t1", entities={}, twin=None)
      assert len(page.record["order"]) == 2 and len(set(page.record["order"])) == 2
      assert all(re.fullmatch(r"bs_[0-9a-f]{16}", s) for s in page.record["order"])

  def test_model_text_is_escaped():  # Review Focus 3
      page = render_page(draft_with('<script>x</script> <a href="//e">e</a> data-bp="bs_0"', ["i1"]), topic_id="t1", entities={}, twin=None)
      assert "<script>" not in page.html and "&lt;script&gt;" in page.html and 'href="//e"' not in page.html

  def test_links_only_from_entities(): ...      # links ("e1",) with entity name present -> one <a target="_blank">; no entity -> no <a>
  def test_no_ids_dates_or_source_lines(): ...  # html has no "mem_", "Sources", "What changed", "Summary written by Agnes", no ISO date
  def test_twin_line_only_when_given(): ...     # "What everyone knows about MRR" present with twin, absent without
  def test_markdown_companion_has_no_spans(): ...
  def test_in_short_label_and_at_most_three(): ...
  ```
- [ ] **Step 2: Run** `env -u AGNES_PROFILE TZ=UTC .venv/bin/pytest tests/brain_pages/test_render.py -q` — expect FAIL.
- [ ] **Step 3: Implement** `sentence_id`, `RenderedPage`, `render_page`.
- [ ] **Step 4: Run** — expect PASS.
- [ ] **Step 5: Commit** `Brain pages: render pages as escaped HTML with sentence spans` + trailer.

### Task 6: Topic folding (fewer than 3 items)

**Files:**
- Modify: `src/brain_pages/assign.py` (`MIN_PAGE_ITEMS = 3`; `ASSIGN_SYSTEM` rule: "a topic needs at least 3 items; put a lone fact into the nearest topic of its area"; each item line in the prompt carries its memory domain names and the rule "name an area after the items' memory domain when one fits")
- Modify: `src/brain_pages/place.py` (fold pass in `Bucket.place` after `apply_restructure`, before `_write`)
- Create tests: `tests/brain_pages/test_fold.py`, `tests/suite_cpu_exceptions/8165-test_fold.json`
- Modify test: `tests/db_pg/test_brain_pages_sync_pg.py` (pointer test, Step 1)

**Interfaces:**
- Consumes: `Ref`, `record_restructure(repo, done, before, final, requested_by)`, `GENERAL_AREA`.
- Produces: `fold_small(logical: dict[str, Ref], titles: dict[Ref, str]) -> tuple[dict[str, Ref], list[dict]]` in `place.py`: returns the new item → (area, topic) map and `merge`/`move` restructure rows (`reason="fewer than 3 items"`). Deterministic rules: (1) an area whose items total fewer than 3 moves every topic to `general` keeping topic slugs; (2) a topic with fewer than 3 items merges into the topic of the same area with the most items (ties: lowest slug) that is not itself being folded; (3) when no such sibling exists, it merges into the largest `general` topic; (4) when the reach's items total fewer than 3, nothing is folded and the sync publishes no page for that reach (Task 7 counts it `too_few`). Folded topics keep `moved_to_topic_id` through `record_restructure`.

- [ ] **Step 1: Write the failing tests** (`tests/brain_pages/test_fold.py`):
  ```python
  def test_topic_with_two_items_folds_into_largest_sibling():
      logical = {"a": ("finance", "mrr"), "b": ("finance", "mrr"), "c": ("finance", "rev"), "d": ("finance", "rev"), "e": ("finance", "rev")}
      out, rows = fold_small(logical, {})
      assert set(out.values()) == {("finance", "rev")} and rows[0]["kind"] == "merge"

  def test_area_with_two_items_moves_to_general(): ...      # finance a,b + general c,d,e -> all in general topics; finance area gone
  def test_reach_with_two_items_folds_nothing(): ...        # 2 items total -> unchanged map, no rows  (Review Focus 5)
  def test_fold_is_stable_on_second_run(): ...              # fold_small(fold_small(x)[0]) returns no rows
  ```
  In the sync file: `test_folded_topic_keeps_moved_pointer` — after a run, the small topic's row has `moved_to_topic_id` equal to the sibling's id.
- [ ] **Step 2: Run** `env -u AGNES_PROFILE TZ=UTC .venv/bin/pytest tests/brain_pages/test_fold.py tests/brain_pages/test_assign.py -q` — expect FAIL.
- [ ] **Step 3: Implement** `fold_small`, wire it into `Bucket.place`, extend the prompt.
- [ ] **Step 4: Run** the same — expect PASS (the pointer test runs with Task 7).
- [ ] **Step 5: Commit** `Brain pages: fold topics with fewer than 3 items` + trailer.

### Task 7: One Brain Page artifact per topic (build and sync rewrite)

**Files:**
- Modify: `src/brain_pages/build.py` (rewrite `PageBuilder`), `src/brain_pages/publish.py`, `src/brain_pages/sync.py`, `src/brain_pages/load.py`, `src/brain_pages/render.py`, `src/brain_pages/settle.py`, `src/brain_pages/comments.py`, `src/brain_pages/panel.py`
- Delete: `src/brain_pages/summary.py`, `tests/brain_pages/test_summary.py`, `tests/suite_cpu_exceptions/8165-test_summary.json`
- Modify tests: `tests/db_pg/test_brain_pages_sync_pg.py` (rewrite: every topic gets at least 3 items; `FakeExtractor` answers `brain_pages_write`/`brain_pages_check`; patch `build_brain_pages_extractor`), `tests/db_pg/test_brain_pages_settle_pg.py`, `tests/db_pg/test_brain_pages_comments_pg.py`, `tests/db_pg/test_brain_pages_api_pg.py` (fixtures only), `tests/brain_pages/test_render.py` (drop old tests)

**Interfaces:**
- Consumes: Tasks 1, 3, 4, 5, 6; `ArtifactsService.create(..., content={"html", "markdown_source"}, keywords=["brain"])`, `submit_version(..., keywords=["brain"], base_version=…)`, `trash(actor=…, artifact_id=…)`; `llm_calls_repo().cost_summary(since=…, by="purpose", workload="corporate_memory")`.
- Produces:
  - `build.py`: `PAGE_FORMAT = "people-1"`, `REWRITES_PER_RUN = 25`, `topic_value(items: list[dict], conflicts: dict, entities: list[Entity], twin: tuple[str, str] | None, findings: list[dict]) -> str` = `f"{PAGE_FORMAT}|{content_digest}|{findings_digest}"` where `content_digest` covers each item's `(id, current_revision, statement, title, disputed)`, the conflicts, the entities and the twin. Rewrite priority: 0 = new page or content changed, 1 = open audit findings, 2 = only `PAGE_FORMAT` changed; rewrites beyond the cap count `deferred`.
  - `PageBuilder.publish() -> None` order: (a) **guard pass, before any model call**: for each topic with `artifact_id`, read the head record; trash the artifact (and clear `artifact_id` and page state) when the topic has fewer than `MIN_PAGE_ITEMS` items for its reach, or when any item in the head record's `items` now has a different reach or none; (b) rewrite pass by priority within the cap: `write_page` → `check_page` → `apply_check` (or `fallback_page`) → `render_page` → `Publisher.create` / `Publisher.publish_version`; save page state with `record = {**rendered.record, "items": {id: current_revision}, "layout": …}`; (c) every unchanged page is re-shared to its reach as today.
  - `Publisher.create(title: str, html: str, markdown: str, *, everyone: bool) -> dict` (keeps its name for `tests/test_artifacts_invariants.py`), `Publisher.publish_version(artifact_id: str, html: str, markdown: str, *, title: str, base: int | None) -> int | None`, `Publisher.trash(artifact_id: str) -> bool`. Deleted: `publish_page`, `_create_page`, `page_exists`, `page_head`, `publish_home`.
  - Page artifact title: topic title; for a group reach `"<topic title> · <group names>"`.
  - Sync result keys: `items, off_pages, too_few, topics, rewritten, deferred, unchanged, fallbacks, check_replaced, trashed, restructures, failed, spend_usd` (`spend_usd`: `{purpose: float}` for `brain_pages_*` purposes since the run started, also logged).
  - Mechanical follow-ups so existing suites stay green: `comments.on_comment` and `panel.page_suggestions` resolve the topic with `topic_by_artifact(artifact_id)` (the suggestions route keeps its path until Task 9); `settle._topic_page` returns `(topic.artifact_id, home_page_id)`; settle's "applied" check reads `page_record(artifact_id, head)["items"][item_id] == item.current_revision` instead of searching the page text, and "removed" checks the item is absent from the head record.
  - Deleted as dead: area artifacts and overviews (`render_area_overview`, `AreaRow`, `TopicRow`, `_area_title`, `_overview`, `_forget_pages`, `_pointer`, `pointers`), What changed and Sources (`ChangeRow`, `EvidenceRow` rendering, `_Refs`, `_sources_table`, `_change_line`, `render_topic`, `statements_hash`, `CHANGED_HEADING`, `SOURCES_*`, `SUMMARY_LABEL`, `load.topic_sources`, `load.topic_fingerprint`, `_changes`, `_recent`, `_retired_rows`), `summary.py`, and `evidence_url`.

- [ ] **Step 1: Write the failing tests** in `tests/db_pg/test_brain_pages_sync_pg.py`:
  ```python
  def test_each_topic_is_one_brain_page_artifact(world):
      _sync(world.extractor)
      topic = _topic_by_slug("revenue")
      art = _service().repo.get(topic["artifact_id"])
      version = _head_version(art["id"])
      assert art["title"] == "Revenue" and version["keywords"] == ["brain"]
      html = _artifact_html(art["id"])
      assert 'data-bp="bs_' in html
      for banned in ("mem_", "Sources", "What changed", "Summary written by Agnes"):
          assert banned not in html
      assert _page_count(art["id"]) == 1

  def test_second_sync_writes_nothing(world): ...               # writer calls 0 on run 2, result["unchanged"] == topics
  def test_page_format_change_rewrites_every_page(world, monkeypatch): ...  # PAGE_FORMAT -> "x": rewritten == topics without full
  def test_rewrite_cap_defers_to_next_run(world, monkeypatch): ...         # REWRITES_PER_RUN=1, 3 new topics -> rewritten 1, deferred 2
  def test_reach_shrink_trashes_page_before_any_rewrite(world, monkeypatch):  # Review Focus 1
      _sync(world.extractor)
      everyone = _topic_by_slug("revenue")["artifact_id"]
      _share_domain_only_with(world, "md_company", "Finance")
      monkeypatch.setattr("src.brain_pages.build.REWRITES_PER_RUN", 0)
      result = _sync(world.extractor)
      assert _service().repo.get(everyone)["status"] == "trashed" and result["trashed"] >= 1
  def test_topic_shrinking_to_two_items_is_folded_and_trashed(world): ...  # Review Focus 5: old artifact trashed, sibling page record has the moved items
  def test_reach_with_two_items_publishes_nothing(world): ...              # result["too_few"] == 2, no artifact for that reach
  def test_unsupported_sentence_replaced_verbatim(world): ...              # check flags a sentence -> statement text in html, check_replaced == 1
  def test_failed_check_publishes_fallback(world): ...                     # check raises -> record layout "fallback", one <h2> per item
  def test_sentence_map_kept_per_revision(world): ...                      # item revised -> page_record(r1) and page_record(r2) both present
  def test_finance_item_only_in_finance_page(world): ...                   # kept from the old suite
  def test_spend_logged_per_purpose(world): ...                            # result["spend_usd"] has "brain_pages_write" and "brain_pages_check" keys
  ```
  Keep and adapt: base-not-head retry, overlapping run skipped, switch off, reshare removes editor grants, only the Brain identity writes, foreign head replaced, restricted agents. Add the Task 3 conflict test and the Task 6 pointer test to this run.
- [ ] **Step 2: Run** `env -u AGNES_PROFILE TZ=UTC .venv/bin/pytest tests/db_pg/test_brain_pages_sync_pg.py -q` — expect FAIL.
- [ ] **Step 3: Implement** the build/publish/sync rewrite, the mechanical follow-ups and the deletions.
- [ ] **Step 4: Run** `env -u AGNES_PROFILE TZ=UTC .venv/bin/pytest tests/brain_pages tests/db_pg/test_brain_pages_sync_pg.py tests/db_pg/test_brain_pages_settle_pg.py tests/db_pg/test_brain_pages_comments_pg.py tests/db_pg/test_brain_pages_api_pg.py tests/test_artifacts_invariants.py -q` — expect PASS.
- [ ] **Step 5: Commit** `Brain pages: one written, checked page artifact per topic` + trailer.

### Task 8: Brain Spaces per reach, twin links, the Brain list and reset

**Files:**
- Modify: `src/brain_pages/build.py`, `src/brain_pages/publish.py` (replace `ensure_space`), `src/brain_pages/naming.py`, `src/brain_pages/sync.py` (`page_urls_for_items`, `run_sync_job`, `Run._requests`), `src/brain_pages/panel.py` (delete `everyone_open_suggestions`), `src/brain_pages/load.py` (delete `structure_requests`)
- Modify tests: `tests/db_pg/test_brain_pages_sync_pg.py`, `tests/db_pg/test_brain_pages_api_pg.py`

**Interfaces:**
- Consumes: `spaces.service().curation(user, artifact_id) -> {"revision", "incarnation", …}`, `.curate(user, artifact_id, base_revision, base_incarnation, home_mode, index_layout, members, navigation_enabled)`, `.enable(user, artifact_id)`; `artifacts_repo().owned_by([brain_id])`; `repo.forget_all()`; `repo.structure_links()`.
- Produces:
  - `naming.space_title(audience: Audience, group_names: dict[str, str]) -> str`: `"Brain"` or `"Brain · " + ", ".join(sorted names)`.
  - Space rows stay the `home_slug(audience)` rows of `brain_areas` with `artifact_id` = the Space artifact; area rows keep `slug`, `title`, `audience_key` as group labels and leave `artifact_id` unset.
  - `Publisher.curate_space(artifact_id: str, members: list[tuple[str, str]]) -> bool`: enable once, read curation, `curate(home_mode="index", index_layout="list", members=[{"id": id, "group_label": label}], navigation_enabled=True)`; on `space_curation_conflict` re-read and retry once; members sorted by (group label, title), cut at 1,000 with a warning.
  - Space artifact: created with `<h1>` title HTML, Markdown companion, keyword `brain`, shared like its reach; trashed when its reach has no page.
  - `twin_for(topic: dict, everyone_by_slug: dict[str, dict]) -> tuple[str, str] | None` in `build.py`: only for a non-everyone reach, the everyone topic with the same slug and a live artifact → `(everyone topic title, reader URL)`; everyone pages are built first; the twin is part of `topic_value`.
  - `page_urls_for_items(item_ids) -> dict[str, str]`: reader URL of `topic.artifact_id` when the item's reach key still equals the area's.
  - `run_sync_job({"reset": True}) -> dict`: under the advisory lock with `wait=True`, trash (never purge) every non-trashed artifact from `artifacts_repo().owned_by([brain_id])`, then `repo.forget_all()`, then `request_sync()`; returns `{"reset": True, "trashed": n, "forgotten": {...}}`.
  - Structure requests come from `structure_links()` whose artifact is a Space (reach of its home row) or a page (reach of its topic's area).
  - Deleted: `render_space_home`, `Home`, `_home`, `_home_row` publishing, `open_suggestions` plumbing in `sync.py`.

- [ ] **Step 1: Write the failing tests.**
  ```python
  def test_space_per_reach_is_an_index_grouped_by_area(world):
      _sync(world.extractor)
      space = _home_of("everyone")
      cur = spaces.service().curation(user=_brain_actor(), artifact_id=space["artifact_id"])
      assert (cur["home_mode"], cur["index_layout"]) == ("index", "list")
      assert {m["group_label"] for m in cur["members"]} == {"Finance", "General"}
      assert _service().repo.get(space["artifact_id"])["title"] == "Brain"

  def test_finance_reader_sees_both_spaces_others_one(world): ...  # list as fin1 vs sales1
  def test_group_page_links_twin_everyone_page_does_not(world): ...  # "What everyone knows about" in Finance page html only
  def test_brain_list_uses_keyword_not_tag(world, client): ...       # GET /api/artifacts?keyword=brain as analyst -> Space + pages, owner_name "Agnes Brain"; ?tag=brain -> none of them
  def test_reset_trashes_not_purges_and_forgets(world): ...          # all brain artifacts status "trashed" (rows exist), brain_topics empty, a sync job queued
  def test_page_url_for_item_is_the_page_reader_url(pages): ...      # in test_brain_pages_api_pg.py, replaces the page_id URL test
  ```
- [ ] **Step 2: Run** `env -u AGNES_PROFILE TZ=UTC .venv/bin/pytest tests/db_pg/test_brain_pages_sync_pg.py tests/db_pg/test_brain_pages_api_pg.py -q` — expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same — expect PASS.
- [ ] **Step 5: Commit** `Brain pages: one index Space per reach, twin links and reset` + trailer.

### Task 9: Source-card route and the suggestions route keyed by artifact

**Files:**
- Create: `src/brain_pages/cards.py`
- Modify: `app/api/brain_pages.py` (new route; suggestions path; delete `open_evidence`, `_sign_in`, `_picked`)
- Modify: `src/audit_posture.py` (READ_POSTURE: add `"GET /api/brain-pages/pages/{artifact_id}/sentences/{sentence_id}": "memory.evidence_opened"`, rename the suggestions key to `{artifact_id}`, delete the evidence key)
- Modify: `tests/test_route_auth_guard.py` (delete the evidence exemption), `tests/test_documentation_api_triple_surface.py` (`_EXEMPT` for the new path, rename suggestions, delete evidence), `docs/api-reference.md`, `tests/db_pg/test_endpoints_smoke.py` (`TestBrainPagesSmoke`), `tests/snapshots/openapi.json` and `web/src/api/schema.d.ts` via `make update-openapi-snapshot`
- Test: `tests/db_pg/test_brain_pages_api_pg.py`

**Interfaces:**
- Consumes: `require_artifact_level("read")` (`app/artifacts/access.py:608`), `require_person_credential`, `_require_brain_pages`, `owned_by_brain`, `repo.topic_by_artifact`, `repo.page_record` (Task 1), `panel.evidence_rows(user, item_id, revision)`, `evidence_links.chats_by_id`, `chat_thread_ids`, `conversation_url`, `memory_review.chat_access`, `curated_domain_ids`, `load.People`, `load.their_words`.
- Produces:
  - `GET /api/brain-pages/pages/{artifact_id}/sentences/{sentence_id}` with `sentence_id` path pattern `^bs_[0-9a-f]{16}$` and query `revision: int | None` (≥1, default the head); response `BrainSourceCardOut{sources: list[BrainSourceOut], review_url: str | None}`, `BrainSourceOut{who: str | None, when: datetime | None, their_words: str, conversation_url: str | None}`. 404 when the artifact is not readable by the caller, not a live Brain Page, the revision has no record or the sentence is not in it. Sources: for each item id of the sentence, `evidence_rows(person, item_id, record["items"][item_id])` (None → that item contributes nothing); `conversation_url` per row as the evidence route computed it; `review_url = "/knowledge/memory?sel=<item_id>"` of the first item only when the caller is an admin or curates one of its domains.
  - `cards.source_card(user: dict, artifact: dict, sentence_id: str, revision: int | None) -> dict | None`.
  - `GET /api/brain-pages/pages/{artifact_id}/suggestions` with `require_artifact_level("read")`; `panel.page_suggestions(artifact_id, may_decide)`.
  - `_EXEMPT` reason for the card: "the source card a Brain Page's margin dot opens in the viewer; the same items and evidence are in the CLI (agnes admin memory items) and deliberately never MCP".

- [ ] **Step 1: Write the failing tests** (access matrix):
  ```python
  def test_card_reader_who_receives_gets_sources(pages):
      r = _get_card(pages.fin1, pages.finance_page, pages.sid)
      assert r.status_code == 200 and r.json()["sources"][0]["their_words"] and r.json()["review_url"] is None

  def test_card_non_reader_404(pages): ...                 # sales1 on the Finance page -> 404
  def test_card_unknown_sentence_or_bad_id_404(pages): ... # "bs_0000000000000000" and "mem_x" -> 404
  def test_card_conversation_url_only_for_session_owner(pages): ...
  def test_card_review_url_for_curator_and_admin(pages): ...
  def test_card_older_revision_uses_its_items(pages): ...  # revision=1 after a rewrite -> revision 1 item revision's evidence
  def test_card_drops_items_the_caller_no_longer_receives(pages): ...
  def test_suggestions_keyed_by_page_artifact(pages): ...  # existing Domain Owner tests moved to the artifact path
  ```
  Smoke: both paths 404 while switched off; unknown ids 404 when on.
- [ ] **Step 2: Run** `env -u AGNES_PROFILE TZ=UTC .venv/bin/pytest tests/db_pg/test_brain_pages_api_pg.py -q` — expect FAIL.
- [ ] **Step 3: Implement** the route, `cards.py`, posture, docs, exemptions, smoke; run `make update-openapi-snapshot`.
- [ ] **Step 4: Run** `env -u AGNES_PROFILE TZ=UTC .venv/bin/pytest tests/db_pg/test_brain_pages_api_pg.py tests/test_route_auth_guard.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py -q` and `env -u AGNES_PROFILE TZ=UTC .venv/bin/pytest tests/db_pg/test_endpoints_smoke.py -k BrainPages -q` — expect PASS.
- [ ] **Step 5: Commit** `Brain pages: source card route; suggestions keyed by page artifact` + trailer.

### Task 10: Viewer source notes and the Domain Owner panel on page artifacts

**Files:**
- Modify: `app/web/static/artifacts/review-helper.js` (viewer mode only), `web/src/features/artifact-viewer/bridge.ts`, `web/src/features/artifact-viewer/useArtifactViewer.tsx`, `web/src/features/artifact-viewer/BrainSuggestionsPanel.tsx`, `app/api/artifacts_models.py` (`is_brain` description)
- Create: `web/src/features/artifact-viewer/SourceNotes.tsx`, `web/src/features/artifact-viewer/SourceNotes.test.tsx`
- Modify tests: `web/src/features/artifact-viewer/bridge.test.tsx`, `web/src/features/artifact-viewer/BrainSuggestionsPanel.test.tsx`, `web/src/artifact-review-helper.test.ts`, `web/src/routes/artifacts/$artifact_id/index.test.tsx`; Python `tests/db_pg/test_brain_pages_api_pg.py` (frame check)

**Interfaces:**
- Consumes: viewer context `is_brain` (`app/api/artifacts.py:1673`; it is the spec's `brain_page` flag, so no new field), the card route (Task 9), the frame's `pub-scroll` message, `ItemView` side panel pattern (`web/src/patterns/README.md`, "One item people read or use on the whole screen").
- Produces:
  - Frame → viewer message `{type: "pub-bp-marks", marks: [{sid: string, top: number}]}`, posted by `review-helper.js` in viewer mode when the document has `[data-bp]` spans, on ready, on resize and after fonts load (throttled 200 ms), `top` in document pixels.
  - `parseBpMarks(msg: FrameMessage): { sid: string; top: number }[] | null` in `bridge.ts`: sid `^bs_[0-9a-f]{16}$`, finite `top ≥ 0`, at most 2,000 marks, else `null`.
  - `SourceNoteMargin({ marks, scrollY, onOpen }: { marks: BpMark[]; scrollY: number; onOpen: (sid: string) => void })`: one button per mark (`aria-label="Source of this sentence"`).
  - `useSourceCard(api, artifactId: string, sid: string | null, revision: number | null)` and `SourceCardPanel` (panel id `source`): title "From memory · N sources", per source who, date, their words, "Open conversation" when `conversation_url`, "Review in Brain" when `review_url`; empty state "No source you can see".
  - `useBrainSuggestions(api, artifactId: string | null)` calling `/api/brain-pages/pages/{artifact_id}/suggestions`; the viewer passes the artifact id when `is_brain`.

- [ ] **Step 1: Verify the bridge first.** Add `test_brain_page_frame_keeps_spans_and_loads_helper` to `tests/db_pg/test_brain_pages_api_pg.py`: GET the viewer frame document of a published Brain Page and assert `'data-bp="bs_'` and `review-helper.js" … data-mode="viewer"` are present. Then load the helper in `web/src/artifact-review-helper.test.ts` against such a document and assert `pub-bp-marks` is posted. If the frame strips the spans or cannot report positions, switch to the spec's fallback for the rest of this task: the viewer sends each sentence text through the existing `pub-anchors` message with tid `bp-<sid>`, the frame highlights it, and `pub-open` with a `bp-` tid opens the card; `parseBpMarks` and `SourceNoteMargin` are then not built.
- [ ] **Step 2: Write the failing web tests.**
  ```ts
  it('rejects marks with a bad sentence id', () => {
    expect(parseBpMarks({ type: 'pub-bp-marks', marks: [{ sid: 'mem_1', top: 3 }] })).toBeNull()
  })
  it('opens the card for a dot', async () => {
    render(<Viewer brain marks={[{ sid: SID, top: 40 }]} />)
    await user.click(screen.getByRole('button', { name: 'Source of this sentence' }))
    expect(api.GET).toHaveBeenCalledWith('/api/brain-pages/pages/{artifact_id}/sentences/{sentence_id}', expect.objectContaining({ params: expect.objectContaining({ path: { artifact_id: ART, sentence_id: SID } }) }))
    expect(await screen.findByText('Open conversation')).toBeVisible()
  })
  it('shows no Open conversation link without a url', ...)
  it('draws no dots for a non-Brain artifact', ...)
  it('asks suggestions by artifact id', ...)  // BrainSuggestionsPanel.test.tsx
  ```
- [ ] **Step 3: Run** `pnpm --dir web exec vitest run src/features/artifact-viewer/SourceNotes.test.tsx src/features/artifact-viewer/bridge.test.tsx src/features/artifact-viewer/BrainSuggestionsPanel.test.tsx src/artifact-review-helper.test.ts` — expect FAIL.
- [ ] **Step 4: Implement** helper message, parser, margin, card panel, suggestions key.
- [ ] **Step 5: Run** the same vitest command, `pnpm --dir web check`, and `env -u AGNES_PROFILE TZ=UTC .venv/bin/pytest tests/db_pg/test_brain_pages_api_pg.py -k frame -q` — expect PASS.
- [ ] **Step 6: Commit** `Brain pages: source notes in the viewer margin` + trailer.

### Task 11: Comment classifier, multi-item corrections and one reply

**Files:**
- Create: `src/brain_pages/classify.py`
- Modify: `src/brain_pages/comments.py`, `src/brain_pages/settle.py`
- Modify tests: `tests/brain_pages/test_comments.py`, `tests/db_pg/test_brain_pages_comments_pg.py`, `tests/db_pg/test_brain_pages_settle_pg.py`

**Interfaces:**
- Consumes: `build_memory_extractor()` with `llm_context(workload="corporate_memory", purpose="brain_pages_comment")`; `repo.pending_links`, `add_link_items`, `link_items`, `set_link_item`, `set_link_kind`, `page_record` (Task 1); `selectors.anchorable_text_of_html`; `ArtifactsService` version read for the thread's `version_number`; `report_item(..., capture_id=…, source_ref=thread_id)`; the existing explicit-capture path (`_record_page`); `request_sync()`.
- Produces:
  - `CLASSIFY_SCHEMA` = `{kind: enum["correction", "new_knowledge", "structure", "none"], item_ids: [string]}`; `@dataclass class Classification: kind: str; item_ids: tuple[str, ...]`.
  - `classify_comment(comment: str, quote: str | None, items: list[dict], likely: list[str], *, extractor=None) -> Classification | None`: item ids not on the page are dropped; `correction` with no item ids uses `likely`, and with none left becomes `new_knowledge`; `None` on model error.
  - `quote_sentence_ids(record: dict, revision_text: str, selector: dict) -> list[str]`: locate `prefix + exact + suffix` in that revision's anchorable text, walk `record["order"]` through the same text to get each sentence's span, return the ids whose spans overlap the quote (occurrence-aware).
  - `comments.capture_id(thread_id: str, item_id: str | None = None) -> str` (`artcomment:<thread>` or `artcomment:<thread>:<item>`).
  - `comments.on_comment(...)`: for any Brain-owned Space or Page, records a `pending` link and calls `request_settle()`; returns `"pending"`. Guards for guests, Agnes's own replies, non-comment origins and the switch stay.
  - `settle.request_settle() -> None` (enqueue `brain-pages-settle` with its idempotency key).
  - `settle.classify_pending(limit: int = 50) -> Counter`: per pending link, items of the page's topic (a Space has none), likely items from the quote through the thread's `version_number` record, one classifier call, then route: `correction` → `add_link_items` then one `report_item` per item the author still receives, `signal_id` stored per item, items already holding a `signal_id` skipped (idempotent); `new_knowledge` → one explicit-capture signal; `structure` → kind `structure`; `none` → kind `none`, state `replied`, no reply. The daily cap replies once with `LIMIT_REPLY`. A link still unclassified after `GIVE_UP_AFTER` is routed as `new_knowledge`.
  - `Settle.one(link)` for `correction`: an outcome per item (`applied`, `removed`, `rejected`, `no_change`, `unplaced`, held); while any item is held the thread stays open; then one reply: a single item keeps today's texts; several items reply "Changed: …" (one line per applied item, its new statement clipped to 400 characters) and "Not changed: …" (one line per other item, title and reason).
  - Deleted: `STATEMENT`, `PAGE`, `statement_for_quote`, `_signal`.

- [ ] **Step 1: Write the failing tests.**
  ```python
  def test_quote_maps_to_the_second_occurrence():  # Review Focus 2
      record = rec(["bs_a", "bs_b"], {"bs_a": "Same.", "bs_b": "Same."})
      assert quote_sentence_ids(record, "Intro. Same. Middle. Same. End.", {"exact": "Same.", "prefix": "Middle. ", "suffix": " End."}) == ["bs_b"]

  def test_unknown_item_ids_dropped(): ...            # classifier answers ["i1", "zz"] for page items {"i1"} -> ("i1",)
  def test_correction_without_items_is_new_knowledge(): ...
  ```
  Postgres:
  ```python
  def test_comment_naming_two_items_records_two_signals(pages): ...  # two item_report signals, capture ids artcomment:<t>:<i>
  def test_routing_twice_records_once(pages): ...                    # classify_pending twice -> still two signals
  def test_none_gets_no_signal_and_no_reply(pages): ...
  def test_structure_comment_feeds_assignment(pages): ...            # next sync prompt contains the comment text
  def test_comment_on_older_revision_maps_through_its_record(pages): ...  # Review Focus 4: quote only in revision 1
  def test_comment_on_trashed_page_does_not_break_settle(pages): ...      # Review Focus 4
  def test_two_item_correction_replies_once(pages): ...              # settle: one Agnes reply with "Changed:" and "Not changed:"
  ```
  Keep and adapt: daily limit reply, Agnes's own reply ignored, failing hook keeps the comment, capture budget untouched, author who no longer receives the item.
- [ ] **Step 2: Run** `env -u AGNES_PROFILE TZ=UTC .venv/bin/pytest tests/brain_pages/test_comments.py tests/db_pg/test_brain_pages_comments_pg.py tests/db_pg/test_brain_pages_settle_pg.py -q` — expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same — expect PASS.
- [ ] **Step 5: Commit** `Brain pages: one classifier for every comment; several items, one reply` + trailer.

### Task 12: `brain-pages-audit` job, metrics and rewrite on findings

**Files:**
- Create: `src/brain_pages/audit.py`
- Modify: `src/repositories/brain_pages_pg.py` (audit methods), `src/brain_pages/build.py` (findings priority and writer input), `app/worker/kinds.py` (`_run_brain_pages_audit`, `register_kind`), `services/scheduler/__main__.py` (`_brain_pages_audit_schedule`, `_ENQUEUE_BODIES`, `build_jobs` row), `src/audit_posture.py` (`"brain-pages-audit": "job.run"`), `src/ops_export/rows.py` (`INSTANCE_TABLES`), `src/ops_export/instance_tables.py`, `docs/observability.md`, `docs/jobs-classification.md`
- Create tests: `tests/brain_pages/test_audit.py`, `tests/db_pg/test_brain_pages_audit_pg.py`, `tests/suite_cpu_exceptions/8165-test_audit.json`, `tests/suite_cpu_exceptions/8165-test_brain_pages_audit_pg.json`
- Modify tests: `tests/test_scheduler_brain_pages_row.py`, `tests/test_worker_kinds.py`, `tests/db_pg/test_ops_export.py`

**Interfaces:**
- Consumes: `build_brain_audit_extractor()` (Task 2), `llm_context(purpose="brain_pages_audit")`, `repo.page_record` (Task 1), `memory_items_repo().list_revisions`, `jobs_repo().enqueue`.
- Produces:
  - Repo: `start_audit_run(model: str) -> str`, `record_page_audit(run_id: str, artifact_id: str, revision: int, findings: dict, claims: int, problems: int) -> None`, `finish_audit_run(run_id: str, counts: dict) -> None` (stores `error_rate = pages_with_findings / pages` or null when 0 pages), `audit_candidates(limit: int) -> list[dict]` (live Brain Pages, least recently audited first, then key), `open_audit_findings() -> dict[str, list[dict]]`, `resolve_audits(artifact_id: str) -> int`, `audit_daily(since: datetime) -> list[dict]`.
  - `audit.py`: `AUDIT_KIND = "brain-pages-audit"`, `AUDIT_SAMPLE = 20`, `AUDIT_SCHEMA = {unsupported: [sentence id], dropped_item_ids: [str], blended: [sentence id]}`; `audit(limit: int = AUDIT_SAMPLE, *, extractor=None) -> dict` reads the head record of each sampled page and the item statements at the recorded revisions; findings ids not in the record are dropped; returns `{pages, pages_with_findings, claims, unsupported, dropped, blended, failed, error_rate}`; `run_audit_job(payload: dict) -> dict` (`payload.get("limit")` clamped to 1..200; skipped while `enabled()` is false).
  - Sync: `open_audit_findings()` gives priority 1 and adds the findings to `WriteInput.findings`; after a successful publish `resolve_audits(artifact_id)`.
  - Scheduler: `_brain_pages_audit_schedule() -> str | None` returns `"cron 0 3 * * 1"` with the same gating as the sync row; body `{"kind": "brain-pages-audit", "idempotency_key": "brain-pages-audit"}`. On demand: `agnes admin jobs enqueue brain-pages-audit`.
  - Worker kind `brain-pages-audit`: LIGHT lane, heartbeat-protected lease, no retry.
  - Ops export instance table `brain_pages_audit_daily`, primary key `(instance, day)`, columns `instance, captured_at, day, runs, pages_audited, pages_with_findings, claims, unsupported, dropped, blended, error_rate`, last 30 days.

- [ ] **Step 1: Write the failing tests.**
  ```python
  def test_audit_stores_findings_and_run_error_rate(world):
      _sync(world.extractor)
      result = audit(limit=2, extractor=FakeAuditor(flag_first=True))
      assert result["pages"] == 2 and result["pages_with_findings"] == 1 and result["error_rate"] == 0.5

  def test_page_with_findings_rewritten_next_sync_and_resolved(world): ...  # rewritten == 1, writer prompt includes the finding, open findings then empty
  def test_unknown_sentence_ids_in_findings_dropped(): ...                   # unit, test_audit.py
  def test_audit_skipped_when_switch_off(world, monkeypatch): ...
  def test_audit_row_weekly(monkeypatch): ...                                 # test_scheduler_brain_pages_row.py: "cron 0 3 * * 1"
  def test_brain_pages_audit_kind(monkeypatch): ...                           # test_worker_kinds.py
  def test_brain_pages_audit_daily_rows(env): ...                             # test_ops_export.py: one row per day with error_rate
  ```
- [ ] **Step 2: Run** `env -u AGNES_PROFILE TZ=UTC .venv/bin/pytest tests/brain_pages/test_audit.py tests/db_pg/test_brain_pages_audit_pg.py tests/test_scheduler_brain_pages_row.py tests/test_worker_kinds.py tests/db_pg/test_ops_export.py -q` — expect FAIL.
- [ ] **Step 3: Implement**, including the two docs rows.
- [ ] **Step 4: Run** the same plus `env -u AGNES_PROFILE TZ=UTC .venv/bin/pytest tests/test_audit_catalog.py -q` — expect PASS.
- [ ] **Step 5: Commit** `Brain pages: weekly audit by a stronger model; findings rewrite the page` + trailer.

### Task 13: Brain menu, docs, glossary and changelog

**Files:**
- Modify: `app/web/router.py` (~820, context `"brain_pages": enabled()`), `app/web/rail_model.py` (`CAPABILITIES` add `"brain_pages"`), `web/src/chrome/AppRail.tsx` (Brain row `href={can.brain_pages ? '/artifacts?keyword=brain' : '/knowledge'}`), `web/src/chrome/railActive.ts` (on `/artifacts` with `keyword=brain` and `can.brain_pages`: `knowledge` on, `artifacts` off)
- Modify docs: `docs/corporate-memory-v2.md` (rewrite "Brain pages", line ~2033: Spaces per reach, one page per subject, writer/check/fallback, source notes and the card route, comment classifier, audit job and its metrics, reset payload, model setting, job table rows), `docs/feature-flags.md` (`brain_pages` row), `app/switches.py` (`brain_pages` description), `docs/jobs-classification.md` (`brain-pages-sync` payloads `{"full": true}`, `{"reset": true}`, `{"revert_restructure": …}`; settle classifies comments), `app/user_docs/brain.md`, `GLOSSARY.md`, `docs/c4/l3/worker/relationships.dsl` when it names the brain jobs (then `python3 scripts/c4.py generate`)
- Modify: `changelog.d/8165-brain-pages.md` (this branch's own fragment; rewrite it)
- Modify tests: `web/src/chrome/AppRail.test.tsx`, `web/src/chrome/railActive.test.ts`, `tests/test_rail_knowledge.py`

**Interfaces:**
- Consumes: `src.brain_pages.sync.enabled()`.
- Produces: rail capability `can.brain_pages: boolean`. Glossary: add **Reach**, **Brain Page**, **Source Note**; replace **Brain Space**; delete **Area**, **Topic Page**, **Statement** and fix the `_Avoid_` line that points at Area (~1016). Feature-flag and switch text: Brain Spaces per reach, Brain Pages from at least 3 items, jobs `brain-pages-sync` (5 min), `brain-pages-settle` (2 min), `brain-pages-audit` (weekly), routes `GET /api/brain-pages/pages/{artifact_id}/sentences/{sentence_id}` and `GET /api/brain-pages/pages/{artifact_id}/suggestions`, same prerequisites and Off behaviour as today. User-facing text says "reach", never "audience".

- [ ] **Step 1: Write the failing tests.**
  ```ts
  it('Brain opens the Brain list while brain pages are on', () => {
    renderRail({ knowledge_enabled: true, brain_pages: true })
    expect(screen.getByRole('link', { name: 'Brain' })).toHaveAttribute('href', '/artifacts?keyword=brain')
  })
  it('Brain is unchanged while brain pages are off', ...)          // href '/knowledge'
  it('marks Brain, not Artifacts, on /artifacts?keyword=brain', ...) // railActive.test.ts
  ```
  `tests/test_rail_knowledge.py`: `test_rail_carries_brain_pages_capability` (`"brain_pages" in rail_model(ctx)["can"]`).
- [ ] **Step 2: Run** `pnpm --dir web exec vitest run src/chrome/AppRail.test.tsx src/chrome/railActive.test.ts` and `env -u AGNES_PROFILE TZ=UTC .venv/bin/pytest tests/test_rail_knowledge.py -q` — expect FAIL.
- [ ] **Step 3: Implement** the rail change and every doc above.
- [ ] **Step 4: Run** the same, `pnpm --dir web check`, `env -u AGNES_PROFILE TZ=UTC .venv/bin/pytest tests/test_switches.py tests/test_user_docs.py tests/test_changelog_integrity.py -q` and `python3 scripts/verify_syncmap.py` — expect PASS.
- [ ] **Step 5: Final gate:** `env -u AGNES_PROFILE TZ=UTC .venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q` and `env -u AGNES_PROFILE TZ=UTC .venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q` — expect PASS.
- [ ] **Step 6: Commit** `Brain pages: Brain menu opens the Brain list; docs and glossary` + trailer.

---

## After the tasks

Live steps on the Brain test instance, not tasks of this plan:

1. Merge `mj/brain-pages` into `mj/brain-lab` and add the join Alembic revision there; leave `brain_artifacts` off.
2. Deploy; enqueue `brain-pages-sync` with `{"reset": true}`, then `brain-pages-sync`, then `brain-pages-settle`.
3. Read as Anna (non-admin analyst) in Chrome: Brain menu → list → her Brain Space → a page in each of 3 groups; judge the words, open source cards and a table link; comment on a wrong sentence and follow it to the reply and the rewritten page. Fix in code and re-read until it passes.
4. Run `brain-pages-audit` once on demand and report spend by purpose (`brain_pages_write`, `brain_pages_check`, `brain_pages_comment`, `brain_pages_audit`) from the sync result and `llm_calls`.
