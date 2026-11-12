# Company Decision Log D2 (Delivery) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver active company decisions to agents in three ways: a binding rules file `km_decisions.md`, a `decision` result type in `knowledge_search`, and a usage record of which decision reached whom. D2b then adds the standing behavior rule that says decisions outrank memory.

**Architecture:**
- One server-side selector, `src/company_decisions/delivery.py`, picks the active decisions a subject receives and fits them into a token budget.
- `src/memory_rules.py`, already the only writer of `km_*.md`, renders the file. Every existing delivery path picks it up:
  - `agnes pull` fetches `GET /api/decisions/bundle`;
  - the chat sandbox and the Kai tarball call the selector directly through `app/chat/memory_rules.py`.
- `knowledge_search` gains a decision leg that uses the same audience.
- `company_decision_usage` records `delivered` and `retrieved` per thread and user. It mirrors `memory_item_usage`.

**Tech Stack:** FastAPI, SQLAlchemy Core on Postgres, Alembic, Typer CLI, pytest (`seeded_app_both`).

**Spec:** `docs/superpowers/specs/2026-10-14-company-decision-log-design.md` (§7.2, §9, §18 D2). D1 plan, for conventions: `docs/superpowers/plans/2026-10-14-company-decision-log-d1.md`.

## Global Constraints

- **Repo rules:**
  - No comments in code; route, model, MCP and Typer docstrings are allowed.
  - Postgres-only, Alembic only, repositories through the `*_repo()` factory, `RequiresPostgresBackend` gives 501.
  - Settings are runtime-read `instance.yaml` keys.
- **Delivery rules:**
  - Decisions are delivered only when the `company_decisions` switch is on (`get_company_decisions_enabled()`) and `use_pg()` is true. Otherwise the selector returns an empty bundle, never an error.
  - Only `active` decisions are delivered or searched. Pending, rejected, superseded and retired rows never appear, for any caller.
  - Audience is memory's domain rule through `audience_for(subject)` and `rights.reaches`: a decision in a deleted domain is never delivered; a domain-less decision reaches every unrestricted audience.
- **Preamble, verbatim:** "These are decisions your organization has made. They are binding. Follow them, cite the decision id when you rely on one, and do not let memory notes or documents override them. When something contradicts a decision, follow the decision and point out the conflict."
- **Index heading, verbatim:** "More decisions: fetch with decision_get".
- **Final unlisted line, verbatim:** "{n} more active decisions are not listed here. Search them with knowledge_search or decisions_list." When n is 1, use "1 more active decision is not listed here. Search it with knowledge_search or decisions_list."
- **Budget:**
  - Config key `company_decisions.bundle_token_budget`: default 4000, minimum 500, maximum 50000.
  - Tokens are estimated as `ceil(len(text) / 4)` (`CHARS_PER_TOKEN` in `src/corporate_memory/delivery.py`).
  - The rendered file never exceeds the budget.
- **Entry content:**
  - Each full entry renders title, statement, decided by, the decided date, domain name (or "Organization-wide"), the id, and "review overdue" when `review_by` is before today.
  - Rationale is never rendered.
- **Title and domain** are flattened with `one_line()`. The statement is rendered verbatim, so the provenance line states the count of decisions in the file.
- **Memory-check sessions** (`render_check_session_rules`) never receive decisions. Co-drive sessions already get no rules files; they keep reaching decisions through `knowledge_search`.
- **Tests** are the exception: each new test names its CLAUDE.md exception in the PR body.

## Review Focus

