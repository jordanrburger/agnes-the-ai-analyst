# People page rework and chart lenses (W7) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Two-tab People page (Org chart, List) with shared views that filter the list and highlight the chart, a Unit filter, a person panel, an export dialog, and the server lenses behind them.

**Architecture:** `src/people/tree.py` computes lens matches, counts below each card and reveal paths on the graph it already builds per call; the reporting-lines route, the CLI and the MCP tool expose the same parameters. The web reuses `IndexPage` (with its `aside` for the person panel), extends the `OrgChart` pattern (muted cards, summary slot, export dialog; compact, colour toggle and crumbs removed) and deletes the Units tab and the focus view.

**Tech Stack:** Python 3.12, FastAPI, Postgres repos; React 19, TanStack Router/Query, `@keboola/design`, Vitest.

**Spec:** `docs/superpowers/specs/2026-11-16-people-chart-highlights-design.md`

## Global Constraints

- Everything sits under the existing `people` rollout switch; no new switch, no migration.
- No comments in code (rule 2); one `changelog.d/` fragment; user docs, GLOSSARY "Needs fixing" and D84 in the same PR.
- Lens names on the wire: `my_unit`, `leads`, `agents`, `needs_fixing`. UI words: Everyone, My unit, Leads, Agents, Needs fixing. Tabs: Org chart, List.
- `REVEAL_PAGE = 200`. Unit paths use ` / ` between levels, exactly as `GET /api/directory/people?unit=`.
- `needs_fixing` is allowed only when `app.auth.access.is_admin_session(user)` is true (admin rights active), not `sees_private_agents`.
- Refusal envelope: `{"detail": {"error": <code>, "message": <sentence with the next step>}}`.
- Shared patterns are extended inside their existing files (D47 step 3); no new component file under `web/src/patterns/` (the export dialog lives in `OrgChart.tsx`).
- Local runs: only the touched test files and `scripts/verify_syncmap.py`, never `pytest tests/ -n auto`; `pnpm --dir web check` once web changed.
- Work in `.worktrees/w7-highlights` on branch `zdeneksrotyr-teag-1705-w7-chart-highlights`; stage explicit paths; no `git stash`.

## Review Focus

1. A viewer who may not see an agent: `highlight_below` and `highlight_total` for `agents` must not count it (D81). Test in Task 1.
2. Someone whose manager is in `people.hidden_groups`: not a Needs fixing match, and no hidden person in any count. Test in Task 1.
3. `my_unit` count on the chart equals the list's `view_counts.my_unit` for the same caller and data. Test in Task 1.
4. An old link (`view=units&unit=Finance`, `layout=focus`, `show=agents`, `agents=true`) lands on the right tab with the right state instead of a 404 or an empty page. Test in Task 4.
5. Export with "only highlighted" while no lens is on, or "branch" with no selected card: the choice is disabled with its reason, never an empty file. Test in Task 3.

---

### Task 1: Lenses in the reporting-lines tree and route

**Files:**
- Modify: `src/people/tree.py` (`_Graph`, `_person_nodes`, `reporting_lines`)
- Modify: `app/api/people_models.py` (`ReportingLinesNode`, `ReportingLines`)
- Modify: `app/api/people.py` (`get_reporting_lines`)
- Test: `tests/db_pg/test_people_api_pg.py` (new class `TestReportingLinesHighlights`, reusing `_client`, `_import`, `_seed_directory`, `_auth`)

**Interfaces:**
- Produces in `src/people/tree.py`:
  - `HIGHLIGHTS: tuple[str, ...] = ("my_unit", "leads", "agents", "needs_fixing")`, `REVEAL_PAGE = 200`
  - `class HighlightRefused(Exception)` with attributes `code: str`, `status: int`, `message: str`
  - `reporting_lines(user, *, root, depth, focus, include_agents, agents_visible, admin, roots_offset=0, highlight: str | None = None, unit: list[str] | None = None, reveal: bool = False, reveal_offset: int = 0, fixer: bool = False) -> dict`
  - `_Graph.manager_hidden: set[str]` (node ids of people whose manager is hidden)
