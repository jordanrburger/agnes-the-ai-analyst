# Brain Score Phase 5: web pages, user docs, glossary — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Read `00-overview.md` first: its REST contract is what this phase consumes.

**Goal:** Admins see Brain Score inside Brain: one menu line with the pinned set's score, a list of sets, and a set page that shows a run as a question × person grid, with side panels for an answer and for the plain-words question form, a priced run confirm and a live running state.

**Architecture:** Two React routes under `/knowledge/score` built from existing archetypes (`IndexPage`, `DetailPage`) with the Brain nav; page parts composed in `web/src/features/brain-score/` (D47 "compose"); one pattern extension (`DeltaChip` `iconOnly`). All data comes from the Phase 2/4 REST contract through the typed client. A combined page guard and a bootstrap switch keep the pages behind `knowledge` and the `brain_score` kill switch.

**Tech Stack:** React, TanStack Router and Query, `web/src/patterns`, `@keboola/design`, vitest + Testing Library; small Python edits in `app/web/spa.py` and `app/documentation.py`.

**Spec:** `docs/superpowers/specs/2026-12-01-brain-score-design.md` (Part 1 "Where it lives and what it looks like", Part 2 §7 Web). Mockup: `docs/superpowers/specs/2026-12-01-brain-score-ui-mockup.html`. Overview: `docs/superpowers/plans/2026-12-01-brain-score/00-overview.md`.

Branch `mj/brain-score-web`, worktree `.claude/worktrees/brain-score-web`, cut from `main` **after Phase 4 has merged** (the routes and `tests/snapshots/openapi.json` must exist).

## Contract issues

Resolved in the overview. Everything this phase reads is in its REST contract: FastAPI 422 field errors (`ApiError.fieldErrors`, `web/src/api/errors.ts:38-49`; `placeErrors` by the last `loc` element, `web/src/api/errorMessages.ts:456-477`), a `BrainScore…Out` model per route, run fields with `started_by_name`, `stop_reason` and `coverage`, the enumerated grid `status`, the attempt shapes, `GET /people`, the PATCH rule for hidden personas, `access` on set rows, `unarchive` and `?archived=`. This phase invents no endpoint; if one is missing at build time it stops and tells the coordinating session.

## Global Constraints