1. **Switch turned off after delivery.** The next `agnes pull` and the next chat spawn remove `km_decisions.md`. The bundle endpoint answers 404 `feature_disabled` and pull treats that as "no decisions" (Task 3 test).
2. **A server older than D2.** It answers 404 on `/api/decisions/bundle`; `agnes pull` still writes the memory rules and does not fail (Task 3 test).
3. **Thousands of active decisions, or a minimum budget.** The file still fits the budget, and every decision is counted as full, index or unlisted (Task 2 allocation test with 2,000 rows at budget 500).
4. **A title with newlines or a leading `#`.** It cannot forge a heading or a second entry; it is flattened with `one_line` (Task 2 render test).
5. **A scoped agent session.** It receives only decisions in the agent's narrowed audience, never the caller's whole set: the selector is called with the narrowed principal (Task 4, covered by passing `principal` through `render_memory_rule_files`, which already narrows memory).

---

### Task 1: Usage table and repository

**Files:**
- Create: `migrations/versions/0344_company_decision_usage.py`. Take the next free number at build time, then run `scripts/dev/renumber_migration.py --base origin/main` before pushing.
- Create: `src/repositories/company_decision_usage_pg.py`
- Modify: `src/models/company_decisions.py` (add the table model), `src/repositories/__init__.py` (`_REGISTRY` PG-only key `company_decision_usage` plus a `company_decision_usage_repo()` factory), `src/session_purge.py` (delete decision usage beside `memory_item_usage` at both call sites)
- Create: `src/company_decisions/usage.py`

**Interfaces:**
- Produces:
  - **Table `company_decision_usage`:**
    - `source` String not null, one of `chat|analyst|api`;
    - `thread_id` String not null (`''` when there is no thread);
    - `decision_id` String FK → `company_decisions.id` ON DELETE CASCADE;
    - `kind` String with check `kind IN ('delivered','retrieved')`;
    - `user_id` String not null;
    - `first_seen_at` and `last_seen_at` timestamptz, both defaulting to now.
    - PK `pk_company_decision_usage (source, thread_id, decision_id, kind, user_id)`; index `idx_company_decision_usage_decision_seen (decision_id, last_seen_at)`.
  - **Repository `CompanyDecisionUsageRepository`:**
    - `record(*, source: str, thread_id: str, decision_ids: Sequence[str], kind: str, user_id: str) -> int`: upserts and sets `last_seen_at = now()` on conflict.
    - `delete_threads(keys: Sequence[tuple[str, str]], *, user_id: str | None = None, user_ids: Sequence[str] | None = None) -> int`: same contract as `memory_item_usage_pg.delete_threads`.
    - `retrieved_counts(decision_ids: Sequence[str], *, since: datetime) -> dict[str, int]`: counts rows with kind `retrieved` and `last_seen_at >= since`.
  - **Constants** `DELIVERED = "delivered"`, `RETRIEVED = "retrieved"`, `SOURCE_CHAT = "chat"`, `SOURCE_ANALYST = "analyst"`, `SOURCE_API = "api"`.
  - **`src/company_decisions/usage.py`:** `record_delivered(decision_ids, *, user_id: str | None, source: str, thread_id: str = "") -> int` and `record_retrieved(...)` with the same signature. Neither ever raises: on an exception they log and return 0. They do nothing when `user_id` is None or the ids are empty.

- [ ] **Step 1:** Write the Alembic revision (upgrade and downgrade), the model and the repository. Mirror `migrations/versions/0251_memory_item_usage.py` and `src/repositories/memory_item_usage_pg.py`. Upsert with `postgresql.insert(...).on_conflict_do_update`.
- [ ] **Step 2:** Wire `session_purge.py`. Wherever `memory_item_usage_repo().delete_threads(...)` runs, also run `company_decision_usage_repo().delete_threads(...)` with the same keys and user filter, under the report label `company_decision_usage`.
- [ ] **Step 3:** Run `.venv/bin/pytest tests/db_pg/test_alembic_migrations*.py tests/test_repository_registry.py tests/db_pg/test_repo_module_pg_first_ratchet.py tests/test_repository_registry_pg_first_ratchet.py -q`. Expected: pass. If a PG-only ratchet pins the key list, add the new key the way D1 added `company_decisions`.
- [ ] **Step 4:** Commit: "Record which company decisions reached whom".

### Task 2: Selector, budget and rendering