- Produces on the wire: node fields `highlight_match: bool`, `highlight_below: int`, `fix_reason: Literal["manager_not_listed","manager_cycle","deactivated","not_reported","no_manager","accountable_not_listed"] | None`; answer fields `highlight_total: int`, `highlight_revealed: int`; query params `highlight`, `unit`, `reveal`, `reveal_offset`.

- [ ] **Step 1: Write the failing tests** in `TestReportingLinesHighlights`, each building on `_seed_directory` (admin@test.com CFO in Finance; analyst@test.com in Finance / Controlling and petra@test.com in Finance / Treasury, both under admin) plus `users_repo().create(...)`/`_import` additions where named:
  - `test_leads_marks_managers_and_counts_them_below`: `highlight=leads&depth=0` → the admin node has `highlight_match` true and `highlight_below == 0`; with `depth=5`, analyst and petra have `highlight_match` false; `highlight_total == 1`.
  - `test_my_unit_matches_the_lists_count`: analyst token, `highlight=my_unit&depth=5` → only analyst matches; `highlight_total` equals `GET /api/directory/people?view=my_unit` `view_counts.my_unit`.
  - `test_unit_narrows_any_lens_and_alone_is_the_lens`: `unit=Finance / Treasury` with no highlight → only petra matches; `highlight=leads&unit=Finance / Treasury` → `highlight_total == 0`.
  - `test_agents_counts_only_agents_the_reader_may_see`: an agent owned by analyst, private to its owner; petra's `highlight=agents&depth=0` → admin `highlight_below == 0`; analyst's → `1`.
  - `test_needs_fixing_reasons_and_hidden_managers`: import `lone@test.com` (no manager, no reports), `orphan@test.com` with `manager_email` not in the directory, `kid@test.com` whose manager is a member of a hidden group (set `people.hidden_groups` via `_set_switches(sections=...)`); admin token `highlight=needs_fixing&depth=1` → `fix_reason` is `no_manager` for lone, `manager_not_listed` for orphan, `kid` is not a match, admin (top with reports) is not a match.
  - `test_refusals_carry_a_message`: analyst `highlight=needs_fixing` → 403 `reporting_lines_highlight_forbidden`; a caller outside the directory `highlight=my_unit` → 409 `reporting_lines_view_unavailable`; `highlight=nope` → 422; every 4xx body has `detail.message` (except 422).
  - `test_reveal_opens_paths_to_matches_in_pages`: import 3 extra reports under petra; `highlight=leads&depth=0&reveal=true` → nodes include admin and petra and `highlight_revealed == 2`; `reveal_offset=1` → `highlight_revealed == 1`.
- [ ] **Step 2: Run them and see them fail**
  Run: `.venv/bin/pytest tests/db_pg/test_people_api_pg.py -k Highlights --tb=short -q`
  Expected: FAIL (unknown query params are ignored, fields missing).
- [ ] **Step 3: Implement in `src/people/tree.py`.** Matches are computed over every listed node: `agents` by id prefix; `leads` from `directory_repo().managers()`; `my_unit`/`unit` with `placed_unit` and `unit_branches` over `directory_repo().attributes_by_email(<all listed emails>)`, scoped exactly as `src/people/search.py` does (`caller_scopes`, `_starts_with`); `needs_fixing` from `graph.reason`, children, `graph.manager_hidden`, and `status_fields`/`not_reported_by_email` for all listed people in one batched read. `highlight_below` is one post-order walk from the starts (the same shape as `_measure`). `reveal` adds `_chain(match)` (cut at `root`) for matches in tree order from `reveal_offset`, at most `REVEAL_PAGE`; a match at the top joins the starts as `focus` does. Raise `HighlightRefused` for the three refusals. `agents` forces `include_agents`.
- [ ] **Step 4: Wire the route and models.** `get_reporting_lines` takes `highlight: Literal["my_unit","leads","agents","needs_fixing"] | None`, `unit: str` (split on ` / `), `reveal: bool`, `reveal_offset: int >= 0`; passes `fixer=is_admin_session(user)`; maps `HighlightRefused` to `HTTPException(status, {"error": code, "message": message})`. Extend the docstring with the new params and fields.
- [ ] **Step 5: Run the tests and see them pass**, plus the existing reporting-lines tests.
  Run: `.venv/bin/pytest tests/db_pg/test_people_api_pg.py --tb=short -q`
  Expected: PASS.
