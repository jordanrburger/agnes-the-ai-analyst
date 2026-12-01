# People: Light Up Several Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let People's Light up switches combine (OR) on the org chart and the List, with each lit card or row saying which highlights it matches.

**Architecture:** The server takes a list of highlights (`highlight` on reporting-lines, `view` on people search), computes one union, and tags each node or row with the highlights it matched. The web keeps `?hl=` as a comma list, sends every lit highlight, and threads a list instead of one value through the chart and list hooks. CLI and MCP mirror the REST change.

**Tech Stack:** FastAPI, Python 3.13, pytest; React 19, TanStack Router/Query, vitest; typer CLI.

**Spec:** `docs/superpowers/specs/2026-12-01-people-light-up-several-design.md`

## Global Constraints

- OR only; one match set; `highlight_below`, `highlight_total` and reveal count a node once however many highlights it matches.
- `my_unit` (chart) and `everyone`, `my_unit` (List) never combine: repeated with others → 422 (`reporting_lines_highlight_not_combinable`, `people_view_not_combinable`).
- Any refused highlight in the list fails the whole call with today's error for it.
- Payload keys use server names: `highlight_lenses: list[str]` on every node, `matched_views: list[str]` on every search row, both always present, in the fixed order `leads, agents, operations, coverage, access_group, away, needs_fixing`.
- `?hl=` is a comma list in `PEOPLE_HIGHLIGHTS` order; one value parses as today; unknown values dropped; old links keep working.
- Repo rules: no comments in code; one `changelog.d/` fragment; REST × CLI × MCP change together; tests are basic coverage only (CLAUDE.md rule 13).

## Review Focus

- A node that is both a lead and away: counted once in `highlight_below`/`highlight_total` (Task 1 test).
- `?hl=away,leads` (out of order) and `?hl=leads,bogus`: normalise to `leads,away` and `leads` (Task 4 test).
- Non-admin opens `?hl=leads,fixing`: web sends only `leads`, Display shows only Leads lit (Task 4 test on `effectiveHighlights`).
- Turning off the last lit switch leaves `hl` absent from the address, not `hl=` (Task 4 test on `peopleHref`).
- Groups lit with no coloured groups plus Leads: the chart still lights leads (Task 4 test on `chartScope`).

---

### Task 1: Reporting lines take several highlights

**Files:**
- Modify: `src/people/tree.py` (`reporting_lines`, `_highlight` callers, node dict)
- Modify: `app/api/people.py` (`get_reporting_lines` `highlight` param, `access_group` checks, docstring)
- Test: `tests/test_people_reporting_lines_multi.py` (new; use `seeded_app`/`shared_app` per `tests/test_shared_app_contract.py`)

**Interfaces:**
- Produces: `reporting_lines(..., highlights: Sequence[str] = (), ...)` replacing `highlight: str | None`; REST `highlight: list[Literal[...]] = Query(default_factory=list)`; node keys `highlight_lenses: list[str]`; `fix_reason`, `operations_count`, `coverage_reason`, `coverage_detail` filled when their highlight is in the list.
- Constant `LENS_ORDER = ("leads", "agents", "operations", "coverage", "access_group", "away", "needs_fixing")` in `src/people/tree.py`; dedupe and sort `highlights` by it.

- [ ] **Step 1: Write the failing tests**

```python
def test_two_highlights_unite_and_count_once(seeded_app): ...
    # call /api/directory/reporting-lines?highlight=leads&highlight=away&reveal=true
    # pick a seeded lead who is away today
    # assert node["highlight_lenses"] == ["leads", "away"]
    # assert body["highlight_total"] == len(leads | away)
def test_my_unit_does_not_combine(seeded_app):
    # highlight=my_unit&highlight=leads -> 422, detail.error == "reporting_lines_highlight_not_combinable"
def test_refused_member_fails_whole_call(seeded_app):
    # non-admin, highlight=leads&highlight=needs_fixing -> 403 reporting_lines_highlight_forbidden
```

- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_people_reporting_lines_multi.py -q` → FAIL.
- [ ] **Step 3:** In `reporting_lines`, run the refusal checks for each highlight; `include_agents |= bool({"agents","coverage"} & set(highlights))`; for each highlight call `_highlight(...)` and union matches into `matches`, keeping a `lenses: dict[str, list[str]]` per node and the `reasons` of `needs_fixing` and `coverage` separately; with no highlights and a `unit`, call `_highlight(graph, None, unit, …)` as today. `my_unit` stays a single-value lens. REST: `access_group` ids allowed when `"access_group" in highlight`; the two existing 422s keep their codes.
- [ ] **Step 4:** Run the new tests plus `tests/` files that grep `reporting-lines` (`grep -rl "reporting-lines\|reporting_lines" tests`) → PASS.
- [ ] **Step 5:** Commit `feat(people): reporting lines light up several highlights`.

### Task 2: People search takes several views

**Files:**
- Modify: `src/people/search.py` (`search`)
- Modify: `app/api/people.py` (`search_people` `view`, docstring)
- Test: `tests/test_people_search_multi_view.py` (new)

**Interfaces:**
- Produces: `search(..., views: Sequence[str] = ("everyone",), ...)` replacing `view: str`; REST `view: list[Literal[...]] = Query(default=["everyone"])`; every row carries `matched_views: list[str]` (server names `leads, agents, operations, coverage, away`, in that order).
- Ordering: the `operations` sort key applies only when `views == ["operations"]`; `operations_count` and `coverage_reason` are filled when their view is in the list.

- [ ] **Step 1: Write the failing tests**

```python
def test_two_views_unite(seeded_app):
    # view=leads&view=away -> every item has matched_views ⊆ ["leads","away"], non-empty
    # total == |leads ∪ away|
def test_everyone_does_not_combine(seeded_app):
    # view=everyone&view=leads -> 422, detail.error == "people_view_not_combinable"