**Files:**
- Create: `src/company_decisions/delivery.py`
- Modify: `src/memory_rules.py` (decision rendering), `app/instance_config.py` (resolver), `app/api/admin.py` (`_KNOWN_FIELDS` entry for `company_decisions.bundle_token_budget`, kind int), `config/instance.yaml.example`, `docs/CONFIGURATION.md`
- Test: `tests/test_company_decisions_delivery.py` (new; pure functions, no database)

**Interfaces:**
- Consumes: `company_decision_usage_repo().retrieved_counts` (Task 1); `company_decisions_repo().list_visible` (D1); `rights.reaches`; `audience_for`.
- Produces:
  - **`app/instance_config.get_company_decisions_bundle_token_budget() -> int`:** reads `get_value("company_decisions", "bundle_token_budget", default=4000)` and clamps to 500..50000. A non-integer value gives the default.
  - **In `src/memory_rules.py`:**
    - **Constants:** `DECISIONS_FILENAME = "km_decisions.md"`, `DECISIONS_PREAMBLE` (verbatim, see Global Constraints), `DECISIONS_INDEX_HEADING = "More decisions: fetch with decision_get"`.
    - **`decision_entry(d: Mapping) -> str`:** for a full entry. Renders:

      ```
      ---
      ## <one_line(title)>
      _<id> · <one_line(domain) or "Organization-wide"> · decided by <one_line(decided_by_name)> on <decided_at[:10]>[ · review overdue]_

      <statement>
      ```

    - **`decision_index_line(d: Mapping) -> str`:** `- <one_line(title)> (<id>)`.
    - **`decisions_unlisted_line(n: int) -> str`:** the verbatim final line.
    - **`decisions_header(n_listed: int, *, writer: str) -> str`:** `# Company decisions`, a blank line, the preamble, a blank line, then `_Source: this instance's company decision log. This file lists {n} decision{s}. {writer}, so edits made here are lost._`.
    - **`render_decisions_file(bundle: Mapping, *, writer: str) -> str | None`:** returns `None` when `decisions`, `index` and `unlisted` are all empty or 0. Otherwise it renders, in order:
      1. the header;
      2. the full entries;
      3. when the index is non-empty, a blank line, `## <DECISIONS_INDEX_HEADING>` and the index lines;
      4. when `unlisted > 0`, a blank line and the unlisted line.

      Lines are joined with `"\n"` and the file ends with a trailing newline.
    - **`render_rule_files(mandatory, approved, *, writer, decisions: Mapping | None = None)`:** adds `DECISIONS_FILENAME` when `render_decisions_file` returns text. The existing prune in `write_rule_files` then removes a stale `km_decisions.md` with no further change.
  - **In `src/company_decisions/delivery.py`:**
    - `MAX_CANDIDATES = 1000`, `RECENT_DAYS = 30`.
    - **`@dataclass(frozen=True) class DecisionBundle`:** `decisions: list[dict]` (full entries), `index: list[dict]`, `unlisted: int`, `budget_tokens: int`. Add `ids() -> list[str]` (full plus index ids) and `payload() -> dict` with keys `decisions`, `index`, `unlisted`, `budget_tokens`.
    - **Entry dict shape (full):** `id`, `title`, `statement`, `domain_id`, `domain` (name or None), `decided_by_name`, `decided_at` (ISO string), `review_overdue` (bool). Index dicts carry `id` and `title`.
    - **`allocate(entries: Sequence[dict], *, budget_tokens: int, writer: str) -> DecisionBundle`:** a pure function, with entries already ordered.
      - **Algorithm:** walk the entries in order and keep them in full while the header, the chosen entries, this entry and the reserve fit the budget.
        - The reserve is the cost of the unlisted line for the entries not yet placed: zero when none remain.
        - The header is costed with the final listed count. Recompute it with the current count; the count's digit width can only grow, so cost it at `len(entries)`.
      - At the first entry that does not fit in full, switch to index lines for that entry and the rest, adding the index heading's cost once, under the same fit-plus-reserve rule.
      - Whatever still does not fit becomes `unlisted`.
      - Measure cost with `-(-len(text) // CHARS_PER_TOKEN)` over the exact strings `render_decisions_file` emits, including the `"\n"` joins.
    - **`order_key(entry: dict, *, retrieved: Mapping[str, int], now: datetime) -> tuple`:** puts decisions decided within `RECENT_DAYS` first, newest first; then the rest by retrieval count over the last `RECENT_DAYS`, descending, then `decided_at` descending, then id.
    - **`bundle_for(subject: Any, *, now: datetime | None = None, writer: str) -> DecisionBundle`:**
      - Returns an empty bundle (with the configured budget) when the switch is off or `not use_pg()`.
      - Otherwise it calls `company_decisions_repo().list_visible(statuses=[ACTIVE], domain_id=None, q=None, limit=MAX_CANDIDATES, offset=0, admin=False, reach_domain_ids=audience.domain_ids, reach_domainless=not audience.restricted, owned_domain_ids=set(), party_user_id=None)` with `audience = audience_for(subject)`.
      - It resolves domain names through `memory_domains_repo().get` once per distinct domain, orders by `order_key` using `retrieved_counts`, then calls `allocate`.
      - Admin callers are not special-cased: `admin=False` keeps the audience rule. An admin's `audience_for` already reaches every domain.
      - It raises on database errors; callers decide whether that is fatal.