- [ ] **Step 6: Commit** `src/people/tree.py app/api/people_models.py app/api/people.py tests/db_pg/test_people_api_pg.py` — `feat(people): lenses on reporting lines (highlight, unit, reveal)`.

### Task 2: CLI and MCP parity, API snapshot and client types

**Files:**
- Modify: `cli/commands/directory.py` (`reporting_lines` command)
- Modify: `app/api/mcp/foundation_tools.py` (`directory_reporting_lines`)
- Modify: `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts` (regenerated, never hand-edited)
- Test: `tests/test_cli_directory_people.py`

**Interfaces:**
- Consumes: Task 1's query params and fields.
- Produces: `agnes directory reporting-lines --highlight {my_unit,leads,agents,needs_fixing} --unit TEXT --reveal --reveal-offset N`; MCP `directory_reporting_lines(focus="", root="", depth=1, include_agents=False, roots_offset=0, highlight="", unit="", reveal=False, reveal_offset=0)`.

- [ ] **Step 1: Write the failing CLI test** `test_reporting_lines_passes_the_lens_and_marks_matches`: with a mocked `api_get` returning two nodes (one `highlight_match: true`, one with `highlight_below: 3`), the command sends `highlight`, `unit`, `reveal` and prints the match marked and "3 below" on the other line; `--json` passes the fields through.
- [ ] **Step 2: Run it and see it fail.** Run: `.venv/bin/pytest tests/test_cli_directory_people.py -k lens -q` — Expected: FAIL.
- [ ] **Step 3: Implement** the CLI options and output, and the MCP arguments (empty string means none) with the tool description naming the lenses, `unit`, `reveal` and the refusals.
- [ ] **Step 4: Regenerate** the OpenAPI snapshot with the repo's snapshot script (the one `tests/test_openapi_snapshot*.py` names) and `pnpm --dir web gen:api`.
- [ ] **Step 5: Run** `.venv/bin/pytest tests/test_cli_directory_people.py tests/test_mcp_tool_parity.py tests/test_documentation_api_triple_surface.py -q` and the OpenAPI snapshot test — Expected: PASS. Run `python3 scripts/verify_syncmap.py` — Expected: no errors.
- [ ] **Step 6: Commit** the five files — `feat(people): lenses in the CLI and MCP`.

### Task 3: OrgChart pattern: muted cards, summary slot, export dialog, fewer toggles

**Files:**
- Modify: `web/src/patterns/OrgChart.tsx`, `web/src/patterns/orgChartLayout.ts`, `web/src/patterns/orgChartExport.ts`, `web/src/patterns/OrgChart.css`, `web/src/patterns/OrgChart.stories.tsx`, `web/src/patterns/README.md` (OrgChart row; remove the OrgChartFocus row)
- Delete: `web/src/patterns/OrgChartFocus.tsx` and its story/test files
- Test: `web/src/patterns/orgChartExport.test.ts` (create if absent)

**Interfaces:**
- Produces:
  - `OrgChartNode.muted?: boolean`
  - `OrgChartProps.summary?: ReactNode` (drawn between the controls and the canvas)
  - `OrgChartProps.selected?: string` (the card the person panel shows; drawn selected, used by the "branch" export scope)
  - removed: `OrgChartProps.crumbs`, `crumbsLabel`, `onCrumb`, `density`, the Compact and Colour by unit buttons, `OrgChartDensity` other than the detailed metrics; colour by unit is always on when cards carry `unit`
  - `export interface ExportChoice { format: 'png' | 'svg'; scope: 'all' | 'view' | 'branch'; agents: boolean; photos: boolean; onlyHighlighted: boolean; transparent: boolean }`
  - `export function exportSelection(layout: OrgChartLayout, tree: OrgChartTree, choice: ExportChoice, view: { x: number; y: number; width: number; height: number }, selected?: string): ReadonlySet<string>` — the card ids that go into the file
  - `export function exportChoiceProblem(choice: ExportChoice, state: { lensOn: boolean; selected?: string; size: ExportSize }): string | undefined` — the reason a choice cannot run
  - `ExportCard.muted?: boolean`, `ExportCard.noteTone?: 'warning' | 'danger'`