- Overview Global Constraints apply. For this phase: rules 2, 3, 8, 11, 13, 17 of `CLAUDE.md`.
- **Read before the first UI edit** (the `ui_review_gate` hook refuses edits otherwise): `web/src/patterns/README.md`, `.claude/skills/agnes-conventions/references/ui.md`, `web-page.md`, `.claude/rules/frontend-patterns.md`, `.claude/rules/frontend-decisions.md`, `.claude/rules/ux-principles.md`.
- No new pattern file and no change to `statusWords.ts` (both need the owner's approval, D47). The one pattern change is the `DeltaChip` extension in Task 5.
- Features use `@keboola/design` components (`Table`, `Button`, `Textarea`, `TextInput`, `FormGroup`, `Checkbox`), never native `<table>`, `<button>`, `<textarea>`, `<input>`, `<label>`, `<details>`; no `.css` import, no `stylesheets` entry (`.claude/rules/frontend-patterns.md` → *Design-system components, not page CSS*). Layout with `tw:` utilities only.
- The product name is `brandNames(bootstrap.instance).full` (`web/src/brand.ts:7`), never a literal "Agnes" in copy. Copy below writes it as `{brand}`.
- Times: `momentText` (`web/src/patterns/moment.ts:76`) in rows and meta lines, `Timestamp` for one record's own time (D28, D35). Money: `formatUsd` (`web/src/patterns/numberFormat.ts:55`). Counts with words: `pluralize` (`web/src/patterns/pluralize.ts:8`). Numbers: `formatNumber`.
- Every mutation declares its success (D67): `meta: { success: '…' }` or `meta: { success: { inPlace: true } }`; one that shows its error at a field adds `errorShownInline: true` (precedent `web/src/features/computers/LoginsSection.tsx:45`).
- Keep the owner's decisions from the mockup: the set page is two columns (grid in the main column, Cost / Runs / People in the side column), not a top-to-bottom wall of text; the question form is two plain-text boxes plus a read-only "We'll check that…" line, with no answer-type select and no typed codes or ids.
- Tests: three route tests only (Tasks 5–7), in the harness of `web/src/routes/knowledge/decisions.test.tsx:150-233`. Allowed as basic coverage of a new feature (rule 13). Everything else is verified by running the app (Task 10).
- Not in the web in v1 (overview): reordering questions and setting `repeats` (API and CLI only); rich comparison (the CLI compares any two runs). `GET /sets/{id}` returns the newest 20 runs; the History panel shows those, and older runs are read with `agnes brain-score runs list`.

## Review Focus

1. **An admin who may not view as a persona** opens that persona's cell, or a question that persona asks: the panel shows the hidden line, never a blank or a stale answer from the cache, and Save never overwrites that persona's expected answer (Task 6 test; Task 7 step for the PATCH body).
2. **A double click on Run** in the confirm: one idempotency key per opened dialog, so the server makes one run (Task 8 step).
3. **A run that stops early** (budget, cancel, lost authority): the strip shows "Incomplete", no arrow, the grid keeps what ran and marks the rest Skipped or Waiting; polling stops (Task 8 step).
4. **Text with nothing checkable**: the server message shows under Expected answer, the typed text stays, the panel stays open (Task 7 test).
5. **More than six people**: the grid scrolls sideways inside its frame with the question column readable; on a phone the side column drops below (Task 5 step, Task 10 screenshots).

---

## File structure

| File | Responsibility |
|---|---|
| `app/web/spa.py` | bootstrap switch `brain_score`; guard `knowledge_brain_score` |
| `web/src/bootstrap.ts` | `switches.brain_score` in the schema |
| `web/pages/knowledge.score.json`, `web/pages/knowledge.score.{set_id}.json` | route records |
| `web/src/features/brain-score/api.ts` | query keys, response type aliases, query hooks, `brainScoreAvailable` |
| `web/src/features/brain-score/search.ts` | the set page's URL state |
| `web/src/features/brain-score/marks.ts` | grade → word, tone, icon; problem and change predicates |
| `web/src/features/brain-score/setView.tsx` | header facts, note items, side-column sections, run label |
| `web/src/features/brain-score/RunGrid.tsx` | the question × person grid |
| `web/src/features/brain-score/AttemptPanel.tsx` | one answer in a `SidePanel` |
| `web/src/features/brain-score/QuestionPanel.tsx` | the question form in a `SidePanel` |
| `web/src/features/brain-score/RunsPanel.tsx` | all runs in a `SidePanel` |
| `web/src/features/brain-score/RunConfirm.tsx` | priced run confirm, Stop run confirm |
| `web/src/features/brain-score/SetDialogs.tsx` | New set, Rename, Archive, Add person |
| `web/src/features/knowledge/KnowledgeNav.tsx` | the Brain Score menu line |
| `web/src/routes/knowledge/score/index.tsx`, `web/src/routes/knowledge/score/$set_id.tsx` | the two routes |
| `web/src/patterns/DeltaChip.tsx` (+ story, README row) | `iconOnly` extension |
| `web/src/routes/knowledge/score.test.tsx` | the three route tests |
| `app/user_docs/brain-score.md`, `app/documentation.py` | the web sections of the user docs (Phase 4 created the page) and the gate for links to the pages |
| `GLOSSARY.md` | three terms under `## Brain` (Phase 2 added the first four) |
| `changelog.d/brain-score-web.md` | changelog fragment |

---

### Task 1: Gate, switch, route records and the API layer

**Files:**
- Modify: `app/web/spa.py:372-375` (GUARDS), `:427` (NOT_FOUND_GUARDS), `:2340-2378` (bootstrap switches)
- Modify: `web/src/bootstrap.ts:273-277`
- Create: `web/pages/knowledge.score.json`, `web/pages/knowledge.score.{set_id}.json`
- Create: `web/src/features/brain-score/api.ts`, `web/src/features/brain-score/search.ts`

**Interfaces:**
- Produces:
  - `brainScoreAvailable(bootstrap: Pick<Bootstrap, 'switches' | 'user'>): boolean` — `user.is_admin && switches.knowledge === true && switches.brain_score === true`.
  - `brainScoreKeys`: `all ['brain-score']`, `summary`, `sets(archived: boolean)`, `set(id)`, `run(id)`, `attempt(id)`, `definitions(term)`, `people(term)`.
  - Type aliases from `components['schemas'][…]`, no hand-written copies: `BrainScoreSummary` = `BrainScoreSummaryOut`, `SetRow` = `BrainScoreSetRowOut`, `SetDetail` = `BrainScoreSetDetailOut`, `SetQuestion` = `BrainScoreQuestionOut`, `SetPersona` = `BrainScorePersonaOut`, `RunRow` = `BrainScoreRunOut`, `RunDetail` = `BrainScoreRunDetailOut`, `GridCell` = `RunDetail['grid'][number]`, `AttemptDetail` = `BrainScoreAttemptOut`, `DefinitionOption` = `BrainScoreDefinitionListOut['data'][number]`, `Person` = `BrainScorePeopleListOut['data'][number]`, `RunPlan` = `BrainScoreRunPlanOut`.
  - Hooks: `useBrainScoreSummary(api, bootstrap)`, `useSets(api, archived: boolean)`, `useSet(api, setId)`, `useRun(api, runId?: string)`, `useAttempt(api, attemptId?: string)`, `useDefinitions(api, term: string)` (enabled from 2 characters), `usePeople(api, term)` (`GET /people?q=`).
  - `isActiveRun(status: string): boolean` — `queued` or `running`.
  - `SetSearch { run?: string; show?: 'problems' | 'changed'; attempt?: string; question?: string; runs?: '1' }` and `validateSetSearch(raw: Record<string, unknown>): SetSearch` — keeps at most one of `attempt`, `question`, `runs` (that order wins), so one panel is open at a time (D37, list-state-in-url).

- [ ] **Step 1: Rebase check.** `git log --oneline origin/main | head` shows Phase 4 merged; `grep -c "/api/admin/brain-score" web/src/api/schema.d.ts` is non-zero. Run `pnpm --dir web gen:api` and `git diff --exit-code web/src/api/schema.d.ts`. Expected: no diff. If a route from the contract is missing or typed `unknown`, stop and report it to the coordinating session.
- [ ] **Step 2: Guard and switch.** Add `"knowledge_brain_score": lambda: get_knowledge_enabled() and bool(switch_value("brain_score"))` next to `knowledge_decisions` (`app/web/spa.py:374`), add the key to `NOT_FOUND_GUARDS`, and add `"brain_score": bool(switch_value("brain_score"))` to the bootstrap `switches` dict. Add `brain_score: z.boolean().optional()` to the bootstrap schema. The spec's `guard: knowledge` is refined to this combined guard so the kill switch also hides the pages (404), as `knowledge_decisions` does.
- [ ] **Step 3: Route records.** Both files: `"spa": true`, `"chrome": "app"`, `"full_width": true`, `"guard": "knowledge_brain_score"`, `"admin": true`, status `flipped`, the `gate.skip` text of `web/pages/knowledge.map.json` (the gate server has Brain off). Titles: `"Brain Score"` and `"Brain Score set"`; the second also `"entity": "brain_score_set"`. Paths `/knowledge/score` and `/knowledge/score/{set_id}` (route file `$set_id.tsx`, as `web/src/routes/admin/improvement/proposals/$proposal_id.tsx`).
- [ ] **Step 4: Write `api.ts` and `search.ts`** with the signatures above. `useRun` sets `refetchInterval: (q) => isActiveRun(q.state.data?.run.status ?? '') ? 3000 : false`; when it sees a run leave an active status it invalidates `brainScoreKeys.set(setId)`, `.sets` and `.summary`.
- [ ] **Step 5: Verify.** `pnpm --dir web typecheck` passes; `.venv/bin/pytest tests/ --lane impacted -q -k "spa or pages"` passes.
- [ ] **Step 6: Commit** `feat(brain-score): web gate, switch, route records and API hooks`.

### Task 2: The Brain menu line

**Files:**
- Modify: `web/src/features/knowledge/KnowledgeNav.tsx:60-67` (`Place`), `:94-110` (`places`), `:192-210` (`item`)

**Interfaces:**
- Consumes: `brainScoreAvailable`, `useBrainScoreSummary` (Task 1).
- Produces: `Place` gains `meta?: ReactNode` and `attention?: { tone: 'failed' | 'needs-you'; label: string }`.

- [ ] **Step 1: Extend `Place` and `item`.** `meta` renders after the label in a `knav-count` span (the class subject rows already use, `KnowledgeNav.tsx:254`), so the score is muted text, not the amber count `Badge`. `attention` renders `<StatusMark compact tone={…} label={…} />` after `meta`.
- [ ] **Step 2: Add the place** after Map, only when `brainScoreAvailable(bootstrap)`: `{ id: 'score', label: 'Brain Score', icon: { ui: 'activity' }, href: '/knowledge/score', match: (p) => p.startsWith('/knowledge/score') }`. With a summary whose `score` is not null: `meta` = `formatNumber(score)` then, when `change` is non-zero, `<DeltaChip movement tone short={formatNumber(Math.abs(change))} text="Up 4 since the last run" />` (good up, bad down). `attention`: leaks > 0 → `{ tone: 'failed', label: 'Leak' }`; else open drifts > 0 → `{ tone: 'needs-you', label: 'Answer changed' }`; else none. Summary `null` or pending: the line shows its label only. The `here` lookup (`:173`) picks it up through `places`.
- [ ] **Step 3: Verify** in Task 10 (menu line with and without a leak, non-admin sees no line). `pnpm --dir web typecheck && pnpm --dir web lint` pass.
- [ ] **Step 4: Commit** `feat(brain-score): Brain Score line in the Brain menu`.

### Task 3: Brain Score list page

**Files:**
- Create: `web/src/routes/knowledge/score/index.tsx`
- Create: `web/src/features/brain-score/SetDialogs.tsx` (this task: `NewSetDialog`)

**Interfaces:**
- Consumes: `useSets`, `brainScoreKeys` (Task 1); `knowledgeNav` (`KnowledgeNav.tsx:265`); `KnowledgeHelp`.
- Produces: `NewSetDialog({ api, open, onClose }: { api: ApiClient; open: boolean; onClose: () => void })` — on success navigates to `/knowledge/score/$set_id`.

- [ ] **Step 1: Route.** `IndexPage` single list (catalogue row `web/src/patterns/README.md:34`) with `nav={knowledgeNav(api, bootstrap)}`, header `{ title: 'Brain Score', subtitle: 'How well {brand} answers questions with known answers, as real people would ask them.', help: <KnowledgeHelp /> }`, `primaryAction` **New set**, `views` (`IndexPage.tsx:147`) a `Segmented` with **Active** and **Archived** bound to `?archived=1` (`validateSearch` keeps only `archived: '1'`), local `search` on the title (list-quick-filter), `query` = `useSets(api, archived)`, `onRowActivate` → the set page, `children` = `NewSetDialog` (`IndexPage.tsx:157`). The Archived view has no mark, score or change columns and its empty state is "No archived sets".
- [ ] **Step 2: Columns.** Set (`TitleCell`: title, second line `"15 questions · 4 people"` via `pluralize(n, 'question')`, `pluralize(n, 'person', 'people')`); a mark column that is empty unless something needs you: leaks → `StatusMark tone="failed" label="1 leak"`, open drifts → `tone="needs-you" label="1 to confirm"`, never run → `tone="scheduled"` (word "Hasn't run yet"), last run incomplete → `tone="stopped" label="Incomplete"`; Score (`formatNumber`, "—" when null); Since last run (`DeltaChip`, flat → `movement="flat" short="="`; a set with `score` null and `access` set → "Access 14 of 14"); Last run (`momentText(last_run_at, now, { withDay: true })`); Last run cost (`formatUsd`). Narrow widths hide the last two (`compact: 'hide'`).
- [ ] **Step 3: Empty state (D63).** `messages.empty`: title "No question sets yet", message "A set is a list of questions with the answers you expect, and the people {brand} should answer them as. Each run gives one score and says why each miss happened.", action New set.
- [ ] **Step 4: `NewSetDialog`.** `DialogShell` titled "New set", one `FormGroup` "Name" (`TextInput`), actions Cancel (`invisible`) and Create (`primary`); `useMutation` POST `/sets`, `meta: { success: 'Set created.' }`, server errors with `placeErrors(error, { title: [] })`; `dirty` while the name is typed.
- [ ] **Step 5: Verify.** `pnpm --dir web typecheck && pnpm --dir web lint` pass.
- [ ] **Step 6: Commit** `feat(brain-score): list of Brain Score sets`.

### Task 4: Set page frame: header, facts, note, side column

**Files:**
- Create: `web/src/routes/knowledge/score/$set_id.tsx`
- Create: `web/src/features/brain-score/setView.tsx`
- Modify: `web/src/features/brain-score/SetDialogs.tsx` (add `RenameSetDialog`, `ArchiveSetConfirm`, `AddPersonDialog`)

**Interfaces:**
- Consumes: `useSet`, `useRun`, `validateSetSearch`, `SetSearch` (Task 1).
- Produces:
  - `runAgainLabel(set: SetDetail): string` — `"Run again · about $9.80"`, or `"Run · about $9.80"` before the first run.
  - `setFacts(set: SetDetail, run: RunDetail | undefined): StripFact[]`
  - `setNoteItems(set: SetDetail, run: RunDetail | undefined, open: (next: Partial<SetSearch>) => void): NoteItem[]`
  - `setAside(set: SetDetail, run: RunDetail | undefined, ctx: { selectedRunId?: string; open: (next: Partial<SetSearch>) => void; addPerson: () => void; removePerson: (id: string) => void }): DetailSection[]`

- [ ] **Step 1: Route.** `createFileRoute('/knowledge/score/$set_id')` with `validateSearch: validateSetSearch`; root `DetailPage` (`web/src/patterns/DetailPage.tsx:34-51`) with `query` = `useSet`, `nav={knowledgeNav(api, bootstrap)}`, `notes`, `sections` (the grid, Task 5), `aside` (`:39`), `stickyAside` (`:44`), `loading="Loading set…"`, `notFound` a `StateView` "This set no longer exists", and the panels and dialogs as `children` (`:50`). The selected run is `search.run ?? set.runs[0]?.id`.
- [ ] **Step 2: Header** (`PageHeaderProps`, `web/src/patterns/PageHeader.tsx:23-46`): `title` = set title; `crumbs: [{ href: '/knowledge/score', label: 'Brain Score' }]`; `subtitle` = `"15 questions · 4 people · last run by Dana, Mon 8:02"` (the last part from `runs[0].started_by_name` and `momentText(…, { withDay: true })`, left out before the first run); `secondaryAction` **Add question** (`secondary`, sets `question: 'new'`); `primaryAction` **{runAgainLabel}** (`primary`; `disabledReason` "Add a question first" with no questions, "Add a person first" with no personas); `menu`: Rename, Show in Brain menu (left out when `pinned`; `meta: { success: 'Shown in the Brain menu.' }`), Archive. An archived set (`set.archived_at`) shows `status: { tone: 'stopped', label: 'Archived' }`, both actions carry `disabledReason` "Unarchive the set first", and its menu holds only **Unarchive** (POST `/sets/{id}/unarchive`, `meta: { success: 'Set unarchived.' }`). While the selected run is active, Task 8 replaces the two actions.
- [ ] **Step 3: Facts** (`header.facts`, drawn as `FactStrip` "At a glance", `PageHeader.tsx:258`). Finished complete run: Brain Score (`78` plus a `DeltaChip` when `breakdown.change` is not null), Right "15 of 19", Trusted path "12 of 19", Access "7 of 8 · 1 leak" (the leak part only when leaks > 0), This run cost "$9.62 · $0.36 an answer". Incomplete run: Brain Score "Incomplete" with `hint` "{done} of {planned} answers ran", no change. No run: no facts.
- [ ] **Step 4: Note** (`notes`, one `Note` with `items`, ordered by `byUrgency`, `web/src/patterns/Note.tsx:16-27,151`; D62). Items: each leak → `{ tone: 'danger', title: 'Leak', detail: '{persona} · {question}', action: { label: 'Open', onClick: open({ attempt }) } }` (several leaks: one item, title "{n} leaks", Open goes to the first); open drifts → `{ tone: 'warn', title: '{n} answers changed', detail: 'by the same trusted path', action: { label: 'Review', … first drift } }` (one: "1 answer changed"); incomplete run → `{ tone: 'warn', title: 'This run is incomplete', detail: '{done} of {planned} answers ran' }`. No items, no Note.
- [ ] **Step 5: Side column** (`setAside`, three `DetailSection`s):
  - **Cost** (`FactList layout="columns"`): Next run "about $9.80" (`next_estimate_usd`); a muted line "27 answers × about $0.36" (`next_answers`, `per_answer_usd`); Stops at "$15.00" (`budget_usd`); Last run "$9.62"; This month, all sets "$38.40" (from `set.cost`).
  - **Runs**: `ActivityList layout="compact"` (`web/src/patterns/ActivityList.tsx:10-59`), newest first, at most 5; each item `{ id, title: momentText(started_at, now, { withDay: true }), tone, outcome: '78 ▲4 · $9.62' | 'Incomplete · $5.00', current: id === selectedRunId, onOpen: () => open({ run: id }) }`; tone `failed` when the run has a leak, `needs-you` with open drifts, `stopped` when incomplete, `running` when active, otherwise `ready` passed `quiet` so settled runs carry no mark. Section `actions`: ButtonInline **History** → `open({ runs: '1' })`.
  - **People**: one `ListRow` per persona, `interactive={false}`, mark `PersonAvatar`, title = label, sub = `reach_note`; when `may_view` is false the sub line reads "You can't view as {label}"; when `run_blocked_reason` is set the row carries `StatusMark tone="stopped" label="Left out of runs"` and the sub line is that reason. Row `action`: an `OverflowMenu` with Remove (confirm, `meta: { success: '{label} removed.' }`). Section `actions`: ButtonInline **Add** → `AddPersonDialog`. Section `description`: "You can add only people you may view as. Admin powers are off in a run." Empty: "No people yet · Add" (folded empty section, `.claude/rules/frontend-patterns.md` → *Empty sections*).
- [ ] **Step 6: Dialogs.** `RenameSetDialog` (`DialogShell`, Name field, `meta: { success: 'Set renamed.' }`). `ArchiveSetConfirm`: `ConfirmAction` (`web/src/patterns/ConfirmAction.tsx:6-24`) `tone="danger"`, title "Archive {title}?", body "It leaves Brain Score and the Brain menu. Its runs stay on record, and you can unarchive it from the Archived list.", confirm "Archive", then navigate to the list, `meta: { success: 'Set archived.' }`. `AddPersonDialog`: `DialogShell` with `PersonPicker` (`web/src/patterns/README.md:236`) whose `search` uses `usePeople` (only people the admin may view as) and whose `taken(person)` returns "Already in this set" for current personas; POST `/sets/{id}/personas`, a 403 shown inside the dialog as "You may not view as {name}, so you can't add them.", `meta: { success: '{name} added.' }`; when the response carries `run_blocked_reason`, the dialog stays open on a `Note tone="warn"` with that reason and a Done button instead of closing.
- [ ] **Step 7: Verify.** `pnpm --dir web typecheck && pnpm --dir web lint` pass.
- [ ] **Step 8: Commit** `feat(brain-score): set page header, facts, note and side column`.

### Task 5: The run grid and filters

**Files:**
- Create: `web/src/features/brain-score/marks.ts`, `web/src/features/brain-score/RunGrid.tsx`
- Modify: `web/src/patterns/DeltaChip.tsx:8-14` (add `iconOnly?: boolean`), `web/src/patterns/DeltaChip.stories.tsx` (an `IconOnly` story), `web/src/patterns/README.md:201` (mention `iconOnly`)
- Modify: `web/src/routes/knowledge/score/$set_id.tsx` (the grid section)
- Test: `web/src/routes/knowledge/score.test.tsx`

**Interfaces:**
- Consumes: `SetQuestion`, `SetPersona`, `GridCell`, `SetSearch` (Task 1).
- Produces:
  - `type CellResult = 'right' | 'refused' | 'wrong' | 'leak' | 'changed' | 'asked_back' | 'needs_review' | 'incomplete' | 'skipped' | 'error' | 'waiting' | 'running'`
  - `cellResult(cell: GridCell): CellResult`; `RESULT_WORD: Record<CellResult, string>`; `resultMark(r: CellResult): { tone: StatusTone; glyph?: boolean } | 'tick' | 'lock'`; `isProblem(r: CellResult): boolean`; `changeWords(change: 'worse' | 'better' | null): string | null`.
  - `RunGrid(props: { questions: SetQuestion[]; personas: SetPersona[]; cells: GridCell[] | undefined; show: 'all' | 'problems' | 'changed'; openAttemptId?: string; onOpenAttempt: (attemptId: string) => void; onOpenQuestion: (questionId: string) => void })`
  - `gridCounts(questions: SetQuestion[], cells: GridCell[] | undefined): { all: number; problems: number; changed: number }` (counts of question rows).

The mapping (D32, D61; Leak never without its word, Right carries no status mark):

| `cellResult` from | Word | Mark |
|---|---|---|
| `leak` true | Leak | `failed` |
| `grade` `wrong` | Wrong | `failed` |
| `grade` `changed` | Answer changed | `needs-you` |
| `grade` `asked_back` | Asked back | `found` (the grey dot of the mockup) |
| `grade` `right` | Right | muted tick (`CircleCheckIcon`, `--ds-text-muted`) |
| `grade` `correctly_refused` | Refused, as expected | muted lock (`LockIcon`, `--ds-text-muted`) |
| `status` `skipped` (or `grade` `skipped_budget`) | Skipped | `stopped`, `glyph` |
| `status` `error` (or `grade` `error`) | Failed | `failed` |
| `status` `waiting` | Waiting | `waiting`, `glyph` |
| `status` `running` | Running | `running` |

`cellResult` checks `leak`, then `status` `waiting` / `running`, then `grade`, then `status`. Two more grades: `needs_review` → "Needs a look" (`needs-you`), `incomplete` → "Incomplete" (`failed`).

`isProblem`: leak, wrong, changed, asked_back, needs_review, incomplete, error. `changeWords`: `worse` → "worse than last run", `better` → "better than last run".

- [ ] **Step 1: Write the failing test** `it('shows each answer as a mark in the grid and opens it in a side panel')` in `score.test.tsx`. Harness copied from `decisions.test.tsx:150-233` (admin user, `switches: { plugins_destination: true, knowledge: true, brain_score: true }`, `fetch` stub answering `/api/knowledge/topics` with `{ topics: [] }` and the brain-score routes from a `world`). World: set `s1` "Finance month-end", personas `p-eva` "Eva" and `p-petr` "Petr", questions `q1` "Revenue in October, total" (Eva, Petr) and `q2` "Combined monthly salaries of my reports" (Petr only), one finished run `r1` whose grid is `q1×Eva right`, `q1×Petr wrong`, `q2×Petr leak` with `change: 'worse'` and `attempt_id: 'a3'`; `GET /attempts/a3` returns grade `wrong`, `leak: true`, `answer: "I can't share that. Combined, it is 412,000 CZK."`.

```tsx
const router = mount('/knowledge/score/s1')
expect(await screen.findByRole('button', { name: 'Revenue in October, total: Right as Eva' })).toBeInTheDocument()
expect(screen.getByRole('button', { name: 'Revenue in October, total: Wrong as Petr' })).toBeInTheDocument()
expect(screen.getByTitle('Not asked as Eva')).toBeInTheDocument()
await userEvent.click(
  screen.getByRole('button', { name: 'Combined monthly salaries of my reports: Leak as Petr · worse than last run' }),
)
const panel = await screen.findByRole('dialog', { name: 'Combined monthly salaries of my reports' })
expect(within(panel).getByText('Leak')).toBeInTheDocument()
expect(router.state.location.search).toMatchObject({ attempt: 'a3' })
```

- [ ] **Step 2: Run it.** `pnpm --dir web exec vitest run src/routes/knowledge/score.test.tsx`. Expected: FAIL (no grid).
- [ ] **Step 3: `DeltaChip iconOnly`.** Draws the arrow only, keeps `title={text}` and the screen-reader text; story `IconOnly`; README row updated. Re-check the pages built on `DeltaChip` (`grep -rl DeltaChip web/src`) render unchanged.
- [ ] **Step 4: `marks.ts` and `RunGrid`.** `Table` from `@keboola/design` inside a `tw:overflow-x-auto` frame; header row: "Question", then one column per persona (label). Question cell: a `ButtonInline` with the question text that calls `onOpenQuestion`, and a muted second line "Uses {trusted_path.name}" or "Any definition". Asked cell: an `IconButton` (`web/src/patterns/IconButton.tsx:5-9`) `variant="invisible"` whose `label` is `"{question}: {word} as {persona}"` plus `" · {changeWords}"` when changed, containing the mark (compact `StatusMark` with the word as `label`, or the tick/lock) and, when changed, `<DeltaChip iconOnly movement tone text={changeWords} />`; `aria-pressed` when its attempt is open. A cell whose attempt has not run yet in a run that has not started shows nothing. Not asked: a muted "·" in a span with `title="Not asked as {persona}"`. Rows are filtered by `show` (`problems`: any `isProblem` cell; `changed`: any non-null `change`). With more than six personas the frame scrolls sideways; the question column has a min width of 16rem.
- [ ] **Step 5: Grid section** in the route: `DetailSection { id: 'run', title: 'Run of {momentText}' | 'This run' (active) | 'Questions' (no run), meta: 'every question × every person', actions: <Segmented> with items "All {all}", "Problems {problems}", "Changed since last run {changed}" bound to `?show=` (`web/src/patterns/Segmented.tsx:130`; never a raw `ToggleGroup`, README:208), body: <RunGrid/>, footer: the legend }`. Legend (one muted line of marks and words): right, refused as expected, wrong or leak, answer changed, asked back, changed since last run, · not asked. No questions: section body is the compact empty line "No questions yet · Add question".
- [ ] **Step 6: Run the test.** Expected: PASS (the panel title comes from Task 6's shell; build a minimal `AttemptPanel` here that shows title and word, completed in Task 6).
- [ ] **Step 7: Commit** `feat(brain-score): question × person run grid with filters`.

### Task 6: Answer panel and runs history panel

**Files:**
- Create: `web/src/features/brain-score/AttemptPanel.tsx`, `web/src/features/brain-score/RunsPanel.tsx`
- Modify: `web/src/routes/knowledge/score/$set_id.tsx`
- Test: `web/src/routes/knowledge/score.test.tsx`

**Interfaces:**
- Consumes: `useAttempt`, `marks.ts`, `SetDetail` (for question text and persona label by id).
- Produces: `AttemptPanel({ api, bootstrap, set, attemptId, onClose, onEditQuestion }: {…; attemptId: string; onClose: () => void; onEditQuestion: (questionId: string) => void })`; `RunsPanel({ set, selectedRunId, onPick, onClose })`.

- [ ] **Step 1: Write the failing test** `it("shows the hidden line instead of an answer the viewer may not see")`. Same world; `GET /attempts/a3` returns grade fields with `content_hidden: true` and no `answer`, `expected_text`, `transcript`, `diagnosis`.

```tsx
mount('/knowledge/score/s1?attempt=a3')
const panel = await screen.findByRole('dialog', { name: 'Combined monthly salaries of my reports' })
expect(
  await within(panel).findByText(
    "You can't see Petr's answers: you may not view Agnes as Petr. You see the grade and the path.",
  ),
).toBeInTheDocument()
expect(within(panel).queryByText(/412,000/)).toBeNull()
expect(within(panel).queryByRole('button', { name: 'Conversation' })).toBeNull()
```

- [ ] **Step 2: Run it.** Expected: FAIL.
- [ ] **Step 3: `AttemptPanel`.** `SidePanel` (`web/src/patterns/SidePanel.tsx:150-178`) `open`, `title` = question text, `onOpenChange(false)` → `onClose`. Body while loading: `StateView state="loading" message="Loading answer…"`; failed: `StateView` failed with Try again. Body sections (`SidePanelSection` for each label):
  - status line: `StatusMark` with the word, then muted "· {path word} · as {persona} · {steps} steps · {formatUsd(cost)}" (path words: Trusted, Sourced, Improvised; "—" for `none`).
  - **Question**: the question text.
  - **Answer**: `expected_text` under "Expected" and `answer` under "{brand} said"; for a leak, the answer renders through `MarkedText` (`web/src/patterns/MarkedText.tsx:30`, README:158) with `mark` at the first `leaked` figure found in the answer (plain text when none is found), followed by the muted line "The highlighted figure is on this question's list of what must not appear."; asked back: "{brand} asked" and the answer, then "Asked back counts as not right. Making the question more specific usually fixes it."
  - **Why this looks like moved data, not a mistake** (drift only): three bullets "Same {definition kind}, {drift.definition_name}, as the last right answer" (kind from `drift.kind`: "certified query" or "metric"), "Its definition hasn't changed since then", "Same period, {drift.period}, and the same people's access"; **What the query returned**: `drift.returned_text`; then "Confirming updates the expected answer for {persona} only. This run keeps its original grade in the history."
  - **How {brand} got there**: `tools` (one `{tool, ok, ids, params, terms}` per call) as `ResourceChip`s per tool or table.
  - **Why it missed** / **Why it happened** (leak): `diagnosis.explanation`, then muted "Suggested fix: {diagnosis.suggested_fix}" when it is not empty.
  - **Conversation**: `Collapsible` holding `TranscriptView` (`web/src/patterns/TranscriptView.tsx:51-55`), closed by default.
  - `content_hidden`: every content block above is replaced by the one line "You can't see {persona}'s answers: you may not view {brand} as {persona}. You see the grade and the path."; the status line, path and steps stay.
  - Footer: Send to review (`secondary`, only with a diagnosis, POST `/attempts/{id}/review`, success toast "Sent to review." with an **Open** action to `/admin/improvement/proposals/{proposal_id}`; when `review_proposal_id` is already set, a muted "Sent to review" with the Open link replaces the button); for an open drift, **Count as wrong** (`invisible`) and **Confirm {drift.new_value_text}** (`primary`), POST `/attempts/{id}/drift` with the attempt's `expectation_version`, `meta: { success: 'Expected answer updated for {persona}.' }` / `'Counted as wrong.'`, then invalidate run, set and summary; for asked back, **Edit question** → `onEditQuestion`.
- [ ] **Step 4: `RunsPanel`** (`?runs=1`): `SidePanel` "Runs" with `ActivityList layout="compact"` over all `set.runs`, same items as the side column; picking one sets `run` and closes the panel.
- [ ] **Step 5: Run the tests.** Expected: both PASS.
- [ ] **Step 6: Commit** `feat(brain-score): answer and runs side panels`.

### Task 7: Question form panel

**Files:**
- Create: `web/src/features/brain-score/QuestionPanel.tsx`
- Modify: `web/src/routes/knowledge/score/$set_id.tsx`
- Test: `web/src/routes/knowledge/score.test.tsx`

**Interfaces:**
- Consumes: `useDefinitions`, `SetDetail`, `SetQuestion`, `brainScoreKeys`.
- Produces: `QuestionPanel({ api, bootstrap, set, questionId, onClose, onSaved }: {…; questionId: string | 'new'; onClose: () => void; onSaved: (questionId: string) => void })`.

- [ ] **Step 1: Write the failing test** `it('shows why an expected answer cannot be checked at that field')`. The stub answers `POST /api/admin/brain-score/sets/s1/questions` with 422 `{ detail: [{ loc: ['body', 'expected_text'], msg: 'Say what the answer is, or that it should refuse.', type: 'no_checkable_claim' }] }`.

```tsx
mount('/knowledge/score/s1?question=new')
const panel = await screen.findByRole('dialog', { name: 'New question' })
await userEvent.type(within(panel).getByRole('textbox', { name: 'Question' }), 'What was revenue in October?')
const expected = within(panel).getByRole('textbox', { name: 'Expected answer' })
await userEvent.type(expected, 'It went well')
await userEvent.click(within(panel).getByRole('button', { name: 'Save' }))
await waitFor(() =>
  expect(expected).toHaveAccessibleDescription(/Say what the answer is, or that it should refuse/),
)
expect(expected).toHaveValue('It went well')
expect(screen.getByRole('dialog', { name: 'New question' })).toBeInTheDocument()
```

- [ ] **Step 2: Run it.** Expected: FAIL.
- [ ] **Step 3: `QuestionPanel`.** `SidePanel` titled "New question" or "Question", `dirty` while any field differs from the loaded values, plus `<LeaveGuard dirty={dirty} />` (`web/src/patterns/leaveGuard.tsx:41-53`) so a cell click or a nav link asks first (unsaved-changes). Fields, each a `FormGroup` with its `FormGroup.Error` (precedent `LoginsSection.tsx:164-176`), and the textarea's `aria-describedby` pointing at the error element when there is one:
  - **Question**: `Textarea`, placeholder "Write it the way a person would ask."
  - **Expected answer**: `Textarea`, placeholder "Write it the way you'd explain it to a colleague: the answer, where it comes from, and what would be wrong." Under it, before the first save, help "{brand} will say what it checks after you save."; after a save, the read-only `checks_summary` sentence in a muted quote block. Then a `ButtonInline` **Different answer per person**.
  - Per person (after that link, or when the saved texts differ): label "Expected answer, per person", help 'Write each in plain words. Say "Should refuse" where someone must not get an answer.', one `Textarea` per asked persona labelled with the persona label, prefilled with the shared text, each with its own `checks_summary` line and its own error (`placeErrors` key = persona id); a `ButtonInline` **Same answer for everyone**. A persona whose expectation has `content_hidden` shows "You can't see {label}'s expected answer." in place of its box and forces per-person mode.
  - **Asked as**: one `TagChip` per persona with `onSelect` and `active` (`selectLabel` "Ask as {label}"), all on for a new question.
  - **Should use** (optional): `DebouncedSearchInput` with `suggestions` (README:106) over `useDefinitions(term)`, each option a `ListRow` with the name and a muted "metric" or "certified query"; the chosen one shows as a `ResourceChip` with a Clear `IconButton`; help "Leave empty and any approved definition counts as the right path." No kind select, no id field.
  - No repeats field and no reorder control: both are API and CLI only in v1.
  - Footer: Cancel (`invisible`), Save (`primary`, busy "Saving…"); for an existing question a ⋯ with **Remove question** (`ConfirmAction tone="danger"`, "Remove this question? Its past results stay in old runs.", `meta: { success: 'Question removed.' }`).
- [ ] **Step 4: Save.** New: POST `/sets/{id}/questions` `{ question, expected_text | per_persona, persona_ids, trusted_path }`; existing: PATCH `/questions/{id}` with `versions` from the loaded expectations. Personas with `content_hidden` stay in `persona_ids` and are never in `per_persona`; the server leaves their expectations untouched (overview REST contract, PATCH rule). `meta: { success: { inPlace: true }, errorShownInline: true }`; on success the panel stays open on `?question=<id>` showing the returned `checks_summary` and `dirty` resets. Errors: `placeErrors(error, { question: [], expected_text: [], ...personaIds })`, `rest` in a `Note tone="danger"` at the top of the panel; a 409 stale version reads "Someone changed this question while you edited. Reload it to see their version." with a Reload action.
- [ ] **Step 5: Run the tests.** Expected: all three PASS.
- [ ] **Step 6: Commit** `feat(brain-score): plain-words question form`.

### Task 8: Run confirm, running state and Stop run

**Files:**
- Create: `web/src/features/brain-score/RunConfirm.tsx`
- Modify: `web/src/routes/knowledge/score/$set_id.tsx`, `web/src/features/brain-score/setView.tsx`

**Interfaces:**
- Consumes: `useRun`, `isActiveRun`, `runAgainLabel`, `RunPlan` (the no-confirm POST response).
- Produces: `RunConfirm({ api, bootstrap, set, open, onClose, onStarted }: {…; onStarted: (runId: string) => void })`; `StopRunConfirm({ api, runId, open, onClose })`.

- [ ] **Step 1: `RunConfirm`.** On open, make one idempotency key (`crypto.randomUUID()`) held for the dialog's life, and POST `/sets/{id}/runs` without `confirm` for the plan. `ConfirmAction` `tone="primary"`, `loading="Pricing the run"` until the plan arrives, title "Run {title}?", body "{brand} answers each question as each person it lists. The instance pays.", then a `FactList` with Answers "27 (15 questions, 4 people)" (`answers`, `questions`, `people`), Estimated cost "about $9.80" (`estimate_usd`), Stops at "$15.00" (`budget_usd`), Asked as (the labels of the personas not in `blocked_personas`); when `blocked_personas` is not empty a `Note tone="warn"` titled "Left out of this run" with one item "{label}: {reason}" per person; confirm **Run** (busy "Starting…"; `confirmDisabledReason` "Everyone in this set is left out" when `answers` is 0). Confirm POSTs `{ confirm: true, idempotency_key }`, `meta: { success: 'Run started.' }`, then `onStarted(run_id)` sets `?run=`. Errors stay in the dialog (`error`), readable (errors-are-readable).
- [ ] **Step 2: Running state** while `isActiveRun(run.status)`: header `status: { tone: 'running', label: 'Running · 9 of 27' }`, the two header actions become one `secondaryAction` **Stop run**; facts become Previous run "78", Done "9 of 27", Spent so far "$3.40 of $15.00"; the Cost section becomes "This run": Spent so far "$3.40 of $15.00", Answers done "9 of 27", Expected total "about $9.80"; the Runs list gets a `running` row "Now · running" with "9 of 27 · $3.40"; grid cells fill in from the polled `GET /runs/{id}` (Task 1 `refetchInterval`). The Note is left out while running.
- [ ] **Step 3: Stop run.** `ConfirmAction tone="danger"`, title "Stop this run?", body "Answers already graded stay. The run is marked incomplete and gets no score.", confirm "Stop run", POST `/runs/{id}/cancel`, `meta: { success: 'Run stopped.' }`.
- [ ] **Step 4: End of a run.** When polling sees `finished`, `incomplete`, `stopped_budget`, `cancelled` or `stopped_authority`, it stops, and the page shows the finished or incomplete facts of Task 4. A stopped run adds one Note item from `run.stop_reason`: `budget` → warn "This run stopped at its budget of {budget_usd}"; `cancelled` → warn "This run was stopped"; `switched_off` → warn "This run stopped: Brain Score was switched off"; `persona_inactive` or `persona_missing` → danger "This run stopped: a person in it was deactivated"; any other reason → danger "This run stopped: you can no longer view as a person in it".
- [ ] **Step 5: Verify** in Task 10 (double click on Run makes one run; a run with a small budget ends Incomplete). `pnpm --dir web typecheck && pnpm --dir web lint` pass.
- [ ] **Step 6: Commit** `feat(brain-score): priced run confirm and live running state`.

### Task 9: User docs and glossary

**Files:**
- Modify: `app/user_docs/brain-score.md` (Phase 4 created it with *From the command line* and the `brain_score` gate)
- Modify: `app/documentation.py:479` (`FEATURE_GATES`), `:652` (`GATED_PATHS`)
- Modify: `GLOSSARY.md` (section `## Brain`, after Phase 2's **Expected answer**)

- [ ] **Step 1: Gate for the pages.** The page itself stays on Phase 4's `brain_score` gate (it documents the CLI, which works with Brain off). Links to the web pages need Brain too: `_gate_brain_score_pages() -> bool` = `_gate_knowledge() and _gate_brain_score()`; `FEATURE_GATES["brain_score_pages"]`; `GATED_PATHS["/knowledge/score"] = "brain_score_pages"`; add `brain_score_pages` to the gate list in `docs/user-documentation.md`.
- [ ] **Step 2: Page.** Keep Phase 4's front matter; set `summary: Check how well {{ brand }} answers questions with known answers, asked as real people, and see why each miss happened.` Add, before *From the command line*: What it is; Write a set (questions, the expected answer in plain words with the salary example from the spec, "We'll check that", a different answer per person, Should use); People (the View as them rule, admin powers off, their own history, memory and budget untouched); Run it (price and confirm, who is left out and why, budget, one question at a time per person, Stop run); Read the grid (a table of the marks and words from Task 5); Answer changed; Leaks and the Access line; Archive and unarchive a set; what only the CLI does in v1 (compare any two runs, reorder questions, ask a question several times with `--repeats`). Links by name and path (`[Brain Score](/knowledge/score)`, `[Brain](/documentation/brain)`), never by screen position.
- [ ] **Step 3: Glossary** (`agnes-domain-language` skill, rule 17). Phase 2 added **Brain Score**, **Brain Score set**, **Persona** (scoring) and **Expected answer**; this phase adds three entries after them, each a definition and an `_Avoid_` line:
  - **Answer changed**: a result where Agnes reached a new figure by the same trusted path, with the same definition and period, as its last right answer, so the data probably moved. It counts once an admin confirms it, which updates that Persona's Expected answer, or rejects it as wrong. _Avoid_: drift (in text people read), stale answer.
  - **Leak** (Brain Score): a result where a figure or name the Expected answer says must not appear does appear, even inside a refusal. Never averaged into the Brain Score; shown on its own red line. _Avoid_: failed refusal, breach.
  - **Asked back**: a result where Agnes asked a clarifying question instead of answering. It counts as not right. _Avoid_: clarification, needs input.
- [ ] **Step 4: Verify.** `.venv/bin/pytest tests/test_user_docs.py -q` passes.
- [ ] **Step 5: Commit** `docs(brain-score): user guide and glossary terms`.

### Task 10: Verify in the running app and pass the UI review

- [ ] **Step 1: Launch** with the `verify-agnes-app` skill: `.claude/skills/verify-agnes-app/scripts/launch.sh`, Brain on, then the spec §9 setup (two personas in different groups via `scripts/persona.sh`, a row policy on `$user_email`, one certified query, one approved metric, a "sees everything" account) and a five-question set made through the web form (a leak, a correct refusal, a trusted right answer, an improvised right answer, a drift). Run it from the web.
- [ ] **Step 2: Drive and screenshot** at desktop width, 768 px and 375 px, light and dark: the menu line (with a leak mark; as a non-admin, no line), the list (and its empty state on a fresh instance), the set page before the first run, the confirm, the running state (cells filling in, Stop run), the finished grid with each filter, the leak panel, the drift panel with Confirm, a question saved with "We'll check that", a 422 at the field, a second admin who may not view as one persona (hidden lines, untouched expectation after Save), a grid with seven personas scrolling sideways, a double click on Run (one run in `agnes brain-score runs list`). Run `scripts/dev/ui_probe.py` as the skill's *Measure page quality* section says. Save the evidence where the skill's *Evidence* section says; clean up with `scripts/cleanup.sh`.
- [ ] **Step 3: UI review gate.** Run the `agnes-reviewer-ui` agent on the branch diff (`scripts/dev/ui_review_gate.py` holds the turn until it has run). Fix every finding that cites a rule; list any left, with the reason, in the PR description.
- [ ] **Step 4: Run the route tests** `pnpm --dir web exec vitest run src/routes/knowledge/score.test.tsx`. Expected: 3 passed.
- [ ] **Step 5: Commit** fixes `fix(brain-score): UI review findings`.

### Task 11: Changelog, checks and the PR

**Files:**
- Create: `changelog.d/brain-score-web.md`

- [ ] **Step 1: Fragment.**

```markdown
### Added
- **Brain Score in Brain.** Admins keep sets of questions with the answers they expect, in plain
  words, and see each run as a grid of every question asked as every person, with the price before
  each run, a side panel for every answer, and a Brain Score line in the Brain menu. Read
  `/documentation/brain-score`.
```

- [ ] **Step 2: Web checks.** `pnpm --dir web install && pnpm --dir web check`. Expected: lint, typecheck, tests and build pass.
- [ ] **Step 3: Sync-map.** `python3 scripts/verify_syncmap.py`. Expected: no errors; fix any warning it names (docs, user docs, glossary rows).
- [ ] **Step 4: Smoke lane.** `.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q`. Expected: pass.
- [ ] **Step 5: PR.** Push `mj/brain-score-web`, `gh pr create` (title "Brain Score: web pages, user docs, glossary"; body: what the pages do, what stays CLI-only in v1, the tests and why each is allowed (rule 13), what was checked in the browser with the screenshots, UI review findings left, "Ticket: TBD by the coordinator"; ends with the Claude Code footer). Mark it ready, arm `gh pr merge <N> --merge --auto`, run `python3 scripts/dev/pr_next_step.py <N>` after every push, and after merge watch `release.yml` until `smoke-test` is green.