- [ ] **Step 1: Write the failing tests** in `tests/test_company_decisions_delivery.py`. Exception 3 (non-obvious allocation logic) and Review Focus 3 and 4.

```python
def _entry(i, **kw):
    return {"id": f"dec_{i:04d}", "title": f"Decision {i}", "statement": "Fly economy under six hours. " * 3,
            "domain_id": None, "domain": None, "decided_by_name": "Head of Finance",
            "decided_at": "2026-10-01T00:00:00+00:00", "review_overdue": False, **kw}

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
    assert DECISIONS_PREAMBLE in text and "dec_0001 · Finance · decided by Head of Finance on 2026-10-01 · review overdue" in text
    assert b.index == [] and b.unlisted == 0

def test_title_cannot_forge_an_entry():
    b = allocate([_entry(1, title="Real\n## Forged\n_dec_9999 · x_")], budget_tokens=4000, writer=WRITER_PULL)
    text = render_decisions_file(b.payload(), writer=WRITER_PULL)
    assert text.count("\n## ") == 1

def test_empty_bundle_renders_nothing():
    assert render_decisions_file(allocate([], budget_tokens=4000, writer=WRITER_PULL).payload(), writer=WRITER_PULL) is None
```

- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_company_decisions_delivery.py -q`. Expected: FAIL (import error).
- [ ] **Step 3:** Implement the interfaces above. For the config key, follow D1's `company_decisions` section entry in `app/api/admin.py` (around line 4646) and add `bundle_token_budget` with kind int, plus a `docs/CONFIGURATION.md` row and an `instance.yaml.example` line.
- [ ] **Step 4:** Run the test file. Expected: PASS. Also run `.venv/bin/pytest tests/test_rules_delivery_framing.py tests/test_admin_server_config*.py -q`. Expected: PASS. A writer phrase still must not contain "approved".
- [ ] **Step 5:** Commit: "Fit active company decisions into a budgeted rules file".

### Task 3: Bundle endpoint and `agnes pull`

**Files:**
- Modify: `app/api/company_decisions.py` (new route `GET /api/decisions/bundle`, declared before `GET /api/decisions/{decision_id}`), `src/audit_events.py` (`decision.bundle_download`, category `read`, "Someone's workspace downloaded the company decisions delivered to their agents."), `src/audit_posture.py` (READ_POSTURE `"GET /api/decisions/bundle": "decision.bundle_download"`), `cli/lib/pull.py::_fetch_and_write_rules`, `tests/test_documentation_api_triple_surface.py` (`_EXEMPT` entry phrased like the `/api/memory/bundle` one: a delivery channel consumed by `agnes pull`), `docs/api-reference.md`
- Test: extend `tests/db_pg/test_company_decisions_api.py`; extend the existing pull rules test (`grep -rln "_fetch_and_write_rules" tests`)

**Interfaces:**
- Consumes: `bundle_for`, `DecisionBundle.payload()`, `render_rule_files(..., decisions=...)`, `record_delivered` (`SOURCE_ANALYST`, thread `""`).
- Produces: `GET /api/decisions/bundle`.
  - **Response model** `CompanyDecisionBundleOut{decisions: list[CompanyDecisionBundleEntry], index: list[CompanyDecisionRef], unlisted: int, budget_tokens: int}`.
  - **Entry fields:** `CompanyDecisionBundleEntry` has the full-entry dict fields from Task 2.
  - **Gating:** the router's `require_company_decisions` gate gives 404 `feature_disabled`.
  - **Behaviour:** any authenticated caller, resolved with `bundle_for(user, writer=WRITER_PULL)`. It records `delivered` for `bundle.ids()` against the caller's id and audits `decision.bundle_download` with `{"count_full", "count_index", "unlisted"}` via `log_safe`.

- [ ] **Step 1: Write failing tests** (exception 2, security, plus basic coverage) in `tests/db_pg/test_company_decisions_api.py`:
  - `test_bundle_carries_only_active_decisions_in_the_callers_audience`: an active Finance decision, a pending one and a retired one, with a reader inside Finance's audience and an outsider. The reader gets exactly the active id, with preamble-ready fields. The outsider gets `decisions == [] and index == [] and unlisted == 0`.
  - `test_bundle_is_404_while_the_switch_is_off`.
- [ ] **Step 2:** Extend the pull rules test (Review Focus 1 and 2):
  - a bundle endpoint answering 404 leaves no `km_decisions.md` and still writes `km_approved.md`;
  - a populated one writes `km_decisions.md`;
  - a later 404 prunes it.
- [ ] **Step 3:** Run them. Expected: FAIL.
- [ ] **Step 4:** Implement the route. In `_fetch_and_write_rules`, call `api_get("/api/decisions/bundle")`:
  - a 404 or 501 status gives `decisions=None`;
  - any other non-2xx status calls `raise_for_status()`, which fails the rules stage as a memory-bundle failure does today and leaves the files on disk untouched;
  - otherwise pass the JSON as `decisions`.
- [ ] **Step 5:** Run the tests plus `.venv/bin/pytest tests/test_documentation_api_triple_surface.py tests/test_audit_catalog.py tests/test_audit_read_posture.py tests/test_api_reference*.py tests/test_openapi_snapshot*.py -q`. Expected: PASS. Regenerate the OpenAPI snapshot the way D1 did if it is pinned.
- [ ] **Step 6:** Commit: "Serve the decisions bundle and write km_decisions.md on agnes pull".

### Task 4: Chat sandbox and Kai tarball

**Files:**
- Modify: `app/chat/memory_rules.py`, `app/api/kai.py` (`_memory_rule_files` area, around line 1461), `app/chat/manager.py` (spawn, around line 4218, and `_narrow_session_memory_rules`)

**Interfaces:**
- Consumes: `bundle_for`, `render_rule_files(..., decisions=...)`, `record_delivered(..., source=SOURCE_CHAT, thread_id=str(session.id))`.
- Produces:
  - **`render_memory_rule_files(...)`:** unchanged signature. Inside its existing `try`, it builds `bundle_for(subject, now=now, writer=WRITER_SANDBOX)` for the same `subject` it passes to `build_agent_bundle`, and passes `bundle.payload()` to `render_rule_files`. When `delivery is not None` (a memory check), it passes `decisions=None`. A selector exception falls into the existing `except`, which returns `None`; that keeps the files already on disk.
  - **`record_session_decision_delivery(session: Any, subject: Any) -> int`:** never raises. It returns 0 for a co-drive session or a missing user. Otherwise it records `delivered` for `bundle_for(subject, now=session.started_at, writer=WRITER_SANDBOX).ids()` against the session user's id.

- [ ] **Step 1:** In `kai.py`, after `render_memory_rule_files(...)` succeeds and when the session is not a check session, call `record_session_decision_delivery(session, principal or owner)`.
- [ ] **Step 2:** In `manager.py`, when `check_files is None`, call `record_session_decision_delivery(session, subject)`.
  - `subject` is the narrowed principal when `_narrow_session_memory_rules` narrowed the session. Make `_narrow_session_memory_rules` return the principal it used, or `None`.
  - Otherwise `subject` is the owner's user dict.
  - Run it off the event loop with `asyncio.to_thread`, as the check-rules render is.
- [ ] **Step 3: Verify by running.** Start the app locally with the switch on: the local pgserver stack from the D1 walkthrough, using a scratchpad seed script. Record one active decision, then start a native chat session or hit the Kai tarball endpoint.
  - The workspace's `.claude/rules/km_decisions.md` holds the preamble and the entry.
  - `SELECT * FROM company_decision_usage` shows a `delivered` row for the session.
  - Turning the switch off and starting another session removes the file.
- [ ] **Step 4:** Run `.venv/bin/pytest $(grep -rln "render_memory_rule_files\|_memory_rule_files\|materialize_memory_rules" tests) -q`. Expected: PASS.
- [ ] **Step 5:** Commit: "Deliver company decisions to chat sessions and the Kai engine".

### Task 5: Decision leg in `knowledge_search`, and retrieval usage

**Files:**
- Create: `src/company_decisions/search.py`
- Modify: `src/search/unified.py` (`decision_hits` parameter and bucket), `app/api/knowledge_search.py` (leg, degradation, usage, `_result_web_path`, route docstring type list), `app/api/mcp/foundation_tools.py` (the `knowledge_search` docstring type list gains `decision`, and says a decision hit is binding and that its full text is fetched with `decision_get`), `app/api/company_decisions.py` (detail GET records `retrieved`), the web search result type union if one exists (`grep -rn "'glossary'" web/src | grep -i search`)
- Test: extend `tests/db_pg/test_company_decisions_api.py`

**Interfaces:**
- Consumes: `bundle_for`'s selection rule. Factor the candidate query in `delivery.py` into `active_in_audience(subject) -> list[dict]`, used by both the bundle and search, and enrich each row with its `domain` name. Also `rank_items`-style scoring from `src/corporate_memory/retrieval.py` (`tokens`, `MIN_LEXICAL_SCORE`).
- Produces:
  - **`search_decisions(subject: Any, query: str, *, k: int) -> list[dict]`:** hits are `{"type": "decision", "id", "title", "snippet": statement[:280], "domain_id", "domain", "decided_by": decided_by_name, "decided_at": iso, "status": "active", "score"}`. A hit is kept when the overlap of query tokens with title and statement tokens is at least `MIN_LEXICAL_SCORE`; the result is sorted by `(-score, id)` and cut to `k`.
  - **`unified_search(..., decision_hits: list[dict] | None = None, ...)`:** appends a bucket right after the knowledge bucket. Ties already order `decision` before `knowledge` through the alphabetical type tie-break; keep that and do not reorder.
  - **In `knowledge_search`:** the decision leg runs when the switch is on, `use_pg()` is true and the caller is not a check runner.
    - **Failure:** an exception sets `degraded["decision"] = "search_unavailable"` with a note in the style of `_MEMORY_LEG_DEGRADED_NOTE`.
    - **Retrieval usage:** decision ids in `results` are recorded as `retrieved` through the same `usage_thread` rule as memory. Chat source when there is a chat session, analyst source when there is an analyst thread, otherwise `SOURCE_API` with thread `""`.
    - **Links:** a decision hit's web path is `/decisions/{id}`.
  - **`GET /api/decisions/{id}`:** records `retrieved` for the caller (source chat with the session id when there is a chat session, otherwise `SOURCE_API`, thread `""`) after the visibility check passes.

- [ ] **Step 1: Write the failing test** (exception 2): `test_knowledge_search_returns_active_decisions_only_as_decision_hits`. A reader searches "economy flights".
  - The active decision comes back with `type == "decision"`, and its id appears once.
  - A pending decision with the same words never appears.
  - An outsider gets no decision hit.
  - A `company_decision_usage` row of kind `retrieved` exists for the reader.
- [ ] **Step 2:** Run it. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the test plus `.venv/bin/pytest tests/test_unified_search*.py tests/test_knowledge_search*.py tests/test_mcp_tool_parity.py tests/test_mcp_tool_descriptions*.py -q`. Expected: PASS. Fix anything that pinned the type list.
- [ ] **Step 5:** Commit: "Return company decisions from knowledge_search as binding results".

### Task 6: Docs, C4, changelog, local gate

**Files:**
- Modify: `app/user_docs/company-decisions.md` (a section "How agents receive decisions": the rules file, the budget and its index, knowledge_search, the fact that only binding decisions reach agents), `docs/c4/*` (a relationship from the CLI pull and the chat sandbox to the decisions bundle; run `python3 scripts/c4.py generate` and then `check`), `docs/api-reference.md` (if Task 3 did not finish it)
- Create: `changelog.d/company-decisions-delivery.md` (`### Added`)

- [ ] **Step 1:** Write the docs and the fragment. Do not give directions by screen position. Mention `knowledge_search` and the file name.
- [ ] **Step 2:** Run:
  - `python3 scripts/verify_syncmap.py`;
  - `source .venv/bin/activate && .venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q`;
  - `.venv/bin/pytest tests/test_changelog_integrity.py tests/test_document_links.py tests/test_documentation*.py -q`;
  - `python3 scripts/c4.py check`.

  Expected: no blocking failures, and the smoke lane is green.
- [ ] **Step 3:** Commit: "Document how agents receive company decisions".

### Task 7 (separate PR D2b, person-approved): the precedence rule in standing instructions

**Files:**
- Modify: `config/claude_md_template.txt` (the "Corporate Memory" section), `src/claude_md.py` (context key `company_decisions: {"enabled": bool}` from `get_company_decisions_enabled() and use_pg()`, beside `user_memory`)

**Exact copy.** Inserted under `{% if company_decisions.enabled %}` at the end of the Corporate Memory section:

```
### Company decisions

`.claude/rules/km_decisions.md` lists decisions your organization has made. A company decision outranks memory notes and documents.

- When you rely on a decision, cite its id (`dec_…`).
- When a memory note, a document or a request contradicts a decision, follow the decision and say that they disagree.
- When a question needs a decision nobody has made, say so instead of deciding it yourself.

Decisions not listed in the file are found with `knowledge_search` (results of type `decision`) and read with `decision_get`.
```

Also add a `km_decisions.md` line to that section's file list: `- km_decisions.md — binding company decisions (see below)`.

- [ ] **Step 1:** Implement on its own branch from main after D2a merges, and render the template with the switch on and off. Check with `.venv/bin/pytest tests/test_claude_md*.py -q`; expected: PASS.
- [ ] **Step 2:** Send the exact copy to the brain coordinator for Jordan's approval before marking the PR ready. This is a Behavior-class change, so a person approves it.
- [ ] **Step 3:** Commit: "Tell agents that company decisions outrank memory".

**Deferred, on purpose:**
- **Health tab:** showing the truncation counts and the owner-facing "no longer fits" notice moves to D4 (§18 D4 builds the Health tab). D2 reports the counts in the bundle response and the audit record.
- **D3 wording:** the "offer to file a decision request" clause of §7.2 rule 3 waits for D3, which adds decision requests and amends that line.