- [ ] **Step 1: Write the failing tests** in `orgChartExport.test.ts`:
  - `exportSelection` with `scope: 'branch'` and `selected` = a middle card returns that card and its loaded descendants only; `scope: 'view'` returns only cards intersecting the view box; `onlyHighlighted` keeps non-muted cards plus their ancestors.
  - `exportChoiceProblem` returns "Turn on a view first to export only the highlighted cards." for `onlyHighlighted` with `lensOn: false`, "Pick a person first to export their branch." for `branch` with no `selected`, and the existing too-large message for PNG past `EXPORT_MAX_SIDE`; `undefined` otherwise.
  - `layoutToSvg` draws a muted card at reduced opacity and a `noteTone: 'warning'` note in the warning colour.
- [ ] **Step 2: Run them and see them fail.** Run: `pnpm --dir web test -- orgChartExport` — Expected: FAIL.
- [ ] **Step 3: Implement** the export helpers, then in `OrgChart.tsx`: muted card class (an opacity token in `OrgChart.css`, also applied in export), the `summary` slot, `selected`, and one **Export…** button opening a `DialogShell` with the six choices (format as a segmented control; scope as radios with card counts; four checkboxes), disabled choices showing `exportChoiceProblem` as their reason, Cancel (`invisible`) and Export (`primary`). Photos: embed `photoUrl` as a data URL when fetchable, else initials. Remove Compact, Colour by unit, crumbs; delete `OrgChartFocus`.
- [ ] **Step 4: Run** `pnpm --dir web test -- orgChart` and `pnpm --dir web check` — Expected: PASS (catalogue-coverage and stories-coverage included).
- [ ] **Step 5: Commit** the pattern files — `feat(patterns): org chart muted cards, summary and export dialog`.

### Task 4: People routing: two tabs, URL state, old links

**Files:**
- Modify: `web/src/features/people/peopleView.ts`, `web/src/features/people/PeopleTabs.tsx`, `web/src/routes/people/index.tsx`, `web/src/routes/people/units.tsx`, `web/src/routes/people/reporting-lines.tsx`, `web/src/routes/people/list.tsx`, `web/src/features/people/model.ts` (`unitHref`)
- Delete: `web/src/features/people/usePeopleUnitsPage.tsx`, `UnitTreePane.tsx`, `UnitDetail.tsx` and their tests (keep `OutsideDirectory.tsx`; Task 6 reuses it)
- Test: `web/src/features/people/peopleView.test.tsx`, `web/src/routes/people/index.test.tsx`

**Interfaces:**
- Produces in `peopleView.ts`:
  - `PEOPLE_VIEW_IDS = ['chart', 'list'] as const`; `PEOPLE_VIEW_LABELS = { chart: 'Org chart', list: 'List' }`
  - `PEOPLE_GROUPS = ['my_unit', 'leads', 'agents', 'needs_fixing'] as const`
  - `PeopleSearch` gains `person?: string` and changes `agents?: true` to `agents?: false` (agents hidden only when `agents=0` is in the URL)
  - `agentsShown(search: PeopleSearch): boolean`
  - `resolvePeopleView(search: PeopleSearch, stored: PeopleViewId | undefined, narrow: boolean): PeopleViewId` (no explicit view and narrow → `'list'`)
  - `personPanelHref(search: PeopleSearch, view: PeopleViewId, person: string | undefined): string`
  - `unitHref(path)` → the List with `unit=`