```

- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** In `search`, build one predicate per view, keep rows matching any, record `matched_views`; `everyone`/`my_unit` alone keep today's branch. Raise a `ValueError`-style `ViewNotCombinable` the route maps to 422.
- [ ] **Step 4:** Run the new tests and existing search tests (`grep -rl "/api/directory/people" tests`) → PASS.
- [ ] **Step 5:** Commit `feat(people): people search keeps rows of several views`.

### Task 3: CLI and MCP mirror

**Files:**
- Modify: `cli/commands/directory.py` (`search --view`, `reporting-lines --highlight`, `_LENSES`/`_VIEWS` checks, line printing of lenses)
- Modify: `app/api/mcp/foundation_tools.py` (`directory_reporting_lines.highlight: list[str] | str`, `directory_search.view: list[...] | str`, docstrings)
- Test: extend an existing CLI directory test only if one already covers `--highlight` (`grep -rl "\-\-highlight" tests`); otherwise none (rule 13).

**Interfaces:**
- Consumes: Task 1 and 2 REST params (repeat `highlight` / `view`).
- Produces: `--highlight` and `--view` are `list[str]` typer options, repeatable; MCP accepts a string or a list and sends repeated params.

- [ ] **Step 1:** Change the options and validation; print each node's `highlight_lenses` after its line when more than one highlight was asked.
- [ ] **Step 2:** Run `python3 scripts/verify_syncmap.py` and `.venv/bin/pytest tests/test_mcp_tool_parity.py -q` → PASS.
- [ ] **Step 3:** Commit `feat(people): CLI and MCP light up several highlights`.

### Task 4: Web model: `hl` is a list

**Files:**
- Modify: `web/src/features/people/peopleView.ts` (`PeopleSearch.hl`, `parsePeopleSearch`, `isLegacyPeopleSearch`, `peopleHref`, `chartGroupHref`)
- Modify: `web/src/features/people/peopleScope.ts`
- Modify: `web/src/features/people/api.ts` (`LinesQuery.highlights`, `PeopleQuery.views`, path builders append repeated params)
- Regenerate: `web/src/api/schema.d.ts` (`pnpm --dir web gen:api`)
- Test: `web/src/features/people/peopleScope.test.ts`, `peopleView.test.ts` (extend existing)

**Interfaces:**
- Produces:
  - `PeopleSearch.hl?: readonly PeopleHighlight[]` (non-empty when present).
  - `hlParam(list) => string`, `effectiveHighlights(search, isAdmin): readonly PeopleHighlight[]` (drops `fixing` for non-admin), `isLit(search, isAdmin, h): boolean`, `toggleHighlight(search, h): PeopleSearch` (adds/removes, keeps order, drops `groups` param when Groups goes off).
  - `includeAgents(search)`: true if agents shown or `agents`/`gaps` lit.
  - `chartScope` returns `{ groups: PeopleGroup[], accessGroups?, unit?, waiting? }` (empty `groups` with no unit = no lens; `my_unit` only when nothing lit and Who is mine).
  - `listScope` returns `{ views: PeopleView[], clients: ClientSource[], unit?, waiting?, unavailable? }`.
  - `LinesQuery.highlights?: readonly string[]` replaces `highlight`; `PeopleQuery.views?: readonly PeopleView[]` replaces `view`.

- [ ] **Step 1: Write the failing tests** (the five Review Focus lines that live here):

```ts
expect(parsePeopleSearch({ view: 'chart', hl: 'away,leads' }).hl).toEqual(['leads', 'away'])
expect(parsePeopleSearch({ view: 'chart', hl: 'leads,bogus' }).hl).toEqual(['leads'])
expect(effectiveHighlights({ hl: ['leads', 'fixing'] }, false)).toEqual(['leads'])
expect(peopleHref(toggleHighlight({ hl: ['leads'] }, 'leads'), 'chart')).not.toContain('hl=')
expect(chartScope({ hl: ['groups', 'leads'] }, { isAdmin: false, mine, coloured: [] }).groups).toEqual(['leads'])
```

- [ ] **Step 2:** `pnpm --dir web exec vitest run src/features/people/peopleScope.test.ts src/features/people/peopleView.test.ts` → FAIL.
- [ ] **Step 3:** Implement; fix every consumer `tsc` flags (`pnpm --dir web typecheck`), mechanically where the next tasks do not own them.
- [ ] **Step 4:** Re-run vitest and typecheck → PASS.
- [ ] **Step 5:** Commit `feat(people): the address holds several lit highlights`.

### Task 5: Display and chart light up several

**Files:**
- Modify: `web/src/features/people/PeopleDisplay.tsx` (switches toggle independently; summary; forced agents; help line under every lit switch)
- Modify: `web/src/features/people/usePeopleChartPage.tsx`, `ReportingTree.tsx`, `useReportingLines.ts`, `orgChartNodes.tsx`, `useGroupsLayer.ts`, `useFixingRows.ts` (thread `groups: PeopleGroup[]`)
- Modify: `web/src/features/people/model.ts` (`LinesNode.highlight_lenses: string[]`)
- Test: `web/src/routes/people/index.test.tsx` (extend: turning on Leads then Away keeps both checked, summary reads "Leads, Agents, Away" style)

**Interfaces:**
- Consumes: Task 4's `effectiveHighlights`, `toggleHighlight`, `chartScope().groups`, `LinesQuery.highlights`.
- Produces: `ChartLens.groups: readonly PeopleGroup[]` replacing `group`; `lensOn` true when `groups.length` or `unit`; note text picks the first lit lens in `LENS_ORDER` that has a line for the node; `muted`/`matchesBelow` unchanged on the union.

- [ ] **Step 1:** Write the failing route test (two switches stay on; trigger summary lists both).
- [ ] **Step 2:** Run it → FAIL.
- [ ] **Step 3:** Display: summary `Display · <Who> · <labels joined ", ">`, or `· N lit` when more than 3. Chart node: when `groups.length > 1` and the node matched, add one quiet soft `Badge` per entry of `highlight_lenses` (Light up label via the existing `CHART_LENS` reverse map) in `badges`. `lensNoun` for several lit: `['match', 'matches']`.
- [ ] **Step 4:** Run vitest for `src/features/people` and `src/routes/people`, then `pnpm --dir web check` → PASS.
- [ ] **Step 5:** Commit `feat(people): Display lights up several on the org chart`.

### Task 6: List keeps rows of several highlights

**Files:**
- Modify: `web/src/features/people/usePeopleListPage.tsx`, `peopleWhy.tsx`, `PeopleTable.tsx` (if columns are built there)
- Test: extend `web/src/routes/people/index.test.tsx` (List with Leads + Away lit shows a lead and an away person, each once)

**Interfaces:**
- Consumes: Task 4's `listScope().views/clients`, `PeopleQuery.views`; Task 2's `matched_views`.
- Produces: `whyColumns(lit, sources): WhyColumn[]` replacing `whyColumn` (one column per lit highlight that has one); with more than one lit, a "Lit for" column listing the matched highlights' labels (server `matched_views` plus the client sources the row came from).

- [ ] **Step 1:** Write the failing route test.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** No clients: today's infinite query with `views`. Clients only: today's client path, merged if both are lit. Clients with views: `searchAll({ q, views, unit, includeAgents }, SEARCH_EVERY_BOUND)` merged with client rows by `key`, sorted by name; truncated when either source is.
- [ ] **Step 4:** Run vitest and `pnpm --dir web check` → PASS.
- [ ] **Step 5:** Commit `feat(people): the List keeps rows of several lit highlights`.

### Task 7: Decision, docs, changelog, local gate

**Files:**
- Modify: `.claude/rules/frontend-decisions.md` (add D102; add `**Superseded in part by D102:**` under D88)
- Modify: `app/user_docs/people.md`
- Create: `changelog.d/people-light-up-several.md`
- Check: `GLOSSARY.md` "Light up"/"highlight" wording

- [ ] **Step 1:** Write D102 (question: "Can several People highlights be lit at once?"; answer from the spec's Design; why: people expected the switches to combine, product owner 2026-12-01).
- [ ] **Step 2:** Local gate: `python3 scripts/verify_syncmap.py`; `.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q`; the new and touched PG test files; `pnpm --dir web check`.
- [ ] **Step 3:** Commit `docs(people): several highlights at once (D102)`; push; open draft PR.