- [ ] **Step 1: Write the failing tests:** `parsePeopleSearch`/`peopleCanonicalHref` map `view=units&unit=Finance` → `/people?view=list&unit=Finance`; `view=units` alone → List; `layout=focus` and `layout=list` → chart (or List when narrow); `show=agents` and `agents=true` → no `agents` param; `agents=0` → `agents: false`; `group=needs_fixing` on the List keeps the List's group unset; `person=x@y` survives a tab switch.
- [ ] **Step 2: Run them and see them fail.** Run: `pnpm --dir web test -- peopleView routes/people` — Expected: FAIL.
- [ ] **Step 3: Implement** the parsing, redirects and the route with two hooks (`usePeopleChartPage`, `usePeopleListPage`), no `ListPanePage`; delete the Units files.
- [ ] **Step 4: Run** the same tests and `pnpm --dir web check` — Expected: PASS.
- [ ] **Step 5: Commit** — `feat(people): two tabs, old links redirect`.

### Task 5: The chart page: lenses, Unit, Display, Show where

**Files:**
- Modify: `web/src/features/people/usePeopleChartPage.tsx`, `ReportingTree.tsx`, `ReportingChartControls.tsx`, `useReportingLines.ts`, `api.ts`, `orgChartNodes.tsx`, `chartLevels.ts` if needed
- Delete: `web/src/features/people/FocusView.tsx` and its tests
- Test: `web/src/features/people/orgChartNodes.test.tsx`, `web/src/features/people/ReportingTree.test.tsx`

**Interfaces:**
- Consumes: Task 1 fields, Task 3 `OrgChartNode.muted`, `OrgChartProps.summary`/`selected`, Task 4 `PeopleSearch`, `agentsShown`.
- Produces: `LinesQuery` gains `highlight?: PeopleGroup` and `unit?: string`; `useReportingLines(...)` returns `reveal(offset: number): void`, `highlightTotal: number`, `revealed: number`; `chartNode(node, { highlight, lensOn })` sets `muted` (lens on and not a match), appends `· N <noun> below` to the counts note when `highlight_below > 0` (noun from the lens: agents, leads, people, people needing a fix, through the shared plural helper), and replaces the note with the fix reason sentence and `noteTone: 'warning'` for `needs_fixing`.

- [ ] **Step 1: Write the failing tests** in `orgChartNodes.test.tsx`: a non-matching node under `agents` is muted and its note ends "· 7 agents below" for `highlight_below: 7`; a matching node is not muted; a `needs_fixing` match with `fix_reason: 'manager_not_listed'` has note "Manager isn't in the directory" and tone warning; with no lens nothing is muted. In `ReportingTree.test.tsx`: the views row shows Everyone, My unit, Leads, Agents and Needs fixing only for an admin; picking Agents sends `highlight=agents`; Show where calls the API with `reveal=true`; there is no Show focus view, no breadcrumb and no From chip until the chart starts from someone.
- [ ] **Step 2: Run them and see them fail.** Run: `pnpm --dir web test -- orgChartNodes ReportingTree` — Expected: FAIL.
- [ ] **Step 3: Implement:** views row = lenses (`ViewTabs`, `group=`); toolbar Find a person, Filter (Unit, same facet as the list), Display (Levels shown, Agents checkbox → `agents=0`); controls Expand all, Collapse all, From chip only with `from`; `summary` line "N <noun> in the company · Show where" (in the unit when `unit=`; with a unit and no lens: "Led by <lead> · N people · M agents"), "Showing 200 of N · Show the next K" past the page; switching lens or unit reopens the default line. Remove the focus layout and its toggle.
- [ ] **Step 4: Run** the same tests and `pnpm --dir web check` — Expected: PASS.
- [ ] **Step 5: Commit** — `feat(people): lenses on the org chart`.

### Task 6: Person panel on both tabs; List with Unit and agents by default

**Files:**
- Create: `web/src/features/people/PersonPanel.tsx`, `web/src/features/people/PersonTeam.tsx`
- Modify: `usePeopleChartPage.tsx`, `usePeopleListPage.tsx`, `PeopleIndex.tsx` (facets: agents on by default, Unit gains "Not in the directory"), `OutsideDirectory.tsx` (rendered as the List body for that choice), `PersonSections.tsx` and `routes/people/$id.tsx` (Team section uses `PersonTeam`)
- Test: `web/src/features/people/PersonPanel.test.tsx`

**Interfaces:**
- Consumes: `peopleApi.person(email)`, `personKey`, `IndexPage` `aside: IndexAside`, Task 4 `personPanelHref`, Task 3 `selected`.
- Produces: `PersonPanel({ email, onClose, onStartChart }: { email: string; onClose: () => void; onStartChart: (email: string) => void })` and `AgentPanel({ node, onClose })` for agent cards (name, role, accountable person, Open agent); `PersonTeam({ person }: { person: DirectoryPerson })` (manager, reports and agents counts with the first few names, colleagues).

- [ ] **Step 1: Write the failing test:** `PersonPanel` for a person with a manager, 6 reports, 3 agents and 4 Responsibilities shows the manager, "6 reports · 3 agents", the first three Responsibilities, and actions Open profile (link to the profile), Start chart here (calls `onStartChart`), Report a correction; a load failure shows the shared error state with Try again.
- [ ] **Step 2: Run it and see it fail.** Run: `pnpm --dir web test -- PersonPanel` — Expected: FAIL.
- [ ] **Step 3: Implement** the panel via `IndexPage` `aside` on both pages, opened by a card or row click (`person=` in the URL, Esc/× close), the chart's `selected` following it; the List's row activation opens the panel instead of navigating; agents shown by default on the List; "Not in the directory" as a Unit option rendering `OutsideDirectory`'s rows; the profile's Team section on `PersonTeam`.
- [ ] **Step 4: Run** `pnpm --dir web test -- people` and `pnpm --dir web check` — Expected: PASS.
- [ ] **Step 5: Commit** — `feat(people): person panel and the List's Unit filter`.

### Task 7: Docs, glossary, decision, changelog

**Files:**
- Modify: `app/user_docs/people.md`, `docs/people.md` (if it describes the page), `GLOSSARY.md` ("Needs fixing"), `.claude/rules/frontend-decisions.md` (D84, superseding D79's tabs and D83's focus view), `web/src/patterns/views-tabs-guard.test.ts` (People entry points at D84)
- Create: `changelog.d/teag-1705-people-page-rework.md`

- [ ] **Step 1:** Rewrite the People user doc for two tabs, the views, Unit, lenses with Show where, the person panel and export; keep the "never changes who may reach what" sentence.
- [ ] **Step 2:** Add GLOSSARY **Needs fixing** (directory problems an admin can fix: manager not listed, loop, deactivated, not reported, alone at the top, agent with no accountable person; _Avoid_: needs attention, needs you) and D83.
- [ ] **Step 3: Run** `.venv/bin/pytest tests/test_changelog_integrity.py -q`, `python3 scripts/verify_syncmap.py`, `pnpm --dir web test -- views-tabs-guard` — Expected: PASS.
- [ ] **Step 4: Commit** — `docs(people): two tabs, lenses, person panel`.

### Task 8: Verify, open the draft PR, CI, E2E

- [ ] **Step 1:** Run the app locally with real auth and the gate B in-process mocks (the W6 E2E recipe), switch `people` on, and check as an admin and as an analyst: each view on both tabs, Unit (incl. Not in the directory), Show where past 200 is not needed locally but paging works with `reveal_offset`, the person panel on a card and a row, Start chart here and its ×, Export… with each choice, an old `view=units` link, a 375px window opening the List.
- [ ] **Step 2:** Push the branch and open a draft PR on base `zdeneksrotyr-teag-1705-w6-agent-proposals` titled "People: two tabs, lenses on the org chart, person panel and export dialog (TEAG-1705 W7)"; dispatch `ci.yml` on the branch; never ready, auto-merge or merge.
- [ ] **Step 3:** Fable review of the diff; fix blockers and majors; re-run CI.
- [ ] **Step 4:** E2E on zs-test with the W7 dev image only after Zdeněk says so (the demo is pinned to W6 there).
